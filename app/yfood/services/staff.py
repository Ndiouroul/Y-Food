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


def invite(user, est, email, ws_ids, base_url, delivery=None):
    """Ajout d'un membre. `delivery` (dict) reçoit le résultat de l'envoi de l'invitation par e-mail."""
    access.require_perm(user, est, "staff.manage")
    posts = [_ws(est, w) for w in ws_ids]
    if not posts:
        raise DomainError("Affectez au moins un poste.")
    from .emails import check_address
    address = check_address(email, "Email de la personne")
    if address == (user.email or "").lower():
        raise DomainError("C'est votre propre adresse : vous ne pouvez pas vous ajouter vous-même.")
    known = identity.user_by_login(address)
    if known and known.id == est.account.owner_user_id:
        raise DomainError(f"{address} est l'adresse du propriétaire, qui dispose déjà de toutes les permissions.")
    if known:
        existing = Session.scalar(select(StaffMember).where(StaffMember.establishment_id == est.id,
                                                            StaffMember.user_id == known.id))
        if existing and existing.status == "active":
            raise Conflict(f"L'adresse {address} est déjà utilisée par un membre de l'équipe de {est.name}.")
        if existing and existing.status == "pending_approval":
            raise Conflict(f"L'adresse {address} est déjà invitée à {est.name} : elle attend l'accord du propriétaire.")
        if existing and existing.status == "disabled":
            raise Conflict(f"L'adresse {address} appartient à un membre désactivé de {est.name} : "
                           "utilisez « Réactiver » dans la liste du personnel.")
    delivery = {} if delivery is None else delivery
    target = identity.invite_user(address, base_url, f"Équipe {est.name}", delivery=delivery)
    member = Session.scalar(select(StaffMember).where(StaffMember.establishment_id == est.id,
                                                      StaffMember.user_id == target.id))
    accounts.check_capacity(est, "staff")
    # Ajout par le propriétaire : actif tout de suite. Ajout par un gérant : inactif jusqu'à l'accord du
    # propriétaire (avisé dans la messagerie interne et sur WhatsApp).
    by_owner = user.id == est.account.owner_user_id
    status = "active" if by_owner else "pending_approval"
    if member:
        member.status, member.invited_by_id = status, user.id
    else:
        member = StaffMember(establishment_id=est.id, user_id=target.id, invited_by_id=user.id, status=status)
        Session.add(member)
        Session.flush()
    if by_owner:
        member.approved_by_id, member.approved_at = user.id, utcnow()
    for ws in posts:
        Session.add(StaffPost(member_id=member.id, workstation_id=ws.id, assigned_by_id=user.id))
    roles = ", ".join(w.name for w in posts)
    if by_owner:
        notify(target.id, "account", f"Vous rejoignez l'équipe de {est.name}", roles, link=f"/pro/postes/{est.id}",
               email=True, whatsapp=True)
    else:
        notify(est.account.owner_user_id, "account", f"Personnel à approuver : {est.name}",
               f"{user.display_name} a ajouté {target.email} ({roles}). Approuvez ou refusez dans Personnel.",
               link="/pro/personnel", whatsapp=True)
    if delivery.get("new_account") and not delivery.get("sent"):
        why = ("l'envoi d'e-mails n'est pas encore configuré sur Y-Food" if delivery.get("reason") == "not_configured"
               else "le serveur de messagerie n'a pas pu le transmettre")
        notify(user.id, "account", f"Invitation non envoyée à {target.email}",
               f"Le membre est bien ajouté à {est.name}, mais l'e-mail d'invitation n'est pas parti ({why}). "
               "Transmettez-lui le lien de connexion Y-Food vous-même.", link="/pro/personnel")
    audit(user, "staff.invited", "staff_member", member.id,
          after={"posts": ",".join(w.code for w in posts), "status": status})
    Session.flush()
    return member


def approve(user, est, member_id, approved, note=""):
    """Décision du propriétaire sur un membre ajouté par un gérant."""
    access.require(user.id == est.account.owner_user_id, "Seul le propriétaire approuve le personnel.")
    member = _member(est, member_id)
    if member.status != "pending_approval":
        raise Conflict("Ce membre n'attend pas d'approbation.")
    if approved:
        accounts.check_capacity(est, "staff", extra=1)
        member.status, member.approved_by_id, member.approved_at = "active", user.id, utcnow()
        notify(member.user_id, "account", f"Vous rejoignez l'équipe de {est.name}",
               ", ".join(p.workstation.name for p in member.posts), link=f"/pro/postes/{est.id}", email=True,
               whatsapp=True)
    else:
        member.status = "disabled"
        for p in member.posts:
            p.removed_at = utcnow()
    if member.invited_by_id and member.invited_by_id != user.id:
        notify(member.invited_by_id, "account",
               f"{member.user.email} {'approuvé' if approved else 'refusé'} par le propriétaire",
               (note or "")[:200], link="/pro/personnel")
    audit(user, "staff.approved" if approved else "staff.refused", "staff_member", member.id, reason=note)
    return member


def pending_approvals(owner):
    """Membres en attente d'approbation dans tous les établissements du propriétaire."""
    from ..models import BusinessAccount, Establishment
    return Session.scalars(select(StaffMember).join(Establishment, Establishment.id == StaffMember.establishment_id)
                           .join(BusinessAccount, BusinessAccount.id == Establishment.account_id)
                           .where(BusinessAccount.owner_user_id == owner.id,
                                  StaffMember.status == "pending_approval")).all()


def team(owner):
    """Tableau « Personnel » du propriétaire : une ligne par personne et par restaurant (rôle, nom, téléphone,
    restaurant, état). Une même personne peut travailler dans plusieurs restaurants."""
    from ..models import BusinessAccount, Establishment
    rows = Session.execute(select(StaffMember, Establishment).join(Establishment, Establishment.id ==
                                                                   StaffMember.establishment_id)
                           .join(BusinessAccount, BusinessAccount.id == Establishment.account_id)
                           .where(BusinessAccount.owner_user_id == owner.id)
                           .order_by(Establishment.name, StaffMember.created_at)).all()
    return [{"id": m.id, "establishment_id": e.id, "establishment": e.name, "user_id": m.user_id,
             "name": m.user.display_name, "email": m.user.email, "phone": m.user.phone, "status": m.status,
             "roles": [p.workstation.name for p in m.posts], "role_codes": [p.workstation.code for p in m.posts]}
            for m, e in rows]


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
    if status == "active" and member.status == "pending_approval":
        raise Conflict("Ce membre attend l'approbation du propriétaire.")
    if status == "active":
        accounts.check_capacity(est, "staff", extra=0 if member.status == "active" else 1)
    member.status = status
    audit(user, f"staff.{status}", "staff_member", member.id)
    return member


def post_history(est):
    return Session.scalars(select(StaffPost).join(StaffMember, StaffMember.id == StaffPost.member_id)
                           .where(StaffMember.establishment_id == est.id)
                           .order_by(StaffPost.assigned_at.desc()).limit(200)).all()
