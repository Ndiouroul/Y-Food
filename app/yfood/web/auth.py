"""Connexion, inscription client / professionnelle (lien email), activation, mot de passe, appareils,
notifications et rémunération GPU du compte."""
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for

from ..services import identity
from ..utils import DomainError
from .helpers import (auth_limiter, base_url, client_ip, login_account_limiter, login_ip_limiter, login_required,
                      safe_next)

bp = Blueprint("auth", __name__)


def login_session(user):
    session.clear()
    session.permanent = True
    s = identity.open_session(user, client_ip(), request.headers.get("User-Agent"))
    session["uid"], session["sid"], session["pwd"] = user.id, s.id, user.password_hash[-16:]


def home_for(user):
    from ..services import access, accounts
    if access.is_staff(user):
        return url_for("admin.home")
    if accounts.accounts_of(user) or access.my_establishments(user):
        return url_for("pro.home")
    return url_for("public.home")


@bp.route("/connexion", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(home_for(g.user))
    if request.method == "POST":
        ip = client_ip()
        account_key = f"{ip}:{(request.form.get('identifier') or '').strip().lower()[:120]}"
        if login_ip_limiter.blocked(ip) or login_account_limiter.blocked(account_key):
            abort(429)
        try:
            user = identity.authenticate(request.form.get("identifier"), request.form.get("password"))
        except DomainError:
            login_ip_limiter.hit(ip)
            login_account_limiter.hit(account_key)
            raise
        login_account_limiter.reset(account_key)
        login_session(user)
        flash(f"Bienvenue, {user.first_name or user.pseudo} !", "success")
        return redirect(safe_next(request.form.get("next")) or home_for(user))
    return render_template("auth/login.html", next=request.args.get("next", ""))


@bp.route("/deconnexion", methods=["POST"])
def logout():
    if g.user and session.get("sid"):
        try:
            identity.revoke_session(g.user, session["sid"])
        except DomainError:
            pass
    session.clear()
    flash("Vous êtes déconnecté.", "info")
    return redirect(url_for("public.home"))


@bp.route("/inscription", methods=["GET", "POST"])
def signup():
    """Compte client (ou professionnel avec ?pro=1) : email → lien de validation → identifiants choisis."""
    from ..services import referentials
    pro_mode = request.values.get("pro") == "1"
    if request.method == "POST":
        auth_limiter.check(f"signup:{client_ip()}")
        pro = None
        if pro_mode:
            pro = {"name": request.form.get("business_name"), "seller_class": request.form.get("seller_class"),
                   "activity_codes": request.form.getlist("activity_codes"), "legal_id": request.form.get("legal_id"),
                   "phone": request.form.get("phone")}
        identity.start_signup(request.form.get("email"), request.form.get("first_name"),
                              request.form.get("last_name"), base_url(), pro=pro)
        return render_template("auth/check_email.html", signup=True)
    return render_template("auth/signup.html", pro=pro_mode, seller_classes=referentials.SELLER_CLASSES,
                           activities=referentials.activities(), families=referentials.FAMILIES)


@bp.route("/activation/<token>", methods=["GET", "POST"])
def activate(token):
    try:
        _, user = identity.get_activation(token)
    except DomainError as exc:
        return render_template("auth/link_invalid.html", message=str(exc)), 400
    if request.method == "POST":
        auth_limiter.check(f"activate:{client_ip()}")
        user = identity.activate(token, request.form.get("pseudo"), request.form.get("password"),
                                 request.form.get("password2"), request.form.get("phone"))
        login_session(user)
        flash("Compte activé.", "success")
        return redirect(home_for(user))
    return render_template("auth/activate.html", email=user.email)


@bp.route("/mot-de-passe/oublie", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        auth_limiter.check(f"reset:{client_ip()}")
        identity.request_password_reset(request.form.get("identifier"), base_url())
        return render_template("auth/check_email.html")
    return render_template("auth/forgot.html")


@bp.route("/mot-de-passe/reinitialiser/<token>", methods=["GET", "POST"])
def reset(token):
    if request.method == "POST":
        auth_limiter.check(f"reset-do:{client_ip()}")
        try:
            identity.reset_password(token, request.form.get("password"), request.form.get("password2"))
        except DomainError as exc:
            if "lien" in str(exc):
                return render_template("auth/link_invalid.html", message=str(exc)), 400
            raise
        session.clear()
        flash("Mot de passe modifié. Vous pouvez vous connecter.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/reset.html")


@bp.route("/compte", endpoint="profile")
@bp.route("/compte/securite", methods=["GET", "POST"])
def security():
    if not g.user:
        return redirect(url_for("auth.login", next=request.path))
    if request.method == "POST":
        action = request.form.get("action")
        if action == "password":
            identity.change_password(g.user, request.form.get("current"), request.form.get("password"),
                                     request.form.get("password2"))
            flash("Mot de passe modifié.", "success")
        elif action == "revoke":
            identity.revoke_session(g.user, request.form.get("session_id"))
            flash("Appareil déconnecté.", "success")
        elif action == "regional":
            identity.set_regional(g.user, request.form.get("language"), request.form.get("timezone"),
                                  current_app.config.get("LANGUAGES"))
            flash("Préférences enregistrées.", "success")
        return redirect(url_for("auth.security"))
    from ..socle import regional
    return render_template("auth/security.html", sessions=identity.sessions(g.user), current_sid=session.get("sid"),
                           languages={c: regional.LANGUAGE_NAMES.get(c, c) for c in
                                      regional.available(current_app.config.get("LANGUAGES"))},
                           timezones=identity.TIMEZONES)


@bp.route("/compte/notifications", methods=["GET", "POST"])
@login_required
def notifications():
    from sqlalchemy import select, update
    from ..db import Session
    from ..models import Notification
    from ..utils import utcnow
    if request.method == "POST":
        Session.execute(update(Notification).where(Notification.user_id == g.user.id, Notification.read_at.is_(None))
                        .values(read_at=utcnow()))
        return redirect(url_for("auth.notifications"))
    rows = Session.scalars(select(Notification).where(Notification.user_id == g.user.id)
                           .order_by(Notification.created_at.desc()).limit(100)).all()
    return render_template("auth/notifications.html", rows=rows)


@bp.route("/compte/gpu", methods=["GET", "POST"])
@login_required
def gpu():
    """Allocation de GPU au Workshop Cloud et rémunération (portefeuille distinct, retraits)."""
    from ..services import gpu as gpu_svc
    if request.method == "POST":
        action = request.form.get("action")
        if action == "register":
            alloc = gpu_svc.register(g.user, request.form)
            flash(f"GPU enregistré. Identifiant à renseigner dans l'agent Workshop : {alloc.id}", "success")
        elif action in ("pause", "resume", "revoke"):
            gpu_svc.set_allocation_status(g.user, request.form.get("allocation_id"),
                                          {"pause": "paused", "resume": "active", "revoke": "revoked"}[action])
            flash("Allocation mise à jour.", "success")
        elif action == "withdraw":
            gpu_svc.request_withdrawal(g.user, request.form.get("amount"), request.form.get("method"),
                                       request.form.get("phone"))
            flash("Demande de retrait enregistrée.", "success")
        return redirect(url_for("auth.gpu"))
    return render_template("auth/gpu.html", balance=gpu_svc.balance(g.user.id), allocations=gpu_svc.allocations(g.user),
                           entries=gpu_svc.entries(g.user.id), withdrawals=gpu_svc.withdrawals(g.user),
                           kinds=gpu_svc.KINDS)
