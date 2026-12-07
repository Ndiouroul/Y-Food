"""Stocks, recettes, inventaires, fournisseurs, achats et dépenses (README 1 §9, §10).

- le stock d'un ingrédient ne change jamais sans mouvement historisé (clé ``reference`` = idempotence) ;
- unités contrôlées : g↔kg, ml↔l, unité ; aucune conversion entre familles (masse / volume / unité) ;
- la décrémentation automatique n'a lieu que si l'établissement l'a activée ET que le plat a une recette ;
  elle n'interdit jamais une vente (disponibilité commerciale et stock réel sont distincts) ;
- lots et dates suivis seulement si l'établissement le choisit (consommation FEFO) ;
- achats réceptionnés et dépenses → écritures comptables de l'établissement (via l'outbox).
"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..db import Session, lock_row
from ..models import Expense, Ingredient, InventoryCount, Item, Purchase, RecipeLine, StockLot, StockMovement, Supplier
from ..utils import Conflict, DomainError, NotFound, money, qty, utcnow
from . import access, accounts
from .common import audit, emit, next_number

UNITS = {"g": ("mass", Decimal("1")), "kg": ("mass", Decimal("1000")), "ml": ("volume", Decimal("1")),
         "l": ("volume", Decimal("1000")), "unit": ("count", Decimal("1"))}
UNIT_LABELS = {"g": "g", "kg": "kg", "ml": "ml", "l": "L", "unit": "unité"}
MOVEMENT_KINDS = {"purchase": "Achat", "entry": "Entrée", "exit": "Sortie", "consumption": "Consommation",
                  "loss": "Perte", "breakage": "Casse", "expired": "Périmé", "inventory": "Ajustement d'inventaire",
                  "supply": "Réception fournisseur Y-Food"}
MANUAL_KINDS = ("entry", "exit", "loss", "breakage", "expired")
EXPENSE_CATEGORIES = {"rent": "Loyer", "salaries": "Salaires", "energy": "Énergie / eau", "gas": "Gaz",
                      "transport": "Transport", "maintenance": "Entretien", "packaging": "Emballages",
                      "marketing": "Communication", "payment_fees": "Commissions de paiement", "taxes": "Taxes",
                      "other": "Autre"}
PAY_METHODS = ("cash", "wave", "orange_money", "bank", "card")


def convert(quantity, from_unit, to_unit):
    if from_unit not in UNITS or to_unit not in UNITS:
        raise DomainError("Unité inconnue.")
    fam_a, fa = UNITS[from_unit]
    fam_b, fb = UNITS[to_unit]
    if fam_a != fam_b:
        raise DomainError(f"Conversion impossible : {UNIT_LABELS[from_unit]} → {UNIT_LABELS[to_unit]}.")
    return Decimal(quantity) * fa / fb


# ------------------------------------------------------------------ ingrédients
def ingredients(est, include_inactive=False):
    q = select(Ingredient).where(Ingredient.establishment_id == est.id)
    if not include_inactive:
        q = q.where(Ingredient.active.is_(True))
    return Session.scalars(q.order_by(Ingredient.name)).all()


def get_ingredient(est, ingredient_id, lock=False):
    q = select(Ingredient).where(Ingredient.id == (ingredient_id or ""), Ingredient.establishment_id == est.id)
    ing = Session.scalar(lock_row(q) if lock else q)
    if not ing:
        raise NotFound("Ingrédient introuvable.")
    return ing


def save_ingredient(user, est, form, ingredient_id=None):
    access.require_perm(user, est, "stock.manage")
    name = (form.get("name") or "").strip()[:120]
    unit = form.get("unit")
    if len(name) < 2:
        raise DomainError("Nom de l'ingrédient requis.")
    if unit not in UNITS:
        raise DomainError("Unité invalide.")
    threshold = qty(form.get("alert_threshold") or 0, "Seuil d'alerte")
    if ingredient_id:
        ing = get_ingredient(est, ingredient_id, lock=True)
        if ing.unit != unit and ing.stock != 0:
            raise DomainError("Unité modifiable seulement lorsque le stock est nul.")
    else:
        ing = Ingredient(establishment_id=est.id, name=name, unit=unit)
        Session.add(ing)
    ing.name, ing.unit, ing.alert_threshold = name, unit, threshold
    ing.track_lots = bool(form.get("track_lots"))
    ing.active = form.get("active", "1") not in ("0", "", None) if ingredient_id else True
    try:
        with Session.begin_nested():
            Session.flush()
    except IntegrityError:
        raise Conflict("Un ingrédient porte déjà ce nom.")
    audit(user, "ingredient.saved", "ingredient", ing.id, after={"name": name, "unit": unit})
    return ing


def low_stock(est):
    return [i for i in ingredients(est) if i.alert_threshold > 0 and i.stock <= i.alert_threshold]


def lots(ing):
    return Session.scalars(select(StockLot).where(StockLot.ingredient_id == ing.id,
                                                  StockLot.quantity_remaining > 0)
                           .order_by(StockLot.expiry_date.asc().nulls_last(), StockLot.created_at)).all()


def expiring_lots(est, days=3):
    from datetime import timedelta
    limit = accounts.local_now().date() + timedelta(days=days)
    return Session.execute(select(StockLot, Ingredient).join(Ingredient, Ingredient.id == StockLot.ingredient_id)
                           .where(Ingredient.establishment_id == est.id, StockLot.quantity_remaining > 0,
                                  StockLot.expiry_date.is_not(None), StockLot.expiry_date <= limit)
                           .order_by(StockLot.expiry_date)).all()


# ------------------------------------------------------------------ mouvements
def _record(est, ing, kind, quantity, actor_id, reason="", unit_cost=None, reference=None, lot=None):
    """Mouvement signé, dans l'unité de l'ingrédient. ``reference`` déjà vue → mouvement ignoré (None)."""
    if reference and Session.scalar(select(StockMovement.id).where(StockMovement.reference == reference)):
        return None
    if quantity > 0 and unit_cost is not None and unit_cost >= 0:
        base = max(ing.stock, Decimal("0"))
        total = base + quantity
        ing.avg_cost = ((ing.avg_cost * base + unit_cost * quantity) / total).quantize(Decimal("0.0001")) \
            if total > 0 else unit_cost
    ing.stock = qty(ing.stock + quantity)
    if quantity > 0 and (ing.track_lots or lot is not None):
        # Entrée : dans le lot donné (achat : un lot par ligne, à son coût) ou un nouveau lot (péremption suivie).
        if lot is None:
            lot = StockLot(ingredient_id=ing.id, code=f"E-{utcnow():%y%m%d%H%M}", quantity_remaining=quantity,
                           unit_cost=unit_cost)
            Session.add(lot)
        else:
            lot.quantity_remaining += quantity
        Session.flush()
    elif quantity < 0:
        # Sortie : le lot le plus ancien d'abord (péremption la plus proche en premier) ; coût réel des lots.
        need = -quantity
        pool = [lot] if lot is not None else lots(ing)
        value, lotted = Decimal("0"), Decimal("0")
        for l in pool:
            take = min(need, l.quantity_remaining)
            l.quantity_remaining -= take
            need -= take
            lotted += take
            value += take * Decimal(l.unit_cost if l.unit_cost is not None else ing.avg_cost)
            if need <= 0:
                break
        if unit_cost is None and lotted > 0:
            value += (-quantity - lotted) * Decimal(ing.avg_cost)
            unit_cost = (value / -quantity).quantize(Decimal("0.0001"))
    mv = StockMovement(establishment_id=est.id, ingredient_id=ing.id, kind=kind, quantity=quantity,
                       unit_cost=unit_cost if unit_cost is not None else ing.avg_cost,
                       lot_id=lot.id if lot is not None else None, reference=reference, reason=(reason or "")[:255],
                       balance_after=ing.stock, actor_id=actor_id)
    Session.add(mv)
    if ing.alert_threshold > 0 and ing.stock <= ing.alert_threshold and ing.stock - quantity > ing.alert_threshold:
        accounts.notify_establishment(est, ("stock.manage",), f"Stock bas : {ing.name}",
                                      f"{ing.stock.normalize()} {UNIT_LABELS[ing.unit]}",
                                      link=f"/pro/{est.id}/stocks", dedup_key=f"low:{ing.id}:{utcnow():%Y%m%d}")
    return mv


def movement(user, est, ingredient_id, kind, quantity, reason="", unit=None, reference=None, lot_id=None,
             unit_cost=None):
    access.require_perm(user, est, "stock.manage")
    if kind not in MANUAL_KINDS:
        raise DomainError("Type de mouvement invalide.")
    ing = get_ingredient(est, ingredient_id, lock=True)
    q = qty(quantity, "Quantité")
    if q <= 0:
        raise DomainError("Quantité positive attendue.")
    q = convert(q, unit or ing.unit, ing.unit)
    if kind != "entry":
        if len((reason or "").strip()) < 3 and kind != "exit":
            raise DomainError("Motif obligatoire pour une perte, une casse ou un produit périmé.")
        q = -q
    lot = None
    if lot_id:
        lot = Session.get(StockLot, lot_id)
        if not lot or lot.ingredient_id != ing.id:
            raise NotFound("Lot introuvable.")
    cost = money(unit_cost) if unit_cost not in (None, "") else None
    mv = _record(est, ing, kind, q, user.id, reason, cost, reference, lot)
    if mv is not None:
        emit("stock.moved", mv.id, establishment_id=est.id, ingredient_id=ing.id, kind=kind, quantity=q)
    return mv


def history(est, ingredient_id=None, limit=300):
    q = select(StockMovement).where(StockMovement.establishment_id == est.id)
    if ingredient_id:
        q = q.where(StockMovement.ingredient_id == ingredient_id)
    return Session.scalars(q.order_by(StockMovement.created_at.desc()).limit(limit)).all()


# ------------------------------------------------------------------ recettes et décrémentation automatique
def recipe(item):
    return Session.scalars(select(RecipeLine).where(RecipeLine.item_id == item.id)).all()


def save_recipe(user, est, item, form):
    """form : ``ingredient_<id>`` = quantité par unité vendue, ``unit_<id>`` = unité (même famille)."""
    access.require_perm(user, est, "stock.manage")
    if item.establishment_id != est.id:
        raise NotFound("Article introuvable.")
    existing = {r.ingredient_id: r for r in recipe(item)}
    for ing in ingredients(est):
        raw = (form.get(f"ingredient_{ing.id}") or "").strip()
        if not raw or qty(raw) == 0:
            if ing.id in existing:
                Session.delete(existing.pop(ing.id))
            continue
        unit = form.get(f"unit_{ing.id}") or ing.unit
        convert(1, unit, ing.unit)  # contrôle de cohérence d'unité
        q = qty(raw, f"Quantité de {ing.name}")
        if q < 0:
            raise DomainError("Quantité négative.")
        line = existing.get(ing.id) or RecipeLine(item_id=item.id, ingredient_id=ing.id, quantity=q, unit=unit)
        line.quantity, line.unit = q, unit
        Session.add(line)
    audit(user, "recipe.saved", "item", item.id)


def consume_for_order(order, user=None):
    """Décrémentation théorique à la fin de la préparation (si activée). Idempotente par commande/ligne."""
    est = order.establishment
    for line in order.lines:
        if line.status != "confirmed" or not line.item_id:
            continue
        for r in Session.scalars(select(RecipeLine).where(RecipeLine.item_id == line.item_id)):
            ing = Session.scalar(lock_row(select(Ingredient).where(Ingredient.id == r.ingredient_id)))
            if not ing or not ing.active:
                continue
            q = convert(r.quantity * line.quantity, r.unit, ing.unit)
            _record(est, ing, "consumption", -q, getattr(user, "id", None), f"Commande {order.number}",
                    reference=f"cons:{line.id}:{ing.id}")


def theoretical_cost(item):
    total = Decimal("0")
    for r in recipe(item):
        ing = r.ingredient
        total += convert(r.quantity, r.unit, ing.unit) * ing.avg_cost
    return money(total)


# ------------------------------------------------------------------ inventaires
def start_count(user, est, note=""):
    access.require_perm(user, est, "stock.manage")
    if Session.scalar(select(InventoryCount.id).where(InventoryCount.establishment_id == est.id,
                                                      InventoryCount.status == "draft")):
        raise Conflict("Un inventaire est déjà en cours.")
    inv = InventoryCount(establishment_id=est.id, note=(note or "")[:255], created_by_id=user.id,
                         lines=[{"ingredient_id": i.id, "name": i.name, "unit": i.unit, "expected": str(i.stock),
                                 "counted": None} for i in ingredients(est)])
    Session.add(inv)
    Session.flush()
    return inv


def get_count(est, count_id):
    inv = Session.scalar(lock_row(select(InventoryCount).where(InventoryCount.id == (count_id or ""),
                                                               InventoryCount.establishment_id == est.id)))
    if not inv:
        raise NotFound("Inventaire introuvable.")
    return inv


def save_count(user, est, count_id, form, validate=False):
    access.require_perm(user, est, "stock.manage")
    inv = get_count(est, count_id)
    if inv.status != "draft":
        raise Conflict("Inventaire déjà validé.")
    lines = []
    for l in inv.lines:
        raw = (form.get(f"counted_{l['ingredient_id']}") or "").strip()
        l = dict(l)
        if raw:
            c = qty(raw, f"Quantité comptée de {l['name']}")
            if c < 0:
                raise DomainError("Quantité comptée négative.")
            l["counted"] = str(c)
        lines.append(l)
    inv.lines = lines
    if validate:
        if any(l["counted"] is None for l in lines):
            raise DomainError("Comptez tous les ingrédients avant de valider (0 si épuisé).")
        for l in lines:
            ing = get_ingredient(est, l["ingredient_id"], lock=True)
            diff = Decimal(l["counted"]) - ing.stock  # écart par rapport au stock à l'instant de la validation
            l["difference"] = str(diff)
            if diff != 0:
                _record(est, ing, "inventory", diff, user.id, f"Inventaire {inv.id}", reference=f"inv:{inv.id}:{ing.id}")
                if ing.track_lots and diff < 0:
                    pass  # la sortie FEFO a déjà été appliquée par _record
        inv.lines = lines
        inv.status, inv.validated_by_id, inv.validated_at = "validated", user.id, utcnow()
        audit(user, "inventory.validated", "inventory_count", inv.id)
    return inv


def counts(est, limit=30):
    return Session.scalars(select(InventoryCount).where(InventoryCount.establishment_id == est.id)
                           .order_by(InventoryCount.created_at.desc()).limit(limit)).all()


# ------------------------------------------------------------------ fournisseurs et achats
def suppliers(est, include_inactive=False):
    q = select(Supplier).where(Supplier.establishment_id == est.id)
    if not include_inactive:
        q = q.where(Supplier.active.is_(True))
    return Session.scalars(q.order_by(Supplier.name)).all()


def save_supplier(user, est, form, supplier_id=None):
    access.require_perm(user, est, "purchases.manage")
    name = (form.get("name") or "").strip()[:160]
    if len(name) < 2:
        raise DomainError("Nom du fournisseur requis.")
    if supplier_id:
        sup = Session.get(Supplier, supplier_id)
        if not sup or sup.establishment_id != est.id:
            raise NotFound("Fournisseur introuvable.")
    else:
        sup = Supplier(establishment_id=est.id, name=name)
        Session.add(sup)
    sup.name, sup.phone = name, (form.get("phone") or "").strip()[:30]
    sup.active = form.get("active", "1") not in ("0", "")
    Session.flush()
    return sup


def _purchase(est, purchase_id):
    p = Session.scalar(lock_row(select(Purchase).where(Purchase.id == (purchase_id or ""),
                                                       Purchase.establishment_id == est.id)))
    if not p:
        raise NotFound("Achat introuvable.")
    return p


def create_purchase(user, est, form):
    """Lignes : ``ing_<n>``, ``qty_<n>``, ``unit_<n>``, ``cost_<n>`` (coût unitaire dans l'unité saisie),
    ``lot_<n>``, ``expiry_<n>`` (n = 0..29)."""
    access.require_perm(user, est, "purchases.manage")
    sup = Session.get(Supplier, form.get("supplier_id") or "")
    if not sup or sup.establishment_id != est.id or not sup.active:
        raise DomainError("Fournisseur invalide.")
    lines, total = [], Decimal("0")
    for n in range(30):
        ing_id = form.get(f"ing_{n}")
        if not ing_id:
            continue
        ing = get_ingredient(est, ing_id)
        q = qty(form.get(f"qty_{n}"), "Quantité")
        cost = money(form.get(f"cost_{n}") or 0)
        unit = form.get(f"unit_{n}") or ing.unit
        convert(1, unit, ing.unit)
        if q <= 0 or cost < 0:
            raise DomainError("Quantités et coûts positifs attendus.")
        line_total = money(q * cost)
        expiry = (form.get(f"expiry_{n}") or "").strip()
        lines.append({"ingredient_id": ing.id, "name": ing.name, "quantity": str(q), "unit": unit,
                      "unit_cost": str(cost), "total": str(line_total), "lot": (form.get(f"lot_{n}") or "")[:40],
                      "expiry": expiry[:10]})
        total += line_total
    if not lines:
        raise DomainError("Ajoutez au moins une ligne.")
    p = Purchase(number=next_number("ACH"), establishment_id=est.id, supplier_id=sup.id, lines=lines,
                 total=money(total), created_by_id=user.id)
    Session.add(p)
    Session.flush()
    return p


PURCHASE_UNITS = ("Sac", "Carton", "Caisse", "Bidon", "Vrac", "Paquet", "Botte", "Panier", "Pièce")


def new_invoice(user, est):
    """« Nouvelle facture » : une facture vide et structurée ; un brouillon vide déjà ouvert est repris."""
    access.require_perm(user, est, "purchases.manage")
    prev = Session.scalar(select(Purchase).where(Purchase.establishment_id == est.id, Purchase.status == "draft",
                                                 Purchase.created_by_id == user.id, Purchase.supplier_id.is_(None))
                          .order_by(Purchase.created_at.desc()))
    if prev and not prev.lines and not prev.invoice_key:
        return prev
    p = Purchase(number=next_number("ACH"), establishment_id=est.id, supplier_id=None, lines=[], total=0,
                 created_by_id=user.id)
    Session.add(p)
    Session.flush()
    return p


def _draft(user, est, purchase_id):
    access.require_perm(user, est, "purchases.manage")
    p = _purchase(est, purchase_id)
    if p.status != "draft":
        raise Conflict("Facture réceptionnée ou annulée : elle ne se modifie plus.")
    return p


def invoice_supplier(user, est, purchase_id, form):
    p = _draft(user, est, purchase_id)
    if (form.get("name") or "").strip():
        sup = save_supplier(user, est, form)
    else:
        sup = Session.get(Supplier, form.get("supplier_id") or "")
        if not sup or sup.establishment_id != est.id or not sup.active:
            raise NotFound("Fournisseur introuvable.")
    p.supplier_id = sup.id
    return sup


def invoice_details(user, est, purchase_id, form):
    p = _draft(user, est, purchase_id)
    p.supplier_reference = (form.get("supplier_reference") or "").strip()[:60]
    p.note = (form.get("note") or "").strip()[:255]


def invoice_add_line(user, est, purchase_id, form):
    """Unité d'achat × quantité par unité (dans une unité de l'ingrédient) = quantité entrée en stock."""
    p = _draft(user, est, purchase_id)
    ing = get_ingredient(est, form.get("ingredient_id"))
    packs = qty(form.get("pack_count"), "Nombre acheté")
    per = qty(form.get("qty_per_unit") or 1, "Quantité par unité d'achat")
    unit = form.get("unit") or ing.unit
    convert(1, unit, ing.unit)  # unité compatible avec l'ingrédient
    price = money(form.get("price_per_unit"))
    if packs <= 0 or per <= 0 or price <= 0:
        raise DomainError("Quantités et prix positifs attendus.")
    total = money(packs * price)
    q = packs * per
    expiry = (form.get("expiry") or "").strip()[:10]
    if expiry:
        from datetime import date
        try:
            date.fromisoformat(expiry)
        except ValueError:
            raise DomainError("Date de péremption invalide.")
    line = {"ingredient_id": ing.id, "name": ing.name, "quantity": str(q), "unit": unit,
            "unit_cost": str((total / q).quantize(Decimal("0.0001"))), "total": str(total),
            "purchase_unit": (form.get("purchase_unit") or "").strip()[:30] or "Unité", "pack_count": str(packs),
            "qty_per_unit": str(per), "price_per_unit": str(price), "lot": (form.get("lot") or "").strip()[:40],
            "expiry": expiry}
    p.lines = list(p.lines or []) + [line]
    p.total = money(sum((Decimal(l["total"]) for l in p.lines), Decimal("0")))
    return line


def invoice_remove_line(user, est, purchase_id, index):
    p = _draft(user, est, purchase_id)
    lines = list(p.lines or [])
    index = int(index)
    if not 0 <= index < len(lines):
        raise NotFound("Ligne introuvable.")
    lines.pop(index)
    p.lines = lines
    p.total = money(sum((Decimal(l["total"]) for l in lines), Decimal("0")))


def receive_purchase(user, est, purchase_id, paid=False, method=""):
    access.require_perm(user, est, "purchases.manage")
    p = _purchase(est, purchase_id)
    if p.status != "draft":
        raise Conflict("Achat déjà réceptionné ou annulé.")
    if not p.supplier_id:
        raise DomainError("Ajoutez le fournisseur de la facture.")
    if not p.lines:
        raise DomainError("Ajoutez au moins un ingrédient.")
    if paid and method not in PAY_METHODS:
        raise DomainError("Moyen de paiement invalide.")
    from datetime import date
    for i, l in enumerate(p.lines):
        ing = get_ingredient(est, l["ingredient_id"], lock=True)
        q = convert(Decimal(l["quantity"]), l["unit"], ing.unit)
        unit_cost = (Decimal(l["total"]) / q).quantize(Decimal("0.0001")) if q else Decimal("0")
        # Un lot par ligne, à son coût : un même ingrédient racheté à un autre prix reste distinct et le plus ancien
        # est consommé d'abord.
        expiry = None
        if l.get("expiry"):
            try:
                expiry = date.fromisoformat(l["expiry"])
            except ValueError:
                raise DomainError(f"Date de péremption invalide pour {ing.name}.")
        lot = StockLot(ingredient_id=ing.id, code=l.get("lot") or f"{p.number}-{i + 1}", expiry_date=expiry,
                       quantity_remaining=Decimal("0"), unit_cost=unit_cost)
        Session.add(lot)
        Session.flush()
        _record(est, ing, "purchase", q, user.id, f"Achat {p.number}", unit_cost, f"pur:{p.id}:{i}", lot)
    p.status, p.received_at, p.paid = "received", utcnow(), bool(paid)
    p.method = method if paid else ""
    emit("purchase.received", p.id, amount=p.total, paid=bool(paid), method=method or None, reference=p.number,
         dims={"scope_id": est.id, "party_id": p.supplier_id, "item_id": p.id, "category": "purchase"})
    audit(user, "purchase.received", "purchase", p.id, after={"total": str(p.total), "paid": bool(paid)})
    return p


def pay_purchase(user, est, purchase_id, method):
    access.require_perm(user, est, "purchases.manage")
    p = _purchase(est, purchase_id)
    if p.status != "received" or p.paid:
        raise Conflict("Achat non réceptionné ou déjà réglé.")
    if method not in PAY_METHODS:
        raise DomainError("Moyen de paiement invalide.")
    p.paid, p.method = True, method
    emit("purchase.paid", p.id, amount=p.total, method=method, reference=p.number,
         dims={"scope_id": est.id, "party_id": p.supplier_id, "item_id": p.id, "category": "purchase"})
    return p


def cancel_purchase(user, est, purchase_id):
    access.require_perm(user, est, "purchases.manage")
    p = _purchase(est, purchase_id)
    if p.status != "draft":
        raise Conflict("Un achat réceptionné ne s'annule pas : enregistrez une sortie de stock.")
    p.status = "cancelled"
    return p


def purchases(est, limit=200):
    return Session.scalars(select(Purchase).where(Purchase.establishment_id == est.id)
                           .order_by(Purchase.created_at.desc()).limit(limit)).all()


def attach_invoice(user, est, purchase_id, file):
    access.require_perm(user, est, "purchases.manage")
    p = _purchase(est, purchase_id)
    from . import storage
    p.invoice_key = storage.save_upload(file, f"invoices/{est.id}", storage.DOC_EXT) or p.invoice_key
    return p


# ------------------------------------------------------------------ dépenses
def record_expense(user, est, form):
    access.require_perm(user, est, "establishment.manage")
    category = form.get("category")
    if category not in EXPENSE_CATEGORIES:
        raise DomainError("Catégorie invalide.")
    label = (form.get("label") or "").strip()[:200]
    amount = money(form.get("amount"))
    method = form.get("method")
    if len(label) < 3 or amount <= 0 or method not in PAY_METHODS:
        raise DomainError("Libellé, montant positif et moyen de paiement requis.")
    e = Expense(establishment_id=est.id, category=category, label=label, amount=amount, method=method,
                actor_id=user.id)
    Session.add(e)
    Session.flush()
    emit("expense.recorded", e.id, amount=amount, method=method, category=category, reference=label[:60],
         dims={"scope_id": est.id, "item_id": e.id, "category": category})
    audit(user, "expense.recorded", "expense", e.id, after={"amount": str(amount), "label": label})
    return e


def expenses(est, limit=200):
    return Session.scalars(select(Expense).where(Expense.establishment_id == est.id)
                           .order_by(Expense.created_at.desc()).limit(limit)).all()


__all__ = ["Item"]
