"""Tâches planifiées (worker Y-Food).

À chaque tick : expiration des réservations de quantité et des propositions sans réponse, alertes de commandes non
prises en charge, file de validation IA, menus programmés, transmissions / réconciliation Y-Transit, relais de
l'outbox vers Redpanda (si configuré), comptabilisation.
Une fois par jour (verrou JobRun) : expiration des abonnements, relevés IA, paiements abandonnés, purge des
journaux techniques.
"""
import logging
from datetime import timedelta

from sqlalchemy import delete, select

from ..db import Session
from ..models import ApiRequestLog, Order, Payment
from ..utils import utcnow
from . import accounts, catalog, orders, settings, transit, validation
from .common import claim_job, finish_job

log = logging.getLogger("yfood.jobs")


def _step(report, name, fn):
    try:
        report[name] = fn()
        Session.commit()
    except Exception:
        Session.rollback()
        log.exception("Tâche %s en échec", name)
        report[name] = "error"


def alert_unconfirmed():
    """Commande reçue sans prise en charge en caisse au-delà du délai : alerte (README 2 §15)."""
    limit = utcnow() - timedelta(minutes=settings.current()["orders"]["unconfirmed_alert_min"])
    n = 0
    for o in Session.scalars(select(Order).where(Order.status == "received", Order.received_at <= limit).limit(200)):
        orders._staff_notify(o, ("orders.check", "orders.cancel"), f"Commande en attente : {o.number}",
                             "Aucune prise en charge en caisse.")
        n += 1
    return n


def cleanup_payments():
    """Paiements mobiles jamais confirmés après 24 h : annulés (la commande reste à régler autrement)."""
    n = 0
    for p in Session.scalars(select(Payment).where(Payment.status == "pending",
                                                   Payment.created_at <= utcnow() - timedelta(hours=24))):
        p.status, p.note = "cancelled", "Abandonné (24 h sans confirmation)"
        if p.purpose == "order":
            o = Session.get(Order, p.purpose_id)
            if o and o.payment_status == "pending":
                o.payment_status = "unpaid"
        n += 1
    return n


def tick():
    report = {}
    _step(report, "holds_released", orders.expire_holds)
    _step(report, "proposals_expired", orders.expire_proposals)
    _step(report, "unconfirmed_alerts", alert_unconfirmed)
    _step(report, "menus", catalog.run_menu_schedule)
    _step(report, "validations", validation.process_queue)
    from . import reviews
    _step(report, "ai_reviews", reviews.process)
    _step(report, "transit", transit.process_pending)
    from . import settlement
    _step(report, "payouts", settlement.run)
    from .common import send_whatsapp_pending
    _step(report, "whatsapp", send_whatsapp_pending)
    try:
        from . import relay
        _step(report, "relay", relay.publish_pending)
    except ImportError:
        pass
    from . import platform
    _step(report, "backups", platform.scheduled)
    from . import graph
    _step(report, "graph", graph.sync)
    day = accounts.local_now().date()
    run = claim_job("daily", f"daily:{day.isoformat()}")
    Session.commit()
    if run:
        daily = {}
        _step(daily, "subscriptions", accounts.expire_subscriptions)
        _step(daily, "payments_cleaned", cleanup_payments)
        _step(daily, "accounting_backups", platform.check_accounting_backups)
        _step(daily, "api_logs_purged", lambda: Session.execute(delete(ApiRequestLog).where(
            ApiRequestLog.created_at < utcnow() - timedelta(days=30))).rowcount)
        finish_job(run, **{k: str(v) for k, v in daily.items()})
        Session.commit()
        report["daily"] = daily
    try:
        from . import accounting_client
        report["accounting"] = accounting_client.sync()
    except Exception:
        Session.rollback()
        log.exception("Comptabilisation locale en échec")
    return report
