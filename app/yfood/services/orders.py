"""Commandes alimentaires (README 1 §7, README 2 §8–9, §13).

Chaîne contrôlée par le backend : création → réception → contrôle de disponibilité (caisse) → [proposition
acceptée par le client] → confirmée → préparation (cuisine) → préparation terminée → service sur place,
retrait ou transmission à Y-Transit → servie / retirée / livrée (sur confirmation Y-Transit uniquement).

- l'instantané des articles, prix et options est figé à la commande ; le catalogue ne la réécrit jamais ;
- les quantités limitées sont réservées temporairement (verrou de ligne), engagées à la confirmation,
  libérées au refus, à l'annulation ou à l'expiration ;
- chaque transition vérifie l'état courant ET la permission du poste ; elle est historisée avec l'acteur, le
  poste, le motif et l'identifiant de corrélation ;
- toute modification de contenu ou de prix passe par une proposition acceptée par le client.
"""
import hmac
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from ..db import Session, lock_row
from ..models import (DailyMenu, DailyMenuEntry, Establishment, Handoff, Item, Option, Order, OrderEvent, OrderLine,
                      OrderProposal, Payment, QuantityHold, TransitMission)
from ..utils import Conflict, DomainError, Forbidden, NotFound, clean_email, clean_phone, money, qty, sha256, token, \
    utcnow
from . import access, accounts, catalog, settings
from .common import audit, correlation_id, emit, next_number, notify

LABELS = {
    "created": "Créée", "received": "Reçue", "availability_check": "Vérification en caisse",
    "awaiting_customer_confirmation": "Modification proposée", "confirmed": "Confirmée", "rejected": "Refusée",
    "in_preparation": "En préparation", "preparation_completed": "Préparation terminée",
    "awaiting_service": "À servir", "ready_for_pickup": "Prête au retrait",
    "handoff_to_transit": "Livraison en cours de traitement",
    "delivering": "En livraison", "served": "Servie", "collected": "Retirée", "delivered": "Livrée",
    "cancelled": "Annulée", "incident": "Incident",
}
FINAL = ("served", "collected", "delivered", "cancelled", "rejected")
BEFORE_PREPARATION = ("created", "received", "availability_check", "awaiting_customer_confirmation", "confirmed")
ALLOWED = {
    "created": {"received", "cancelled"},
    "received": {"availability_check", "confirmed", "rejected", "awaiting_customer_confirmation", "cancelled",
                 "incident"},
    "availability_check": {"confirmed", "rejected", "awaiting_customer_confirmation", "cancelled", "incident"},
    "awaiting_customer_confirmation": {"confirmed", "cancelled", "availability_check", "incident"},
    "confirmed": {"in_preparation", "cancelled", "incident"},
    "in_preparation": {"preparation_completed", "cancelled", "incident"},
    "preparation_completed": {"awaiting_service", "ready_for_pickup", "handoff_to_transit", "cancelled", "incident"},
    "awaiting_service": {"served", "cancelled", "incident"},
    "ready_for_pickup": {"collected", "cancelled", "incident"},
    "handoff_to_transit": {"delivering", "delivered", "cancelled", "incident"},
    "delivering": {"delivered", "incident"},
    "incident": {"received", "availability_check", "confirmed", "in_preparation", "preparation_completed",
                 "awaiting_service", "ready_for_pickup", "handoff_to_transit", "delivering", "delivered",
                 "cancelled"},
}
MODES = accounts.MODES
PAYMENT_FOR_MODE = {"dine_in": ("at_counter", "online"), "pickup": ("on_pickup", "at_counter", "online"),
                    "delivery": ("online", "on_delivery")}


# ------------------------------------------------------------------ outils
def _move(order, to, actor_type, actor_id=None, workstation="", reason=""):
    if to not in ALLOWED.get(order.status, set()):
        raise Conflict(f"Transition impossible : {LABELS.get(order.status)} → {LABELS.get(to)}.")
    Session.add(OrderEvent(order_id=order.id, from_status=order.status, to_status=to, actor_type=actor_type,
                           actor_id=actor_id, workstation=workstation, reason=(reason or "")[:255],
                           correlation_id=order.correlation_id or correlation_id()))
    previous, order.status = order.status, to
    emit(f"order.{to}", order.id, order_id=order.id, number=order.number, establishment_id=order.establishment_id,
         previous=previous, actor_type=actor_type)
    return previous


def lock(order_id):
    order = Session.scalar(lock_row(select(Order).where(Order.id == (order_id or ""))))
    if not order:
        raise NotFound("Commande introuvable.")
    return order


def for_staff(user, est, order_id, *perms):
    order = Session.get(Order, order_id or "")
    if not order or order.establishment_id != est.id:
        raise NotFound("Commande introuvable.")
    if perms:
        access.require_perm(user, est, *perms)
    return lock(order.id)


def by_tracking(number, raw_token, user=None):
    order = Session.scalar(select(Order).where(Order.number == (number or "")))
    if not order:
        raise NotFound("Commande introuvable.")
    owner = user is not None and order.customer_user_id == user.id
    if not owner and (not raw_token or not hmac.compare_digest(sha256(raw_token), order.tracking_hash or "")):
        raise NotFound("Commande introuvable.")
    return order


def notify_customer(order, title, body=""):
    """Notification minimale (numéro et état, sans détail privé de la commande)."""
    link = f"/commande/{order.number}"
    if order.group_id:
        from ..models import Checkout
        chk = Session.get(Checkout, order.group_id)
        link = f"/commandes/{chk.number}" if chk else link
    if order.customer_user_id:
        notify(order.customer_user_id, "order", title, body, link=link, whatsapp=True)
    if order.customer_email:
        from . import mailer
        mailer.send_email(order.customer_email, title, "notification", title=title, body=body, link="", text=body)


def _staff_notify(order, perms, title, body=""):
    est = order.establishment
    accounts.notify_establishment(est, perms, title, body, link=f"/pro/postes/{est.id}",
                                  dedup_key=f"{order.id}:{title}", whatsapp=True)


# ------------------------------------------------------------------ chiffrage (README 1 §4.3 : prix final avant envoi)
def _entry_and_menu(est, entry_id):
    entry = Session.get(DailyMenuEntry, entry_id or "")
    if not entry:
        raise DomainError("Plat du menu introuvable.")
    menu = Session.get(DailyMenu, entry.menu_id)
    if menu.establishment_id != est.id or not catalog.menu_open(menu):
        raise DomainError(f"Le menu « {menu.title} » n'est pas servi en ce moment.")
    return entry, menu


def price_line(est, raw):
    """Chiffre une ligne demandée : article publié, options autorisées, quantité, prix (base + options)."""
    raw = raw or {}
    item_id = raw.get("item_id")
    if not item_id and raw.get("entry_id"):  # plat choisi dans un menu : le plat se déduit de la ligne du menu
        found_entry = Session.get(DailyMenuEntry, str(raw["entry_id"]))
        item_id = found_entry.item_id if found_entry else None
    item = Session.get(Item, item_id or "")
    if not item or item.establishment_id != est.id:
        raise DomainError("Un plat du panier n'existe plus : retirez-le puis ajoutez-le de nouveau.")
    entry = menu = None
    if raw.get("entry_id"):
        entry, menu = _entry_and_menu(est, raw["entry_id"])
        if entry.item_id != item.id:
            raise DomainError("Article incohérent avec le menu.")
    elif not item.in_catalog:
        # Plat générique : vendu seulement à travers un menu ouvert maintenant. Une entrée sans prix ni quantité
        # propres n'a pas besoin d'être suivie (le plat garde son prix et son éventuel stock).
        found = catalog.open_entry(item)
        if found is None:
            raise DomainError(f"« {item.public.get('name', item.name)} » n'est proposé dans aucun menu en ce moment.")
        if found.price is not None or found.quantity_limit is not None:
            entry, menu = _entry_and_menu(est, found.id)
    quantity = qty(raw.get("quantity") or 1)
    limits = settings.current()["orders"]
    if quantity > limits["max_quantity_per_line"]:
        raise DomainError("Quantité trop élevée.")
    if item.sale_unit in ("unit", "portion", "lot", "package") and quantity != quantity.to_integral_value():
        raise DomainError(f"« {item.public.get('name')} » se commande à l'unité.")
    if item.min_order_qty and quantity < item.min_order_qty:
        raise DomainError(f"Quantité minimale pour « {item.public.get('name')} » : {item.min_order_qty}.")
    ok, why = catalog.orderable(item, entry, menu)
    if not ok:
        raise DomainError(f"« {item.public.get('name', item.name)} » : {why}.")
    left = catalog.remaining(item, entry)
    if left is not None and quantity > left:
        raise DomainError(f"« {item.public.get('name')} » : il n'en reste que {left.normalize()}.")
    chosen = set(raw.get("options") or [])
    snapshot_opts, extra = [], Decimal("0")
    for group, opts in catalog.public_options(item):
        picked = [o for o in opts if o.id in chosen]
        if len(picked) < group.min_choices or len(picked) > group.max_choices:
            raise DomainError(f"« {group.name} » : choisissez entre {group.min_choices} et {group.max_choices} option(s).")
        for o in picked:
            snapshot_opts.append({"group": group.name, "option": o.name, "option_id": o.id,
                                  "price_delta": str(o.price_delta)})
            extra += o.price_delta
            chosen.discard(o.id)
    if chosen:
        raise DomainError("Option non disponible pour cet article.")
    unit = catalog.unit_price(item, entry, quantity) + extra
    return {"item": item, "entry": entry, "name": item.public.get("name", item.name),
            "unit_label": item.public.get("unit_label") or catalog.SALE_UNITS.get(item.sale_unit, ""),
            "unit_price": money(unit), "options": snapshot_opts, "quantity": quantity,
            "line_total": money(unit * quantity), "notes": str(raw.get("notes") or "").strip()[:255]}


def price_cart(est, raw_lines, mode=None, delivery=None):
    if not raw_lines:
        raise DomainError("Votre panier est vide.")
    if len(raw_lines) > settings.current()["orders"]["max_lines"]:
        raise DomainError("Trop de lignes dans la commande.")
    lines = [price_line(est, r) for r in raw_lines]
    subtotal = money(sum((l["line_total"] for l in lines), Decimal("0")))
    rules = accounts.rules(est)
    service_fee = money(rules.get("service_fee") or 0)
    delivery_fee, quote = Decimal("0"), None
    if mode == "delivery" and delivery:
        from . import transit
        quote = transit.estimate(est, delivery)
        delivery_fee = money(quote["fee"])
    return {"lines": lines, "subtotal": subtotal, "service_fee": service_fee, "delivery_fee": delivery_fee,
            "total": money(subtotal + service_fee + delivery_fee), "quote": quote,
            "min_order": money(rules.get("min_order") or 0)}


# ------------------------------------------------------------------ réservations de quantité (README 2 §5.3)
def _ttl(est):
    rules = accounts.rules(est)
    return int(rules.get("reservation_ttl_min") or settings.current()["orders"]["reservation_ttl_min"])


def _hold(order, item, entry, quantity, ttl_min):
    Session.scalar(lock_row(select(Item).where(Item.id == item.id)))  # sérialise les réservations de l'article
    if entry is not None:
        Session.scalar(lock_row(select(DailyMenuEntry).where(DailyMenuEntry.id == entry.id)))
    left = catalog.remaining(item, entry)
    if left is None:
        return None
    if quantity > left:
        raise Conflict(f"« {item.public.get('name', item.name)} » : quantité insuffisante (reste {left.normalize()}).")
    h = QuantityHold(item_id=item.id, menu_entry_id=entry.id if entry else None, order_id=order.id,
                     quantity=quantity, expires_at=utcnow() + timedelta(minutes=ttl_min))
    Session.add(h)
    return h


def release_holds(order):
    for h in Session.scalars(select(QuantityHold).where(QuantityHold.order_id == order.id,
                                                        QuantityHold.status == "held")):
        h.status = "released"


def _commit_quantities(order, lines):
    """Engage les quantités à la confirmation (réservation encore valide, sinon nouvelle vérification)."""
    holds = {(h.item_id, h.menu_entry_id): h for h in Session.scalars(
        select(QuantityHold).where(QuantityHold.order_id == order.id, QuantityHold.status == "held"))}
    for line in lines:
        if line.status not in ("pending", "confirmed", "added") or not line.item_id:
            continue
        item = Session.scalar(lock_row(select(Item).where(Item.id == line.item_id)))
        entry = Session.scalar(lock_row(select(DailyMenuEntry).where(DailyMenuEntry.id == line.menu_entry_id))) \
            if line.menu_entry_id else None
        h = holds.pop((line.item_id, line.menu_entry_id), None)
        valid_hold = h is not None and h.expires_at > utcnow()
        if h is not None:
            h.status = "committed" if valid_hold else "released"
        if entry is not None and entry.quantity_limit is not None:
            left = entry.quantity_limit - entry.sold - (Decimal("0") if valid_hold else catalog.held_quantity(item.id, entry.id))
            if not valid_hold and line.quantity > left:
                raise Conflict(f"« {line.name} » n'est plus disponible en quantité suffisante.")
            entry.sold += line.quantity
            if entry.sold >= entry.quantity_limit:
                entry.sold_out = True
        elif entry is None and item.quantity_available is not None:
            if not valid_hold and line.quantity > catalog.remaining(item):
                raise Conflict(f"« {line.name} » n'est plus disponible en quantité suffisante.")
            item.quantity_available -= line.quantity
            if item.quantity_available <= 0:
                item.quantity_available = Decimal("0")
                item.availability = "sold_out"
                emit("availability.changed", item.id, establishment_id=item.establishment_id, item_id=item.id,
                     availability="sold_out", cause="order")
    for h in holds.values():
        h.status = "released"


def expire_holds():
    n = 0
    for h in Session.scalars(select(QuantityHold).where(QuantityHold.status == "held",
                                                        QuantityHold.expires_at <= utcnow())):
        h.status = "released"
        n += 1
    return n


# ------------------------------------------------------------------ création (README 2 §8.1)
def create(est, customer, data, idempotency_key, group=None):
    """Crée la commande. ``data`` : mode, table, lines, payment_mode, method, contact, delivery, quoted_fee.
    Avec ``group`` (panier validé, services/checkout.py) : paiement unique et livraison portés par le panier."""
    if not idempotency_key or len(idempotency_key) > 80:
        raise DomainError("Requête invalide, rechargez la page.")
    existing = Session.scalar(select(Order).where(Order.idempotency_key == idempotency_key))
    if existing:
        if existing.establishment_id != est.id:
            raise Conflict("Requête déjà utilisée.")
        return existing, None, False
    est = Session.scalar(lock_row(select(Establishment).where(Establishment.id == est.id)))
    ok, why = accounts.can_order(est)
    if not ok:
        raise DomainError(f"Commandes indisponibles : {why}.")
    mode = data.get("mode")
    if mode not in MODES or not getattr(est, mode):
        raise DomainError("Mode de réception non proposé par l'établissement.")
    rules = accounts.rules(est)
    payment_mode = "online" if group is not None else data.get("payment_mode")
    if group is None and (payment_mode not in rules["payment_modes"] or payment_mode not in PAYMENT_FOR_MODE[mode]):
        raise DomainError("Mode de paiement non disponible pour ce mode de réception.")
    name = (data.get("customer_name") or (customer.display_name if customer else "")).strip()[:120]
    phone = clean_phone(data.get("customer_phone") or (customer.phone if customer else ""), required=True)
    email = data.get("customer_email") or (customer.email if customer else "")
    email = clean_email(email) if email else ""
    if len(name) < 2:
        raise DomainError("Indiquez votre nom.")
    delivery = None
    if mode == "delivery" and group is not None:
        if not est.delivery:
            raise DomainError(f"{est.name} ne propose pas la livraison.")
        delivery = group.delivery_address
    elif mode == "delivery":
        from . import transit
        delivery = transit.check_destination(est, data.get("delivery") or {})
    table = (data.get("table_label") or "").strip()[:30]
    if mode == "dine_in" and not table:
        raise DomainError("Indiquez votre table (ou votre nom pour le service).")
    priced = price_cart(est, data.get("lines") or [], mode, None if group is not None else delivery)
    if priced["subtotal"] < priced["min_order"]:
        raise DomainError(f"Montant minimum de commande : {priced['min_order']} FCFA.")
    quoted = data.get("quoted_fee")
    if mode == "delivery" and quoted not in (None, "") and money(quoted) != priced["delivery_fee"]:
        raise Conflict(f"Les frais de livraison ont changé ({priced['delivery_fee']} FCFA) : vérifiez le total.")
    raw_token = token(24)
    order = Order(number=next_number("YF"), establishment_id=est.id, group_id=getattr(group, "id", None),
                  customer_user_id=getattr(customer, "id", None),
                  customer_name=name, customer_phone=phone, customer_email=email, tracking_hash=sha256(raw_token),
                  mode=mode, table_label=table, subtotal=priced["subtotal"], service_fee=priced["service_fee"],
                  delivery_fee=priced["delivery_fee"], total=priced["total"], payment_mode=payment_mode,
                  delivery_address=delivery or {}, notes=(data.get("notes") or "").strip()[:500],
                  idempotency_key=idempotency_key, correlation_id=correlation_id() or token(8),
                  promised_at=utcnow() + timedelta(minutes=int(rules.get("prep_minutes") or 20)))
    Session.add(order)
    Session.flush()
    ttl = _ttl(est)
    for pos, l in enumerate(priced["lines"]):
        Session.add(OrderLine(order_id=order.id, item_id=l["item"].id, menu_entry_id=l["entry"].id if l["entry"] else None,
                              name=l["name"], unit_label=l["unit_label"], unit_price=l["unit_price"],
                              options=l["options"], quantity=l["quantity"], line_total=l["line_total"],
                              notes=l["notes"], position=pos))
        _hold(order, l["item"], l["entry"], l["quantity"], ttl)
    Session.add(OrderEvent(order_id=order.id, from_status="", to_status="created", actor_type="customer",
                           actor_id=order.customer_user_id, correlation_id=order.correlation_id))
    emit("order.created", order.id, order_id=order.id, number=order.number, establishment_id=est.id, mode=mode,
         total=order.total)
    _move(order, "received", "system", reason="Commande enregistrée")
    order.received_at = utcnow()
    if payment_mode == "online" and group is None:
        from . import payments
        payments.create_order_payment(order, data.get("method"))
    elif group is not None:
        order.payment_status = group.payment_status
    from .stats import bump
    bump(est.id, "order_created")
    _staff_notify(order, ("orders.check",), f"Nouvelle commande {order.number}",
                  f"{MODES[mode]} · {order.total} FCFA")
    Session.flush()
    Session.expire(order, ["lines"])
    return order, raw_token, True


# ------------------------------------------------------------------ caisse (README 1 §7.2, README 2 §8.2)
def start_check(user, est, order_id):
    order = for_staff(user, est, order_id, "orders.check")
    if order.status != "received":
        raise Conflict("Commande déjà prise en charge en caisse.")
    _move(order, "availability_check", "staff", user.id, "caisse")
    order.check_started_at = utcnow()
    return order


def confirm(user, est, order_id, unavailable_line_ids=()):
    """Confirmation explicite des disponibilités. Une ligne indisponible impose une proposition ou un refus."""
    order = for_staff(user, est, order_id, "orders.check")
    if order.status == "received":
        _move(order, "availability_check", "staff", user.id, "caisse")
        order.check_started_at = utcnow()
    if order.status != "availability_check":
        raise Conflict("La commande n'est pas en vérification.")
    if unavailable_line_ids:
        raise DomainError("Des articles sont indisponibles : proposez une modification au client ou refusez.")
    active = [l for l in order.lines if l.status in ("pending", "confirmed", "added")]
    _commit_quantities(order, active)
    for l in active:
        l.status = "confirmed"
    _move(order, "confirmed", "staff", user.id, "caisse", "Disponibilités confirmées")
    order.confirmed_by_id, order.confirmed_at, order.confirmed_version = user.id, utcnow(), order.version
    _after_confirm(order)
    return order


def _after_confirm(order):
    notify_customer(order, f"Commande {order.number} confirmée",
                    "L'établissement a confirmé les disponibilités." +
                    (" Réglez maintenant par paiement mobile pour lancer la préparation."
                     if order.payment_mode == "online" and order.payment_status != "paid" else ""))
    _staff_notify(order, ("kitchen.prepare",), f"À préparer : {order.number}", f"{len(order.lines)} ligne(s)")


def reject(user, est, order_id, reason):
    order = for_staff(user, est, order_id, "orders.check")
    if len((reason or "").strip()) < 3:
        raise DomainError("Motif du refus obligatoire.")
    if order.status not in ("received", "availability_check", "awaiting_customer_confirmation"):
        raise Conflict("La commande ne peut plus être refusée : annulez-la avec un motif.")
    _close_proposals(order, "expired")
    _move(order, "rejected", "staff", user.id, "caisse", reason)
    order.reject_reason = reason.strip()[:255]
    release_holds(order)
    _refund_if_paid(order, user, "Commande refusée")
    notify_customer(order, f"Commande {order.number} refusée", reason.strip()[:200])
    return order


def _close_proposals(order, status):
    for p in Session.scalars(select(OrderProposal).where(OrderProposal.order_id == order.id,
                                                         OrderProposal.status == "pending")):
        p.status, p.responded_at = status, utcnow()


def propose(user, est, order_id, form):
    """Proposition de correction : retrait de lignes, quantité réduite, remplacement (README 1 §7.2)."""
    order = for_staff(user, est, order_id, "orders.check")
    if order.status == "received":
        _move(order, "availability_check", "staff", user.id, "caisse")
        order.check_started_at = utcnow()
    if order.status != "availability_check":
        raise Conflict("La commande n'est pas en vérification.")
    changes, new_total = [], order.subtotal
    for line in order.lines:
        if line.status not in ("pending", "confirmed"):
            continue
        action = form.get(f"action_{line.id}") or "keep"
        if action == "keep":
            continue
        if action == "remove":
            changes.append({"line_id": line.id, "action": "remove", "name": line.name})
            new_total -= line.line_total
        elif action == "quantity":
            q = qty(form.get(f"qty_{line.id}"), "Nouvelle quantité")
            if q <= 0 or q >= line.quantity:
                raise DomainError(f"« {line.name} » : la nouvelle quantité doit être inférieure.")
            changes.append({"line_id": line.id, "action": "quantity", "name": line.name, "quantity": str(q)})
            new_total -= money(line.unit_price * (line.quantity - q))
        elif action == "replace":
            repl = price_line(est, {"item_id": form.get(f"replace_{line.id}"), "quantity": str(line.quantity),
                                    "options": []})
            changes.append({"line_id": line.id, "action": "replace", "name": line.name,
                            "replacement": {"item_id": repl["item"].id, "name": repl["name"],
                                            "unit_price": str(repl["unit_price"]), "quantity": str(repl["quantity"]),
                                            "line_total": str(repl["line_total"]), "unit_label": repl["unit_label"]}})
            new_total += repl["line_total"] - line.line_total
        else:
            raise DomainError("Action invalide.")
    if not changes:
        raise DomainError("Aucune modification indiquée.")
    remaining = [l for l in order.lines if l.status in ("pending", "confirmed")
                 and not any(c["line_id"] == l.id and c["action"] == "remove" for c in changes)]
    if not remaining and not any(c["action"] == "replace" for c in changes):
        raise DomainError("La commande serait vide : refusez-la plutôt.")
    ttl = int(accounts.rules(est).get("proposal_ttl_min") or settings.current()["orders"]["proposal_ttl_min"])
    _close_proposals(order, "expired")
    prop = OrderProposal(order_id=order.id, changes=changes, previous_total=order.total,
                         new_total=money(new_total + order.service_fee + order.delivery_fee),
                         message=(form.get("message") or "").strip()[:500], created_by_id=user.id,
                         expires_at=utcnow() + timedelta(minutes=ttl))
    Session.add(prop)
    _move(order, "awaiting_customer_confirmation", "staff", user.id, "caisse", "Modification proposée au client")
    notify_customer(order, f"Commande {order.number} : modification proposée",
                    "Certains articles ne sont pas disponibles. Acceptez ou refusez la proposition.")
    Session.flush()
    return prop


def pending_proposal(order):
    return Session.scalar(select(OrderProposal).where(OrderProposal.order_id == order.id,
                                                      OrderProposal.status == "pending"))


def respond(order, accept, customer_id=None):
    """Réponse du client : seule une acceptation modifie le contenu ou le montant."""
    order = lock(order.id)
    prop = pending_proposal(order)
    if order.status != "awaiting_customer_confirmation" or not prop:
        raise Conflict("Aucune proposition en attente.")
    if prop.expires_at <= utcnow():
        raise Conflict("La proposition a expiré.")
    prop.responded_at = utcnow()
    if not accept:
        prop.status = "declined"
        _move(order, "cancelled", "customer", customer_id, reason="Proposition refusée par le client")
        order.cancel_reason = "Proposition refusée par le client"
        release_holds(order)
        _refund_if_paid(order, None, "Proposition refusée")
        _staff_notify(order, ("orders.check",), f"{order.number} : proposition refusée")
        return order
    est = order.establishment
    lines = {l.id: l for l in order.lines}
    pos = max((l.position for l in order.lines), default=0)
    for c in prop.changes:
        line = lines.get(c["line_id"])
        if not line:
            continue
        if c["action"] == "remove":
            line.status = "removed"
        elif c["action"] == "quantity":
            line.quantity = Decimal(c["quantity"])
            line.line_total = money(line.unit_price * line.quantity)
        elif c["action"] == "replace":
            line.status = "removed"
            r = c["replacement"]
            item = Session.get(Item, r["item_id"])
            ok, why = catalog.orderable(item)
            if not ok:
                prop.status = "expired"
                _move(order, "availability_check", "system", reason="Remplacement devenu indisponible")
                raise Conflict(f"Le remplacement « {r['name']} » n'est plus disponible : la caisse va revenir vers vous.")
            pos += 1
            Session.add(OrderLine(order_id=order.id, item_id=item.id, name=r["name"], unit_label=r["unit_label"],
                                  unit_price=Decimal(r["unit_price"]), quantity=Decimal(r["quantity"]),
                                  line_total=Decimal(r["line_total"]), status="added", position=pos))
    Session.flush()
    Session.expire(order, ["lines"])
    active = [l for l in order.lines if l.status in ("pending", "confirmed", "added")]
    for h in Session.scalars(select(QuantityHold).where(QuantityHold.order_id == order.id,
                                                        QuantityHold.status == "held")):
        if not any(l.item_id == h.item_id and l.menu_entry_id == h.menu_entry_id for l in active):
            h.status = "released"
    order.subtotal = money(sum((l.line_total for l in active), Decimal("0")))
    order.total = money(order.subtotal + order.service_fee + order.delivery_fee - order.discount)
    order.version += 1
    prop.status = "accepted"
    _commit_quantities(order, active)
    for l in active:
        l.status = "confirmed"
    _move(order, "confirmed", "customer", customer_id, reason="Proposition acceptée par le client")
    order.confirmed_by_id, order.confirmed_at, order.confirmed_version = prop.created_by_id, utcnow(), order.version
    from . import payments
    payments.adjust_pending_online(order)
    _after_confirm(order)
    _ = est
    return order


def expire_proposals():
    n = 0
    for prop in Session.scalars(select(OrderProposal).where(OrderProposal.status == "pending",
                                                            OrderProposal.expires_at <= utcnow())):
        order = lock(prop.order_id)
        prop.status, prop.responded_at = "expired", utcnow()
        if order.status == "awaiting_customer_confirmation":
            _move(order, "cancelled", "system", reason="Proposition sans réponse du client")
            order.cancel_reason = "Proposition sans réponse du client"
            release_holds(order)
            _refund_if_paid(order, None, "Proposition expirée")
            notify_customer(order, f"Commande {order.number} annulée", "Proposition restée sans réponse.")
        n += 1
    return n


# ------------------------------------------------------------------ cuisine (README 1 §7.3, README 2 §8.3–8.4)
def start_preparation(user, est, order_id):
    order = for_staff(user, est, order_id, "kitchen.prepare")
    if order.status != "confirmed":
        raise Conflict("Seule une commande confirmée se prépare.")
    if order.payment_mode == "online" and order.payment_status != "paid":
        raise Conflict("Paiement mobile non confirmé : la préparation attend le règlement.")
    _move(order, "in_preparation", "staff", user.id, "cuisine")
    order.cook_id, order.prep_started_at = user.id, utcnow()
    notify_customer(order, f"Commande {order.number} en préparation")
    return order


def toggle_line(user, est, order_id, line_id):
    order = for_staff(user, est, order_id, "kitchen.prepare")
    if order.status != "in_preparation":
        raise Conflict("La commande n'est pas en préparation.")
    line = next((l for l in order.lines if l.id == line_id and l.status == "confirmed"), None)
    if not line:
        raise NotFound("Ligne introuvable.")
    line.prepared = not line.prepared
    return order


def complete_preparation(user, est, order_id):
    order = for_staff(user, est, order_id, "kitchen.prepare")
    if order.status != "in_preparation":
        raise Conflict("La commande n'est pas en préparation.")
    active = [l for l in order.lines if l.status == "confirmed"]
    pending = [l.name for l in active if not l.prepared]
    if pending and len(active) > 1 and any(l.prepared for l in active):
        raise DomainError("Lignes non terminées : " + ", ".join(pending[:5]) + ".")
    for l in active:
        l.prepared = True
    _move(order, "preparation_completed", "staff", user.id, "cuisine", "Préparation validée")
    order.prep_completed_at = utcnow()
    if accounts.rules(est).get("auto_decrement"):
        from . import inventory
        inventory.consume_for_order(order, user)
    _route_after_preparation(order)
    return order


def _route_after_preparation(order):
    if order.mode == "dine_in":
        _move(order, "awaiting_service", "system", reason="Envoyée au service")
        _staff_notify(order, ("service.serve",), f"À servir : {order.number}", f"Table {order.table_label}")
    elif order.mode == "pickup":
        _move(order, "ready_for_pickup", "system", reason="Prête au retrait")
        notify_customer(order, f"Commande {order.number} prête", "Vous pouvez venir la retirer.")
        _staff_notify(order, ("pickup.handoff",), f"Prête au retrait : {order.number}")
    else:
        from . import transit
        _move(order, "handoff_to_transit", "system", reason="Livraison en cours de traitement (Y-Transit)")
        mission = transit.request_for(order)
        if mission is None:
            notify_customer(order, f"{order.establishment.name} : votre plat est prêt",
                            "La livraison partira dès que les autres restaurants de votre panier auront terminé.")
        _staff_notify(order, ("transit.supervise",), f"Livraison demandée : {order.number}")


# ------------------------------------------------------------------ remises (README 1 §7.4)
def serve(user, est, order_id):
    order = for_staff(user, est, order_id, "service.serve")
    if order.status != "awaiting_service":
        raise Conflict("La commande n'est pas à servir.")
    Session.add(Handoff(order_id=order.id, kind="service", staff_user_id=user.id, details={"table": order.table_label}))
    _move(order, "served", "staff", user.id, "service", f"Remise à la table {order.table_label}")
    _complete(order)
    return order


def hand_pickup(user, est, order_id):
    order = for_staff(user, est, order_id, "pickup.handoff")
    if order.status != "ready_for_pickup":
        raise Conflict("La commande n'est pas prête au retrait.")
    if order.payment_status != "paid":
        raise Conflict("Commande non réglée : encaissez avant la remise.")
    Session.add(Handoff(order_id=order.id, kind="pickup", staff_user_id=user.id))
    _move(order, "collected", "staff", user.id, "retrait", "Remise au client")
    _complete(order)
    return order


def record_transit_handoff(user, est, order_id, note=""):
    """L'employé consigne la remise au livreur. La collecte n'est acquise qu'à la confirmation Y-Transit."""
    order = for_staff(user, est, order_id, "transit.supervise", "pickup.handoff")
    if order.mode != "delivery" or order.status not in ("handoff_to_transit", "delivering"):
        raise Conflict("Aucune livraison en attente de remise.")
    if Session.scalar(select(Handoff.id).where(Handoff.order_id == order.id, Handoff.kind == "transit")):
        raise Conflict("Remise déjà enregistrée.")
    mission = Session.scalar(select(TransitMission).where(TransitMission.order_id == order.id))
    Session.add(Handoff(order_id=order.id, kind="transit", staff_user_id=user.id,
                        details={"mission": mission.external_id if mission else "", "courier": (mission.courier or {})
                                 .get("display_name", "") if mission else "", "note": (note or "")[:200]}))
    audit(user, "order.handed_to_courier", "order", order.id)
    return order


def _complete(order):
    """Vente constatée à la remise effective (servie, retirée, livrée confirmée)."""
    order.completed_at = utcnow()
    if not order.sale_recorded:
        order.sale_recorded = True
        emit("order.completed", order.id, number=order.number, goods=order.subtotal - order.discount,
             delivery_fee=order.delivery_fee, service_fee=order.service_fee,
             dims={"scope_id": order.establishment_id, "party_id": order.customer_user_id or "",
                   "item_id": order.id, "category": order.mode})
    if order.group_id:
        from . import settlement
        settlement.on_completed(order)
    from .stats import bump
    bump(order.establishment_id, "order_completed")
    notify_customer(order, f"Commande {order.number} : {LABELS[order.status].lower()}",
                    "Merci ! Vous pouvez évaluer l'établissement depuis le suivi de commande.")


# ------------------------------------------------------------------ annulations et incidents (README 2 §13)
def cancel_by_customer(order, reason, customer_id=None):
    order = lock(order.id)
    # Annulation libre tant que la caisse n'a pas validé la commande ; ensuite le plat est engagé.
    if order.status not in ("created", "received", "availability_check", "awaiting_customer_confirmation"):
        raise Conflict("La caisse a déjà validé votre commande : elle ne peut plus être annulée.")
    if len((reason or "").strip()) < 3:
        raise DomainError("Indiquez un motif.")
    _close_proposals(order, "declined")
    _move(order, "cancelled", "customer", customer_id, reason=reason)
    order.cancel_reason = reason.strip()[:255]
    release_holds(order)
    _restock_if_committed(order)
    _refund_if_paid(order, None, "Annulation par le client avant préparation")
    _staff_notify(order, ("orders.check", "kitchen.prepare"), f"Annulée par le client : {order.number}", reason)
    return order


def cancel_by_staff(user, est, order_id, reason):
    order = for_staff(user, est, order_id, "orders.cancel")
    if order.status in FINAL:
        raise Conflict("Commande déjà clôturée.")
    if len((reason or "").strip()) < 5:
        raise DomainError("Motif d'annulation obligatoire.")
    if order.mode == "delivery" and order.status in ("handoff_to_transit", "delivering", "incident"):
        from . import transit
        transit.cancel_for(order, reason)
    started = order.status not in BEFORE_PREPARATION
    _close_proposals(order, "expired")
    _move(order, "cancelled", "staff", user.id, "gestion", reason)
    order.cancel_reason = reason.strip()[:255]
    release_holds(order)
    if not started:
        _restock_if_committed(order)
    notify_customer(order, f"Commande {order.number} annulée", reason.strip()[:200])
    if order.group_id:
        _refund_if_paid(order, user, reason.strip()[:200])
    elif order.payment_status in ("paid", "partially_refunded"):
        _staff_notify(order, ("payments.refund",), f"Remboursement à traiter : {order.number}", reason)
    audit(user, "order.cancelled", "order", order.id, reason=reason)
    return order


def _restock_if_committed(order):
    """Annulation avant préparation : les quantités engagées redeviennent disponibles."""
    if not order.confirmed_at:
        return
    for line in order.lines:
        if line.status != "confirmed" or not line.item_id:
            continue
        if line.menu_entry_id:
            entry = Session.scalar(lock_row(select(DailyMenuEntry).where(DailyMenuEntry.id == line.menu_entry_id)))
            if entry and entry.quantity_limit is not None:
                entry.sold = max(Decimal("0"), entry.sold - line.quantity)
                entry.sold_out = entry.sold >= entry.quantity_limit
        else:
            item = Session.scalar(lock_row(select(Item).where(Item.id == line.item_id)))
            if item and item.quantity_available is not None:
                item.quantity_available += line.quantity
                if item.availability == "sold_out" and item.quantity_available > 0:
                    item.availability = "limited"


def _refund_if_paid(order, actor, reason):
    if order.group_id:
        # Panier payé en une fois à la plateforme : remboursement automatique de la part de ce restaurant.
        from . import checkout, transit
        checkout.refund_order(order, reason, actor)
        if order.mode == "delivery":
            transit.regroup(order.group_id)
        return
    if order.payment_status not in ("paid", "partially_refunded"):
        from . import payments
        payments.cancel_pending_for_order(order)
        return
    _staff_notify(order, ("payments.refund",), f"Remboursement à traiter : {order.number}", reason)


def declare_incident(user, est, order_id, reason):
    order = for_staff(user, est, order_id, "orders.cancel", "orders.check", "kitchen.prepare", "transit.supervise")
    if order.status in FINAL or order.status == "incident":
        raise Conflict("Incident impossible dans cet état.")
    if len((reason or "").strip()) < 5:
        raise DomainError("Décrivez l'incident.")
    order.status_before_incident = order.status
    _move(order, "incident", "staff", user.id, "", reason)
    order.incident_reason = reason.strip()[:255]
    _staff_notify(order, ("orders.cancel",), f"Incident : {order.number}", reason)
    return order


def resolve_incident(user, est, order_id, action, note):
    order = for_staff(user, est, order_id, "orders.cancel")
    if order.status != "incident":
        raise Conflict("Aucun incident ouvert.")
    if len((note or "").strip()) < 5:
        raise DomainError("Décrivez la résolution.")
    if action == "resume":
        target = order.status_before_incident or "received"
        if target == "incident" or target in FINAL:
            target = "received"
        _move(order, target, "staff", user.id, "gestion", f"Incident résolu : {note}")
    elif action == "cancel":
        return_order = cancel_by_staff(user, est, order.id, f"Incident : {note}")
        return return_order
    else:
        raise DomainError("Action invalide.")
    order.incident_reason = ""
    audit(user, "order.incident_resolved", "order", order.id, reason=note)
    return order


# ------------------------------------------------------------------ Y-Transit → commande (README 4 §6)
def apply_transit_status(order, status, detail=""):
    """Met à jour la commande à partir d'un état Y-Transit authentifié. Jamais « livrée » sans Y-Transit."""
    order = lock(order.id)
    if order.status in FINAL:
        return order
    if status in ("picked_up", "in_transit", "at_destination") and order.status == "handoff_to_transit":
        _move(order, "delivering", "transit", reason=f"Y-Transit : {status}")
        notify_customer(order, f"Commande {order.number} en livraison")
    elif status == "delivered":
        if order.status == "incident":
            order.status_before_incident = ""
        _move(order, "delivered", "transit", reason="Livraison confirmée par Y-Transit")
        if order.payment_mode == "on_delivery" and order.payment_status != "paid":
            from . import payments
            payments.record_cod(order)
        _complete(order)
    elif status in ("delivery_failed", "cancelled", "incident") and order.status != "incident":
        order.status_before_incident = order.status
        _move(order, "incident", "transit", reason=f"Y-Transit : {status} {detail}"[:255])
        order.incident_reason = f"Livraison : {status} {detail}"[:255]
        _staff_notify(order, ("transit.supervise", "orders.cancel"), f"Incident de livraison : {order.number}",
                      detail or status)
    return order


# ------------------------------------------------------------------ requêtes
def queue(est, statuses, limit=100):
    return Session.scalars(select(Order).where(Order.establishment_id == est.id, Order.status.in_(statuses))
                           .order_by(Order.created_at).limit(limit)).all()


def search(est, status=None, q="", limit=200):
    query = select(Order).where(Order.establishment_id == est.id)
    if status:
        query = query.where(Order.status == status)
    if q:
        like = f"%{q.strip()[:40]}%"
        query = query.where(Order.number.like(like) | Order.customer_name.ilike(like) | Order.table_label.ilike(like))
    return Session.scalars(query.order_by(Order.created_at.desc()).limit(limit)).all()


def events(order):
    return Session.scalars(select(OrderEvent).where(OrderEvent.order_id == order.id)
                           .order_by(OrderEvent.created_at, OrderEvent.id)).all()


def handoffs(order):
    return Session.scalars(select(Handoff).where(Handoff.order_id == order.id).order_by(Handoff.created_at)).all()


def customer_orders(user, limit=50):
    return Session.scalars(select(Order).where(Order.customer_user_id == user.id)
                           .order_by(Order.created_at.desc()).limit(limit)).all()


def payments_of(order):
    return Session.scalars(select(Payment).where(Payment.purpose == "order", Payment.purpose_id == order.id)
                           .order_by(Payment.created_at)).all()


def counts(est):
    return dict(Session.execute(select(Order.status, func.count()).where(Order.establishment_id == est.id,
                                                                         Order.status.notin_(FINAL))
                                .group_by(Order.status)).all())


def option_name(option_id):
    o = Session.get(Option, option_id or "")
    return o.name if o else ""


__all__ = ["Forbidden"]
