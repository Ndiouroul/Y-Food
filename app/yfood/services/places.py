"""Lieux de livraison enregistrés par le client (« Chez moi », « Travail »…).

La position est prise une fois sur place (localisation du téléphone) ; ensuite le client peut se faire livrer à
ce lieu depuis n'importe où, sans manipuler de carte.
"""
from sqlalchemy import func, select

from ..db import Session
from ..models import UserPlace
from ..utils import Conflict, DomainError, NotFound
from .common import audit

MAX_PLACES = 10


def _coord(value, lo, hi, label):
    try:
        v = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        raise DomainError(f"{label} manquante : touchez « Utiliser ma position actuelle » sur place.")
    if not lo <= v <= hi:
        raise DomainError("Cette position est hors du Sénégal.")
    return v


def of_user(user):
    return Session.scalars(select(UserPlace).where(UserPlace.user_id == user.id)
                           .order_by(UserPlace.created_at)).all()


def get(user, place_id):
    p = Session.get(UserPlace, place_id or "")
    if not p or p.user_id != user.id:
        raise NotFound("Lieu introuvable.")
    return p


def save(user, data, place=None):
    label = " ".join((data.get("label") or "").split())[:40]
    if len(label) < 2:
        raise DomainError("Donnez un nom à ce lieu (ex. Chez moi, Travail).")
    clash = Session.scalar(select(UserPlace.id).where(UserPlace.user_id == user.id,
                                                       func.lower(UserPlace.label) == label.lower(),
                                                       UserPlace.id != (place.id if place else "")))
    if clash:
        raise Conflict(f"Vous avez déjà un lieu « {label} » : choisissez un autre nom ou mettez-le à jour.")
    if place is None:
        count = Session.scalar(select(func.count()).select_from(UserPlace).where(UserPlace.user_id == user.id)) or 0
        if count >= MAX_PLACES:
            raise DomainError(f"{MAX_PLACES} lieux au plus : supprimez-en un d'abord.")
        place = UserPlace(user_id=user.id, label=label, lat=0, lng=0)
        Session.add(place)
    place.label = label
    if place.lat == 0 or "lat" in data or "lng" in data:
        place.lat = _coord(data.get("lat"), 12.0, 16.8, "Position")
        place.lng = _coord(data.get("lng"), -17.6, -11.3, "Position")
        acc = data.get("accuracy")
        place.accuracy_m = float(acc) if acc not in (None, "") else None
    if "landmark" in data:
        place.landmark = (data.get("landmark") or "").strip()[:200]
    Session.flush()
    audit(user, "place.saved", "user_place", place.id)
    return place


def delete(user, place_id):
    p = get(user, place_id)
    Session.delete(p)
    audit(user, "place.deleted", "user_place", place_id)


def as_json(p):
    return {"id": p.id, "label": p.label, "lat": p.lat, "lng": p.lng, "accuracy": p.accuracy_m, "landmark": p.landmark}
