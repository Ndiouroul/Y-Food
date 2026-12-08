"""Y-Food — application Flask (backend opérationnel + rendu des pages)."""
import logging
import os

from flask import Flask, flash, g, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config, check_production
from .db import Session, advisory_lock, create_all, get_engine, init_engine
from .utils import DomainError

csrf = CSRFProtect()
STARTUP_LOCK = 7340004

# Aucun script tiers ni inline : seuls les fichiers servis par Y-Food s'exécutent.
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com",
    "font-src 'self' data: https://fonts.gstatic.com https://cdnjs.cloudflare.com",
    "img-src 'self' data: blob:",
    "media-src 'self' blob:",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
    "form-action 'self'",
])


def create_app(**overrides):
    cfg = Config(**overrides)
    base = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    app = Flask(__name__, template_folder=os.path.join(base, "templates"), static_folder=os.path.join(base, "static"))
    app.config.update(cfg.as_dict())
    proxies = app.config.get("TRUSTED_PROXY_COUNT", 0)
    if proxies > 0:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies, x_host=proxies)
    os.makedirs(app.config["STORAGE_PATH"], exist_ok=True)
    from .socle import observability, versioning
    observability.install(app, "y-food", app.config.get("REDIS_URL"), prefix="yfood")
    versioning.install(app)
    check_production(app.config)

    init_engine(app.config["DATABASE_URL"], app.config.get("DB_ECHO", False))
    csrf.init_app(app)

    from .web import filters
    filters.register(app)

    from .web.admin import bp as admin_bp
    from .web.api import bp as api_bp
    from .web.auth import bp as auth_bp
    from .web.pro import bp as pro_bp
    from .web.public import bp as public_bp
    from .web.v1 import bp as v1_bp
    for blueprint in (public_bp, auth_bp, pro_bp, admin_bp, api_bp, v1_bp):
        app.register_blueprint(blueprint)
    csrf.exempt(v1_bp)  # front-end séparé / mobile : jeton Bearer, jamais de cookie de session
    from .services import reviews
    reviews.setup()  # tout élément créé ou modifié est soumis à Y-GPU
    csrf.exempt(api_bp)  # API : webhooks signés, jetons de service / d'appareil, jamais de cookie de session

    from .models import User

    cors = {o.strip().rstrip("/") for o in (app.config.get("CORS_ORIGINS") or "").split(",") if o.strip()}

    @app.before_request
    def cors_preflight():
        # Application mobile (Capacitor) et front-end servi depuis une autre origine : liste blanche CORS_ORIGINS.
        if request.method == "OPTIONS" and request.path.startswith("/api/v1/"):
            from flask import make_response
            return make_response("", 204)
        return None

    @app.after_request
    def cors_headers(response):
        origin = request.headers.get("Origin", "")
        if origin and origin.rstrip("/") in cors and request.path.startswith(("/api/v1/", "/media/")):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
            response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, Idempotency-Key"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            response.headers["Access-Control-Max-Age"] = "600"
        return response

    @app.before_request
    def legacy_pages_to_frontend():
        """Les anciennes pages serveur que le front-end couvre renvoient vers lui (carte, onglets, nouveaux
        parcours). Restent servies ici : activation, mot de passe, stocks, achats, approvisionnement, statistiques,
        appareils, administration."""
        front = (app.config.get("FRONTEND_BASE_URL") or "").rstrip("/")
        if not front or app.config.get("TESTING") or request.method != "GET":
            return None
        target = legacy_target(request.path)
        if target is None:
            return None
        from flask import redirect
        return redirect(front + target, 302)

    @app.before_request
    def load_user():
        g.user = None
        g.api_session = None
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer yfu_"):
            from .services import identity
            g.user, g.api_session = identity.user_for_token(auth[7:].strip())
            uid = None
        else:
            uid = session.get("uid")
        if uid:
            user = Session.get(User, uid)
            from .services import identity
            if user and user.state in ("active", "active_incomplete") and user.password_hash \
                    and session.get("pwd") == user.password_hash[-16:] \
                    and identity.session_valid(session.get("sid"), user.id):
                g.user = user
            else:
                session.clear()
        from .socle import regional
        langs = regional.available(app.config.get("LANGUAGES"))
        g.lang = regional.negotiate(request.headers.get("Accept-Language"), langs,
                                    getattr(g.user, "language", None) or session.get("lang"))
        g.tz = getattr(g.user, "timezone", None) or app.config.get("TIMEZONE", "Africa/Dakar")

    @app.after_request
    def commit_and_secure(response):
        if response.status_code < 400:
            Session.commit()
        else:
            Session.rollback()
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(self), payment=()")
        response.headers.setdefault("Content-Security-Policy", CSP)
        if g.get("user") or request.path.startswith(("/pro", "/admin", "/api/", "/commande", "/compte")):
            response.headers.setdefault("Cache-Control", "no-store")
        if request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.teardown_appcontext
    def remove_session(exc=None):
        if exc:
            Session.rollback()
        Session.remove()

    def wants_json():
        return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"

    @app.errorhandler(DomainError)
    def domain_error(exc):
        Session.rollback()
        if wants_json():
            from .web.api import envelope_error
            return envelope_error(exc.status, type(exc).__name__.lower(), str(exc))
        if request.method == "GET" and exc.status in (403, 404):
            return render_template("errors/error.html", code=exc.status, message=str(exc)), exc.status
        flash(str(exc), "error")
        ref = request.referrer
        target = ref if ref and ref.startswith(request.host_url) else url_for("public.home")
        return redirect(target)

    @app.errorhandler(CSRFError)
    def csrf_error(exc):
        Session.rollback()
        flash("Votre session a expiré. Merci de recommencer.", "error")
        ref = request.referrer
        return redirect(ref if ref and ref.startswith(request.host_url) else url_for("public.home"))

    for code, message in ((404, "Page introuvable."), (403, "Accès refusé."), (401, "Authentification requise."),
                          (413, "Fichier trop volumineux."), (429, "Trop de tentatives, réessayez plus tard."),
                          (500, "Une erreur interne est survenue.")):
        def handler(exc, code=code, message=message):
            Session.rollback()
            if wants_json():
                from .web.api import envelope_error
                return envelope_error(code, f"http_{code}", message)
            return render_template("errors/error.html", code=code, message=message), code
        app.register_error_handler(code, handler)

    from .cli import register_cli
    register_cli(app)

    if app.config.get("AUTO_MIGRATE"):
        with app.app_context(), advisory_lock(get_engine(), STARTUP_LOCK):
            initialize(app)
    # Formulaires AJAX (connexion, inscription…) : réponses JSON sans rechargement ; enregistré en dernier pour
    # passer avant les en-têtes de sécurité, qui s'appliquent donc aussi aux réponses JSON.
    from .socle import ajaxforms
    ajaxforms.init_app(app)
    # Compte système « dashwood » : jamais créé à la main, invisible pour les autres utilisateurs.
    from .socle import sysaccount
    from .models import User as _SysUser
    from .utils import DomainError as _SysError
    sysaccount.install(app, _SysUser, _SysError)
    return app


def initialize(app):
    """Schéma, référentiels, compte de direction et (optionnel) données de démonstration. Idempotent."""
    from .services import identity, referentials, settings
    create_all()
    from .services import platform
    platform.upgrade()
    settings.ensure_default()
    referentials.ensure_defaults()
    # Compte système « dashwood » : le propriétaire défini par l'environnement est promu une seule fois.
    from .socle import sysaccount
    from .models import User as _User
    with sysaccount.creating():
        sysaccount.promote(Session, _User, identity.ensure_owner(app.config))
    if app.config.get("SEED_DEMO") and not app.config.get("TESTING"):
        from .seed import seed_demo
        seed_demo()
    Session.commit()
    Session.remove()


_BOARDS = {"caisse": "caisse", "cuisine": "cuisine", "service": "service", "retrait": "retrait",
           "livraisons": "livraison"}


def legacy_target(path):
    """Page du front-end équivalente à une ancienne page serveur (None : la page serveur reste servie)."""
    import re
    fixed = {"/": "/", "/connexion": "/connexion", "/inscription": "/connexion?inscription=1", "/mot-de-passe/oublie": "/mot-de-passe-oublie", "/mes-commandes": "/commandes",
             "/compte": "/parametres/profil", "/pro/": "/pro/etablissements", "/pro": "/pro/etablissements"}
    if path in fixed:
        return fixed[path]
    m = re.fullmatch(r"/mot-de-passe/reinitialiser/([^/]+)", path)
    if m:
        return path
    m = re.fullmatch(r"/e/([^/]+)/?", path)
    if m:
        return f"/r/{m.group(1)}"
    if re.fullmatch(r"/pro/compte/[^/]+", path):
        return "/pro/structure"
    m = re.fullmatch(r"/pro/([^/]+)/(?:|parametres|catalogue(?:/.*)?|menus(?:/.*)?)", path)
    if m and m.group(1) not in ("compte", "consolide"):
        return f"/pro/etablissements/{m.group(1)}"
    m = re.fullmatch(r"/pro/([^/]+)/equipe", path)
    if m:
        return "/pro/personnel"
    m = re.fullmatch(r"/pro/([^/]+)/comptabilite", path)
    if m:
        return "/pro/comptabilite"
    m = re.fullmatch(r"/pro/([^/]+)/(caisse|cuisine|service|retrait|livraisons)", path)
    if m:
        return f"/pro/postes/{m.group(1)}/{_BOARDS[m.group(2)]}"
    return None
