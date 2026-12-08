"""Avis clients, favoris et modération (README 1 §12).

L'établissement est noté sur la préparation et la fiabilité des disponibilités ; la note de livraison est
transmise à Y-Transit et n'est jamais imputée à l'établissement. Un seul avis par commande remise.
"""
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..db import Session
from ..models import Establishment, Favorite, Order, Rating
from ..utils import Conflict, DomainError, NotFound
from . import access
from .common import audit

RATEABLE = ("served", "collected", "delivered")


def _score(value, label, optional=False):
    if optional and value in (None, ""):
        return None
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise DomainError(f"{label} : note de 1 à 5.")
    if not 1 <= v <= 5:
        raise DomainError(f"{label} : note de 1 à 5.")
    return v


def rate(order, form):
    if order.status not in RATEABLE:
        raise Conflict("La commande doit être remise avant d'être évaluée.")
    score = _score(form.get("score"), "Établissement")
    accuracy = _score(form.get("accuracy"), "Disponibilités", optional=True)
    delivery = _score(form.get("delivery_score"), "Livraison", optional=True) if order.mode == "delivery" else None
    comment = (form.get("comment") or "").strip()[:500]
    try:
        with Session.begin_nested():
            r = Rating(order_id=order.id, establishment_id=order.establishment_id, score=score, accuracy=accuracy,
                       delivery_score=delivery, comment=comment)
            Session.add(r)
            Session.flush()
    except IntegrityError:
        raise Conflict("Cette commande a déjà été évaluée.")
    _refresh(order.establishment_id)
    if delivery:
        from . import transit
        transit.forward_rating(order, delivery, comment)
    return r


def _refresh(est_id):
    avg, count = Session.execute(select(func.avg(Rating.score), func.count()).where(
        Rating.establishment_id == est_id, Rating.status == "published")).one()
    est = Session.get(Establishment, est_id)
    est.rating_avg, est.rating_count = round(float(avg or 0), 2), count


def rating_of(order):
    return Session.scalar(select(Rating).where(Rating.order_id == order.id))


def ratings(est, include_hidden=False, limit=100):
    q = select(Rating).where(Rating.establishment_id == est.id)
    if not include_hidden:
        q = q.where(Rating.status == "published")
    return Session.scalars(q.order_by(Rating.created_at.desc()).limit(limit)).all()


def moderate(actor, rating_id, status, note):
    access.require(access.can_moderate(actor), "Réservé à la modération.")
    r = Session.get(Rating, rating_id or "")
    if not r:
        raise NotFound("Avis introuvable.")
    if status not in ("published", "hidden") or len((note or "").strip()) < 3:
        raise DomainError("Décision et motif requis.")
    r.status, r.moderation_note = status, note.strip()[:255]
    _refresh(r.establishment_id)
    audit(actor, "rating.moderated", "rating", r.id, after={"status": status}, reason=note)
    return r


def recent_for_moderation(limit=100):
    return Session.scalars(select(Rating).order_by(Rating.created_at.desc()).limit(limit)).all()


def toggle_favorite(user, est):
    fav = Session.scalar(select(Favorite).where(Favorite.user_id == user.id, Favorite.establishment_id == est.id))
    if fav:
        Session.delete(fav)
        return False
    from .accounts import effective_plan
    limit = effective_plan(est).max_followers
    if limit and followers_count(est) >= limit:  # les abonnés déjà inscrits sont toujours conservés
        raise DomainError(f"{est.name} a atteint son nombre maximal d'abonnés.")
    try:
        with Session.begin_nested():
            Session.add(Favorite(user_id=user.id, establishment_id=est.id))
            Session.flush()
    except IntegrityError:
        return True
    from .stats import bump
    bump(est.id, "favorite")
    return True


def is_favorite(user, est):
    return bool(user and Session.scalar(select(Favorite.id).where(Favorite.user_id == user.id,
                                                                  Favorite.establishment_id == est.id)))


def followed_ids(user):
    if not user:
        return set()
    return set(Session.scalars(select(Favorite.establishment_id).where(Favorite.user_id == user.id)))


def followers_count(est):
    return Session.scalar(select(func.count()).select_from(Favorite).where(Favorite.establishment_id == est.id)) or 0


def favorites(user):
    return Session.scalars(select(Establishment).join(Favorite, Favorite.establishment_id == Establishment.id)
                           .where(Favorite.user_id == user.id).order_by(Establishment.name)).all()


__all__ = ["Order"]
