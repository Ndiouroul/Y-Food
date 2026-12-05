"""Paiements, encaissements et remboursements (README 2 §11, README 4 §11).

- une confirmation de paiement n'est jamais déduite d'une redirection navigateur : seuls un webhook signé
  (HMAC) de l'opérateur ou une personne habilitée (référence de transaction) confirment un paiement mobile ;
- montants distincts : produits, frais de service, frais de livraison Y-Transit, remboursements ;
- événements idempotents (référence opérateur unique, clés de remboursement), rapprochables par référence ;
- paiement à la livraison : collecté par Y-Transit (créance), reversé ensuite à l'établissement.
"""
import hashlib
import hmac
import json
from decimal import Decimal

from flask import current_app
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..db import Session, lock_row
from ..models import BusinessAccount, Order, Payment, Refund, Subscription, TransitMission
from ..utils import Conflict, DomainError, Forbidden, NotFound, money, new_id, utcnow
from . import access
from .common import audit, emit, next_number, notify

METHODS = {"wave": "Wave", "orange_money": "Orange Money", "cash": "Espèces", "card": "Carte bancaire",
           "gpu_wallet": "Rémunération GPU", "cod": "Paiement à la livraison (Y-Transit)", "bank": "Virement"}
MOBILE = ("wave", "orange_money")
COUNTER = ("cash", "card", "wave", "orange_money")
STATUS = {"pending": "En attente", "confirmed": "Confirmé", "failed": "Échoué", "cancelled": "Annulé",
          "refunded": "Remboursé", "partially_refunded": "Partiellement remboursé"}


def _dims(order, category="order"):
    return {"scope_id": order.establishment_id, "party_id": order.customer_user_id or "", "item_id": order.id,
            "category": category}


def due(order):
    return money(order.total - order.amount_paid + order.amount_refunded) if order.amount_paid else order.total


# ------------------------------------------------------------------ commandes
def create_order_payment(order, method):
    if method not in MOBILE:
        raise DomainError("Choisissez Wave ou Orange Money.")
    est = order.establishment
    if (method == "wave" and not est.wave_number) or (method == "orange_money" and not est.orange_money_number):
        raise DomainError("Ce moyen de paiement n'est pas proposé par l'établissement.")
    pay = Payment(reference=next_number("PAY"), purpose="order", purpose_id=order.id, establishment_id=est.id,
                  account_id=est.account_id, payer_user_id=order.customer_user_id, method=method, amount=order.total)
    Session.add(pay)
    order.payment_status = "pending"
    Session.flush()
    return pay


def pending_for_order(order):
    return Session.scalar(select(Payment).where(Payment.purpose == "order", Payment.purpose_id == order.id,
                                                Payment.status == "pending"))


def adjust_pending_online(order):
    """Après une proposition acceptée : le paiement mobile attendu suit le nouveau total."""
    pay = pending_for_order(order)
    if pay:
        pay.amount = money(order.total - order.amount_paid)
    elif order.amount_paid > order.total:
        from .orders import _staff_notify
        _staff_notify(order, ("payments.refund",), f"Trop-perçu à rembourser : {order.number}",
                      f"{order.amount_paid - order.total} FCFA")


def cancel_pending_for_order(order):
    for pay in Session.scalars(select(Payment).where(Payment.purpose == "order", Payment.purpose_id == order.id,
                                                     Payment.status == "pending")):
        pay.status = "cancelled"
    if order.payment_status == "pending":
        order.payment_status = "unpaid"


def _apply_to_order(pay, order):
    order.amount_paid = money(order.amount_paid + pay.amount)
    order.payment_status = "paid" if order.amount_paid - order.amount_refunded >= order.total else "pending"
    emit("order.payment.confirmed", pay.id, amount=pay.amount, method=pay.method, reference=pay.reference,
         dims=_dims(order))
    if order.status == "confirmed" and order.payment_mode == "online" and order.payment_status == "paid":
        from .orders import _staff_notify
        _staff_notify(order, ("kitchen.prepare",), f"Paiement reçu : {order.number}", "Préparation possible.")


def _confirm(pay, source, actor=None, provider_reference=None):
    pay = Session.scalar(lock_row(select(Payment).where(Payment.id == pay.id)))
    if pay.status == "confirmed":
        return pay
    if pay.status != "pending":
        raise Conflict("Paiement non confirmable.")
    if provider_reference:
        clash = Session.scalar(select(Payment.id).where(Payment.provider_reference == provider_reference,
                                                        Payment.id != pay.id))
        if clash:
            raise Conflict("Cette référence de transaction a déjà servi.")
        pay.provider_reference = provider_reference
    pay.status, pay.confirmation_source, pay.confirmed_at = "confirmed", source, utcnow()
    pay.confirmed_by_id = getattr(actor, "id", None)
    if pay.purpose == "order":
        order = Session.scalar(lock_row(select(Order).where(Order.id == pay.purpose_id)))
        _apply_to_order(pay, order)
        from .orders import notify_customer
        notify_customer(order, f"Paiement reçu pour {order.number}", f"{pay.amount} FCFA")
    elif pay.purpose == "subscription":
        from .accounts import activate_subscription
        activate_subscription(Session.get(Subscription, pay.purpose_id), pay)
    elif pay.purpose == "ai_statement":
        emit("ai.statement.paid", pay.id, amount=pay.amount, method=pay.method, reference=pay.reference,
             dims={"scope_id": "platform", "party_id": pay.account_id, "item_id": pay.purpose_id,
                   "category": "ai"})
        notify(Session.get(BusinessAccount, pay.account_id).owner_user_id, "billing", "Relevé IA réglé",
               f"{pay.amount} FCFA", link="/pro/compte")
    audit(actor, "payment.confirmed", "payment", pay.id, after={"source": source, "amount": str(pay.amount)})
    return pay


def confirm_mobile_by_staff(user, est, payment_id, provider_reference):
    """La personne habilitée a vérifié la réception sur le terminal marchand (référence obligatoire)."""
    access.require_perm(user, est, "payments.collect")
    pay = Session.get(Payment, payment_id or "")
    if not pay or pay.establishment_id != est.id or pay.purpose != "order":
        raise NotFound("Paiement introuvable.")
    ref = (provider_reference or "").strip()[:60]
    if len(ref) < 4:
        raise DomainError("Saisissez la référence de la transaction reçue.")
    return _confirm(pay, "staff", user, ref)


def record_counter_payment(user, est, order, method, amount=None, provider_reference=""):
    """Encaissement à la caisse ou au retrait (espèces, carte, paiement mobile vérifié)."""
    access.require_perm(user, est, "payments.collect")
    order = Session.scalar(lock_row(select(Order).where(Order.id == order.id)))
    if order.establishment_id != est.id:
        raise NotFound("Commande introuvable.")
    if method not in COUNTER:
        raise DomainError("Moyen d'encaissement invalide.")
    if order.status in ("cancelled", "rejected", "created", "awaiting_customer_confirmation"):
        raise Conflict("Commande non encaissable dans cet état.")
    remaining = money(order.total - (order.amount_paid - order.amount_refunded))
    if remaining <= 0:
        raise Conflict("Commande déjà réglée.")
    received = money(amount) if amount not in (None, "") else remaining
    if method == "cash" and received < remaining:
        raise DomainError(f"Montant insuffisant : {remaining} FCFA dus.")
    if method != "cash" and received != remaining:
        raise DomainError(f"Montant attendu : {remaining} FCFA.")
    ref = (provider_reference or "").strip()[:60] or None
    if method in MOBILE and not ref:
        raise DomainError("Référence de la transaction mobile obligatoire.")
    cancel_pending_for_order(order)
    pay = Payment(reference=next_number("PAY"), purpose="order", purpose_id=order.id, establishment_id=est.id,
                  account_id=est.account_id, payer_user_id=order.customer_user_id, method=method, amount=remaining,
                  recorded_by_id=user.id, note=f"Reçu {received} FCFA, rendu {received - remaining} FCFA"
                  if method == "cash" else "")
    Session.add(pay)
    Session.flush()
    return _confirm(pay, "staff", user, ref), money(received - remaining)


def pay_order_with_wallet(user, order):
    """Le client règle avec sa rémunération GPU (portefeuille distinct de la comptabilité métier)."""
    from . import gpu
    order = Session.scalar(lock_row(select(Order).where(Order.id == order.id)))
    if not user or order.customer_user_id != user.id:
        raise Forbidden("Seul le client connecté règle avec son portefeuille.")
    if order.payment_status == "paid" or order.status in ("cancelled", "rejected"):
        raise Conflict("Commande déjà réglée ou close.")
    amount = money(order.total - (order.amount_paid - order.amount_refunded))
    cancel_pending_for_order(order)
    pay = Payment(reference=next_number("PAY"), purpose="order", purpose_id=order.id,
                  establishment_id=order.establishment_id, account_id=order.establishment.account_id,
                  payer_user_id=user.id, method="gpu_wallet", amount=amount)
    Session.add(pay)
    Session.flush()
    gpu.debit(user, amount, f"pay:{pay.id}", {"payment": pay.reference})
    emit("gpu.wallet.spent", pay.id, amount=amount, reference=pay.reference,
         dims={"scope_id": "platform", "party_id": user.id, "item_id": order.id, "category": "gpu_wallet"})
    return _confirm(pay, "wallet", user)


def record_cod(order):
    """Livraison confirmée avec paiement à la livraison : Y-Transit a collecté pour le compte de l'établissement."""
    amount = money(order.total - (order.amount_paid - order.amount_refunded))
    if amount <= 0:
        return None
    pay = Payment(reference=next_number("PAY"), purpose="order", purpose_id=order.id,
                  establishment_id=order.establishment_id, account_id=order.establishment.account_id,
                  payer_user_id=order.customer_user_id, method="cod", amount=amount)
    Session.add(pay)
    Session.flush()
    _confirm(pay, "transit")
    order.payment_status = "collected_by_transit"
    return pay


def cod_remitted(user, est, order, method, reference):
    access.require_perm(user, est, "payments.collect")
    mission = Session.scalar(lock_row(select(TransitMission).where(TransitMission.order_id == order.id)))
    if not mission or mission.cod_amount <= 0 or order.payment_status != "collected_by_transit":
        raise Conflict("Aucun paiement à la livraison à rapprocher.")
    if mission.cod_remitted:
        raise Conflict("Reversement déjà enregistré.")
    if method not in ("bank", "wave", "orange_money", "cash") or len((reference or "").strip()) < 3:
        raise DomainError("Moyen et référence du reversement requis.")
    mission.cod_remitted = True
    order.payment_status = "paid"
    emit("order.cod.remitted", mission.id, amount=mission.cod_amount, method=method, reference=reference.strip()[:60],
         dims=_dims(order, "cod"))
    audit(user, "payment.cod_remitted", "order", order.id, after={"reference": reference})
    return mission


def refund(user, est, payment_id, amount, reason, key=None):
    access.require_perm(user, est, "payments.refund")
    pay = Session.scalar(lock_row(select(Payment).where(Payment.id == (payment_id or ""))))
    if not pay or pay.establishment_id != est.id or pay.purpose != "order":
        raise NotFound("Paiement introuvable.")
    if pay.status not in ("confirmed", "partially_refunded"):
        raise Conflict("Seul un paiement confirmé se rembourse.")
    if pay.method == "cod":
        raise DomainError("Paiement collecté par Y-Transit : traitez le remboursement avec Y-Transit.")
    amount = money(amount)
    if amount <= 0 or amount > pay.amount - pay.refunded_amount:
        raise DomainError(f"Montant remboursable : {pay.amount - pay.refunded_amount} FCFA au plus.")
    if len((reason or "").strip()) < 5:
        raise DomainError("Justification obligatoire.")
    key = (key or new_id("rk_"))[:80]
    order = Session.scalar(lock_row(select(Order).where(Order.id == pay.purpose_id)))
    try:
        with Session.begin_nested():
            r = Refund(payment_id=pay.id, key=key, amount=amount, reason=reason.strip()[:255],
                       after_sale=order.sale_recorded, actor_id=user.id)
            Session.add(r)
            Session.flush()
    except IntegrityError:
        raise Conflict("Remboursement déjà enregistré.")
    pay.refunded_amount = money(pay.refunded_amount + amount)
    pay.status = "refunded" if pay.refunded_amount >= pay.amount else "partially_refunded"
    order.amount_refunded = money(order.amount_refunded + amount)
    order.payment_status = "refunded" if order.amount_refunded >= order.amount_paid else "partially_refunded"
    if pay.method == "gpu_wallet":
        from . import gpu
        gpu.credit_refund(pay.payer_user_id, amount, r.id, pay.reference)
        emit("gpu.wallet.spent", r.id, amount=-amount, reference=pay.reference,
             dims={"scope_id": "platform", "party_id": pay.payer_user_id, "item_id": order.id,
                   "category": "gpu_wallet"})
    emit("order.payment.refunded", r.id, amount=amount, method=pay.method, reference=pay.reference,
         after_sale=order.sale_recorded, dims=_dims(order, "refund"))
    from .orders import notify_customer
    notify_customer(order, f"Remboursement de {amount} FCFA", f"Commande {order.number}")
    audit(user, "payment.refunded", "payment", pay.id, after={"amount": str(amount)}, reason=reason)
    return r


def provider_webhook(provider, raw_body, signature):
    """Confirmation serveur à serveur de l'opérateur (Wave / Orange Money), signée HMAC-SHA256 du corps."""
    secrets_map = {"wave": current_app.config.get("WAVE_WEBHOOK_SECRET"),
                   "orange_money": current_app.config.get("ORANGE_MONEY_WEBHOOK_SECRET")}
    secret = secrets_map.get(provider)
    if not secret:
        raise NotFound("Opérateur inconnu.")
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, (signature or "").strip()):
        raise Forbidden("Signature invalide.")
    try:
        data = json.loads(raw_body)
        reference, tx = str(data["reference"])[:24], str(data["transaction_id"])[:60]
        amount, status = money(data["amount"]), str(data.get("status", "succeeded"))
    except (ValueError, KeyError, TypeError):
        raise DomainError("Notification mal formée.")
    pay = Session.scalar(lock_row(select(Payment).where(Payment.reference == reference)))
    if not pay or pay.method != provider:
        raise NotFound("Paiement inconnu.")
    if pay.status == "confirmed":
        return pay
    if status != "succeeded":
        pay.status, pay.note = "failed", f"Opérateur : {status}"[:255]
        return pay
    if amount != pay.amount:
        pay.note = f"Montant reçu {amount} ≠ attendu {pay.amount} : vérification manuelle."
        return pay
    return _confirm(pay, "webhook", None, tx)


# ------------------------------------------------------------------ paiements de la plateforme (abonnements, IA)
def create_platform_payment(user, account, purpose, purpose_id, amount, method, reference=""):
    if method not in ("wave", "orange_money", "gpu_wallet"):
        raise DomainError("Moyen de paiement invalide.")
    pay = Payment(reference=next_number("PAY"), purpose=purpose, purpose_id=purpose_id, account_id=account.id,
                  payer_user_id=user.id, method=method, amount=money(amount),
                  note=(reference or "").strip()[:255])
    Session.add(pay)
    Session.flush()
    if method == "gpu_wallet":
        from . import gpu
        gpu.debit(user, pay.amount, f"pay:{pay.id}", {"payment": pay.reference})
        _confirm(pay, "wallet", user)
    return pay


def pay_ai_statement(user, account, period, method):
    from . import validation
    access.require(account.owner_user_id == user.id, "Seul le titulaire du compte règle les relevés.")
    st = validation.statement(account, period)
    if st["paid"] or st["total"] <= 0:
        raise Conflict("Rien à régler pour cette période.")
    if period >= utcnow().strftime("%Y-%m"):
        raise DomainError("Le relevé du mois en cours se règle à sa clôture.")
    key = f"{account.id}:{period}"
    if Session.scalar(select(Payment.id).where(Payment.purpose == "ai_statement", Payment.purpose_id == key,
                                               Payment.status == "pending")):
        raise Conflict("Un paiement est déjà en attente pour ce relevé.")
    return create_platform_payment(user, account, "ai_statement", key, st["total"], method)


def confirm_platform_payment(actor, payment_id, provider_reference):
    access.require(access.can_finance(actor), "Réservé à la comptabilité Y-Food.")
    pay = Session.get(Payment, payment_id or "")
    if not pay or pay.purpose not in ("subscription", "ai_statement"):
        raise NotFound("Paiement introuvable.")
    if pay.payer_user_id == actor.id:
        raise Forbidden("Vous ne pouvez pas confirmer votre propre paiement.")
    ref = (provider_reference or "").strip()[:60]
    if len(ref) < 4:
        raise DomainError("Référence de transaction obligatoire.")
    return _confirm(pay, "staff", actor, ref)


def platform_pending():
    return Session.scalars(select(Payment).where(Payment.purpose.in_(("subscription", "ai_statement")),
                                                 Payment.status == "pending").order_by(Payment.created_at)).all()


def for_establishment(est, limit=200):
    return Session.scalars(select(Payment).where(Payment.establishment_id == est.id)
                           .order_by(Payment.created_at.desc()).limit(limit)).all()


def record_settlement(user, est, kind, amount, method, reference):
    """Reversement des frais de livraison à Y-Transit ou des frais de service à Y-Food (dettes 4672 / 4673)."""
    access.require_perm(user, est, "establishment.manage")
    if kind not in ("transit", "service"):
        raise DomainError("Nature invalide.")
    amount = money(amount)
    if amount <= 0 or method not in ("bank", "wave", "orange_money", "cash") or len((reference or "").strip()) < 3:
        raise DomainError("Montant, moyen et référence requis.")
    event = "transit.fees.settled" if kind == "transit" else "service_fees.settled"
    emit(event, new_id("stl_"), amount=amount, method=method, reference=reference.strip()[:60],
         dims={"scope_id": est.id, "category": kind})
    audit(user, f"settlement.{kind}", "establishment", est.id, after={"amount": str(amount), "reference": reference})
    return amount


__all__ = ["Decimal"]
