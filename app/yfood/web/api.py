"""API technique /api/v1 (aucun cookie de session ; CSRF exempté, chaque route a sa propre authentification).

- webhooks Y-Transit (signature HMAC horodatée) et opérateurs de paiement (HMAC du corps) ;
- contributions GPU poussées par le Workshop Cloud / GPUServeur (jeton de service) ;
- gestion locale hors connexion : instantané et synchronisation par appareil (jeton d'appareil révocable) ;
- santé et métriques Prometheus (jeton de service).
Enveloppe unique : {success, code, message, data, error, request_id}.
"""
import hashlib
import json
import hmac
import time
import uuid

from flask import Blueprint, Response, current_app, g, jsonify, request
from sqlalchemy import func, select

from ..db import Session
from ..models import ApiRequestLog, GpuAllocation, Order, OutboxEvent, TransitMission
from ..services import gpu, local, payments, transit
from ..utils import DomainError, Forbidden, NotFound
from .helpers import RateLimiter, client_ip

bp = Blueprint("api", __name__, url_prefix="/api/v1")
anon_limiter = RateLimiter("api_anon", limit=120, window=60)
device_limiter = RateLimiter("api_device", limit=600, window=60)


def _rid():
    if not getattr(g, "request_id", None):
        g.request_id = "req_" + uuid.uuid4().hex[:20]
    return g.request_id


def envelope(data=None, code="ok", message="", status=200):
    return jsonify({"success": status < 400, "code": code, "message": message, "data": data, "error": None,
                    "request_id": _rid()}), status


def envelope_error(status, code, message, details=None):
    return jsonify({"success": False, "code": code, "message": message, "data": None,
                    "error": {"code": code, "message": message, "details": details or {}},
                    "request_id": _rid()}), status


@bp.before_request
def _start():
    g.t0 = time.monotonic()
    g.api_client = ""
    if anon_limiter.blocked(client_ip()):
        return envelope_error(429, "rate_limited", "Trop de requêtes.")
    anon_limiter.hit(client_ip())
    return None


@bp.after_request
def _log(resp):
    resp.headers["X-Request-ID"] = _rid()
    resp.headers["Cache-Control"] = "no-store"
    try:
        Session.add(ApiRequestLog(request_id=_rid(), client=g.get("api_client", "")[:40], method=request.method,
                                  path=request.path[:160], status_code=resp.status_code,
                                  duration_ms=int((time.monotonic() - g.get("t0", time.monotonic())) * 1000)))
        Session.commit()
    except Exception:
        Session.rollback()
    return resp


def _bearer():
    auth = request.headers.get("Authorization", "")
    return auth[7:].strip() if auth.startswith("Bearer ") else ""


def _service():
    expected = current_app.config.get("SERVICE_TOKEN") or ""
    if not expected or not hmac.compare_digest(_bearer().encode(), expected.encode()):
        raise Forbidden("Jeton de service invalide.")
    g.api_client = "service"


def _body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise DomainError("Corps JSON (objet) attendu.")
    return data


@bp.route("/health")
def health():
    Session.execute(select(1))
    return envelope({"status": "ok", "transit": transit.configured()})


# ------------------------------------------------------------------ webhooks entrants
@bp.route("/webhooks/ytransit", methods=["POST"])
def ytransit_webhook():
    g.api_client = "ytransit"
    raw = request.get_data(cache=False)
    if len(raw) > 64 * 1024:
        raise DomainError("Événement trop volumineux.")
    result = transit.handle_webhook(raw, request.headers.get("X-YTransit-Signature"))
    return envelope({"result": result}, "received")


@bp.route("/webhooks/payments/<provider>", methods=["POST"])
def payment_webhook(provider):
    g.api_client = provider[:20]
    raw = request.get_data(cache=False)
    if len(raw) > 32 * 1024:
        raise DomainError("Notification trop volumineuse.")
    pay = payments.provider_webhook(provider, raw, request.headers.get("X-Signature"))
    return envelope({"reference": pay.reference, "status": pay.status}, "received")


# ------------------------------------------------------------------ Workshop Cloud : rémunération GPU
@bp.route("/gpu/contributions", methods=["POST"])
def gpu_contribution():
    _service()
    data = _body()
    alloc = Session.get(GpuAllocation, str(data.get("allocation_id") or ""))
    if not alloc or alloc.status == "revoked":
        raise NotFound("Allocation inconnue ou révoquée.")
    details = {"allocation_id": alloc.id, "gpu_seconds": str(data.get("gpu_seconds") or "")[:20],
               "task": str(data.get("task") or "")[:40]}
    entry, created = gpu.credit_contribution(str(data.get("reference") or ""), alloc.user_id, data.get("amount"),
                                             details)
    return envelope({"entry_id": entry.id, "duplicate": not created}, "credited" if created else "duplicate",
                    status=201 if created else 200)


# ------------------------------------------------------------------ gestion locale
def _device():
    # Clé de limitation dérivée du jeton (jamais le jeton lui-même dans Redis).
    bucket = hashlib.sha256(_bearer().encode()).hexdigest()[:24]
    if device_limiter.blocked(bucket):
        raise DomainError("Trop de requêtes.")
    device_limiter.hit(bucket)
    dev, user, est = local.authenticate(_bearer())
    g.api_client = f"device:{dev.id}"
    return dev, user, est


@bp.route("/local/snapshot")
def local_snapshot():
    dev, user, est = _device()
    return envelope(local.snapshot(dev, user, est))


@bp.route("/local/sync", methods=["POST"])
def local_sync():
    dev, user, est = _device()
    data = _body()
    batch = local.sync(dev, user, est, data.get("batch_key"), data.get("operations"))
    return envelope({"batch_key": data.get("batch_key"), "received": batch.received, "applied": batch.applied,
                     "rejected": batch.rejected, "snapshot": local.snapshot(dev, user, est)}, "synced")


# ------------------------------------------------------------------ métriques
@bp.route("/ygpu/callback", methods=["POST"])
def ygpu_callback():
    """Rappel signé de Y-GPU (fin d'analyse) : la tâche en attente est réinterrogée au prochain cycle."""
    from ..models import ValidationJob
    from ..socle import ygpu_client
    g.api_client = "ygpu"
    raw = request.get_data(cache=False)
    if len(raw) > 256 * 1024 or not ygpu_client.verify_callback(
            current_app.config.get("YGPU_CALLBACK_SECRET") or "", raw, request.headers.get("X-YGPU-Timestamp"),
            request.headers.get("X-YGPU-Signature")):
        raise Forbidden("Rappel non authentifié.")
    try:
        data = json.loads(raw)
    except ValueError:
        raise DomainError("JSON invalide.")
    job = Session.scalar(select(ValidationJob).where(ValidationJob.request_id == str(data.get("request_id") or "")))
    known = bool(job and job.engine == "ygpu-pending")
    if known:
        job.status = "queued"
    return envelope({"known": known}, "received")


@bp.route("/metrics")
def metrics():
    _service()
    lines = []
    for status, n in Session.execute(select(Order.status, func.count()).group_by(Order.status)):
        lines.append(f'yfood_orders_total{{status="{status}"}} {n}')
    for status, n in Session.execute(select(TransitMission.status, func.count()).group_by(TransitMission.status)):
        lines.append(f'yfood_transit_missions_total{{status="{status}"}} {n}')
    lines.append(f"yfood_outbox_events_total {Session.scalar(select(func.count()).select_from(OutboxEvent)) or 0}")
    from ..services import platform
    return Response(platform.metrics(lines), mimetype="text/plain; version=0.0.4")
