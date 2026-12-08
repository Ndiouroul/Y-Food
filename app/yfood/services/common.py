"""Briques transverses : audit, outbox d'événements, numérotation, notifications, tâches uniques."""
import logging
import uuid

from flask import g, has_request_context, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..db import Session, lock_row
from ..models import AuditLog, Counter, JobRun, Notification, OutboxEvent, User
from ..utils import utcnow

log = logging.getLogger("yfood")
SECRET_FIELDS = {"password", "password_hash", "token", "token_hash", "secret", "secret_hash", "code", "pickup_code",
                 "delivery_code", "secret_encrypted"}


def correlation_id():
    if has_request_context():
        if not getattr(g, "correlation_id", None):
            g.correlation_id = (request.headers.get("X-Correlation-ID") or "")[:40] or uuid.uuid4().hex
        return g.correlation_id
    return ""


def _clean(data):
    return {k: (str(v) if v is not None else None) for k, v in (data or {}).items() if k not in SECRET_FIELDS}


def audit(actor, action, resource_type, resource_id="", before=None, after=None, reason="", actor_type=None):
    """Trace une opération sensible (§21.5). Les champs secrets sont toujours exclus."""
    origin = ""
    if has_request_context():
        origin = f"{request.remote_addr or ''} {request.method} {request.path}"[:80]
    actor_id = getattr(actor, "id", actor)
    if actor_type is None:
        actor_type = "partner" if str(actor_id or "").startswith("ptn_") else ("user" if actor_id else "system")
    Session.add(AuditLog(actor_type=actor_type, actor_id=actor_id, action=action, resource_type=resource_type,
                         resource_id=str(resource_id or ""), before=_clean(before), after=_clean(after),
                         reason=(reason or "")[:255], correlation_id=correlation_id(), origin=origin))


def _jsonable(value):
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return str(value)


def emit(event_type, entity_id="", /, **payload):
    """Écrit l'événement métier dans l'outbox, dans la même transaction que l'opération (§18.7)."""
    ev = OutboxEvent(id=str(uuid.uuid4()), event_type=event_type, entity_id=str(entity_id or ""),
                     correlation_id=correlation_id(), payload={k: _jsonable(v) for k, v in payload.items()})
    Session.add(ev)
    return ev


def next_number(prefix):
    """Numéro unique et lisible : PREFIX-AAAA-000001 (compteur verrouillé)."""
    name = f"{prefix}-{utcnow().year}"
    counter = Session.scalar(lock_row(select(Counter).where(Counter.name == name)))
    if counter is None:
        try:
            with Session.begin_nested():
                counter = Counter(name=name, value=0)
                Session.add(counter)
                Session.flush()
        except IntegrityError:
            counter = Session.scalar(lock_row(select(Counter).where(Counter.name == name)))
    counter.value += 1
    Session.flush()
    return f"{name}-{counter.value:06d}"


def notify(user_id, category, title, body="", link="", email=False, sms=False, dedup_key=None, whatsapp=False):
    """Notification interne (+ email / SMS / WhatsApp facultatifs). Jamais une preuve de transaction (§23).
    WhatsApp : seulement si la personne l'a accepté ; le message part avec le worker (send_whatsapp_pending)."""
    if not user_id:
        return None
    if dedup_key and Session.scalar(select(Notification.id).where(Notification.dedup_key == dedup_key)):
        return None
    n = Notification(user_id=user_id, category=category, title=title[:200], body=body, link=link, dedup_key=dedup_key,
                     whatsapp_status="pending" if whatsapp else "")
    Session.add(n)
    if email or sms:
        user = Session.get(User, user_id)
        from . import mailer
        if email and user and user.email:
            mailer.send_email(user.email, title, "notification", title=title, body=body, link=link, text=body)
        if sms and user and user.phone:
            mailer.send_sms(user.phone, f"Y-Food : {title}")
    return n


def send_whatsapp_pending(limit=50):
    """Worker : copie WhatsApp des notifications importantes (modèle utilitaire WHATSAPP_NOTIFY_TEMPLATE)."""
    from flask import current_app

    from ..socle import whatsapp
    cfg = current_app.config
    rows = Session.scalars(lock_row(select(Notification).where(Notification.whatsapp_status == "pending")
                                    .order_by(Notification.created_at).limit(limit), skip_locked=True)).all()
    if not rows:
        return 0
    template = cfg.get("WHATSAPP_NOTIFY_TEMPLATE") or "notification"
    base = (cfg.get("FRONTEND_BASE_URL") or cfg.get("PUBLIC_BASE_URL") or "").rstrip("/")
    sent = 0
    for n in rows:
        user = Session.get(User, n.user_id)
        if not whatsapp.configured(cfg) or not user or not user.whatsapp_opt_in or not user.phone:
            n.whatsapp_status = "skipped"
            continue
        ok = whatsapp.send_template(cfg, user.phone, template,
                                    [n.title, (n.body or "-")[:900], f"{base}{n.link}" if n.link else base])
        n.whatsapp_status = "sent" if ok else "failed"
        sent += int(ok)
    return sent


def system_admin_ids():
    """Administrateur système « dashwood » (socle/sysaccount) : destinataire des cas que Y-GPU ne sait pas trancher.
    À défaut (base sans compte système), les administrateurs de la plateforme."""
    from ..models import RoleAssignment
    ids = Session.scalars(select(User.id).where(User.is_system.is_(True))).all()
    return ids or Session.scalars(select(RoleAssignment.user_id).where(RoleAssignment.role == "admin",
                                                                       RoleAssignment.active.is_(True))).all()


def notify_many(user_ids, *args, **kwargs):
    for uid in {u for u in user_ids if u}:
        kw = dict(kwargs)
        if kw.get("dedup_key"):
            kw["dedup_key"] = f"{kw['dedup_key']}:{uid}"
        notify(uid, *args, **kw)


def claim_job(job, key):
    """Exécution unique d'une tâche (clé unique), même avec plusieurs workers."""
    try:
        with Session.begin_nested():
            run = JobRun(job=job, key=key)
            Session.add(run)
            Session.flush()
        return run
    except IntegrityError:
        return None


def finish_job(run, **details):
    if run:
        run.status, run.finished_at, run.details = "done", utcnow(), details
