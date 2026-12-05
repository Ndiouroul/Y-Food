"""Statistiques de l'établissement (README 1 §12–13) : vues, favoris, commandes, ventes, délais, produits."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from ..db import Session
from ..models import DailyStat, Order, OrderLine, Rating
from . import accounts

METRICS = {"page_view": "Visites de la page", "item_view": "Consultations d'articles", "favorite": "Ajouts en favori",
           "qr_scan": "Scans du QR code", "order_created": "Commandes reçues", "order_completed": "Commandes remises"}


def bump(est_id, metric, n=1):
    """Incrément atomique (aucune lecture-écriture concurrente perdue)."""
    day = accounts.local_now().date()
    res = Session.execute(update(DailyStat).where(DailyStat.establishment_id == est_id, DailyStat.day == day,
                                                  DailyStat.metric == metric)
                          .values(value=DailyStat.value + n))
    if res.rowcount:
        return
    try:
        with Session.begin_nested():
            Session.add(DailyStat(establishment_id=est_id, day=day, metric=metric, value=n))
            Session.flush()
    except IntegrityError:
        Session.execute(update(DailyStat).where(DailyStat.establishment_id == est_id, DailyStat.day == day,
                                                DailyStat.metric == metric).values(value=DailyStat.value + n))


def overview(est, days=30):
    days = max(1, min(366, int(days)))
    start_day = accounts.local_now().date() - timedelta(days=days - 1)
    series = defaultdict(lambda: defaultdict(int))
    for row in Session.scalars(select(DailyStat).where(DailyStat.establishment_id == est.id,
                                                       DailyStat.day >= start_day)):
        series[row.metric][row.day.isoformat()] += row.value
    totals = {m: sum(series[m].values()) for m in METRICS}
    since = accounts.local_now().replace(tzinfo=None) - timedelta(days=days)
    q = select(Order).where(Order.establishment_id == est.id, Order.created_at >= since)
    orders = Session.scalars(q).all()
    done = [o for o in orders if o.sale_recorded]
    revenue = sum((o.subtotal - o.discount for o in done), Decimal("0"))
    by_status = defaultdict(int)
    by_mode = defaultdict(int)
    for o in orders:
        by_status[o.status] += 1
        by_mode[o.mode] += 1

    def avg_minutes(pairs):
        vals = [(b - a).total_seconds() / 60 for a, b in pairs if a and b and b >= a]
        return round(sum(vals) / len(vals), 1) if vals else None

    top = Session.execute(select(OrderLine.name, func.sum(OrderLine.quantity), func.sum(OrderLine.line_total))
                          .join(Order, Order.id == OrderLine.order_id)
                          .where(Order.establishment_id == est.id, Order.sale_recorded.is_(True),
                                 Order.created_at >= since, OrderLine.status == "confirmed")
                          .group_by(OrderLine.name).order_by(func.sum(OrderLine.line_total).desc()).limit(10)).all()
    ratings = Session.execute(select(func.avg(Rating.score), func.avg(Rating.accuracy), func.count())
                              .where(Rating.establishment_id == est.id, Rating.status == "published")).one()
    return {
        "days": days, "series": {m: dict(series[m]) for m in METRICS}, "totals": totals,
        "orders": len(orders), "completed": len(done), "revenue": revenue,
        "average_basket": (revenue / len(done)).quantize(Decimal("1")) if done else Decimal("0"),
        "by_status": dict(by_status), "by_mode": dict(by_mode),
        "cancel_rate": round(100 * (by_status["cancelled"] + by_status["rejected"]) / len(orders), 1) if orders else 0,
        "conversion": round(100 * len(orders) / totals["page_view"], 1) if totals["page_view"] else None,
        "check_delay": avg_minutes((o.received_at, o.confirmed_at) for o in orders),
        "prep_delay": avg_minutes((o.prep_started_at, o.prep_completed_at) for o in orders),
        "total_delay": avg_minutes((o.created_at, o.completed_at) for o in done),
        "top_items": [{"name": n, "quantity": q, "amount": a} for n, q, a in top],
        "rating_avg": round(float(ratings[0]), 2) if ratings[0] else None,
        "accuracy_avg": round(float(ratings[1]), 2) if ratings[1] else None, "rating_count": ratings[2],
    }


def platform_overview(days=30):
    from ..models import BusinessAccount, Establishment, TransitMission
    since = accounts.local_now().replace(tzinfo=None) - timedelta(days=days)
    return {
        "establishments": Session.scalar(select(func.count()).select_from(Establishment)
                                         .where(Establishment.status == "published")) or 0,
        "accounts_pending": Session.scalar(select(func.count()).select_from(BusinessAccount)
                                           .where(BusinessAccount.qualification_status.in_(("pending", "review")))) or 0,
        "orders": Session.scalar(select(func.count()).select_from(Order).where(Order.created_at >= since)) or 0,
        "completed": Session.scalar(select(func.count()).select_from(Order).where(
            Order.created_at >= since, Order.sale_recorded.is_(True))) or 0,
        "volume": Session.scalar(select(func.coalesce(func.sum(Order.total), 0)).where(
            Order.created_at >= since, Order.sale_recorded.is_(True))) or 0,
        "transit_open": Session.scalar(select(func.count()).select_from(TransitMission).where(
            TransitMission.status.notin_(("delivered", "delivery_failed", "cancelled")))) or 0,
        "incidents": Session.scalar(select(func.count()).select_from(Order).where(Order.status == "incident")) or 0,
    }
