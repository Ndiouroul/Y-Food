"""Carte permanente, fiches alimentaires, options, disponibilités et menus du jour (README 1 §4, README 2 §5).

Versionnement (README 2 §6) : toute modification substantielle (nom, description, catégorie, nature, unité,
photos, options) crée une nouvelle version soumise à validation. Le client voit l'instantané validé
(``Item.public``) : une version non validée n'est jamais publiée, et le résultat d'une ancienne version ne
valide jamais la nouvelle. Prix et disponibilités se modifient sans revalidation mais sont tracés.
"""
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from ..db import Session, lock_row
from ..models import DailyMenu, DailyMenuEntry, Item, ItemChange, MenuSection, Option, OptionGroup, QuantityHold
from ..utils import DomainError, NotFound, money, qty, utcnow
from . import access, accounts, referentials
from .common import audit, emit

SALE_UNITS = {"unit": "À l'unité", "portion": "À la portion", "weight": "Au poids", "volume": "Au volume",
              "lot": "Au lot", "package": "Au conditionnement"}
AVAILABILITY = {"available": "Disponible", "limited": "Quantité limitée", "sold_out": "Épuisé",
                "unavailable": "Indisponible temporairement", "hidden": "Masqué", "archived": "Archivé"}
ALLERGENS = {"gluten": "Gluten", "arachide": "Arachide", "lait": "Lait", "oeuf": "Œuf", "poisson": "Poisson",
             "crustaces": "Crustacés", "mollusques": "Mollusques", "soja": "Soja", "fruits_coque": "Fruits à coque",
             "sesame": "Sésame", "moutarde": "Moutarde", "celeri": "Céleri", "sulfites": "Sulfites"}
SUBSTANTIAL = ("name", "description", "category_code", "kind", "sale_unit", "unit_label", "images")
PUBLIC_FIELDS = ("name", "description", "category_code", "kind", "sale_unit", "unit_label", "images", "ingredients",
                 "allergens", "storage_info", "origin", "packaging")
MENU_STATUS = {"draft": "Brouillon", "scheduled": "Programmé", "published": "Publié", "expired": "Expiré",
               "archived": "Archivé"}


# ------------------------------------------------------------------ sections
def sections(est):
    return Session.scalars(select(MenuSection).where(MenuSection.establishment_id == est.id,
                                                     MenuSection.active.is_(True))
                           .order_by(MenuSection.position, MenuSection.name)).all()


def save_section(user, est, name, position=0, section_id=None, active=True):
    access.require_perm(user, est, "catalog.manage")
    name = (name or "").strip()[:80]
    if len(name) < 2:
        raise DomainError("Nom de rubrique requis.")
    if section_id:
        sec = Session.get(MenuSection, section_id)
        if not sec or sec.establishment_id != est.id:
            raise NotFound("Rubrique introuvable.")
        sec.name, sec.active = name, bool(active)
    else:
        sec = MenuSection(establishment_id=est.id, name=name)
        Session.add(sec)
    try:
        sec.position = int(position or 0)
    except ValueError:
        sec.position = 0
    Session.flush()
    return sec


# ------------------------------------------------------------------ fiches
def get_item(est, item_id):
    item = Session.get(Item, item_id or "")
    if not item or item.establishment_id != est.id:
        raise NotFound("Article introuvable.")
    return item


def items(est, include_archived=False):
    q = select(Item).where(Item.establishment_id == est.id).order_by(Item.position, Item.name)
    if not include_archived:
        q = q.where(Item.availability != "archived")
    return Session.scalars(q).all()


def _hm(value, field):
    value = (value or "").strip()
    if value and not accounts.TIME_RE.match(value):
        raise DomainError(f"{field} : format HH:MM.")
    return value


def _change(item, field, before, after, actor_id):
    Session.add(ItemChange(item_id=item.id, field=field, before=str(before if before is not None else "")[:2000],
                           after=str(after if after is not None else "")[:2000], actor_id=actor_id,
                           version=item.version))


def check_kind_allowed(est, kind):
    """Cohérence vendeur / nature d'article (README 1 §6.1 point 5, §5 fournisseurs exclusivement alimentaires)."""
    acts = referentials.activity_map()
    allowed = set()
    for code in est.activity_codes or []:
        if code in acts:
            allowed.update(acts[code].allowed_kinds or [])
    if est.account.seller_class in referentials.SUPPLY_CLASSES and est.account.seller_class != "producer":
        allowed &= {"raw", "grocery", "beverage"}
    if kind not in allowed:
        raise DomainError(f"La nature « {referentials.KINDS.get(kind, kind)} » n'est pas compatible avec les "
                          "activités déclarées de cet établissement.")


def _volume_prices(text):
    """« 10=900 ; 50=850 » → [{"min_qty": "10", "price": "900"}] (prix unitaire par palier)."""
    out = []
    for part in (text or "").replace(",", ";").split(";"):
        if not part.strip():
            continue
        if "=" not in part:
            raise DomainError("Tarifs par volume : format « quantité=prix ; ... ».")
        q, p = part.split("=", 1)
        out.append({"min_qty": str(qty(q, "Quantité du palier")), "price": str(money(p))})
    return sorted(out, key=lambda t: Decimal(t["min_qty"]))[:10]


def save_item(user, est, form, files=None, item_id=None):
    access.require_perm(user, est, "catalog.manage")
    from .storage import save_upload
    item = get_item(est, item_id) if item_id else None
    name = (form.get("name") or "").strip()[:160]
    if len(name) < 2:
        raise DomainError("Nom de l'article requis.")
    cat = referentials.category(form.get("category_code"))
    if not cat or not cat.active:
        raise DomainError("Catégorie alimentaire invalide.")
    kind = form.get("kind") or cat.kind
    if kind not in referentials.KINDS:
        raise DomainError("Nature d'article invalide.")
    check_kind_allowed(est, kind)
    sale_unit = form.get("sale_unit") if form.get("sale_unit") in SALE_UNITS else "portion"
    price = money(form.get("price"))
    if price <= 0 or price > Decimal("10000000"):
        raise DomainError("Prix invalide.")
    quantity = form.get("quantity_available")
    quantity = qty(quantity, "Quantité disponible", allow_zero=True) if quantity not in (None, "") else None
    days = sorted({int(d) for d in form.getlist("available_days") if str(d).isdigit() and 0 <= int(d) <= 6})
    section_id = form.get("section_id") or None
    if section_id and section_id not in {s.id for s in sections(est)}:
        raise DomainError("Rubrique invalide.")
    try:
        prep = int(form.get("prep_minutes") or 0)
    except ValueError:
        raise DomainError("Temps de préparation invalide.")
    if not 0 <= prep <= 600:
        raise DomainError("Temps de préparation : 0 à 600 minutes.")
    min_qty = form.get("min_order_qty")
    data = {
        "name": name, "description": (form.get("description") or "").strip()[:3000],
        "category_code": cat.code, "kind": kind, "sale_unit": sale_unit,
        "unit_label": (form.get("unit_label") or "").strip()[:40], "price": price,
        "quantity_available": quantity, "available_from": _hm(form.get("available_from"), "Disponible à partir de"),
        "available_until": _hm(form.get("available_until"), "Disponible jusqu'à"), "available_days": days,
        "prep_minutes": prep, "ingredients": (form.get("ingredients") or "").strip()[:2000],
        "allergens": [a for a in form.getlist("allergens") if a in ALLERGENS],
        "storage_info": (form.get("storage_info") or "").strip()[:255],
        "origin": (form.get("origin") or "").strip()[:120], "section_id": section_id,
        "in_catalog": form.get("in_catalog", "1") in ("1", "on"),
        "min_order_qty": qty(min_qty, "Quantité minimale") if min_qty not in (None, "") else None,
        "volume_prices": _volume_prices(form.get("volume_prices")),
        "packaging": (form.get("packaging") or "").strip()[:120],
    }
    images = list(item.images) if item else []
    remove = set(form.getlist("remove_images"))
    images = [k for k in images if k not in remove]
    for f in (files.getlist("images") if files else []):
        if f and f.filename:
            images.append(save_upload(f, f"items/{est.id}", max_mb=6))
    if len(images) > 6:
        raise DomainError("Six photos au plus.")
    data["images"] = images
    if item is None:
        item = Item(establishment_id=est.id, **data)
        Session.add(item)
        Session.flush()
        substantial = True
        audit(user, "item.created", "item", item.id, after={"name": name, "price": str(price)})
        emit("food_item.created", item.id, establishment_id=est.id, item_id=item.id)
    else:
        substantial = any(getattr(item, f) != data[f] for f in SUBSTANTIAL)
        for field, value in data.items():
            old = getattr(item, field)
            if old != value:
                if field in ("price", "quantity_available", "name", "category_code", "kind"):
                    _change(item, field, old, value, user.id)
                setattr(item, field, value)
        if substantial:
            item.version += 1
            _change(item, "version", item.version - 1, item.version, user.id)
        audit(user, "item.updated", "item", item.id, after={"version": item.version, "price": str(price)})
        emit("food_item.updated", item.id, establishment_id=est.id, item_id=item.id, version=item.version,
             substantial=substantial)
    if quantity is not None and item.availability in ("available", "limited", "sold_out"):
        item.availability = "sold_out" if quantity <= 0 else ("limited" if item.availability != "available"
                                                              or quantity < 20 else "available")
    if substantial or item.validation_status in ("draft", "rejected"):
        from .validation import request_validation
        request_validation(user, item)
    Session.flush()
    return item


def save_options(user, est, item, form):
    """Groupes d'options : « Accompagnement | 1 | 1 | Riz=0 ; Frites=500 » — changer les noms crée une version."""
    access.require_perm(user, est, "catalog.manage")
    groups = []
    for i in range(6):
        gname = (form.get(f"group_{i}_name") or "").strip()[:80]
        if not gname:
            continue
        try:
            gmin, gmax = int(form.get(f"group_{i}_min") or 0), int(form.get(f"group_{i}_max") or 1)
        except ValueError:
            raise DomainError("Nombre de choix invalide.")
        opts = []
        for part in (form.get(f"group_{i}_options") or "").split(";"):
            part = part.strip()
            if not part:
                continue
            label, _, delta = part.partition("=")
            label = label.strip()[:80]
            if len(label) < 1:
                continue
            d = money(delta or 0)
            if d < 0 or d > Decimal("1000000"):
                raise DomainError("Supplément invalide.")
            opts.append((label, d))
        if not opts or not 0 <= gmin <= gmax <= len(opts):
            raise DomainError(f"Groupe « {gname} » : choix minimum/maximum incohérents avec les options.")
        groups.append((gname, gmin, gmax, opts))
    before = sorted((g.name, o.name) for g in item.option_groups for o in g.options)
    after = sorted((g[0], o[0]) for g in groups for o in g[3])
    # On ne supprime rien : les anciens groupes sont désactivés (les commandes passées gardent leur instantané).
    old_by_name = {g.name: g for g in item.option_groups}
    keep = set()
    for pos, (gname, gmin, gmax, opts) in enumerate(groups):
        grp = old_by_name.get(gname)
        if grp is None:
            grp = OptionGroup(item_id=item.id, name=gname)
            Session.add(grp)
            Session.flush()
        grp.min_choices, grp.max_choices, grp.position = gmin, gmax, pos
        keep.add(grp.id)
        existing = {o.name: o for o in grp.options}
        names = set()
        for opos, (label, delta) in enumerate(opts):
            opt = existing.get(label) or Option(group_id=grp.id, name=label)
            if opt.id is None:
                Session.add(opt)
            opt.price_delta, opt.position, opt.available = delta, opos, True
            names.add(label)
        for label, opt in existing.items():
            if label not in names:
                opt.available = False
    for grp in item.option_groups:
        if grp.id not in keep:
            grp.max_choices, grp.min_choices, grp.position = 0, 0, 999
            for opt in grp.options:
                opt.available = False
    Session.flush()
    Session.expire(item, ["option_groups"])
    if before != after:
        item.version += 1
        _change(item, "options", before, after, user.id)
        from .validation import request_validation
        request_validation(user, item)
    audit(user, "item.options_saved", "item", item.id)
    return item


def set_availability(user, est, item, availability, quantity=None):
    """Rupture / remise en vente sans supprimer la fiche ; effet immédiat sur les nouvelles commandes."""
    access.require_perm(user, est, "availability.update", "catalog.manage")
    if availability not in AVAILABILITY:
        raise DomainError("Disponibilité invalide.")
    if availability == "archived":
        access.require_perm(user, est, "catalog.manage")
    item = Session.scalar(lock_row(select(Item).where(Item.id == item.id)))
    before = item.availability
    item.availability = availability
    if quantity not in (None, ""):
        q = qty(quantity, "Quantité", allow_zero=True)
        _change(item, "quantity_available", item.quantity_available, q, user.id)
        item.quantity_available = q
    _change(item, "availability", before, availability, user.id)
    audit(user, "item.availability", "item", item.id, {"availability": before}, {"availability": availability})
    emit("availability.changed", item.id, establishment_id=est.id, item_id=item.id, availability=availability)
    return item


def option_ids_public(item):
    return set((item.public or {}).get("option_ids") or [])


def public_options(item):
    allowed = option_ids_public(item)
    out = []
    for g in item.option_groups:
        opts = [o for o in g.options if o.id in allowed and o.available]
        if opts and g.max_choices > 0:
            out.append((g, opts))
    return out


def snapshot(item):
    data = {f: getattr(item, f) for f in PUBLIC_FIELDS}
    data["option_ids"] = [o.id for g in item.option_groups for o in g.options]
    data["version"] = item.version
    return data


def publish_version(item, version):
    """Applique une validation acceptée — uniquement si elle porte sur la version courante."""
    if version != item.version:
        return False
    item.validated_version = version
    item.validation_status = "accepted"
    item.public = snapshot(item)
    emit("food_item.published", item.id, item_id=item.id, version=version)
    return True


# ------------------------------------------------------------------ disponibilité et quantité
def held_quantity(item_id, entry_id=None):
    q = select(func.coalesce(func.sum(QuantityHold.quantity), 0)).where(
        QuantityHold.item_id == item_id, QuantityHold.status == "held", QuantityHold.expires_at > utcnow())
    q = q.where(QuantityHold.menu_entry_id == entry_id) if entry_id else q.where(QuantityHold.menu_entry_id.is_(None))
    return Decimal(Session.scalar(q) or 0)


def remaining(item, entry=None):
    """Quantité encore commandable (None = non suivie)."""
    if entry is not None and entry.quantity_limit is not None:
        return entry.quantity_limit - entry.sold - held_quantity(item.id, entry.id)
    if entry is None and item.quantity_available is not None:
        return item.quantity_available - held_quantity(item.id)
    return None


def in_window(item, menu=None, when=None):
    when = when or accounts.local_now()
    hm, wd = when.strftime("%H:%M"), when.weekday()
    if item.available_days and wd not in item.available_days:
        return False
    start = (menu.available_from if menu and menu.available_from else "") or item.available_from
    end = (menu.available_until if menu and menu.available_until else "") or item.available_until
    if start and hm < start:
        return False
    if end and hm >= end:
        return False
    return True


def is_public(item):
    return bool(item.validated_version > 0 and item.public and item.availability not in ("hidden", "archived")
                and not item.capacity_hidden)


def orderable(item, entry=None, menu=None, when=None):
    """(bool, motif) pour une commande maintenant."""
    if not is_public(item):
        return False, "Article non publié"
    if item.availability in ("sold_out", "unavailable"):
        return False, AVAILABILITY[item.availability]
    if entry is not None and entry.sold_out:
        return False, "Épuisé"
    if not in_window(item, menu, when):
        start = (menu.available_from if menu and menu.available_from else "") or item.available_from
        return False, f"Disponible à partir de {start}" if start else "Hors des horaires de disponibilité"
    left = remaining(item, entry)
    if left is not None and left <= 0:
        return False, "Épuisé"
    return True, ""


def unit_price(item, entry=None, quantity=None):
    price = entry.price if entry is not None and entry.price is not None else item.price
    if quantity is not None and item.volume_prices:
        for tier in item.volume_prices:
            if Decimal(quantity) >= Decimal(tier["min_qty"]):
                price = min(price, Decimal(tier["price"]))
    return money(price)


# ------------------------------------------------------------------ menus du jour
def menus(est, include_archived=False):
    q = select(DailyMenu).where(DailyMenu.establishment_id == est.id).order_by(DailyMenu.start_date.desc())
    if not include_archived:
        q = q.where(DailyMenu.status != "archived")
    return Session.scalars(q.limit(100)).all()


def get_menu(est, menu_id):
    m = Session.get(DailyMenu, menu_id or "")
    if not m or m.establishment_id != est.id:
        raise NotFound("Menu introuvable.")
    return m


def _date(value, field):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise DomainError(f"{field} invalide.")


def save_menu(user, est, form, menu_id=None):
    access.require_perm(user, est, "catalog.manage")
    title = (form.get("title") or "").strip()[:120] or "Menu du jour"
    start = _date(form.get("start_date"), "Date de début")
    end = _date(form.get("end_date") or form.get("start_date"), "Date de fin")
    if end < start or (end - start).days > 31:
        raise DomainError("Période invalide (31 jours au plus).")
    publish_at = None
    if form.get("publish_at"):
        try:
            local = datetime.fromisoformat(form["publish_at"]).replace(tzinfo=accounts.tz())
        except ValueError:
            raise DomainError("Heure de publication invalide.")
        publish_at = local.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    menu = get_menu(est, menu_id) if menu_id else None
    if menu and menu.status in ("expired", "archived"):
        raise DomainError("Ce menu est clôturé ; créez-en un nouveau.")
    if menu is None:
        menu = DailyMenu(establishment_id=est.id, title=title, start_date=start, end_date=end, created_by_id=user.id)
        Session.add(menu)
    menu.title, menu.start_date, menu.end_date, menu.publish_at = title, start, end, publish_at
    menu.available_from = _hm(form.get("available_from"), "Début de service")
    menu.available_until = _hm(form.get("available_until"), "Fin de service")
    menu.note = (form.get("note") or "").strip()[:255]
    Session.flush()
    emit("menu.created", menu.id, establishment_id=est.id, menu_id=menu.id)
    return menu


def save_entries(user, est, menu, form):
    access.require_perm(user, est, "catalog.manage")
    plan = accounts.effective_plan(est.account)
    ids = [i for i in form.getlist("item_id") if i]
    if len(ids) > plan.max_menu_entries:
        raise DomainError(f"Votre package permet {plan.max_menu_entries} plats par menu du jour.")
    existing = {e.item_id: e for e in menu.entries}
    keep = set()
    for pos, item_id in enumerate(ids):
        item = get_item(est, item_id)
        e = existing.get(item.id)
        if e is None:
            e = DailyMenuEntry(menu_id=menu.id, item_id=item.id)
            Session.add(e)
        price = form.get(f"price_{item.id}")
        limit = form.get(f"limit_{item.id}")
        e.price = money(price) if price not in (None, "") else None
        if e.price is not None and e.price <= 0:
            raise DomainError("Prix du menu invalide.")
        e.quantity_limit = qty(limit, "Quantité du menu", allow_zero=True) if limit not in (None, "") else None
        e.position = pos
        keep.add(item.id)
    for item_id, e in existing.items():
        if item_id not in keep:
            if e.sold > 0:
                e.sold_out = True  # déjà vendu : conservé pour l'historique, plus proposé
            else:
                Session.delete(e)
    Session.flush()
    Session.expire(menu, ["entries"])
    return menu


def set_entry_sold_out(user, est, entry_id, sold_out=True):
    access.require_perm(user, est, "availability.update", "catalog.manage")
    e = Session.get(DailyMenuEntry, entry_id or "")
    if not e:
        raise NotFound("Plat introuvable.")
    menu = Session.get(DailyMenu, e.menu_id)
    if menu.establishment_id != est.id:
        raise NotFound("Plat introuvable.")
    e.sold_out = bool(sold_out)
    audit(user, "menu.entry_sold_out" if sold_out else "menu.entry_available", "daily_menu_entry", e.id)
    emit("availability.changed", e.id, establishment_id=est.id, menu_entry_id=e.id, sold_out=bool(sold_out))
    return e


def publish_menu(user, est, menu, action):
    access.require_perm(user, est, "catalog.manage")
    if action == "publish":
        if not menu.entries:
            raise DomainError("Ajoutez au moins un plat.")
        if menu.status not in ("published", "scheduled"):
            plan = accounts.effective_plan(est.account)
            if accounts.active_menu_count(est) >= plan.max_daily_menus:
                raise DomainError(f"Votre package permet {plan.max_daily_menus} menu(s) du jour publiés à la fois.")
        menu.status = "scheduled" if menu.publish_at and menu.publish_at > utcnow() else "published"
        if menu.status == "published":
            emit("menu.published", menu.id, establishment_id=est.id, menu_id=menu.id)
    elif action == "unpublish":
        menu.status = "draft"
    elif action == "archive":
        menu.status = "archived"
    else:
        raise DomainError("Action invalide.")
    audit(user, f"menu.{action}", "daily_menu", menu.id)
    return menu


def run_menu_schedule():
    """Publication programmée et expiration (sans perte d'historique)."""
    now, today = utcnow(), accounts.local_now().date()
    published = expired = 0
    for m in Session.scalars(select(DailyMenu).where(DailyMenu.status == "scheduled", DailyMenu.publish_at <= now)):
        m.status = "published"
        published += 1
        emit("menu.published", m.id, establishment_id=m.establishment_id, menu_id=m.id)
    for m in Session.scalars(select(DailyMenu).where(DailyMenu.status.in_(("published", "scheduled")),
                                                     DailyMenu.end_date < today)):
        m.status = "expired"
        expired += 1
    return {"published": published, "expired": expired}


def current_menus(est, when=None):
    today = (when or accounts.local_now()).date()
    return Session.scalars(select(DailyMenu).where(DailyMenu.establishment_id == est.id,
                                                   DailyMenu.status == "published",
                                                   DailyMenu.start_date <= today, DailyMenu.end_date >= today)
                           .order_by(DailyMenu.start_date)).all()


def public_catalog(est):
    """Carte publiée groupée par rubrique (instantanés validés uniquement)."""
    secs = {s.id: s for s in sections(est)}
    groups = {}
    for item in Session.scalars(select(Item).where(Item.establishment_id == est.id, Item.in_catalog.is_(True))
                                .order_by(Item.position, Item.name)):
        if not is_public(item):
            continue
        key = item.section_id if item.section_id in secs else None
        groups.setdefault(key, []).append(item)
    out = [(secs[k], groups[k]) for k in sorted((k for k in groups if k), key=lambda k: (secs[k].position, secs[k].name))]
    if None in groups:
        out.append((None, groups[None]))
    return out


def item_changes(item, limit=50):
    return Session.scalars(select(ItemChange).where(ItemChange.item_id == item.id)
                           .order_by(ItemChange.created_at.desc()).limit(limit)).all()

