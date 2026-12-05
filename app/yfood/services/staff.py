"""Postes de travail et équipes (README 1 §8, README 2 §7).

- postes standards (gérant, caisse, cuisine, service, retrait, livraison) créés avec l'établissement,
  postes personnalisés possibles, permissions définies action par action ;
- une personne peut cumuler des postes, un poste peut être tenu par plusieurs personnes ;
- les réaffectations n'effacent rien : l'historique des affectations est conservé.
"""
from sqlalchemy import select

from ..db import Session
from ..models import StaffMember, StaffPost, Workstation
from ..utils import Conflict, DomainError, NotFound, slugify, utcnow
from . import access, accounts, identity
from .common import audit, notify


def ensure_standard_posts(est):
    existing = {w.code for w in Session.scalars(select(Workstation).where(Workstation.establishment_id == est.id))}
    for code, (name, perms) in access.STANDARD_POSTS.items():
        if code not in existing:
            Session.add(Workstation(establishment_id=est.id, code=code, name=name, permissions=list(perms),
                                    standard=True))
    Session.flush()


def workstations(est, active_only=False):
    q = select(Workstation).where(Workstation.establishment_id == est.id).order_by(Workstation.standard.desc(),
                                                                                  Workstation.name)
    if active_only:
        q = q.where(Workstation.active.is_(True))
    return Session.scalars(q).all()


def _ws(est, ws_id):
    ws = Session.get(Workstation, ws_id or "")
    if not ws or ws.establishment_id != est.id:
        raise NotFound("Poste introuvable.")
    return ws


def save_workstation(user, est, form, ws_id=None):
    access.require_perm(user, est, "staff.manage")
    perms = [p for p in form.getlist("permissions") if p in access.PERMISSIONS]
    name = (form.get("name") or "").strip()[:80]
    if len(name) < 2:
        raise DomainError("Nom du poste requis.")
    if ws_id:
        ws = _ws(est, ws_id)
        before = {"permissions": ",".join(ws.permissions)}
        if ws.code == "manager" and "staff.manage" not in perms:
            raise DomainError("Le poste Gérant conserve la gestion des équipes.")
        ws.name, ws.permissions = name, perms
        ws.active = form.get("active", "1") in ("1", "on")
        if ws.code == "manager":
            ws.active = True
    else:
        code = slugify(form.get("code") or name).replace("-", "_")[:30]
        if Session.scalar(select(Workstation.id).where(Workstation.establishment_id == est.id,
                                                       Workstation.code == code)):
            raise Conflict("Un poste porte déjà ce code.")
        ws, before = Workstation(establishment_id=est.id, code=code, name=name, permissions=perms), {}
        Session.add(ws)
        Session.flush()
    audit(user, "staff.workstation_saved", "workstation", ws.id, before=before,
          after={"name": ws.name, "permissions": ",".join(ws.permissions)})
    return ws


def members(est):
    return Session.scalars(select(StaffMember).where(StaffMember.establishment_id == est.id)
                           .order_by(StaffMember.status, StaffMember.created_at)).all()


def _member(est, member_id):
    m = Session.get(StaffMember, member_id or "")
    if not m or m.establishment_id != est.id:
        raise NotFound("Membre introuvable.")
    return m


def invite(user, est, email, ws_ids, base_url):
    access.require_perm(user, est, "staff.manage")
    posts = [_ws(est, w) for w in ws_ids]
    if not posts:
        raise DomainError("Affectez au moins un poste.")
    target = identity.invite_user(email, base_url, f"Équipe {est.name}")
    if target.id == est.account.owner_user_id:
        raise DomainError("Le titulaire du compte dispose déjà de toutes les permissions.")
    member = Session.scalar(select(StaffMember).where(StaffMember.establishment_id == est.id,
                                                      StaffMember.user_id == target.id))
    if member and member.status == "active":
        raise Conflict("Cette personne fait déjà partie de l'équipe.")
    accounts.check_capacity(est.account, "staff")
    if member:
        member.status = "active"
    else:
        member = StaffMember(establishment_id=est.id, user_id=target.id, invited_by_id=user.id)
        Session.add(member)
        Session.flush()
    for ws in posts:
        Session.add(StaffPost(member_id=member.id, workstation_id=ws.id, assigned_by_id=user.id))
    notify(target.id, "account", f"Vous rejoignez l'équipe de {est.name}",
           ", ".join(w.name for w in posts), link=f"/pro/{est.id}/", email=True)
    audit(user, "staff.invited", "staff_member", member.id, after={"posts": ",".join(w.code for w in posts)})
    Session.flush()
    return member


def set_posts(user, est, member_id, ws_ids):
    """Réorganise les postes d'un membre ; les affectations retirées restent dans l'historique."""
    access.require_perm(user, est, "staff.manage")
    member = _member(est, member_id)
    wanted = {_ws(est, w).id for w in ws_ids}
    current = Session.scalars(select(StaffPost).where(StaffPost.member_id == member.id,
                                                      StaffPost.removed_at.is_(None))).all()
    have = {p.workstation_id for p in current}
    for p in current:
        if p.workstation_id not in wanted:
            p.removed_at = utcnow()
    for ws_id in wanted - have:
        Session.add(StaffPost(member_id=member.id, workstation_id=ws_id, assigned_by_id=user.id))
    audit(user, "staff.posts_changed", "staff_member", member.id, before={"posts": ",".join(sorted(have))},
          after={"posts": ",".join(sorted(wanted))})
    Session.flush()
    Session.expire(member)
    return member


def set_member_status(user, est, member_id, status):
    access.require_perm(user, est, "staff.manage")
    if status not in ("active", "disabled"):
        raise DomainError("État invalide.")
    member = _member(est, member_id)
    if member.user_id == user.id:
        raise DomainError("Vous ne pouvez pas modifier votre propre accès.")
    if status == "active":
        accounts.check_capacity(est.account, "staff", extra=0 if member.status == "active" else 1)
    member.status = status
    audit(user, f"staff.{status}", "staff_member", member.id)
    return member


def post_history(est):
    return Session.scalars(select(StaffPost).join(StaffMember, StaffMember.id == StaffPost.member_id)
                           .where(StaffMember.establishment_id == est.id)
                           .order_by(StaffPost.assigned_at.desc()).limit(200)).all()
