"""Données de démonstration (développement uniquement, jamais en production).

Crée un professionnel qualifié avec un restaurant publié (carte validée, menu du jour, ingrédients et recettes)
et un grossiste ouvert à la vente professionnelle. Mot de passe : variable DEMO_PASSWORD.
"""
import os
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from werkzeug.security import generate_password_hash

from .db import Session
from .models import (BusinessAccount, DailyMenu, DailyMenuEntry, Establishment, Ingredient, Item, MenuSection,
                     RecipeLine, User)
from .services import accounts, catalog, staff
from .utils import utcnow

WEEK = {str(d): [["11:00", "23:00"]] for d in range(7)}


def _user(email, first, last, pwd):
    u = User(email=email, pseudo=email.split("@")[0].replace(".", "-")[:30], first_name=first, last_name=last,
             phone="+221770000000", state="active", password_hash=generate_password_hash(pwd), email_verified_at=utcnow())
    Session.add(u)
    Session.flush()
    return u


def _est(account, name, slug, codes, commune, lat, lng, rules=None, **kw):
    from .socle import senegal
    region, department, commune_name = senegal.commune(commune)
    est = Establishment(account_id=account.id, slug=slug, name=name, activity_codes=codes, commune_code=commune,
                        region=region, department=department, address=f"{name}, {commune_name}", phone="+221338000000", status="published",
                        opening_hours=WEEK, ordering_hours=WEEK, published_at=utcnow(),
                        order_rules={**accounts.RULE_DEFAULTS, **(rules or {})}, pickup_contact_name="Accueil",
                        pickup_contact_phone="+221338000000", **{"dine_in": True, "pickup": True, **kw})
    Session.add(est)
    Session.flush()
    staff.ensure_standard_posts(est)
    return est


def _item(est, section, name, price, category, kind="prepared", **kw):
    it = Item(establishment_id=est.id, section_id=section.id if section else None, name=name, price=Decimal(price),
              category_code=category, kind=kind, description=kw.pop("description", f"{name} maison."),
              validation_status="accepted", validated_version=1, **kw)
    Session.add(it)
    Session.flush()
    it.public = catalog.snapshot(it)
    return it


def seed_demo():
    if Session.scalar(select(Establishment.id).limit(1)):
        return "Données déjà présentes."
    pwd = os.getenv("DEMO_PASSWORD") or "demo-yfood-2026"
    owner = _user("resto@demo.yfood.local", "Awa", "Diop", pwd)
    acc = BusinessAccount(owner_user_id=owner.id, name="Chez Awa", seller_class="establishment",
                          activity_codes=["restaurant"], qualification_status="qualified", qualified_at=utcnow())
    Session.add(acc)
    Session.flush()
    resto = _est(acc, "Chez Awa", "chez-awa", ["restaurant"], "DAK-DAKARPLATEAU", None, None,
                 {"payment_modes": ["at_counter", "on_pickup"], "auto_decrement": True}, accent="#e8590c",
                 description="Cuisine sénégalaise familiale, plats du jour et jus locaux.",
                 specialties="Thiéboudienne, yassa, bissap")
    plats = MenuSection(establishment_id=resto.id, name="Plats", position=1)
    boissons = MenuSection(establishment_id=resto.id, name="Boissons", position=2)
    Session.add_all([plats, boissons])
    Session.flush()
    thieb = _item(resto, plats, "Thiéboudienne", "2500", "plat", prep_minutes=25,
                  ingredients="Riz, poisson, légumes, tomate", allergens=["poisson"])
    _item(resto, plats, "Yassa poulet", "2000", "plat", ingredients="Poulet, oignons, citron, moutarde",
          allergens=["moutarde"])
    _item(resto, boissons, "Jus de bissap", "500", "boisson", kind="beverage", sale_unit="unit", unit_label="bouteille 33 cl",
          quantity_available=Decimal("40"), availability="limited")
    mafe = _item(resto, plats, "Mafé bœuf", "2200", "plat", in_catalog=False, ingredients="Bœuf, arachide",
                 allergens=["arachide"])
    today = accounts.local_now().date()
    menu = DailyMenu(establishment_id=resto.id, title="Menu du jour", start_date=today, end_date=today + timedelta(days=6),
                     status="published")
    Session.add(menu)
    Session.flush()
    Session.add(DailyMenuEntry(menu_id=menu.id, item_id=mafe.id, price=Decimal("2000"), quantity_limit=Decimal("20")))
    rice = Ingredient(establishment_id=resto.id, name="Riz brisé", unit="kg", stock=Decimal("25"),
                      alert_threshold=Decimal("5"), avg_cost=Decimal("450"))
    fish = Ingredient(establishment_id=resto.id, name="Poisson (thiof)", unit="kg", stock=Decimal("8"),
                      alert_threshold=Decimal("2"), avg_cost=Decimal("3500"))
    Session.add_all([rice, fish])
    Session.flush()
    Session.add_all([RecipeLine(item_id=thieb.id, ingredient_id=rice.id, quantity=Decimal("200"), unit="g"),
                     RecipeLine(item_id=thieb.id, ingredient_id=fish.id, quantity=Decimal("150"), unit="g")])

    wholesaler = _user("grossiste@demo.yfood.local", "Moussa", "Fall", pwd)
    acc2 = BusinessAccount(owner_user_id=wholesaler.id, name="Fall Denrées", seller_class="wholesaler",
                           activity_codes=["grossiste"], qualification_status="qualified", qualified_at=utcnow())
    Session.add(acc2)
    Session.flush()
    depot = _est(acc2, "Fall Denrées", "fall-denrees", ["grossiste"], "DAK-MEDINA", None, None,
                 {"supply_enabled": True, "supply_terms": "Livraison sous 48 h, paiement à 15 jours.",
                  "supply_min_total": "10000"}, dine_in=False)
    _item(depot, None, "Riz brisé parfumé", "450", "epicerie", kind="grocery", sale_unit="weight", unit_label="kg",
          quantity_available=Decimal("2000"), min_order_qty=Decimal("25"),
          volume_prices=[{"min_qty": "100", "price": "420"}], origin="Déclarée : importation")
    return ("Démonstration créée : resto@demo.yfood.local et grossiste@demo.yfood.local "
            "(mot de passe : variable DEMO_PASSWORD).")
