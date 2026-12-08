"""Répartition et reversements (paiements centralisés, « option 2 »).

Le client a tout payé à la plateforme (services/checkout.py). À la remise effective d'une commande :

- **restaurant** : plats + frais de service de la commande, moins la commission « plats » ;
- **Y-Transit** : frais de livraison du panier (une fois par panier), moins la commission « livraison ».

Chaque part est une ligne ``Settlement`` (unique par commande et bénéficiaire : rejouer ne paie jamais deux
fois). Le worker regroupe les parts non reversées par bénéficiaire et par période en un ``Payout`` envoyé par
la passerelle (services/paygate.disburse) vers le numéro Wave / Orange Money de l'établissement ou le compte
de Y-Transit. Sans numéro de reversement : ``on_hold`` et le propriétaire est avisé. Les commissions et les
reversements sont transmis à la comptabilité (événements ``platform.commission`` et ``payout.*``).
"""
import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from flask import current_app
from sqlalchemy import func, select

from ..db import Session, lock_row
from ..models import Checkout, Establishment, Order, Payout, Settlement
from ..utils import money, utcnow
from . import paygate, settings
from .common import emit, next_number, notify, notify_many, system_admin_ids

log = logging.getLogger("yfood.settlement")
DONE = ("served", "collected", "delivered")


def _commission(gross, fixed, rate):
    if gross <= 0:
        return Decimal("0")
    value = Decimal(str(fixed)) + (gross * Decimal(str(rate)) / Decimal("100"))
    return min(money(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)), gross)


def _add(order, kind, beneficiary_id, gross, fixed, rate, service_fee=Decimal("0")):
    if Session.scalar(select(Settlement.id).where(Settlement.order_id == order.id,
                                                  Settlement.beneficiary_type == kind)):
        return None
    gross = money(gross)
    commission = _commission(gross, fixed, rate)
    row = Settlement(order_id=order.id, group_id=order.group_id, beneficiary_type=kind,
                     beneficiary_id=beneficiary_id, gross=gross, commission=commission, net=money(gross - commission))
    Session.add(row)
    Session.flush()
    if kind == "establishment":
        # Livres de l'établissement : la plateforme retient sa commission et les frais de service.
        emit("settlement.recorded", row.id, number=order.number, commission=commission, service_fee=service_fee,
             dims={"scope_id": order.establishment_id, "party_id": "platform", "item_id": order.id,
                   "category": "commission"})
    emit("platform.revenue", f"{row.id}:p", number=order.number, commission=commission, service_fee=service_fee,
         dims={"scope_id": "platform", "party_id": beneficiary_id, "item_id": order.id,
               "category": f"commission_{kind}"})
    return row


def on_completed(order):
    """Appelé à la remise effective d'une commande payée en ligne via la plateforme."""
    if not order.group_id or order.status not in DONE:
        return []
    chk = Session.get(Checkout, order.group_id)
    if chk is None or chk.payment_status not in ("paid", "partially_refunded"):
        return []
    cfg = settings.current()["payments"]
    # Part du restaurant : les plats (les frais de service reviennent à la plateforme).
    rows = [_add(order, "establishment", order.establishment_id, order.subtotal - order.discount,
                 cfg["dish_commission_fixed"], cfg["dish_commission_rate"], service_fee=money(order.service_fee))]
    if chk.mode == "delivery" and chk.delivery_fee > 0 and not Session.scalar(
            select(Settlement.id).where(Settlement.group_id == chk.id, Settlement.beneficiary_type == "ytransit")):
        rows.append(_add(order, "ytransit", "ytransit", chk.delivery_fee, cfg["delivery_commission_fixed"],
                         cfg["delivery_commission_rate"]))
    done = [o for o in Session.scalars(select(Order).where(Order.group_id == chk.id))]
    if all(o.status in DONE + ("cancelled", "rejected") for o in done):
        chk.status = "completed"
    return [r for r in rows if r is not None]


# ------------------------------------------------------------------ reversements
def _destination(kind, beneficiary_id):
    if kind == "ytransit":
        cfg = current_app.config
        return (cfg.get("YTRANSIT_PAYOUT_METHOD") or "wave"), (cfg.get("YTRANSIT_PAYOUT_ACCOUNT") or "")
    est = Session.get(Establishment, beneficiary_id)
    if est is None:
        return "", ""
    if est.wave_number:
        return "wave", est.wave_number
    if est.orange_money_number:
        return "orange_money", est.orange_money_number
    return "", ""


def build_payouts(force=False):
    """Regroupe les parts non reversées (par bénéficiaire) en reversements, une fois par période."""
    cfg = settings.current()["payments"]
    since = utcnow() - timedelta(hours=int(cfg["payout_every_hours"]))
    created = 0
    groups = Session.execute(select(Settlement.beneficiary_type, Settlement.beneficiary_id)
                             .where(Settlement.payout_id.is_(None)).group_by(Settlement.beneficiary_type,
                                                                              Settlement.beneficiary_id)).all()
    for kind, bid in groups:
        last = Session.scalar(select(func.max(Payout.created_at)).where(Payout.beneficiary_type == kind,
                                                                         Payout.beneficiary_id == bid))
        if last and last > since and not force:
            continue
        rows = Session.scalars(lock_row(select(Settlement).where(
            Settlement.beneficiary_type == kind, Settlement.beneficiary_id == bid,
            Settlement.payout_id.is_(None)), skip_locked=True)).all()
        amount = money(sum((r.net for r in rows), Decimal("0")))
        if not rows or (amount < Decimal(str(cfg["payout_min_amount"])) and not force):
            continue
        method, account = _destination(kind, bid)
        po = Payout(reference=next_number("PO"), beneficiary_type=kind, beneficiary_id=bid, method=method,
                    account=account, gross=money(sum((r.gross for r in rows), Decimal("0"))),
                    commission=money(sum((r.commission for r in rows), Decimal("0"))), amount=amount,
                    status="pending" if account else "on_hold",
                    last_error="" if account else "Numéro de reversement (Wave / Orange Money) manquant.")
        Session.add(po)
        Session.flush()
        for r in rows:
            r.payout_id = po.id
        if po.status == "on_hold":
            _tell_missing_account(po)
        created += 1
    return created


def _tell_missing_account(po):
    if po.beneficiary_type == "establishment":
        est = Session.get(Establishment, po.beneficiary_id)
        if est and est.account:
            notify(est.account.owner_user_id, "payment", f"Reversement en attente : {est.name}",
                   f"{po.amount} FCFA vous attendent. Renseignez votre numéro Wave ou Orange Money.",
                   link=f"/pro/etablissements/{est.id}")
            return
    notify_many(system_admin_ids(), "payment", f"Reversement {po.reference} bloqué", po.last_error)


def send_payouts(limit=20):
    """Exécute les reversements en attente (nouvel essai espacé en cas d'échec)."""
    cfg = settings.current()["payments"]
    sent = 0
    for po in Session.scalars(lock_row(select(Payout).where(Payout.status == "pending").limit(limit),
                                       skip_locked=True)):
        po.attempts += 1
        try:
            status, ref = paygate.disburse(po)
        except paygate.PaymentUnavailable as exc:
            po.last_error = str(exc)[:255]
            continue
        if status == "paid":
            po.status, po.provider_reference, po.paid_at, po.last_error = "paid", ref, utcnow(), ""
            if po.beneficiary_type == "establishment":
                emit("payout.paid", po.id, reference=po.reference, amount=po.amount, method=po.method,
                     dims={"scope_id": po.beneficiary_id, "party_id": "platform", "item_id": po.id,
                           "category": "payout"})
            emit("platform.payout" if po.beneficiary_type != "customer" else "platform.refund", f"{po.id}:p",
                 reference=po.reference, amount=po.amount,
                 dims={"scope_id": "platform", "party_id": po.beneficiary_id, "item_id": po.id,
                       "category": f"payout_{po.beneficiary_type}"})
            _tell_paid(po)
            sent += 1
        elif status == "processing":
            po.status, po.provider_reference = "processing", ref
        else:
            po.last_error = ref[:255]
            if po.attempts >= int(cfg["payout_max_attempts"]):
                po.status = "failed"
                notify_many(system_admin_ids(), "payment", f"Reversement {po.reference} en échec", po.last_error)
    return sent


def _tell_paid(po):
    if po.beneficiary_type != "establishment":
        return
    est = Session.get(Establishment, po.beneficiary_id)
    if est and est.account:
        notify(est.account.owner_user_id, "payment", f"Reversement reçu : {po.amount} FCFA",
               f"{est.name} — ventes {po.gross} FCFA, commission {po.commission} FCFA ({po.reference}).",
               link="/pro/comptabilite")


def queue_refund(pay, refund):
    """Remboursement réel (PayDunya) : reversement au client, à exécuter par la finance (mode à choisir)."""
    chk = Session.get(Checkout, pay.purpose_id) if pay.purpose == "checkout" else None
    po = Payout(reference=next_number("PO"), beneficiary_type="customer",
                beneficiary_id=(chk.customer_user_id or chk.number) if chk else pay.id, method="",
                account=chk.customer_phone if chk else "", gross=refund.amount, amount=refund.amount,
                status="on_hold", last_error=f"Remboursement {refund.id} : choisir le mode (Wave, Orange Money).")
    Session.add(po)
    notify_many(system_admin_ids(), "payment", f"Remboursement à exécuter : {refund.amount} FCFA",
                f"{po.account} — {refund.reason}")
    return po


def release(po_id, method, account):
    """Le titulaire a renseigné son numéro (ou la finance a choisi le mode) : le reversement repart."""
    po = Session.scalar(lock_row(select(Payout).where(Payout.id == po_id)))
    if po and po.status in ("on_hold", "failed"):
        po.method, po.account, po.status, po.attempts, po.last_error = method, account, "pending", 0, ""
    return po


def for_establishment(est, limit=100):
    return Session.scalars(select(Payout).where(Payout.beneficiary_type == "establishment",
                                                Payout.beneficiary_id == est.id)
                           .order_by(Payout.created_at.desc()).limit(limit)).all()


def balance(est):
    """Ventes encaissées par la plateforme et non encore reversées à l'établissement."""
    return money(Session.scalar(select(func.coalesce(func.sum(Settlement.net), 0)).where(
        Settlement.beneficiary_type == "establishment", Settlement.beneficiary_id == est.id,
        Settlement.payout_id.is_(None))) or 0)


def run():
    return {"built": build_payouts(), "sent": send_payouts()}
