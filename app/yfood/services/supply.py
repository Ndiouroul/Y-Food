"""Approvisionnement entre professionnels (README 1 §5).

Un établissement (le plus souvent fournisseur, grossiste, producteur ou distributeur qualifié) ouvre la vente aux
professionnels ; un autre établissement lui adresse une demande :
- le vendeur réel reste identifié (aucune revente masquée par Y-Food) ;
- l'acheteur accepte explicitement les conditions du fournisseur, figées dans la commande ;
- les lignes (article, unité, prix par volume, quantité minimale) sont un instantané ;
- chaque échange (messages, changements d'état) est historisé ;
- comptabilité : vente pour le fournisseur (411/702), achat pour l'acheteur (601/401), règlements de part et
  d'autre, chacun dans les livres de son établissement.
"""
from decimal import Decimal

from sqlalchemy import or_, select

from ..db import Session, lock_row
from ..models import Establishment, Item, Supplier, SupplyMessage, SupplyOrder
from ..utils import Conflict, DomainError, NotFound, money, qty, utcnow
from . import access, accounts, catalog
from .common import audit, emit, next_number

STATUS = {"requested": "Demandée", "accepted": "Acceptée", "rejected": "Refusée", "shipped": "Expédiée",
          "received": "Reçue", "cancelled": "Annulée"}
PAY_METHODS = ("bank", "wave", "orange_money", "cash")


def suppliers_available(buyer_est, q=""):
    """Établissements ouverts à la vente professionnelle, comptes qualifiés, hors l'acheteur lui-même."""
    rows = Session.scalars(select(Establishment).where(Establishment.status == "published",
                                                       Establishment.id != buyer_est.id)
                           .order_by(Establishment.name).limit(300)).all()
    out = []
    for e in rows:
        if not accounts.rules(e).get("supply_enabled") or e.account.qualification_status != "qualified":
            continue
        if q and q.lower() not in e.name.lower():
            continue
        out.append(e)
    return out


def supplier_offer(supplier_est):
    if not accounts.rules(supplier_est).get("supply_enabled"):
        raise NotFound("Ce professionnel ne vend pas aux professionnels.")
    return [it for it in catalog.items(supplier_est) if catalog.is_public(it) and it.in_catalog
            and it.availability not in ("sold_out", "hidden", "archived")]


def request(user, buyer_est, supplier_id, form):
    access.require_perm(user, buyer_est, "purchases.manage")
    sup = Session.get(Establishment, supplier_id or "")
    if not sup or sup.id == buyer_est.id or sup not in suppliers_available(buyer_est):
        raise NotFound("Fournisseur introuvable.")
    rules = accounts.rules(sup)
    if rules.get("supply_terms") and form.get("accept_terms") not in ("1", "on"):
        raise DomainError("Acceptez les conditions de vente du fournisseur.")
    lines, total = [], Decimal("0")
    offer = {it.id: it for it in supplier_offer(sup)}
    for item_id, it in offer.items():
        raw = (form.get(f"qty_{item_id}") or "").strip()
        if not raw:
            continue
        q = qty(raw, f"Quantité de {it.public.get('name')}")
        if q <= 0:
            continue
        if it.min_order_qty and q < it.min_order_qty:
            raise DomainError(f"« {it.public.get('name')} » : minimum {it.min_order_qty.normalize()}.")
        left = catalog.remaining(it)
        if left is not None and q > left:
            raise DomainError(f"« {it.public.get('name')} » : {left.normalize()} disponible(s).")
        price = catalog.unit_price(it, None, q)
        line_total = money(price * q)
        lines.append({"item_id": it.id, "name": it.public.get("name"), "unit": it.public.get("unit_label") or
                      catalog.SALE_UNITS.get(it.sale_unit, ""), "quantity": str(q), "unit_price": str(price),
                      "total": str(line_total)})
        total += line_total
    if not lines:
        raise DomainError("Indiquez au moins une quantité.")
    if total < money(rules.get("supply_min_total") or 0):
        raise DomainError(f"Montant minimum chez ce fournisseur : {money(rules['supply_min_total'])} FCFA.")
    so = SupplyOrder(number=next_number("APP"), buyer_establishment_id=buyer_est.id,
                     supplier_establishment_id=sup.id, lines=lines, total=money(total), requested_by_id=user.id,
                     terms={"text": rules.get("supply_terms", ""), "accepted_at": utcnow().isoformat(timespec="seconds"),
                            "accepted_by": user.display_name})
    Session.add(so)
    Session.flush()
    _log(so, user, "buyer", (form.get("message") or "").strip()[:1000] or "Demande d'approvisionnement envoyée.")
    accounts.notify_establishment(sup, ("orders.view", "purchases.manage"), f"Demande professionnelle {so.number}",
                                  f"{buyer_est.name} · {so.total} FCFA", link=f"/pro/{sup.id}/approvisionnement/{so.id}")
    emit("supply.requested", so.id, buyer=buyer_est.id, supplier=sup.id, total=so.total)
    return so


def _log(so, user, side, body):
    Session.add(SupplyMessage(supply_order_id=so.id, author_user_id=getattr(user, "id", None), side=side,
                              body=body[:2000]))


def get(user, est, so_id):
    """Accessible au seul acheteur ou au seul fournisseur ; renvoie (commande, côté)."""
    so = Session.scalar(lock_row(select(SupplyOrder).where(SupplyOrder.id == (so_id or ""))))
    if not so or est.id not in (so.buyer_establishment_id, so.supplier_establishment_id):
        raise NotFound("Commande professionnelle introuvable.")
    access.require_perm(user, est, "purchases.manage", "orders.view")
    return so, "buyer" if so.buyer_establishment_id == est.id else "supplier"


def messages(so):
    return Session.scalars(select(SupplyMessage).where(SupplyMessage.supply_order_id == so.id)
                           .order_by(SupplyMessage.created_at)).all()


def post_message(user, est, so_id, body):
    so, side = get(user, est, so_id)
    body = (body or "").strip()
    if len(body) < 2:
        raise DomainError("Message vide.")
    _log(so, user, side, body)
    _notify_other(so, side, f"Message sur {so.number}")
    return so


def _notify_other(so, side, title):
    other = Session.get(Establishment, so.supplier_establishment_id if side == "buyer" else so.buyer_establishment_id)
    accounts.notify_establishment(other, ("purchases.manage", "orders.view"), title,
                                  link=f"/pro/{other.id}/approvisionnement/{so.id}")


def _transition(user, est, so_id, side_required, allowed_from, to, note="", perm="purchases.manage"):
    so, side = get(user, est, so_id)
    access.require_perm(user, est, perm)
    if side != side_required:
        raise NotFound("Action non disponible.")
    if so.status not in allowed_from:
        raise Conflict(f"Commande « {STATUS[so.status]} » : action impossible.")
    previous, so.status = so.status, to
    _log(so, user, "system", f"{STATUS[previous]} → {STATUS[to]}" + (f" : {note}" if note else ""))
    _notify_other(so, side, f"{so.number} : {STATUS[to].lower()}")
    emit(f"supply.{to}", so.id, previous=previous)
    return so


def accept(user, est, so_id):
    so = _transition(user, est, so_id, "supplier", ("requested",), "accepted")
    for l in so.lines:  # réserve la quantité chez le fournisseur
        it = Session.scalar(lock_row(select(Item).where(Item.id == l["item_id"])))
        if it and it.quantity_available is not None:
            if it.quantity_available < Decimal(l["quantity"]):
                raise Conflict(f"Stock insuffisant pour « {l['name']} ».")
            it.quantity_available -= Decimal(l["quantity"])
            if it.quantity_available <= 0:
                it.availability = "sold_out"
    return so


def reject(user, est, so_id, reason):
    if len((reason or "").strip()) < 3:
        raise DomainError("Motif obligatoire.")
    so = _transition(user, est, so_id, "supplier", ("requested",), "rejected", reason.strip())
    so.reject_reason = reason.strip()[:255]
    return so


def cancel(user, est, so_id, reason):
    if len((reason or "").strip()) < 3:
        raise DomainError("Motif obligatoire.")
    so, side = get(user, est, so_id)
    if so.status not in ("requested", "accepted"):
        raise Conflict("Commande expédiée : réglez le différend par message.")
    was_accepted = so.status == "accepted"
    so = _transition(user, est, so_id, side, ("requested", "accepted"), "cancelled", reason.strip())
    if was_accepted:
        for l in so.lines:
            it = Session.scalar(lock_row(select(Item).where(Item.id == l["item_id"])))
            if it and it.quantity_available is not None:
                it.quantity_available += Decimal(l["quantity"])
                if it.availability == "sold_out":
                    it.availability = "limited"
    return so


def ship(user, est, so_id):
    return _transition(user, est, so_id, "supplier", ("accepted",), "shipped")


def receive(user, est, so_id, stock_map=None):
    """Réception par l'acheteur : vente constatée chez le fournisseur, achat chez l'acheteur, entrée en stock
    facultative (``stock_map`` : item_id → ingredient_id de l'acheteur, unités compatibles)."""
    so = _transition(user, est, so_id, "buyer", ("shipped", "accepted"), "received")
    emit("supply.delivered", f"{so.id}:s", amount=so.total, reference=so.number,
         dims={"scope_id": so.supplier_establishment_id, "party_id": so.buyer_establishment_id, "item_id": so.id,
               "category": "supply"})
    emit("supply.received", f"{so.id}:b", amount=so.total, reference=so.number,
         dims={"scope_id": so.buyer_establishment_id, "party_id": so.supplier_establishment_id, "item_id": so.id,
               "category": "supply"})
    if stock_map:
        from . import inventory
        for i, l in enumerate(so.lines):
            ing_id = stock_map.get(l["item_id"])
            if not ing_id:
                continue
            ing = inventory.get_ingredient(est, ing_id, lock=True)
            unit = (stock_map.get(f"unit_{l['item_id']}") or ing.unit)
            q = inventory.convert(Decimal(l["quantity"]), unit, ing.unit)
            cost = (Decimal(l["total"]) / q).quantize(Decimal("0.0001")) if q else None
            inventory._record(est, ing, "supply", q, user.id, f"Approvisionnement {so.number}", cost,
                              f"spo:{so.id}:{i}")
        so.stocked = True
    _ensure_supplier_entry(est, so)
    return so


def _ensure_supplier_entry(buyer_est, so):
    """Le fournisseur Y-Food apparaît dans la liste des fournisseurs de l'acheteur (vendeur réel identifié)."""
    sup_est = Session.get(Establishment, so.supplier_establishment_id)
    if not Session.scalar(select(Supplier.id).where(Supplier.establishment_id == buyer_est.id,
                                                    Supplier.linked_establishment_id == sup_est.id)):
        Session.add(Supplier(establishment_id=buyer_est.id, name=sup_est.name, phone=sup_est.phone,
                             linked_establishment_id=sup_est.id))


def declare_payment(user, est, so_id, method, reference):
    so, side = get(user, est, so_id)
    access.require_perm(user, est, "purchases.manage")
    if side != "buyer" or so.status != "received" or so.payment_sent_at:
        raise Conflict("Règlement non déclarable.")
    if method not in PAY_METHODS or len((reference or "").strip()) < 3:
        raise DomainError("Moyen et référence du règlement requis.")
    so.payment_method, so.payment_reference, so.payment_sent_at = method, reference.strip()[:60], utcnow()
    emit("supply.payment.sent", f"{so.id}:b", amount=so.total, method=method, reference=so.payment_reference,
         dims={"scope_id": so.buyer_establishment_id, "party_id": so.supplier_establishment_id, "item_id": so.id,
               "category": "supply"})
    _log(so, user, "system", f"Règlement déclaré ({method}, réf. {so.payment_reference}).")
    _notify_other(so, side, f"{so.number} : règlement envoyé")
    return so


def confirm_payment(user, est, so_id):
    so, side = get(user, est, so_id)
    access.require_perm(user, est, "payments.collect")
    if side != "supplier" or not so.payment_sent_at or so.paid:
        raise Conflict("Aucun règlement à confirmer.")
    so.paid = True
    emit("supply.payment.received", f"{so.id}:s", amount=so.total, method=so.payment_method,
         reference=so.payment_reference,
         dims={"scope_id": so.supplier_establishment_id, "party_id": so.buyer_establishment_id, "item_id": so.id,
               "category": "supply"})
    _log(so, user, "system", "Règlement reçu confirmé par le fournisseur.")
    _notify_other(so, side, f"{so.number} : règlement confirmé")
    audit(user, "supply.payment_confirmed", "supply_order", so.id)
    return so


def orders_of(est, limit=200):
    return Session.scalars(select(SupplyOrder).where(or_(SupplyOrder.buyer_establishment_id == est.id,
                                                         SupplyOrder.supplier_establishment_id == est.id))
                           .order_by(SupplyOrder.created_at.desc()).limit(limit)).all()
