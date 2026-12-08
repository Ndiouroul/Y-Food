"""Référentiels administrables : types d'activité, catégories alimentaires, packages (README 1 §2, §11).

La liste se modifie sans toucher au code. Les packages sont marqués « provisoires » : la grille définitive
de Y-Food doit être confirmée (README 1 §11) — les tarifs de Y-Shops ne sont pas repris d'office.
"""
from decimal import Decimal

from sqlalchemy import select

from ..db import Session
from ..models import ActivityType, FoodCategory, Plan
from ..utils import Conflict, DomainError, NotFound, money, slugify
from . import access
from .common import audit

KINDS = {"prepared": "Plat préparé", "beverage": "Boisson", "bakery": "Boulangerie / pâtisserie",
         "raw": "Produit brut / frais", "grocery": "Épicerie / produit emballé"}
FAMILIES = {"restauration": "Restauration", "commerce": "Commerce alimentaire",
            "production": "Production / transformation", "fourniture": "Fourniture / gros"}
SELLER_CLASSES = {"establishment": "Établissement de restauration", "commerce": "Commerce alimentaire",
                  "producer": "Producteur ou transformateur", "supplier": "Fournisseur alimentaire",
                  "wholesaler": "Grossiste alimentaire", "distributor": "Distributeur alimentaire"}
# Classes vendant exclusivement des denrées (aucun plat préparé sur place exigé, contrôle renforcé).
SUPPLY_CLASSES = ("supplier", "wholesaler", "distributor", "producer")

ALL = list(KINDS)
DEFAULT_ACTIVITIES = [
    ("restaurant", "Restaurant traditionnel", "restauration", ALL),
    ("restaurant_specialise", "Restaurant spécialisé", "restauration", ALL),
    ("fast_food", "Fast-food et restauration rapide", "restauration", ALL),
    ("pizzeria", "Pizzeria", "restauration", ALL),
    ("dibiterie", "Dibiterie, grillades et brochettes", "restauration", ALL),
    ("sandwicherie", "Chawarma, kebab et sandwicherie", "restauration", ALL),
    ("food_truck", "Food-truck et cuisine de rue", "restauration", ALL),
    ("emporter", "Vente de plats à emporter", "restauration", ALL),
    ("traiteur", "Traiteur et événementiel", "restauration", ALL),
    ("boulangerie", "Boulangerie et pâtisserie", "restauration", ["bakery", "beverage", "prepared", "grocery"]),
    ("cafe", "Café, salon de thé et boissons", "restauration", ["beverage", "bakery", "prepared"]),
    ("bar", "Bar, brasserie et vente de boissons", "restauration", ["beverage", "prepared", "grocery"]),
    ("glacier", "Glacier", "restauration", ["prepared", "beverage", "bakery"]),
    ("cantine", "Cantine et restauration collective", "restauration", ALL),
    ("hotel", "Hôtel proposant une offre alimentaire", "restauration", ALL),
    ("epicerie", "Épicerie et commerce alimentaire", "commerce", ["grocery", "raw", "beverage", "bakery"]),
    ("boucherie", "Boucherie et charcuterie", "commerce", ["raw", "grocery"]),
    ("poissonnerie", "Poissonnerie", "commerce", ["raw", "grocery"]),
    ("primeur", "Primeur, fruits et légumes", "commerce", ["raw", "grocery", "beverage"]),
    ("cereales", "Commerce de céréales, riz, farine et légumineuses", "commerce", ["raw", "grocery"]),
    ("grossiste", "Grossiste et fournisseur de denrées alimentaires", "fourniture", ["raw", "grocery", "beverage"]),
    ("producteur", "Producteur ou transformateur alimentaire", "production", ALL),
]
# Cuisine d'origine d'un plat : recherche et découverte (« manger chinois », « un plat de chez moi »).
CUISINES = {
    "senegalaise": "Sénégalaise", "africaine": "Africaine", "malienne": "Malienne", "ivoirienne": "Ivoirienne",
    "guineenne": "Guinéenne", "capverdienne": "Cap-verdienne", "marocaine": "Marocaine",
    "libanaise": "Libanaise", "turque": "Turque", "francaise": "Française", "italienne": "Italienne",
    "espagnole": "Espagnole", "portugaise": "Portugaise", "americaine": "Américaine", "mexicaine": "Mexicaine",
    "bresilienne": "Brésilienne", "chinoise": "Chinoise", "taiwanaise": "Taïwanaise", "japonaise": "Japonaise",
    "coreenne": "Coréenne", "thailandaise": "Thaïlandaise", "vietnamienne": "Vietnamienne", "indienne": "Indienne",
    "internationale": "Internationale",
}

# Seuls les restaurants organisent leurs plats en menus ; les autres (bar, glacier, pâtisserie, café, commerce,
# fournisseur…) publient leurs produits directement, un par un.
MENU_ACTIVITIES = ("restaurant", "restaurant_specialise", "fast_food", "pizzeria", "dibiterie", "sandwicherie",
                   "food_truck", "emporter", "traiteur", "cantine", "hotel")


def uses_menus(activity_codes):
    return any(code in MENU_ACTIVITIES for code in (activity_codes or []))


DEFAULT_CATEGORIES = [
    ("entree", "Entrées", "prepared", ["salade", "entrée", "pastel", "nem", "soupe", "accras", "beignet"]),
    ("plat", "Plats", "prepared", ["thieb", "thiéboudienne", "yassa", "mafé", "poulet", "poisson", "riz", "viande",
                                   "plat", "domoda", "soupou kandja", "caldou", "couscous", "grillade", "brochette",
                                   "dibi", "attiéké", "sauce", "ragoût", "pâtes", "pizza", "burger", "sandwich",
                                   "chawarma", "fataya", "omelette", "frites", "lakh", "thiéré", "ndambé"]),
    ("accompagnement", "Accompagnements", "prepared", ["frites", "riz", "attiéké", "alloco", "salade", "pain",
                                                       "couscous", "légumes"]),
    ("dessert", "Desserts", "prepared", ["dessert", "gâteau", "glace", "thiakry", "fondé", "salade de fruits",
                                         "crème", "yaourt", "lakh", "sombi", "tarte"]),
    ("boisson", "Boissons", "beverage", ["jus", "bissap", "bouye", "gingembre", "café", "thé", "ataya", "eau",
                                        "soda", "lait", "boisson", "ditakh", "touba", "smoothie", "citronnade"]),
    ("boulangerie", "Pain et viennoiseries", "bakery", ["pain", "baguette", "croissant", "brioche",
                                                       "viennoiserie", "pain au chocolat", "tapalapa"]),
    ("patisserie", "Pâtisseries", "bakery", ["gâteau", "tarte", "éclair", "pâtisserie", "cake", "beignet",
                                            "millefeuille", "macaron", "cupcake"]),
    ("viande", "Viandes", "raw", ["viande", "bœuf", "boeuf", "mouton", "agneau", "poulet", "volaille", "chèvre",
                                 "kg", "côtelette", "steak", "abats"]),
    ("poisson", "Poissons et fruits de mer", "raw", ["poisson", "thiof", "yaboy", "sardinelle", "capitaine",
                                                    "crevette", "dorade", "mérou", "seiche", "crabe", "huître",
                                                    "kéthiakh", "guedj", "yét"]),
    ("fruits_legumes", "Fruits et légumes", "raw", ["tomate", "oignon", "pomme de terre", "carotte", "chou",
                                                   "mangue", "banane", "orange", "citron", "légume", "fruit",
                                                   "piment", "aubergine", "manioc", "patate", "gombo",
                                                   "papaye", "pastèque", "salade", "ail", "poivron"]),
    ("cereales", "Céréales, riz, farines et légumineuses", "raw", ["riz", "mil", "maïs", "sorgho", "fonio",
                                                                 "farine", "niébé", "haricot", "lentille",
                                                                 "arachide", "sac", "semoule", "blé", "couscous"]),
    ("epicerie", "Épicerie", "grocery", ["huile", "sucre", "sel", "lait", "conserve", "pâtes", "bouillon",
                                        "vinaigre", "café", "thé", "concentré", "beurre", "mayonnaise", "épice",
                                        "cube", "sardine", "confiture", "miel", "biscuit"]),
    ("produits_laitiers", "Produits laitiers et œufs", "raw", ["lait", "œuf", "oeuf", "yaourt", "fromage",
                                                              "lait caillé", "sow", "beurre", "crème"]),
]
# Grille indicative à confirmer (README 1 §11) : capacités distinctes pour fiches permanentes et menus du jour.
# Packages : le paiement se fait à la vente (commission) ; le package donne la visibilité (les plats des packages
# supérieurs passent en premier dans les recherches et les recommandations) et le nombre de menus publiés à la fois.
# code, nom, prix/mois, durée (j), établissements, plats publiés, menus publiés à la fois, plats par menu,
# employés, appareils, validations incluses, menus au total
DEFAULT_PLAN = "classique"
DEFAULT_PLANS = [
    ("classique", "Classique", 0, 3650, 1, 15, 1, 8, 2, 1, 5, 3),
    ("extra", "Extra", 5000, 30, 1, 60, 3, 20, 6, 2, 30, 3),
    ("superieur", "Supérieur", 10000, 30, 3, 250, 3, 40, 20, 6, 120, 3),
    ("elite", "Élite", 15000, 30, 10, 1500, 3, 80, 80, 20, 500, 3),
]
# Abonnés (clients qui suivent l'établissement) par package ; 0 = illimité.
PLAN_FOLLOWERS = {"classique": 100, "extra": 5000, "superieur": 50000, "elite": 0, "privilege": 0}
# Package caché « Privilège » : accordé uniquement par l'administrateur système « dashwood », jamais proposé ni
# payé ; au-dessus de tous les autres en tout point (capacités et rang de visibilité).
HIDDEN_PLAN = ("privilege", "Privilège", 0, 365, 100, 100000, 50, 1000, 1000, 200, 100000, 500)
HIDDEN_POSITION = 100
# Anciens codes (avant décembre 2026) → nouveaux
LEGACY_PLANS = {"decouverte": "classique", "essentiel": "extra", "pro": "superieur", "reseau": "elite"}


def ensure_defaults():
    known = set(Session.scalars(select(ActivityType.code)))
    for i, (code, name, fam, kinds) in enumerate(DEFAULT_ACTIVITIES):
        if code not in known:  # nouvelles activités ajoutées aux bases existantes
            Session.add(ActivityType(code=code, name=name, family=fam, allowed_kinds=kinds, position=i))
    if not Session.scalar(select(FoodCategory.id).limit(1)):
        for i, (code, name, kind, kw) in enumerate(DEFAULT_CATEGORIES):
            Session.add(FoodCategory(code=code, name=name, kind=kind, keywords=kw, position=i))
    if not Session.scalar(select(Plan.id).limit(1)):
        for i, (code, name, price, days, est, items, menus, entries, staff, devices, vals, total) in enumerate(DEFAULT_PLANS):
            Session.add(Plan(code=code, name=name, price=Decimal(price), duration_days=days, max_establishments=est,
                             max_items=items, max_daily_menus=menus, max_menu_entries=entries, max_staff=staff,
                             max_devices=devices, included_validations=vals, max_menus=total,
                             max_followers=PLAN_FOLLOWERS[code], position=i,
                             provisional=False))
    Session.flush()
    ensure_hidden_plan()
    Session.flush()


def ensure_hidden_plan():
    code, name, price, days, est, items, menus, entries, staff, devices, vals, total = HIDDEN_PLAN
    p = Session.scalar(select(Plan).where(Plan.code == code))
    if p is None:
        p = Plan(code=code)
        Session.add(p)
    p.name, p.price, p.duration_days, p.max_establishments, p.max_items = name, Decimal(price), days, est, items
    p.max_daily_menus, p.max_menu_entries, p.max_staff, p.max_devices = menus, entries, staff, devices
    p.included_validations, p.max_menus, p.max_followers = vals, total, PLAN_FOLLOWERS[code]
    p.position, p.hidden, p.active, p.provisional = HIDDEN_POSITION, True, True, False


def activities(active_only=True):
    q = select(ActivityType).order_by(ActivityType.position, ActivityType.name)
    if active_only:
        q = q.where(ActivityType.active.is_(True))
    return Session.scalars(q).all()


def activity_map():
    return {a.code: a for a in activities(False)}


def categories(active_only=True):
    q = select(FoodCategory).order_by(FoodCategory.position, FoodCategory.name)
    if active_only:
        q = q.where(FoodCategory.active.is_(True))
    return Session.scalars(q).all()


def category(code):
    return Session.scalar(select(FoodCategory).where(FoodCategory.code == (code or "")))


def plans(active_only=True, include_hidden=False):
    q = select(Plan).order_by(Plan.position)
    if active_only:
        q = q.where(Plan.active.is_(True))
    if not include_hidden:
        q = q.where(Plan.hidden.is_(False))
    return Session.scalars(q).all()


def plan(code):
    code = LEGACY_PLANS.get(code, code)
    p = Session.scalar(select(Plan).where(Plan.code == (code or "")))
    if not p:
        raise NotFound("Package inconnu.")
    return p


def _kinds(values):
    kinds = [k for k in (values or []) if k in KINDS]
    if not kinds:
        raise DomainError("Choisissez au moins une nature d'article compatible.")
    return kinds


def save_activity(actor, form, activity_id=None):
    access.require(access.has_role(actor, "admin", "moderator"), "Réservé à l'administration.")
    name = (form.get("name") or "").strip()[:120]
    if len(name) < 3:
        raise DomainError("Nom requis.")
    fam = form.get("family") if form.get("family") in FAMILIES else "restauration"
    kinds = _kinds(form.getlist("allowed_kinds") if hasattr(form, "getlist") else form.get("allowed_kinds"))
    if activity_id:
        a = Session.get(ActivityType, activity_id)
        if not a:
            raise NotFound("Type introuvable.")
        a.name, a.family, a.allowed_kinds = name, fam, kinds
        a.active = form.get("active", "1") in ("1", "on", "true", True)
    else:
        code = slugify(form.get("code") or name).replace("-", "_")[:40]
        if Session.scalar(select(ActivityType.id).where(ActivityType.code == code)):
            raise Conflict("Ce code existe déjà.")
        a = ActivityType(code=code, name=name, family=fam, allowed_kinds=kinds, position=99)
        Session.add(a)
    Session.flush()
    audit(actor, "referential.activity_saved", "activity_type", a.id, after={"code": a.code, "name": name})
    return a


def save_category(actor, form, category_id=None):
    access.require(access.has_role(actor, "admin", "moderator"), "Réservé à l'administration.")
    name = (form.get("name") or "").strip()[:120]
    kind = form.get("kind")
    if len(name) < 3 or kind not in KINDS:
        raise DomainError("Nom et nature requis.")
    keywords = [k.strip().lower()[:40] for k in (form.get("keywords") or "").split(",") if k.strip()][:80]
    if category_id:
        c = Session.get(FoodCategory, category_id)
        if not c:
            raise NotFound("Catégorie introuvable.")
        c.name, c.kind, c.keywords = name, kind, keywords
        c.active = form.get("active", "1") in ("1", "on", "true", True)
    else:
        code = slugify(form.get("code") or name).replace("-", "_")[:40]
        if Session.scalar(select(FoodCategory.id).where(FoodCategory.code == code)):
            raise Conflict("Ce code existe déjà.")
        c = FoodCategory(code=code, name=name, kind=kind, keywords=keywords, position=99)
        Session.add(c)
    Session.flush()
    audit(actor, "referential.category_saved", "food_category", c.id, after={"code": c.code})
    return c


def save_plan(actor, plan_id, form):
    access.require(access.has_role(actor, "admin"), "Réservé à l'administration.")
    p = Session.get(Plan, plan_id or "")
    if not p:
        raise NotFound("Package introuvable.")
    before = {"price": str(p.price)}
    try:
        p.price = money(form.get("price"))
        for f in ("duration_days", "max_establishments", "max_items", "max_daily_menus", "max_menu_entries",
                  "max_staff", "max_devices", "included_validations", "max_menus", "max_followers"):
            value = int(form.get(f))
            if value < 0 or value > 100000:
                raise ValueError
            setattr(p, f, value)
    except (TypeError, ValueError):
        raise DomainError("Valeurs numériques invalides.")
    if p.price < 0 or p.duration_days < 1:
        raise DomainError("Prix ou durée invalide.")
    p.name = (form.get("name") or p.name).strip()[:80]
    p.provisional = form.get("provisional") in ("1", "on", "true")
    p.active = form.get("active", "1") in ("1", "on", "true")
    audit(actor, "referential.plan_saved", "plan", p.id, before=before, after={"price": str(p.price)},
          reason=(form.get("reason") or "")[:255])
    return p
