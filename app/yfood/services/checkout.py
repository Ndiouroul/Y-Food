"""Panier et paiement unique (catalogue de tous les restaurants → une commande par restaurant).

1. ``quote`` : le client voit le détail avant de payer — plats par restaurant, frais de service, livraison
   (tarif Y-Transit de la tournée complète : un arrêt par restaurant). Le devis est signé (15 minutes) : le prix
   annoncé est celui payé.
2. ``place`` : crée le panier (``Checkout``), une commande par restaurant, et UNE demande de paiement
   (plats + livraison + frais de service) auprès de la passerelle centralisée (services/paygate.py).
3. ``confirm_payment`` (notification du fournisseur) : le panier est payé ; chaque commande arrive en caisse.

Le client peut annuler une commande tant que la caisse ne l'a pas validée (services/orders.cancel_by_customer).
"""
import hashlib
import hmac
import json
import time
from collections import OrderedDict
from decimal import Decimal

from flask import current_app
from sqlalchemy import select

from ..db import Session, lock_row
from ..models import Checkout, DailyMenuEntry, Establishment, Item, Order, Payment, Refund
from ..utils import Conflict, DomainError, NotFound, clean_email, clean_phone, money, sha256, token, utcnow
from . import accounts, orders, paygate
from .common import audit, emit, next_number, notify

QUOTE_TTL = 900
MODES = {"delivery": "Livraison", "pickup": "À emporter", "dine_in": "Sur place"}


# ------------------------------------------------------------------ regroupement du panier
def _split(lines):
    """Regroupe les lignes du panier par restaurant (ordre d'ajout conservé)."""
    if not isinstance(lines, list) or not lines:
        raise DomainError("Votre panier est vide.")
    groups = OrderedDict()
    for raw in lines[:80]:
        if not isinstance(raw, dict):
            raise DomainError("Ligne de panier invalide.")
        est_id = None
        if raw.get("entry_id"):
            entry = Session.get(DailyMenuEntry, str(raw["entry_id"]))
            item = Session.get(Item, entry.item_id) if entry else None
        else:
            item = Session.get(Item, str(raw.get("item_id") or ""))
        est_id = item.establishment_id if item else None
        if not est_id:
            raise NotFound("Un plat du panier n'existe plus.")
        groups.setdefault(est_id, []).append(raw)
    out = []
    for est_id, est_lines in groups.items():
        est = Session.get(Establishment, est_id)
        if not est or est.status != "published":
            raise DomainError("Un restaurant du panier n'est plus disponible.")
        out.append((est, est_lines))
    return out


def _canon(v):
    """Forme stable pour la signature : le navigateur réécrit 20.0 en 20 (JSON) ; un nombre garde donc la même
    écriture qu'il soit entier ou décimal."""
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float, Decimal)):
        return format(float(v), ".12g")
    if isinstance(v, dict):
        return {str(k): _canon(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_canon(x) for x in v]
    return str(v)


def _sign(payload):
    raw = json.dumps(_canon(payload), sort_keys=True, default=str).encode()
    return hmac.new(current_app.config["SECRET_KEY"].encode(), raw, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ devis
def quote(data):
    mode = data.get("mode")
    if mode not in MODES:
        raise DomainError("Choisissez livraison, à emporter ou sur place.")
    parts = _split(data.get("lines"))
    if mode != "delivery" and len(parts) > 1:
        raise DomainError("À emporter ou sur place : un seul restaurant par commande. Choisissez la livraison pour "
                          "regrouper plusieurs restaurants.")
    restaurants, items_total, service_fee = [], Decimal("0"), Decimal("0")
    for est, est_lines in parts:
        ok, why = accounts.can_order(est)
        if not ok:
            raise DomainError(f"{est.name} : commandes indisponibles ({why}).")
        if not getattr(est, mode):
            raise DomainError(f"{est.name} ne propose pas : {MODES[mode].lower()}.")
        priced = orders.price_cart(est, est_lines)
        if priced["subtotal"] < priced["min_order"]:
            raise DomainError(f"{est.name} : minimum de commande {priced['min_order']} FCFA.")
        items_total += priced["subtotal"]
        service_fee += priced["service_fee"]
        restaurants.append({"establishment_id": est.id, "name": est.name, "subtotal": str(priced["subtotal"]),
                            "service_fee": str(priced["service_fee"]),
                            "lines": [{"name": l["name"], "quantity": str(l["quantity"]),
                                       "unit_price": str(l["unit_price"]), "total": str(l["line_total"])}
                                      for l in priced["lines"]]})
    delivery, route = None, {}
    delivery_fee = Decimal("0")
    if mode == "delivery":
        from . import transit
        delivery = transit.destination(data.get("delivery") or {})
        for est, _ in parts:
            if est.delivery_communes and delivery["commune_code"] and delivery["commune_code"] not in est.delivery_communes:
                raise DomainError(f"{est.name} ne livre pas dans cette commune.")
        route = transit.estimate_route([est for est, _ in parts], delivery)
        delivery_fee = money(route["fee"])
    total = money(items_total + service_fee + delivery_fee)
    body = {"mode": mode, "restaurants": restaurants, "items_total": str(money(items_total)),
            "service_fee": str(money(service_fee)), "delivery_fee": str(delivery_fee), "total": str(total),
            "delivery": delivery, "route": {k: route.get(k) for k in ("distance_km", "duration_min", "stops",
                                                                       "breakdown", "routing")} if route else {},
            "expires_at": int(time.time()) + QUOTE_TTL}
    body["signature"] = _sign({k: v for k, v in body.items() if k != "signature"})
    return body


def _check_quote(data, fresh):
    """Le client paie le prix qu'on lui a annoncé ; si la tournée a changé de prix entre-temps, il le revoit."""
    q = data.get("quote") or {}
    if not isinstance(q, dict) or not q.get("signature"):
        return
    sig = q.get("signature")
    unsigned = {k: v for k, v in q.items() if k != "signature"}
    if not hmac.compare_digest(_sign(unsigned), str(sig)):
        raise DomainError("Devis invalide : rechargez votre panier.")
    if int(q.get("expires_at") or 0) < time.time():
        return  # devis expiré : le prix recalculé ci-dessous fait foi s'il est identique
    if money(q.get("total")) != money(fresh["total"]):
        raise Conflict(f"Le total a changé ({fresh['total']} FCFA) : vérifiez votre panier.")


# ------------------------------------------------------------------ validation du panier
def place(customer, data, idempotency_key):
    """Crée le panier, ses commandes et la demande de paiement. Retourne (checkout, jeton de suivi, url de
    paiement). Idempotent : même clé → même panier."""
    if not idempotency_key or len(idempotency_key) > 80:
        raise DomainError("Requête invalide, rechargez la page.")
    existing = Session.scalar(select(Checkout).where(Checkout.idempotency_key == idempotency_key))
    if existing:
        pay = payment_of(existing)
        return existing, None, pay.checkout_url if pay else ""
    fresh = quote(data)
    _check_quote(data, fresh)
    contact = data.get("contact") or {}
    name = (contact.get("name") or (customer.display_name if customer else "")).strip()[:120]
    phone = clean_phone(contact.get("phone") or (customer.phone if customer else ""), required=True)
    email = contact.get("email") or (customer.email if customer else "")
    email = clean_email(email) if email else ""
    if len(name) < 2:
        raise DomainError("Indiquez votre nom.")
    raw_token = token(24)
    chk = Checkout(number=next_number("YC"), customer_user_id=getattr(customer, "id", None), customer_name=name,
                   customer_phone=phone, customer_email=email, tracking_hash=sha256(raw_token), mode=fresh["mode"],
                   delivery_address=fresh["delivery"] or {}, quote=fresh["route"],
                   items_total=money(fresh["items_total"]), service_fee=money(fresh["service_fee"]),
                   delivery_fee=money(fresh["delivery_fee"]), total=money(fresh["total"]),
                   payment_status="pending", idempotency_key=idempotency_key)
    Session.add(chk)
    Session.flush()
    for i, (est, est_lines) in enumerate(_split(data.get("lines"))):
        orders.create(est, customer, {"mode": fresh["mode"], "lines": est_lines, "customer_name": name,
                                      "customer_phone": phone, "customer_email": email,
                                      "table_label": data.get("table_label") or "", "notes": data.get("notes") or ""},
                      f"{idempotency_key}:{i}", group=chk)
    if customer and phone and not customer.phone:
        customer.phone = phone  # numéro demandé à la première commande (Google ne le fournit pas)
    pay = Payment(reference=next_number("PAY"), purpose="checkout", purpose_id=chk.id,
                  payer_user_id=chk.customer_user_id, method="platform", amount=chk.total,
                  provider=paygate.provider())
    Session.add(pay)
    Session.flush()
    try:
        pay.checkout_url, pay.provider_token = paygate.create_invoice(
            pay, f"Y-Food {chk.number}",
            [{"name": r["name"][:60], "quantity": 1, "unit_price": r["subtotal"], "total_price": r["subtotal"]}
             for r in fresh["restaurants"]])
    except paygate.PaymentUnavailable:
        raise DomainError("Le service de paiement est momentanément indisponible : réessayez dans un instant.")
    emit("checkout.placed", chk.id, number=chk.number, total=chk.total, restaurants=len(fresh["restaurants"]),
         mode=chk.mode)
    return chk, raw_token, pay.checkout_url


def payment_of(chk):
    return Session.scalar(select(Payment).where(Payment.purpose == "checkout", Payment.purpose_id == chk.id)
                          .order_by(Payment.created_at.desc()))


def by_tracking(number, raw_token):
    chk = Session.scalar(select(Checkout).where(Checkout.number == (number or "")))
    if not chk or not raw_token or not hmac.compare_digest(chk.tracking_hash, sha256(raw_token)):
        raise NotFound("Commande introuvable.")
    return chk


def of_customer(user, limit=30):
    return Session.scalars(select(Checkout).where(Checkout.customer_user_id == user.id)
                           .order_by(Checkout.created_at.desc()).limit(limit)).all()


# ------------------------------------------------------------------ confirmation du paiement
def confirm_payment(pay, provider_reference, source="webhook"):
    """Paiement confirmé par le fournisseur : panier payé, chaque commande arrive en caisse."""
    pay = Session.scalar(lock_row(select(Payment).where(Payment.id == pay.id)))
    if pay.status == "confirmed":
        return pay
    if pay.status != "pending":
        raise Conflict("Paiement non confirmable.")
    pay.status, pay.confirmation_source, pay.confirmed_at = "confirmed", source, utcnow()
    pay.provider_reference = (provider_reference or pay.provider_token or pay.reference)[:60]
    chk = Session.scalar(lock_row(select(Checkout).where(Checkout.id == pay.purpose_id)))
    chk.payment_status = "paid"
    emit("platform.checkout.paid", pay.id, reference=chk.number, amount=pay.amount,
         dims={"scope_id": "platform", "party_id": chk.customer_user_id or "", "item_id": chk.id,
               "category": "checkout"})
    for order in Session.scalars(select(Order).where(Order.group_id == chk.id)):
        order.amount_paid, order.payment_status = order.total, "paid"
        emit("order.payment.confirmed", pay.id, amount=order.total, method="platform", reference=pay.reference,
             dims={"scope_id": order.establishment_id, "party_id": order.customer_user_id or "",
                   "item_id": order.id, "category": "order"})
        if order.status not in ("cancelled", "rejected"):
            orders._staff_notify(order, ("orders.check",), f"Commande payée {order.number}",
                                 f"{orders.MODES[order.mode]} · {order.total} FCFA — à valider en caisse")
    if chk.customer_user_id:
        notify(chk.customer_user_id, "order", f"Paiement reçu ({chk.number})",
               f"{chk.total} FCFA. Les restaurants valident votre commande.", link=f"/commandes/{chk.number}")
    audit(None, "checkout.paid", "checkout", chk.id, after={"amount": str(pay.amount), "source": source})
    return pay


def fail_payment(pay, reason):
    pay = Session.scalar(lock_row(select(Payment).where(Payment.id == pay.id)))
    if pay.status != "pending":
        return pay
    pay.status, pay.note = "failed", reason[:255]
    chk = Session.get(Checkout, pay.purpose_id)
    chk.payment_status = "unpaid"
    for order in Session.scalars(select(Order).where(Order.group_id == chk.id)):
        if order.status not in orders.FINAL:
            orders.cancel_by_customer(order, "Paiement non abouti", order.customer_user_id)
    chk.status = "cancelled"
    return pay


def simulate(provider_token, outcome):
    """Page de simulation du front-end (PAYMENT_PROVIDER=simulated uniquement)."""
    if not paygate.is_simulated():
        raise NotFound("Simulation désactivée.")
    pay = Session.scalar(select(Payment).where(Payment.provider_token == (provider_token or "")))
    if not pay or pay.purpose not in ("checkout", "subscription"):
        raise NotFound("Paiement introuvable.")
    if pay.purpose == "subscription":
        return _subscription_paid(pay, f"SIM-{pay.reference}", "simulation", outcome == "success")
    if outcome == "success":
        return confirm_payment(pay, f"SIM-{pay.reference}", source="simulation")
    return fail_payment(pay, "Paiement refusé (simulation).")


def _subscription_paid(pay, reference, source, ok):
    """Package payé → activé (payments._confirm) ; échec → souscription annulée."""
    from ..models import Subscription
    from . import payments
    if ok:
        return payments._confirm(pay, source, provider_reference=reference)
    pay = Session.scalar(lock_row(select(Payment).where(Payment.id == pay.id)))
    if pay.status == "pending":
        pay.status, pay.note = "failed", "Paiement du package non abouti."
        sub = Session.get(Subscription, pay.purpose_id)
        if sub and sub.status == "pending_payment":
            sub.status = "cancelled"
    return pay


def paydunya_ipn(form):
    tok, status, amount = paygate.verify_paydunya_ipn(form)
    pay = Session.scalar(select(Payment).where(Payment.provider_token == tok, Payment.provider == "paydunya"))
    if not pay:
        raise NotFound("Paiement inconnu.")
    if pay.purpose == "subscription" and status in ("completed", "cancelled", "failed"):
        if status == "completed" and amount is not None and money(amount) != pay.amount:
            pay.note = f"Montant reçu {amount} ≠ attendu {pay.amount} : vérification manuelle."
            return pay
        return _subscription_paid(pay, tok, "webhook", status == "completed")
    if status == "completed":
        if amount is not None and money(amount) != pay.amount:
            pay.note = f"Montant reçu {amount} ≠ attendu {pay.amount} : vérification manuelle."
            return pay
        return confirm_payment(pay, tok)
    if status in ("cancelled", "failed"):
        return fail_payment(pay, f"PayDunya : {status}")
    return pay


# ------------------------------------------------------------------ remboursements
def refund_order(order, reason, actor=None):
    """Remboursement automatique de la part d'une commande refusée ou annulée (plats + frais de service de ce
    restaurant) ; quand toutes les commandes du panier sont annulées, la livraison est remboursée aussi.
    En simulation l'argent est réputé rendu ; avec PayDunya le remboursement est enregistré et exécuté par le
    worker des reversements (vers le numéro du client)."""
    if not order.group_id or order.payment_status not in ("paid", "partially_refunded"):
        return None
    chk = Session.scalar(lock_row(select(Checkout).where(Checkout.id == order.group_id)))
    pay = payment_of(chk)
    if pay is None or pay.status != "confirmed":
        return None
    amount = money(order.total - order.amount_refunded)
    refunds = []
    if amount > 0:
        refunds.append(_refund(pay, f"refund:{order.id}", amount, reason, actor))
        order.amount_refunded, order.payment_status = money(order.amount_refunded + amount), "refunded"
        emit("order.payment.refunded", order.id, amount=amount, method="platform",
             dims={"scope_id": order.establishment_id, "party_id": order.customer_user_id or "",
                   "item_id": order.id, "category": "refund"})
    siblings = Session.scalars(select(Order).where(Order.group_id == chk.id)).all()
    if chk.delivery_fee > 0 and all(o.status in ("cancelled", "rejected") for o in siblings):
        r = _refund(pay, f"refund:{chk.id}:delivery", chk.delivery_fee, "Livraison annulée", actor)
        if r is not None:
            refunds.append(r)
            from . import transit
            transit.cancel_group(chk.id, "Toutes les commandes du panier sont annulées")
    refunds = [r for r in refunds if r is not None]
    if not refunds:
        return None
    total = money(sum((r.amount for r in refunds), Decimal("0")))
    chk.payment_status = "refunded" if pay.refunded_amount >= pay.amount else "partially_refunded"
    if all(o.status in ("cancelled", "rejected") for o in siblings):
        chk.status = "cancelled"
    if chk.customer_user_id:
        notify(chk.customer_user_id, "order", f"Remboursement {order.number}", f"{total} FCFA — {reason}",
               link=f"/commandes/{chk.number}")
    return refunds


def _refund(pay, key, amount, reason, actor):
    if Session.scalar(select(Refund.id).where(Refund.key == key)):
        return None
    amount = min(money(amount), money(pay.amount - pay.refunded_amount))
    if amount <= 0:
        return None
    r = Refund(payment_id=pay.id, key=key, amount=amount, reason=(reason or "")[:255],
               actor_id=getattr(actor, "id", None))
    Session.add(r)
    pay.refunded_amount = money(pay.refunded_amount + amount)
    Session.flush()
    if paygate.is_simulated():
        emit("platform.refund", r.id, reference=key, amount=amount,
             dims={"scope_id": "platform", "party_id": pay.payer_user_id or "", "item_id": pay.purpose_id,
                   "category": "refund"})
    else:
        from . import settlement
        settlement.queue_refund(pay, r)
    return r
