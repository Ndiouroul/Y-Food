"""Paramètres de la plateforme, versionnés en base (modifiables sans redéploiement, historisés).

Chaque décision de validation IA enregistre la version des paramètres appliquée.
"""
import copy

from sqlalchemy import func, select

from ..db import Session
from ..models import SettingsVersion
from ..utils import DomainError
from . import access
from .common import audit

DEFAULTS = {
    "validation": {
        # Politique de publication (README 1 §6.2) : acceptation automatique au-dessus du seuil, refus en
        # dessous du plancher, revue humaine entre les deux. Le moteur local ne voit pas le contenu des images :
        # il ne peut jamais accepter seul une fiche dont la cohérence image-produit est inconnue.
        "auto_accept_min_score": 0.85,
        "auto_reject_max_score": 0.25,
        "local_engine_can_auto_accept": False,
        "require_image": True,
        "price_per_validation": 50,
        "max_attempts": 5,
    },
    "ai_generation_price_per_word": 0.2,
    "orders": {
        "reservation_ttl_min": 20,  # réservation de quantité avant confirmation caisse
        "proposal_ttl_min": 15,  # délai de réponse du client à une proposition
        "unconfirmed_alert_min": 10,
        "max_lines": 40,
        "max_quantity_per_line": 100,
    },
    "transit": {
        "max_attempts": 8,
        "reconcile_after_min": 20,
    },
    "gpu": {"min_withdrawal": 1000},
}


def current():
    row = Session.scalar(select(SettingsVersion).where(SettingsVersion.active.is_(True))
                         .order_by(SettingsVersion.version.desc()))
    data = copy.deepcopy(DEFAULTS)
    if row:
        for k, v in (row.data or {}).items():
            if isinstance(v, dict) and isinstance(data.get(k), dict):
                data[k].update(v)
            else:
                data[k] = v
    return data


def version_number():
    return Session.scalar(select(func.max(SettingsVersion.version))) or 0


def ensure_default():
    if not Session.scalar(select(SettingsVersion.id).limit(1)):
        Session.add(SettingsVersion(version=1, data=copy.deepcopy(DEFAULTS), note="Paramètres initiaux", active=True))
        Session.flush()


def _validate(data):
    v = data.get("validation") or {}
    try:
        lo, hi = float(v["auto_reject_max_score"]), float(v["auto_accept_min_score"])
        price = float(v["price_per_validation"])
        ttl = int(data["orders"]["reservation_ttl_min"])
        pttl = int(data["orders"]["proposal_ttl_min"])
    except (KeyError, TypeError, ValueError):
        raise DomainError("Structure des paramètres invalide.")
    if not 0 <= lo < hi <= 1:
        raise DomainError("Seuils de validation : 0 ≤ refus < acceptation ≤ 1.")
    if price < 0 or not 1 <= ttl <= 240 or not 1 <= pttl <= 240:
        raise DomainError("Valeurs hors limites (tarif ≥ 0, délais de 1 à 240 minutes).")


def publish(actor, data, note):
    access.require(access.has_role(actor, "admin"), "Seul un administrateur publie des paramètres.")
    if not isinstance(data, dict):
        raise DomainError("Objet JSON attendu.")
    merged = copy.deepcopy(DEFAULTS)
    for k, v in data.items():
        if k in merged and isinstance(merged[k], dict) and isinstance(v, dict):
            merged[k].update(v)
        elif k in merged:
            merged[k] = v
    _validate(merged)
    if len((note or "").strip()) < 5:
        raise DomainError("Décrivez la modification.")
    for row in Session.scalars(select(SettingsVersion).where(SettingsVersion.active.is_(True))):
        row.active = False
    row = SettingsVersion(version=version_number() + 1, data=merged, note=note.strip()[:255], active=True,
                          created_by_id=actor.id)
    Session.add(row)
    Session.flush()
    audit(actor, "settings.published", "settings", row.id, after={"version": row.version}, reason=note)
    return row


def versions():
    return Session.scalars(select(SettingsVersion).order_by(SettingsVersion.version.desc()).limit(50)).all()
