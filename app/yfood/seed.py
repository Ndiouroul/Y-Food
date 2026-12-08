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
from .models import (BusinessAccount, DailyMenu, DailyMenuEntry, Establishment, Ingredient, Item,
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
                        lat=lat, lng=lng, validation_status="accepted",
                        opening_hours=WEEK, ordering_hours=WEEK, published_at=utcnow(),
                        order_rules={**accounts.RULE_DEFAULTS, **(rules or {})}, pickup_contact_name="Accueil",
                        pickup_contact_phone="+221338000000", **{"dine_in": True, "pickup": True, **kw})
    Session.add(est)
    Session.flush()
    staff.ensure_standard_posts(est)
    return est


def _item(est, name, price, category, kind="prepared", **kw):
    kw.setdefault("cuisine", "senegalaise" if category in ("plat", "boisson") else "")
    it = Item(establishment_id=est.id, name=name, price=Decimal(price),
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
    acc = BusinessAccount(owner_user_id=owner.id, name="Chez Awa", seller_class="establishment", validation_status="accepted",
                          activity_codes=["restaurant"], qualification_status="qualified", qualified_at=utcnow())
    Session.add(acc)
    Session.flush()
    resto = _est(acc, "Chez Awa", "chez-awa", ["restaurant"], "DAK-DAKARPLATEAU", 14.6708, -17.4381,
                 {"payment_modes": ["at_counter", "on_pickup"], "auto_decrement": True}, accent="#e8590c",
                 description="Cuisine sénégalaise familiale, plats du jour et jus locaux.",
                 specialties="Thiéboudienne, yassa, bissap")
    # Plats génériques du restaurant (vendus seulement à travers ses menus publiés).
    thieb = _item(resto, "Thiéboudienne", "2500", "plat", in_catalog=False, ingredients="Riz, poisson, légumes, tomate")
    yassa = _item(resto, "Yassa poulet", "2000", "plat", in_catalog=False, ingredients="Poulet, oignons, citron, moutarde")
    bissap = _item(resto, "Jus de bissap", "500", "boisson", kind="beverage", sale_unit="unit", in_catalog=False,
                   unit_label="bouteille 33 cl", quantity_available=Decimal("40"), availability="limited",
                   ingredients="Fleurs d'hibiscus, sucre, menthe")
    mafe = _item(resto, "Mafé bœuf", "2200", "plat", in_catalog=False, ingredients="Bœuf, pâte d'arachide, tomate")
    today = accounts.local_now().date()
    lunch = DailyMenu(establishment_id=resto.id, title="Déjeuner et dîner", status="published")  # toute la journée
    breakfast = DailyMenu(establishment_id=resto.id, title="Petit-déjeuner", available_from="07:00",
                          available_until="11:00", status="published")
    menu = DailyMenu(establishment_id=resto.id, title="Menu du jour", start_date=today, end_date=today + timedelta(days=6),
                     status="published")
    Session.add_all([lunch, breakfast, menu])
    Session.flush()
    Session.add_all([DailyMenuEntry(menu_id=lunch.id, item_id=it.id, position=i) for i, it in enumerate((thieb, yassa, bissap))])
    Session.add(DailyMenuEntry(menu_id=breakfast.id, item_id=bissap.id))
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
    acc2 = BusinessAccount(owner_user_id=wholesaler.id, name="Fall Denrées", seller_class="wholesaler", validation_status="accepted",
                           activity_codes=["grossiste"], qualification_status="qualified", qualified_at=utcnow())
    Session.add(acc2)
    Session.flush()
    depot = _est(acc2, "Fall Denrées", "fall-denrees", ["grossiste"], "DAK-MEDINA", 14.6858, -17.4560,
                 {"supply_enabled": True, "supply_terms": "Livraison sous 48 h, paiement à 15 jours.",
                  "supply_min_total": "10000"}, dine_in=False)
    _item(depot, "Riz brisé parfumé", "450", "epicerie", kind="grocery", sale_unit="weight", unit_label="kg",
          quantity_available=Decimal("2000"), min_order_qty=Decimal("25"),
          volume_prices=[{"min_qty": "100", "price": "420"}], origin="Déclarée : importation")
    return ("Démonstration créée : resto@demo.yfood.local et grossiste@demo.yfood.local "
            "(mot de passe : variable DEMO_PASSWORD).")
