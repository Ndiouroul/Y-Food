"""Contrôle d'accès.

Deux niveaux indépendants :
- rôles de la plateforme Y-Food (globaux) : admin, moderator (qualification et revue des fiches),
  accountant, support ;
- dans un établissement : le propriétaire du compte a toutes les permissions ; un employé n'a que les
  permissions des postes qui lui sont affectés (README 1 §8 : une personne cumulant caisse et cuisine ne
  reçoit que ces actions). Les permissions sont vérifiées côté serveur à chaque action.
"""
from sqlalchemy import select

from ..db import Session
from ..models import Establishment, StaffMember
from ..utils import Forbidden, NotFound, utcnow

ROLES = {"admin": "Administration", "moderator": "Modération et qualification", "accountant": "Comptabilité",
         "support": "Support"}
ROLE_SCOPES = {r: ("global",) for r in ROLES}

PERMISSIONS = {
    "establishment.manage": "Configurer l'établissement (infos, horaires, modes, publication)",
    "staff.manage": "Gérer les postes, employés et permissions",
    "catalog.manage": "Gérer la carte, les menus du jour et les prix",
    "availability.update": "Modifier les disponibilités (épuisé, indisponible)",
    "orders.view": "Consulter les commandes",
    "orders.check": "Caisse : vérifier, confirmer, refuser, proposer une modification",
    "payments.collect": "Encaisser et confirmer les paiements",
    "payments.refund": "Rembourser",
    "kitchen.prepare": "Cuisine : prendre en charge, préparer, valider la fin",
    "service.serve": "Service : remettre à table",
    "pickup.handoff": "Retrait : remettre au client",
    "transit.supervise": "Livraison : suivre Y-Transit et remettre au livreur",
    "orders.cancel": "Annuler une commande, déclarer et résoudre un incident",
    "stock.manage": "Stocks, recettes, inventaires",
    "purchases.manage": "Achats, fournisseurs et commandes professionnelles",
    "reports.view": "Statistiques et comptabilité de l'établissement",
    "devices.manage": "Appareils de gestion locale",
}
STANDARD_POSTS = {
    "manager": ("Gérant", list(PERMISSIONS)),
    "cashier": ("Caissier", ["orders.view", "orders.check", "payments.collect", "availability.update"]),
    "cook": ("Cuisinier", ["orders.view", "kitchen.prepare", "availability.update"]),
    "server": ("Serveur", ["orders.view", "service.serve"]),
    "pickup": ("Responsable de retrait", ["orders.view", "pickup.handoff", "payments.collect"]),
    "delivery": ("Responsable de livraison", ["orders.view", "transit.supervise"]),
}


def active_roles(user):
    if not user:
        return []
    now = utcnow()
    return [r for r in user.roles if r.active and (r.expires_at is None or r.expires_at > now)]


def role_names(user):
    return {r.role for r in active_roles(user)}


def has_role(user, *roles):
    return bool(role_names(user) & set(roles))


def is_staff(user):
    return bool(role_names(user))


def require(condition, message="Action non autorisée."):
    if not condition:
        raise Forbidden(message)


def can_moderate(user):
    return has_role(user, "admin", "moderator")


def can_finance(user):
    return has_role(user, "admin", "accountant")


# ------------------------------------------------------------------ établissements
def membership(user, establishment):
    if not user or not establishment:
        return None
    return Session.scalar(select(StaffMember).where(StaffMember.establishment_id == establishment.id,
                                                    StaffMember.user_id == user.id, StaffMember.status == "active"))


def is_owner(user, establishment):
    return bool(user and establishment and establishment.account.owner_user_id == user.id)


def permissions(user, establishment):
    """Permissions effectives d'une personne dans un établissement."""
    if not user or not establishment or user.state != "active":
        return set()
    if is_owner(user, establishment):
        return set(PERMISSIONS)
    member = membership(user, establishment)
    if not member:
        return set()
    perms = set()
    for post in member.posts:
        if post.workstation.active:
            perms.update(p for p in post.workstation.permissions if p in PERMISSIONS)
    return perms


def can(user, establishment, *perms):
    have = permissions(user, establishment)
    return any(p in have for p in perms)


def require_perm(user, establishment, *perms):
    if not can(user, establishment, *perms):
        raise Forbidden("Votre poste ne permet pas cette action.")


def establishment_for(user, establishment_id, *perms):
    """Établissement accessible (404 si la personne n'y a aucun accès : pas d'énumération)."""
    est = Session.get(Establishment, establishment_id or "")
    if not est or not permissions(user, est):
        raise NotFound("Établissement introuvable.")
    if perms:
        require_perm(user, est, *perms)
    return est


def my_establishments(user):
    if not user:
        return []
    from ..models import BusinessAccount
    owned = Session.scalars(select(Establishment).join(BusinessAccount)
                            .where(BusinessAccount.owner_user_id == user.id)).all()
    staffed = Session.scalars(select(Establishment).join(StaffMember, StaffMember.establishment_id == Establishment.id)
                              .where(StaffMember.user_id == user.id, StaffMember.status == "active")).all()
    seen, out = set(), []
    for e in list(owned) + list(staffed):
        if e.id not in seen:
            seen.add(e.id)
            out.append(e)
    return sorted(out, key=lambda e: e.name.lower())
