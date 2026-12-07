"""Administration Y-Food /admin : qualification alimentaire, revue des validations IA, référentiels, packages,
paramètres versionnés, établissements, commandes et missions (supervision), paiements de la plateforme,
retraits GPU, avis, comptabilité, équipe, comptes, audit, observabilité."""
import json
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func, select

from ..db import Session
from ..models import (ApiRequestLog, AuditLog, BusinessAccount, Establishment, Item, JobRun, Order, OutboxEvent,
                      RoleAssignment, User, ValidationJob)
from ..services import (access, accounting_client, accounts, identity, orders, payments, quality, referentials,
                        settings, stats, transit, validation)
from ..utils import DomainError, utcnow
from .helpers import base_url

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.before_request
def _staff_only():
    user = g.get("user")
    if not user:
        return redirect(url_for("auth.login", next=request.full_path))
    if user.state != "active" or not access.is_staff(user):
        abort(404)
    return None


def need(*roles):
    if not access.has_role(g.user, *roles):
        abort(403)


def render(template, **ctx):
    return render_template(template, roles=access.ROLES, **ctx)


@bp.route("/")
def home():
    return render("admin/home.html", s=stats.platform_overview(),
                  to_qualify=len(accounts.accounts_to_qualify()), to_review=len(validation.review_queue()),
                  pending_payments=len(payments.platform_pending()))


# ------------------------------------------------------------------ qualification alimentaire
@bp.route("/qualification", methods=["GET", "POST"])
def qualification():
    need("admin", "moderator")
    if request.method == "POST":
        accounts.qualify(g.user, request.form.get("account_id"), request.form.get("decision"), request.form.get("note"))
        flash("Décision enregistrée.", "success")
        return redirect(url_for("admin.qualification"))
    return render("admin/qualification.html", rows=accounts.accounts_to_qualify(),
                  classes=referentials.SELLER_CLASSES, activities=referentials.activity_map(),
                  recent=Session.scalars(select(BusinessAccount).order_by(BusinessAccount.created_at.desc())
                                         .limit(50)).all())


# ------------------------------------------------------------------ validations IA à revoir
@bp.route("/validations", methods=["GET", "POST"])
def validations():
    need("admin", "moderator")
    if request.method == "POST":
        validation.human_review(g.user, request.form.get("job_id"), request.form.get("decision"),
                                request.form.get("note"))
        flash("Revue enregistrée.", "success")
        return redirect(url_for("admin.validations"))
    queue = validation.review_queue()
    return render("admin/validations.html", queue=queue, items={j.id: Session.get(Item, j.item_id) for j in queue},
                  recent=Session.scalars(select(ValidationJob).order_by(ValidationJob.created_at.desc()).limit(40)).all(),
                  categories={c.code: c for c in referentials.categories(False)})


# ------------------------------------------------------------------ référentiels et paramètres
@bp.route("/referentiels", methods=["GET", "POST"])
def referentials_page():
    need("admin", "moderator")
    if request.method == "POST":
        f = request.form
        kind = f.get("ref")
        if kind == "activity":
            referentials.save_activity(g.user, f, f.get("id") or None)
        elif kind == "category":
            referentials.save_category(g.user, f, f.get("id") or None)
        elif kind == "plan":
            referentials.save_plan(g.user, f.get("id"), f)
        else:
            abort(400)
        flash("Référentiel mis à jour.", "success")
        return redirect(url_for("admin.referentials_page"))
    return render("admin/referentials.html", activities=referentials.activities(False),
                  categories=referentials.categories(False), plans=referentials.plans(False),
                  kinds=referentials.KINDS, families=referentials.FAMILIES)


@bp.route("/parametres", methods=["GET", "POST"])
def settings_page():
    need("admin", "moderator", "accountant")
    if request.method == "POST":
        need("admin")
        try:
            data = json.loads(request.form.get("data") or "")
        except ValueError:
            raise DomainError("JSON invalide.")
        settings.publish(g.user, data, request.form.get("note"))
        flash("Nouvelle version des paramètres publiée.", "success")
        return redirect(url_for("admin.settings_page"))
    return render("admin/settings.html", current=json.dumps(settings.current(), indent=2, ensure_ascii=False),
                  versions=settings.versions())


# ------------------------------------------------------------------ établissements et commandes
@bp.route("/etablissements", methods=["GET", "POST"])
def establishments():
    if request.method == "POST":
        need("admin", "moderator")
        f = request.form
        if f.get("action") == "suspend":
            accounts.suspend(g.user, f.get("establishment_id"), f.get("reason"))
            flash("Établissement suspendu.", "success")
        return redirect(url_for("admin.establishments", q=f.get("q", "")))
    q = (request.args.get("q") or "").strip()[:60]
    query = select(Establishment).order_by(Establishment.created_at.desc()).limit(200)
    if q:
        query = query.where(func.lower(Establishment.name).like(f"%{q.lower()}%"))
    rows = Session.scalars(query).all()
    return render("admin/establishments.html", rows=rows, q=q, statuses={e.id: accounts.public_status(e) for e in rows})


@bp.route("/commandes")
def orders_page():
    need("admin", "support", "moderator")
    status = request.args.get("statut") or None
    query = select(Order).order_by(Order.created_at.desc()).limit(200)
    if status:
        query = query.where(Order.status == status)
    q = (request.args.get("q") or "").strip()[:30]
    if q:
        query = query.where(Order.number.like(f"%{q}%"))
    return render("admin/orders.html", rows=Session.scalars(query).all(), labels=orders.LABELS, status=status or "", q=q)


@bp.route("/commandes/<order_id>")
def order_page(order_id):
    need("admin", "support", "moderator")
    order = Session.get(Order, order_id) or abort(404)
    mission = transit.mission_of(order)
    return render("admin/order.html", order=order, labels=orders.LABELS, events=orders.events(order),
                  pays=orders.payments_of(order), mission=mission, mission_labels=transit.STATUS_LABELS,
                  transit_events=transit.events_of(mission) if mission else [])


@bp.route("/transit")
def transit_page():
    need("admin", "support")
    return render("admin/transit.html", missions=transit.missions(None, request.args.get("statut") or None),
                  labels=transit.STATUS_LABELS, configured=transit.configured(), status=request.args.get("statut", ""))


# ------------------------------------------------------------------ paiements de la plateforme, retraits GPU
@bp.route("/paiements", methods=["GET", "POST"])
def payments_page():
    need("admin", "accountant")
    if request.method == "POST":
        f = request.form
        if f.get("action") == "confirm":
            payments.confirm_platform_payment(g.user, f.get("payment_id"), f.get("reference"))
            flash("Paiement confirmé.", "success")
        return redirect(url_for("admin.payments_page"))
    pending = payments.platform_pending()
    ids = {p.payer_user_id for p in pending}
    return render("admin/payments.html", pending=pending, methods=payments.METHODS,
                  users={u.id: u for u in Session.scalars(select(User).where(User.id.in_(ids or {""})))},
                  account_names={a.id: a.name for a in Session.scalars(select(BusinessAccount).where(
                      BusinessAccount.id.in_({p.account_id for p in pending} or {""})))})


@bp.route("/avis", methods=["GET", "POST"])
def ratings():
    need("admin", "moderator")
    if request.method == "POST":
        quality.moderate(g.user, request.form.get("rating_id"), request.form.get("status"), request.form.get("note"))
        flash("Avis modéré.", "success")
        return redirect(url_for("admin.ratings"))
    return render("admin/ratings.html", rows=quality.recent_for_moderation())


# ------------------------------------------------------------------ comptabilité (plateforme et établissements)
@bp.route("/comptabilite", methods=["GET", "POST"])
def accounting():
    need("admin", "accountant")
    if request.method == "POST":
        f = request.form
        op = f.get("op")
        params = {"close": {"day": f.get("day")}, "integrity": {},
                  "reverse": {"seq": f.get("seq"), "reason": f.get("reason")},
                  "resolve": {"id": f.get("id"), "status": f.get("status"), "resolution": f.get("resolution")},
                  "declare": {"day": f.get("day"), "account": f.get("account"), "amount": f.get("amount")}}.get(op)
        if params is None:
            abort(400)
        accounting_client.call(op, params, g.user)
        flash("Opération comptable effectuée.", "success")
        return redirect(url_for("admin.accounting", scope_id=f.get("scope_id", "")))
    filters = accounting_client.scope_filters(g.user, {"scope_id": request.args.get("scope_id")})
    params = {"start": request.args.get("start"), "end": request.args.get("end"), **filters}
    names = {e.id: e.name for e in Session.scalars(select(Establishment))}
    names["platform"] = "Plateforme Y-Food"
    return render("admin/accounting.html", data=accounting_client.call("dashboard", params, g.user),
                  report=accounting_client.call("report", {**params, "group_by": "scope_id"}, g.user),
                  journal=accounting_client.call("journal", {"limit": 100, **filters}, g.user),
                  anomalies=accounting_client.call("anomalies", {}, g.user),
                  closures=accounting_client.call("closures", {}, g.user), names=names, params=params,
                  status=accounting_client.call("status", {}, g.user))


# ------------------------------------------------------------------ équipe, comptes, audit, observabilité
@bp.route("/equipe", methods=["GET", "POST"])
def team():
    need("admin")
    if request.method == "POST":
        f = request.form
        if f.get("action") == "invite":
            expires = None
            if f.get("expires_on"):
                from datetime import datetime
                try:
                    expires = datetime.strptime(f["expires_on"], "%Y-%m-%d")
                except ValueError:
                    raise DomainError("Date d'expiration invalide.")
            identity.invite_staff(g.user, f.get("email"), f.get("role"), "global", None, base_url(), expires)
            flash("Rôle attribué.", "success")
        elif f.get("action") == "revoke":
            identity.revoke_role(g.user, f.get("assignment_id"))
            flash("Rôle retiré.", "success")
        return redirect(url_for("admin.team"))
    rows = Session.scalars(select(RoleAssignment).where(RoleAssignment.active.is_(True))
                           .order_by(RoleAssignment.created_at)).all()
    return render("admin/team.html", rows=rows, users={r.user_id: Session.get(User, r.user_id) for r in rows})


@bp.route("/comptes", methods=["GET", "POST"])
def users():
    need("admin", "support")
    if request.method == "POST":
        identity.set_account_state(g.user, request.form.get("user_id"), request.form.get("state"),
                                   request.form.get("reason"))
        flash("Compte mis à jour.", "success")
        return redirect(url_for("admin.users", q=request.form.get("q", "")))
    q = (request.args.get("q") or "").strip()[:80].lower()
    query = select(User).order_by(User.created_at.desc()).limit(100)
    if q:
        query = query.where(func.lower(User.email).like(f"%{q}%") | func.lower(User.pseudo).like(f"%{q}%"))
    return render("admin/users.html", rows=Session.scalars(query).all(), q=q)


@bp.route("/audit")
def audit_log():
    need("admin", "accountant")
    return render("admin/audit.html", rows=Session.scalars(select(AuditLog).order_by(AuditLog.created_at.desc())
                                                          .limit(300)).all())


@bp.route("/observabilite", methods=["GET", "POST"])
def observability():
    need("admin", "support")
    from ..services import platform
    if request.method == "POST":
        if not g.user.is_system:  # sauvegardes : administrateur système (dashwood) uniquement
            abort(403)
        platform.request_action(g.user, request.form.get("action", ""), request.form.get("name", ""))
        flash("Demande transmise au worker de sauvegarde.", "success")
        return redirect(url_for("admin.observability"))
    since = utcnow() - timedelta(hours=24)
    api = Session.execute(select(ApiRequestLog.status_code, func.count(), func.avg(ApiRequestLog.duration_ms))
                          .where(ApiRequestLog.created_at >= since).group_by(ApiRequestLog.status_code)).all()
    return render("admin/observability.html", api=api,
                  jobs=Session.scalars(select(JobRun).order_by(JobRun.started_at.desc()).limit(20)).all(),
                  outbox=Session.scalar(select(func.count()).select_from(OutboxEvent)) or 0,
                  last_events=Session.scalars(select(OutboxEvent).order_by(OutboxEvent.seq.desc()).limit(30)).all(),
                  accounting=accounting_client.call("status", {}, g.user) if access.has_role(g.user, "admin")
                  else None, backups=platform.overview() if g.user.is_system else None, can_run_backups=g.user.is_system,
                  acc_backups=_safe_call("backups") if g.user.is_system else None)


def _safe_call(op):
    try:
        return accounting_client.call(op, {}, g.user)
    except Exception:
        return None


@bp.route("/validations-ia")
def ai_reviews():
    """Validation par l'IA (Y-GPU) des structures, établissements et autres éléments créés ou modifiés."""
    need("admin", "moderator")
    from ..socle import autoreview
    status = request.args.get("statut") or None
    return render("admin/ai_reviews.html", rows=autoreview.recent(Session, 300, status),
                  labels=autoreview.STATUS_LABELS, current=status or "",
                  filters=("rejected", "review_required", "pending", "unavailable", "accepted"))
