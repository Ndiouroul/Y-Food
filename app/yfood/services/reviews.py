"""Validation par l'IA de Y-GPU de tout élément créé ou modifié (socle/autoreview.py).

Les articles du menu gardent leur propre circuit (services/validation.py : publication décidée par Y-Food) ; ici
sont couverts les autres éléments : structures, établissements, rubriques, menus du jour, ingrédients, fournisseurs.
"""
from sqlalchemy import select

from ..db import Session
from ..models import BusinessAccount, DailyMenu, Establishment, Ingredient, MenuSection, RoleAssignment, Supplier
from ..socle import autoreview

SITE = ("Y-Food : plateforme de restauration et d'alimentation au Sénégal (restaurants, fast-foods, traiteurs, "
        "pâtisseries, boissons, commerces et fournisseurs de produits alimentaires, plats, menus, ingrédients). "
        "Tout ce qui n'est ni alimentaire ni lié à la restauration est hors sujet (véhicules, vêtements, "
        "électronique, immobilier…).")


def _est_owner(est):
    return est.account.owner_user_id if est and est.account else None


def _by_est(obj):
    return _est_owner(Session.get(Establishment, obj.establishment_id))


def _notify(user_id, title, body, link):
    from .common import notify
    notify(user_id, "moderation", title, body, link=link)


def _moderators():
    return Session.scalars(select(RoleAssignment.user_id).where(RoleAssignment.role.in_(("admin", "moderator")),
                                                                RoleAssignment.active.is_(True))).all()


def setup():
    autoreview.configure("yfood", SITE, notify=_notify, moderators=_moderators,
                         link=lambda kind, obj: "/admin/validations-ia")
    autoreview.register(BusinessAccount, "structure", "structure",
                        {"name": "Nom", "seller_class": "Type de vendeur", "activity_codes": "Activités"},
                        owner=lambda a: a.owner_user_id)
    autoreview.register(Establishment, "establishment", "établissement",
                        {"name": "Nom", "description": "Description", "specialties": "Spécialités",
                         "activity_codes": "Activités", "address": "Adresse"},
                        images=("logo_key", "cover_key"), owner=_est_owner)
    autoreview.register(MenuSection, "menu_section", "rubrique du menu", {"name": "Nom"}, owner=_by_est)
    autoreview.register(DailyMenu, "daily_menu", "menu du jour", {"title": "Titre", "note": "Note"},
                        owner=_by_est)
    autoreview.register(Ingredient, "ingredient", "ingrédient", {"name": "Nom", "unit": "Unité"}, owner=_by_est)
    autoreview.register(Supplier, "supplier", "fournisseur", {"name": "Nom"}, owner=_by_est)
    autoreview.install(Session)


def process(limit=10):
    return autoreview.process(Session, limit)
