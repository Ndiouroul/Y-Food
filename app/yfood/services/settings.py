"""Paramètres de la plateforme, versionnés en base (modifiables sans redéploiement, historisés).

Chaque décision de validation enregistre la version des paramètres appliquée.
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
        # Y-GPU juge chaque fiche (readme_cons §11) ; Y-Food applique son verdict. Une fiche sans photo est refusée
        # sans appel à Y-GPU. Au-delà de `escalate_after_attempts` essais sans réponse, « dashwood » est avisé.
        "require_image": True,
        "escalate_after_attempts": 10,
    },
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
        # Frais de livraison calculés par Y-Food : distance à vol d'oiseau × road_factor (approximation de la
        # distance par la route), puis forfait + prix au km + supplément par restaurant en plus, arrondi à 50 F.
        "road_factor": 1.5,
        "base_fee": 500,
        "per_km": 150,
        "extra_stop_fee": 200,
        "max_km": 30,
        "speed_kmh": 20,
    },
    "payments": {
        # Paiements centralisés : la plateforme garde une commission sur les plats (par commande) et sur la
        # livraison (par panier), puis reverse le reste au restaurant et à Y-Transit (services/settlement.py).
        "dish_commission_fixed": 100,
        "dish_commission_rate": 0,  # % du montant des plats, ajouté au fixe
        "delivery_commission_fixed": 100,
        "delivery_commission_rate": 0,
        "payout_every_hours": 24,  # un reversement groupé par bénéficiaire et par période
        "payout_min_amount": 500,  # en dessous, le solde attend la période suivante
        "payout_max_attempts": 5,
    },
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
    try:
        attempts = int((data.get("validation") or {})["escalate_after_attempts"])
        ttl = int(data["orders"]["reservation_ttl_min"])
        pttl = int(data["orders"]["proposal_ttl_min"])
    except (KeyError, TypeError, ValueError):
        raise DomainError("Structure des paramètres invalide.")
    if not 0 <= attempts <= 1000 or not 1 <= ttl <= 240 or not 1 <= pttl <= 240:
        raise DomainError("Valeurs hors limites (essais de 0 à 1000, délais de 1 à 240 minutes).")
    pay = data.get("payments") or {}
    try:
        rates = [float(pay.get("dish_commission_rate", 0)), float(pay.get("delivery_commission_rate", 0))]
        fixed = [float(pay.get("dish_commission_fixed", 0)), float(pay.get("delivery_commission_fixed", 0))]
        hours = int(pay.get("payout_every_hours", 24))
    except (TypeError, ValueError):
        raise DomainError("Paramètres de paiement invalides.")
    if any(not 0 <= r <= 50 for r in rates) or any(f < 0 for f in fixed) or not 1 <= hours <= 24 * 31:
        raise DomainError("Commission : taux de 0 à 50 %, montant fixe positif, période de 1 h à 31 jours.")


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
