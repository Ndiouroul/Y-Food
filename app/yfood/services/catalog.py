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
from ..models import DailyMenu, DailyMenuEntry, Establishment, Item, ItemChange, MenuSection, Option, OptionGroup, QuantityHold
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
SUBSTANTIAL = ("name", "description", "category_code", "kind", "sale_unit", "unit_label", "images", "ingredients",
               "halal", "cuisine")
PUBLIC_FIELDS = ("name", "description", "category_code", "kind", "sale_unit", "unit_label", "images", "ingredients",
                 "allergens", "storage_info", "origin", "packaging", "halal", "cuisine")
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
        raise DomainError(f"{field} : heure sur 24 h, de 00:00 à 23:59 (ex. 18:30).")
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


def _opt_text(form, key, limit):
    return (form.get(key) or "").strip()[:limit]


def save_item(user, est, form, files=None, item_id=None):
    """Plat générique de l'établissement : nom, catégorie, nature, prix, unité de vente, photos, ingrédients,
    description et mention halal. Aucune heure ni rubrique : la disponibilité vient des menus qui le contiennent."""
    access.require_perm(user, est, "catalog.manage")
    from .storage import save_upload
    item = get_item(est, item_id) if item_id else None
    name = _opt_text(form, "name", 160)
    if len(name) < 2:
        raise DomainError("Nom du plat requis.")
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
    cuisine = form.get("cuisine") or ""
    if cuisine and cuisine not in referentials.CUISINES:
        raise DomainError("Cuisine inconnue.")
    halal = str(form.get("halal", "1")).lower() not in ("0", "false", "off", "non", "no", "")
    data = {
        "name": name, "description": _opt_text(form, "description", 3000), "category_code": cat.code,
        "kind": kind, "sale_unit": sale_unit, "price": price, "halal": halal, "cuisine": cuisine,
        "ingredients": _opt_text(form, "ingredients", 2000),
        # Plus d'horaires ni de rubrique au niveau du plat (ce sont les menus qui portent l'horaire).
        "section_id": None, "available_from": "", "available_until": "", "available_days": [],
        # Restaurant : un plat n'est vendu qu'à travers un menu publié. Bar, glacier, pâtisserie, commerce,
        # fournisseur : le produit est publié directement (sans menu).
        "in_catalog": not referentials.uses_menus(est.activity_codes),
    }
    # Champs facultatifs (catalogue professionnel, anciennes pages) : modifiés seulement s'ils sont envoyés.
    if "unit_label" in form:
        data["unit_label"] = _opt_text(form, "unit_label", 40)
    if "quantity_available" in form:
        q = form.get("quantity_available")
        data["quantity_available"] = qty(q, "Quantité disponible", allow_zero=True) if q not in (None, "") else None
    if "min_order_qty" in form:
        q = form.get("min_order_qty")
        data["min_order_qty"] = qty(q, "Quantité minimale") if q not in (None, "") else None
    if "volume_prices" in form:
        data["volume_prices"] = _volume_prices(form.get("volume_prices"))
    if "packaging" in form:
        data["packaging"] = _opt_text(form, "packaging", 120)
    # Une seule photo par plat : une nouvelle photo remplace l'ancienne (effacée du stockage, sauf si c'est
    # celle de la version en ligne, gardée jusqu'à la validation de la nouvelle).
    before = list(item.images) if item else []
    remove = set(form.getlist("remove_images"))
    uploads = [f for f in (files.getlist("images") if files else []) if f and f.filename]
    if len(uploads) > 1:
        raise DomainError("Une seule photo par plat.")
    images = [k for k in before if k not in remove][:1]
    if uploads:
        images = [save_upload(uploads[0], f"items/{est.id}", max_mb=6)]
    data["images"] = images
    _drop_images(item, [k for k in before if k not in images])
    if item is None:
        item = Item(establishment_id=est.id, **data)
        Session.add(item)
        Session.flush()
        substantial = True
        audit(user, "item.created", "item", item.id, after={"name": name, "price": str(price)})
        emit("food_item.created", item.id, establishment_id=est.id, item_id=item.id)
    else:
        substantial = any(getattr(item, f) != data[f] for f in SUBSTANTIAL if f in data)
        for field, value in data.items():
            old = getattr(item, field)
            if old != value:
                if field in ("price", "quantity_available", "name", "category_code", "kind", "halal"):
                    _change(item, field, old, value, user.id)
                setattr(item, field, value)
        if substantial:
            item.version += 1
            _change(item, "version", item.version - 1, item.version, user.id)
        audit(user, "item.updated", "item", item.id, after={"version": item.version, "price": str(price)})
        emit("food_item.updated", item.id, establishment_id=est.id, item_id=item.id, version=item.version,
             substantial=substantial)
    quantity = item.quantity_available
    if "quantity_available" in data and quantity is not None and item.availability in ("available", "limited", "sold_out"):
        item.availability = "sold_out" if quantity <= 0 else ("limited" if item.availability != "available"
                                                              or quantity < 20 else "available")
    if substantial or item.validation_status in ("draft", "rejected"):
        from .validation import request_validation
        request_validation(user, item)
    Session.flush()
    return item


def _drop_images(item, keys):
    """Efface du stockage les photos retirées d'un plat, sauf celles de la version publiée."""
    from . import storage
    published = set(((item.public or {}).get("images") or []) if item else [])
    for key in keys:
        if key and key not in published:
            storage.delete(key)


def delete_item(user, est, item):
    """Suppression d'un plat par le vendeur : retiré de la vente, de ses menus et de la liste des plats ; ses
    photos sont effacées. La fiche reste en base (archivée) pour l'historique des commandes déjà passées."""
    from . import storage
    from ..models import OrderLine
    access.require_perm(user, est, "catalog.manage")
    item = Session.scalar(lock_row(select(Item).where(Item.id == item.id)))
    for entry in Session.scalars(select(DailyMenuEntry).where(DailyMenuEntry.item_id == item.id)).all():
        used = Session.scalar(select(func.count()).select_from(OrderLine).where(OrderLine.menu_entry_id == entry.id))
        held = Session.scalar(select(func.count()).select_from(QuantityHold)
                              .where(QuantityHold.menu_entry_id == entry.id))
        if used or held:
            entry.sold_out = True  # déjà commandé : la ligne reste pour l'historique, plus jamais vendue
        else:
            Session.delete(entry)
    for key in set(list(item.images or []) + list((item.public or {}).get("images") or [])):
        storage.delete(key)
    before = item.availability
    item.availability, item.images = "archived", []
    if item.public:
        item.public = {**item.public, "images": []}
    _change(item, "availability", before, "archived", user.id)
    audit(user, "item.deleted", "item", item.id, {"name": item.name}, {"availability": "archived"})
    emit("food_item.deleted", item.id, establishment_id=est.id, item_id=item.id)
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


def snapshot_of(item_id):
    """Version publiée (validée) d'un plat : ce que voient les clients et les livreurs."""
    item = Session.get(Item, item_id or "")
    return dict(item.public or {}) if item else {}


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
    old = list((item.public or {}).get("images") or [])
    item.public = snapshot(item)
    from . import storage
    for key in old:  # l'ancienne photo en ligne, remplacée par la nouvelle validée, est effacée
        if key not in (item.images or []):
            storage.delete(key)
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


def _in_range(hm, start, end):
    """Plage HH:MM quotidienne ; « 18:00 → 02:00 » passe minuit ; bornes vides = toute la journée."""
    if not start and not end:
        return True
    start, end = start or "00:00", end or "24:00"
    if start <= end:
        return start <= hm < end
    return hm >= start or hm < end


def menu_open(menu, when=None):
    """Menu publié, dans ses dates éventuelles et dans sa plage horaire du jour : sinon il disparaît de la vente."""
    when = when or accounts.local_now()
    today = when.date()
    if menu.status != "published":
        return False
    if menu.start_date and today < menu.start_date:
        return False
    if menu.end_date and today > menu.end_date:
        return False
    return _in_range(when.strftime("%H:%M"), menu.available_from, menu.available_until)


def in_window(item, menu=None, when=None):
    """Seuls les menus portent un horaire (le plat générique n'en a plus)."""
    return menu_open(menu, when) if menu is not None else True


def open_entry(item, when=None):
    """Entrée d'un menu ouvert maintenant qui propose ce plat (la première, par ordre des menus)."""
    for m in current_menus(Session.get(Establishment, item.establishment_id), when):
        for e in m.entries:
            if e.item_id == item.id and not e.sold_out:
                return e
    return None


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
    if menu is not None and not menu_open(menu, when):
        return False, f"Servi de {menu.available_from or '00:00'} à {menu.available_until or '23:59'}"
    if entry is None and not item.in_catalog and open_entry(item, when) is None:
        return False, "Proposé seulement dans un menu, pas en ce moment"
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
    q = select(DailyMenu).where(DailyMenu.establishment_id == est.id).order_by(DailyMenu.available_from, DailyMenu.created_at)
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


def _require_menus(est):
    if not referentials.uses_menus(est.activity_codes):
        raise DomainError("Les menus sont réservés aux restaurants : publiez vos produits directement.")


def save_menu(user, est, form, menu_id=None):
    """Menu (petit-déjeuner, déjeuner, dîner…) : un titre, une plage horaire quotidienne facultative et,
    facultativement, une période (menu du jour, menu de fête). Sans période, le menu revient chaque jour."""
    access.require_perm(user, est, "catalog.manage")
    _require_menus(est)
    title = (form.get("title") or "").strip()[:120]
    if len(title) < 2:
        raise DomainError("Nom du menu requis (ex. : Petit-déjeuner, Déjeuner, Dîner).")
    start = _date(form.get("start_date"), "Date de début") if form.get("start_date") else None
    end = _date(form.get("end_date"), "Date de fin") if form.get("end_date") else None
    if start and end and end < start:
        raise DomainError("La date de fin précède la date de début.")
    publish_at = None
    if form.get("publish_at"):
        try:
            local = datetime.fromisoformat(form["publish_at"]).replace(tzinfo=accounts.tz())
        except ValueError:
            raise DomainError("Heure de publication invalide.")
        publish_at = local.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    frm = _hm(form.get("available_from"), "Disponible de")
    until = _hm(form.get("available_until"), "Disponible jusqu'à")
    if frm and until and frm == until:
        raise DomainError("Plage horaire vide : l'heure de fin doit différer de l'heure de début.")
    menu = get_menu(est, menu_id) if menu_id else None
    if menu and menu.status in ("expired", "archived"):
        raise DomainError("Ce menu est clôturé ; créez-en un nouveau.")
    if menu is None:
        plan = accounts.effective_plan(est)
        count = Session.scalar(select(func.count()).select_from(DailyMenu).where(
            DailyMenu.establishment_id == est.id, DailyMenu.status != "archived")) or 0
        if count >= plan.max_menus:
            raise DomainError(f"Le package {plan.name} permet {plan.max_menus} menus : supprimez-en un d'abord.")
        menu = DailyMenu(establishment_id=est.id, title=title, created_by_id=user.id)
        Session.add(menu)
    menu.title, menu.start_date, menu.end_date, menu.publish_at = title, start, end, publish_at
    menu.available_from, menu.available_until = frm, until
    menu.note = (form.get("note") or "").strip()[:255]
    Session.flush()
    emit("menu.created", menu.id, establishment_id=est.id, menu_id=menu.id)
    return menu


def save_entries(user, est, menu, form):
    access.require_perm(user, est, "catalog.manage")
    plan = accounts.effective_plan(est)
    ids = [i for i in form.getlist("item_id") if i]
    if len(ids) > plan.max_menu_entries:
        raise DomainError(f"Votre package permet {plan.max_menu_entries} plats par menu.")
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
    _require_menus(est)
    if action == "publish":
        if not menu.entries:
            raise DomainError("Ajoutez au moins un plat.")
        if menu.status not in ("published", "scheduled"):
            plan = accounts.effective_plan(est)
            if accounts.active_menu_count(est) >= plan.max_daily_menus:
                live = [m.title for m in menus(est) if m.status in ("published", "scheduled")]
                raise DomainError(f"Le package {plan.name} permet {plan.max_daily_menus} menu(s) en ligne à la fois : "
                                  f"retirez d'abord « {', '.join(live)} », ou passez au package Extra.")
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


def current_menus(est, when=None, include_closed=False):
    """Menus publiés aujourd'hui ; par défaut seulement ceux ouverts à cette heure (hors plage = retirés)."""
    when = when or accounts.local_now()
    rows = Session.scalars(select(DailyMenu).where(DailyMenu.establishment_id == est.id,
                                                   DailyMenu.status == "published")
                           .order_by(DailyMenu.available_from, DailyMenu.created_at)).all()
    if include_closed:
        today = when.date()
        return [m for m in rows if (not m.start_date or m.start_date <= today) and (not m.end_date or m.end_date >= today)]
    return [m for m in rows if menu_open(m, when)]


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



# ------------------------------------------------------------------ fil des plats paginé (lectures limitées)
FEED_PAGE = 20


def feed_page(followed=(), q="", cuisine="", activity="", commune="", mode="", offset=0, limit=FEED_PAGE):
    """Une page du fil des plats, filtrée et triée en base (jamais tout le catalogue en mémoire).

    Plats publiés d'établissements en ligne, présents dans un menu publié en cours de validité ou à la carte.
    Ordre : établissements suivis, package (Privilège, Élite, …), votes, puis l'établissement et la position du plat.
    Renvoie (liste de (plat, établissement), il_en_reste)."""
    from sqlalchemy import String, case, cast, exists, false, literal, or_
    from ..models import Plan
    today = accounts.local_now().date()
    in_menu = exists().where(
        DailyMenuEntry.item_id == Item.id, DailyMenu.id == DailyMenuEntry.menu_id, DailyMenu.status == "published",
        or_(DailyMenu.start_date.is_(None), DailyMenu.start_date <= today),
        or_(DailyMenu.end_date.is_(None), DailyMenu.end_date >= today))
    stmt = (select(Item, Establishment).join(Establishment, Establishment.id == Item.establishment_id)
            .outerjoin(Plan, Plan.code == Establishment.plan_code)
            .where(Establishment.status == "published", Establishment.hidden_by_capacity.is_(False),
                   Item.validated_version > 0, Item.availability.notin_(("hidden", "archived")),
                   Item.capacity_hidden.is_(False), or_(Item.in_catalog.is_(True), in_menu)))
    if cuisine:
        stmt = stmt.where(Item.cuisine == cuisine[:20])
    if commune:
        stmt = stmt.where(Establishment.commune_code == commune.upper()[:20])
    if mode in accounts.MODES:
        stmt = stmt.where(getattr(Establishment, mode).is_(True))
    if activity:
        stmt = stmt.where(cast(Establishment.activity_codes, String).like(f'%"{activity[:40]}"%'))
    q = (q or "").strip().lower()[:60]
    if q:
        like = f"%{q}%"
        codes = [c for c, label in referentials.CUISINES.items() if q in label.lower()]
        stmt = stmt.where(or_(func.lower(Item.name).like(like), func.lower(Item.description).like(like),
                              func.lower(Item.ingredients).like(like), func.lower(Establishment.name).like(like),
                              Item.cuisine.in_(codes) if codes else false()))
    followed = list(followed or ())
    is_followed = case((Establishment.id.in_(followed), 1), else_=0) if followed else literal(0)
    stmt = stmt.order_by(is_followed.desc(), func.coalesce(Plan.position, 0).desc(), Establishment.vote_count.desc(),
                         Establishment.name, Establishment.id, Item.position, Item.name, Item.id)
    rows = Session.execute(stmt.offset(max(0, int(offset))).limit(limit + 1)).all()
    return [(r[0], r[1]) for r in rows[:limit]], len(rows) > limit


def best_entry(item, est):
    """(entrée, menu) à afficher pour un plat du fil : un menu ouvert en priorité, sinon le premier du jour."""
    best = None
    for m in current_menus(est, include_closed=True):
        for e in m.entries:
            if e.item_id != item.id:
                continue
            ok, _why = orderable(item, e, m)
            if ok:
                return e, m
            best = best or (e, m)
    return best or (None, None)
