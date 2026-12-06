"""Accès de l'application principale au service comptable.

- production : appels HTTP internes (ACCOUNTING_URL + jeton de service) ;
- développement / tests : appel direct du module comptable (sa base reste distincte : tables acc_*).
Les droits sont vérifiés ici (côté application principale) avant tout appel.
"""
import requests
from flask import current_app

from ..db import get_engine
from ..utils import DomainError
from . import access

_local_ready = {"url": None}


def _local():
    from ..accounting import db as acc_db, ledger
    url = current_app.config["ACCOUNTING_DATABASE_URL"]
    if _local_ready["url"] != url:
        acc_db.init(url)
        acc_db.create_all()
        _local_ready["url"] = url
    ledger.settings["signing_key"] = current_app.config.get("ACCOUNTING_SIGNING_KEY") or current_app.config["SECRET_KEY"]
    ledger.settings["timezone"] = current_app.config.get("TIMEZONE", "Africa/Dakar")


def sync():
    """Mode local uniquement : comptabilise immédiatement les événements en attente."""
    if current_app.config.get("ACCOUNTING_URL"):
        return 0
    _local()
    from ..accounting import consumer
    from ..accounting.db import AccSession
    from ..db import Session
    Session.commit()
    try:
        count = consumer.poll_outbox(get_engine()) + consumer.retry_marked(get_engine())
        AccSession.commit()
        return count
    finally:
        AccSession.remove()


def call(op, params=None, actor=None):
    actor_id = getattr(actor, "id", None) or "system"
    url = current_app.config.get("ACCOUNTING_URL")
    if url:
        try:
            resp = requests.post(f"{url}/api/{op}", json={"params": params or {}, "actor": actor_id}, timeout=15,
                                 headers={"Authorization": f"Bearer {current_app.config['ACCOUNTING_API_TOKEN']}"})
        except requests.RequestException:
            raise DomainError("Service comptable momentanément indisponible.")
        data = resp.json() if resp.headers.get("Content-Type", "").startswith("application/json") else {}
        if resp.status_code >= 400:
            raise DomainError(data.get("error") or "Erreur du service comptable.")
        return data
    sync()
    _local()
    from ..accounting.api import dispatch
    from ..accounting.db import AccSession
    try:
        return dispatch(op, params or {}, actor_id)
    finally:
        AccSession.remove()


# ------------------------------------------------------------------ droits
def can_view(user):
    """Comptabilité de la plateforme et de tous les établissements : administration et comptabilité Y-Food."""
    return access.has_role(user, "admin", "accountant")


def can_write(user):
    return access.has_role(user, "admin", "accountant")


def scope_filters(user, requested):
    filters = {k: v for k, v in (requested or {}).items() if v}
    if not can_view(user):
        raise DomainError("Périmètre comptable non autorisé.")
    return filters


def establishment_filters(user, est, requested=None):
    """Comptabilité propre à un établissement : propriétaire ou poste disposant de « reports.view »."""
    access.require_perm(user, est, "reports.view")
    filters = {k: v for k, v in (requested or {}).items() if v and k != "scope_id"}
    filters["scope_id"] = est.id
    return filters


def owner_filters(user, requested=None):
    """Vue consolidée d'un propriétaire possédant plusieurs établissements (README 1 §10)."""
    ids = [e.id for e in access.my_establishments(user) if access.is_owner(user, e)]
    if not ids:
        raise DomainError("Aucun établissement dont vous êtes propriétaire.")
    wanted = (requested or {}).get("scope_id")
    filters = {k: v for k, v in (requested or {}).items() if v and k != "scope_id"}
    filters["scope_id"] = wanted if wanted in ids else ids
    return filters
