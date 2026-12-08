"""Identité (Cons §4.1) : inscription par lien de validation, connexion, réinitialisation, appareils, rôles.

Parcours d'inscription (client ou professionnel) :
1. soumission de l'email (et, pour un professionnel, de son activité alimentaire déclarée) ;
2. compte en attente + lien de validation temporaire envoyé par email (aucune énumération des comptes) ;
3. vérification de l'email → la personne choisit elle-même pseudo, mot de passe et téléphone ;
4. un compte professionnel reste « à qualifier » : ses établissements ne sont publiés qu'après qualification
   alimentaire (README 2 §3.2).
"""
import re
from datetime import timedelta

from flask import current_app
from sqlalchemy import func, or_, select
from werkzeug.security import check_password_hash, generate_password_hash

from ..db import Session
from ..models import ActivationToken, LoginSession, RoleAssignment, User
from ..utils import Conflict, DomainError, NotFound, clean_email, clean_phone, sha256, token, utcnow
from . import access, mailer
from .common import audit, emit

PSEUDO_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,30}$")
STATES = {"pending_activation": "En attente d'activation", "active_incomplete": "Profil incomplet",
          "active": "Actif", "suspended": "Suspendu", "disabled": "Désactivé", "closed": "Clôturé"}


def validate_password(pwd, pwd2):
    pwd = pwd or ""
    if len(pwd) < 8 or not re.search(r"[A-Za-z]", pwd) or not re.search(r"\d", pwd):
        raise DomainError("Le mot de passe doit contenir au moins 8 caractères, dont des lettres et des chiffres.")
    if pwd != pwd2:
        raise DomainError("Les deux mots de passe ne correspondent pas.")


def user_by_login(identifier):
    ident = (identifier or "").strip().lower()
    if not ident:
        return None
    return Session.scalar(select(User).where(or_(func.lower(User.email) == ident, func.lower(User.pseudo) == ident)))


def issue_token(user, purpose, hours=None):
    raw = token(32)
    hours = hours or (current_app.config.get("ACTIVATION_TTL_HOURS", 72) if purpose == "activation" else 2)
    for old in Session.scalars(select(ActivationToken).where(ActivationToken.user_id == user.id,
                                                             ActivationToken.purpose == purpose,
                                                             ActivationToken.used_at.is_(None))):
        old.used_at = utcnow()  # un seul lien valide à la fois
    Session.add(ActivationToken(user_id=user.id, purpose=purpose, token_hash=sha256(raw),
                                expires_at=utcnow() + timedelta(hours=hours)))
    return raw


def get_token(raw, purpose):
    tok = Session.scalar(select(ActivationToken).where(ActivationToken.token_hash == sha256(raw or ""),
                                                       ActivationToken.purpose == purpose))
    if not tok or tok.used_at or tok.expires_at < utcnow():
        raise DomainError("Ce lien est invalide, déjà utilisé ou expiré. Demandez un nouveau lien.")
    return tok


def _send_link(user, raw, base_url, subject, intro, pro_intent=False):
    """Retourne (envoyé, cause) — voir mailer.deliver."""
    link = f"{base_url}/activation/{raw}" + ("?pro=1" if pro_intent else "")
    return mailer.deliver(user.email, subject, "activation", link=link, role=intro, text=f"{subject} : {link}")


# ------------------------------------------------------------------ inscription
SEND_FAILURES = {"not_configured": "l'envoi d'e-mails n'est pas encore configuré sur Y-Food",
                 "error": "le serveur de messagerie n'a pas pu le transmettre pour le moment"}


def start_signup(email, pseudo, base_url, pro_intent=False):
    """Inscription d'une personne (client par défaut) : pseudo + email, puis lien de validation où elle complète
    son inscription. Une structure professionnelle (restaurant, fast-food…) se crée ensuite depuis le compte.

    La personne est toujours avertie de ce qui se passe : adresse non acceptable (cause exacte), adresse déjà
    utilisée par un compte, ou lien non envoyé. Retourne {"user", "created", "sent", "reason", "resent"}."""
    from .emails import check_address
    email = check_address(email, "Adresse e-mail")
    pseudo = (pseudo or "").strip()
    if not PSEUDO_RE.match(pseudo):
        raise DomainError("Pseudo : 3 à 30 caractères (lettres, chiffres, . _ -).")
    existing = user_by_login(email)
    if existing:
        if existing.is_system or existing.state in ("disabled", "closed", "suspended"):
            raise Conflict(f"L'adresse {email} est déjà utilisée par un compte qui n'est pas actif. "
                           "Contactez le support Y-Food.")
        if existing.state != "pending_activation":
            raise Conflict(f"L'adresse {email} est déjà utilisée par un compte Y-Food. Connectez-vous, ou utilisez "
                           "« Mot de passe oublié » si vous ne vous en souvenez plus.")
        # Inscription commencée mais jamais terminée : nouveau lien (au plus un toutes les 2 minutes).
        last = Session.scalar(select(func.max(ActivationToken.created_at)).where(
            ActivationToken.user_id == existing.id, ActivationToken.purpose == "activation"))
        if last is not None and last > utcnow() - RESEND_COOLDOWN:
            raise Conflict(f"Un lien d'activation vient déjà d'être envoyé à {email}. Vérifiez vos courriers "
                           "indésirables, ou réessayez dans 2 minutes.")
        raw = issue_token(existing, "activation")
        sent, reason = _send_link(existing, raw, base_url, "Finalisez votre inscription Y-Food", "Compte Y-Food",
                                  pro_intent)
        _raise_if_refused(email, reason)
        return {"user": existing, "created": False, "sent": sent, "reason": reason, "resent": True}
    if Session.scalar(select(User.id).where(func.lower(User.pseudo) == pseudo.lower())):
        raise Conflict("Ce pseudo est déjà pris : choisissez-en un autre.")
    user = User(email=email, pseudo=pseudo, state="pending_activation")
    Session.add(user)
    Session.flush()
    raw = issue_token(user, "activation")
    sent, reason = _send_link(user, raw, base_url, "Finalisez votre inscription Y-Food", "Compte Y-Food", pro_intent)
    _raise_if_refused(email, reason)
    emit("account.created", user.id, user_id=user.id, kind="customer")
    return {"user": user, "created": True, "sent": sent, "reason": reason, "resent": False}


def _raise_if_refused(email, reason):
    if reason == "refused":
        raise DomainError(f"Le serveur de messagerie refuse l'adresse {email} : vérifiez-la (elle n'existe "
                          "peut-être pas).")


def invite_user(email, base_url, intro, first_name="", last_name="", delivery=None):
    """Compte invité (employé d'un établissement) : lien d'activation, identifiants choisis par la personne.
    `delivery` (dict facultatif) reçoit {"sent": bool, "reason": str} pour avertir la personne qui invite."""
    from .emails import check_address
    email = check_address(email, "Email de la personne")
    user = user_by_login(email)
    if user is None:
        user = User(email=email, state="pending_activation", first_name=(first_name or "")[:80],
                    last_name=(last_name or "")[:80])
        Session.add(user)
        Session.flush()
        raw = issue_token(user, "activation")
        sent, reason = _send_link(user, raw, base_url, "Votre accès Y-Food", intro)
        if reason == "refused":
            raise DomainError(f"Le serveur de messagerie refuse l'adresse {email} : vérifiez-la.")
        if delivery is not None:
            delivery.update(sent=sent, reason=reason, new_account=True)
    elif user.is_system:
        raise DomainError("Cette adresse ne peut pas être ajoutée au personnel.")
    elif user.state in ("disabled", "closed", "suspended"):
        raise Conflict(f"L'adresse {email} correspond à un compte suspendu ou fermé : elle ne peut pas être ajoutée.")
    elif delivery is not None:
        delivery.update(sent=True, reason="", new_account=False)  # compte existant : avisé dans Y-Food
    return user


RESEND_COOLDOWN = timedelta(minutes=2)


def _resend_if_pending(user, base_url):
    """Nouveau lien pour un compte encore en attente d'activation (lien expiré ou jamais reçu). Silencieux :
    rien n'indique à l'appelant si le compte existe ; au plus un envoi toutes les 2 minutes par compte."""
    if user is None or user.state != "pending_activation" or user.is_system:
        return False
    last = Session.scalar(select(func.max(ActivationToken.created_at)).where(ActivationToken.user_id == user.id,
                                                                            ActivationToken.purpose == "activation"))
    if last is not None and last > utcnow() - RESEND_COOLDOWN:
        return False
    raw = issue_token(user, "activation")
    _send_link(user, raw, base_url, "Activez votre compte Y-Food", "Nouveau lien d'activation")
    audit(user, "account.activation_resent", "user", user.id, reason="Demande de nouveau lien par la personne")
    return True


def resend_from_token(raw, base_url):
    """Depuis un lien expiré (ou remplacé) : le nouveau lien part à l'adresse du compte, jamais ailleurs."""
    tok = Session.scalar(select(ActivationToken).where(ActivationToken.token_hash == sha256(raw or ""),
                                                       ActivationToken.purpose == "activation"))
    return _resend_if_pending(Session.get(User, tok.user_id) if tok else None, base_url)


def resend_by_email(email, base_url):
    """« Je n'ai pas reçu mon lien » : nouvel envoi si un compte en attente d'activation a cette adresse."""
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        raise DomainError("Adresse email invalide.")
    user = Session.scalar(select(User).where(func.lower(User.email) == email))
    return _resend_if_pending(user, base_url)


def get_activation(raw):
    tok = get_token(raw, "activation")
    return tok, Session.get(User, tok.user_id)


def activate(raw, form):
    """Finalisation de l'inscription : email vérifié (le lien le prouve) ; la personne complète prénom, nom,
    téléphone et choisit son mot de passe (et son pseudo s'il n'a pas été choisi à l'inscription : compte invité)."""
    tok, user = get_activation(raw)
    first_name, last_name = (form.get("first_name") or "").strip()[:80], (form.get("last_name") or "").strip()[:80]
    if len(first_name) < 2 or len(last_name) < 2:
        raise DomainError("Prénom et nom requis.")
    if not user.pseudo:
        pseudo = (form.get("pseudo") or "").strip()
        if not PSEUDO_RE.match(pseudo):
            raise DomainError("Pseudo : 3 à 30 caractères (lettres, chiffres, . _ -).")
        if Session.scalar(select(User.id).where(func.lower(User.pseudo) == pseudo.lower(), User.id != user.id)):
            raise Conflict("Ce pseudo est déjà pris.")
        user.pseudo = pseudo
    validate_password(form.get("password"), form.get("password2"))
    user.first_name, user.last_name = first_name, last_name
    user.password_hash = generate_password_hash(form.get("password"))
    user.email_verified_at = utcnow()
    if form.get("phone"):
        user.phone = clean_phone(form.get("phone"), required=True)
    user.state = "active"
    tok.used_at = utcnow()
    audit(user, "account.activated", "user", user.id)
    emit("account.activated", user.id, user_id=user.id)
    return user


# ------------------------------------------------------------------ connexion Google (choix du compte, popup)
GOOGLE_TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")


def google_claims(id_token):
    """Vérifie le jeton d'identité Google (Google Identity Services) auprès de Google : signature (par Google),
    audience = l'un de nos identifiants client, émetteur Google, non expiré, email vérifié."""
    import time

    import requests
    allowed = [c.strip() for c in (current_app.config.get("GOOGLE_CLIENT_IDS") or "").split(",") if c.strip()]
    if not allowed:
        raise DomainError("La connexion Google n'est pas configurée.")
    if not id_token or len(id_token) > 4096:
        raise DomainError("Jeton Google invalide.")
    try:
        r = requests.get(GOOGLE_TOKENINFO, params={"id_token": id_token}, timeout=8)
    except requests.RequestException:
        raise DomainError("Google est momentanément injoignable : réessayez.")
    if r.status_code != 200:
        raise DomainError("Jeton Google refusé.")
    claims = r.json()
    if claims.get("aud") not in allowed or claims.get("iss") not in GOOGLE_ISSUERS:
        raise DomainError("Jeton Google destiné à une autre application.")
    if int(claims.get("exp") or 0) < time.time():
        raise DomainError("Jeton Google expiré.")
    if str(claims.get("email_verified")).lower() != "true" or not claims.get("email") or not claims.get("sub"):
        raise DomainError("Adresse Google non vérifiée.")
    return claims


def _free_pseudo(email):
    base = re.sub(r"[^a-zA-Z0-9_.-]", "", email.split("@")[0])[:24] or "client"
    base = base if len(base) >= 3 else f"{base}yf"
    candidate, n = base, 1
    while Session.scalar(select(User.id).where(func.lower(User.pseudo) == candidate.lower())):
        n += 1
        candidate = f"{base}{n}"
    return candidate


def google_sign_in(id_token):
    """Connexion (ou inscription) par Google. Retourne (utilisateur, créé ?). Un compte existant avec le même email
    vérifié est rattaché à Google ; une invitation en attente (personnel) est activée."""
    c = google_claims(id_token)
    user = Session.scalar(select(User).where(User.google_sub == str(c["sub"])))
    created = False
    if user is None:
        user = user_by_login(c["email"])
        if user is None:
            user = User(email=clean_email(c["email"]), pseudo=_free_pseudo(c["email"]), state="active",
                        first_name=str(c.get("given_name") or "")[:80], last_name=str(c.get("family_name") or "")[:80])
            Session.add(user)
            created = True
        user.google_sub = str(c["sub"])
    if user.state in ("suspended", "disabled", "closed"):
        raise DomainError("Ce compte n'est pas actif. Contactez le support Y-Food.")
    if user.state == "pending_activation":
        user.state = "active"
        for tok in Session.scalars(select(ActivationToken).where(ActivationToken.user_id == user.id,
                                                                 ActivationToken.used_at.is_(None))):
            tok.used_at = utcnow()
    if not user.email_verified_at:
        user.email_verified_at = utcnow()
    if not user.first_name and c.get("given_name"):
        user.first_name = str(c["given_name"])[:80]
    if not user.last_name and c.get("family_name"):
        user.last_name = str(c["family_name"])[:80]
    user.last_seen_at = utcnow()
    Session.flush()
    if created:
        emit("account.created", user.id, user_id=user.id, kind="customer", via="google")
    audit(user, "account.google_login", "user", user.id)
    return user, created


# ------------------------------------------------------------------ profil
def update_profile(user, data):
    """Profil de la personne (distinct de sa structure) : nom, téléphone, WhatsApp, photo, présentation,
    adresse et position. Complété avant de « devenir revendeur »."""
    if "first_name" in data or "last_name" in data:
        first, last = (data.get("first_name") or "").strip()[:80], (data.get("last_name") or "").strip()[:80]
        if len(first) < 2 or len(last) < 2:
            raise DomainError("Prénom et nom requis.")
        user.first_name, user.last_name = first, last
    if "phone" in data:
        user.phone = clean_phone(data.get("phone"), required=True)
    if "whatsapp_opt_in" in data:
        user.whatsapp_opt_in = str(data.get("whatsapp_opt_in")).lower() in ("1", "true", "on", "yes", "oui")
    if "bio" in data:
        user.bio = (data.get("bio") or "").strip()[:1000]
    if "address" in data:
        user.address = (data.get("address") or "").strip()[:255]
    if "lat" in data or "lng" in data:
        from .transit import _coord
        lat, lng = _coord(data.get("lat"), 12.0, 16.8), _coord(data.get("lng"), -17.6, -11.3)
        if (data.get("lat") or data.get("lng")) and (lat is None or lng is None):
            raise DomainError("Position hors du Sénégal.")
        user.lat, user.lng = lat, lng
    if "avatar_key" in data:
        user.avatar_key = (data.get("avatar_key") or "")[:255]
    if user.state == "active_incomplete" and not profile_issues(user):
        user.state = "active"
    audit(user, "account.profile_updated", "user", user.id)
    return user


def profile_issues(user):
    """Ce qui manque au profil pour devenir revendeur (structure, établissements)."""
    issues = []
    if len(user.first_name or "") < 2 or len(user.last_name or "") < 2:
        issues.append("Prénom et nom")
    if not user.phone:
        issues.append("Téléphone")
    if not user.address:
        issues.append("Adresse")
    if user.lat is None or user.lng is None:
        issues.append("Position (« Utiliser ma position actuelle »)")
    if not user.avatar_key:
        issues.append("Photo de profil")
    return issues


def user_by_pseudo(pseudo):
    ident = (pseudo or "").strip().lower()
    if not ident:
        return None
    return Session.scalar(select(User).where(func.lower(User.pseudo) == ident))


def authenticate(identifier, password):
    """Connexion par nom d'utilisateur (pseudo) uniquement ; l'email ne sert qu'aux liens de validation."""
    user = user_by_pseudo(identifier)
    if not user or not user.password_hash or not check_password_hash(user.password_hash, password or ""):
        raise DomainError("Identifiant ou mot de passe incorrect.")
    if user.state not in ("active", "active_incomplete"):
        raise DomainError("Ce compte n'est pas actif. Contactez le support Y-Food.")
    user.last_seen_at = utcnow()
    return user


def open_session(user, ip, agent):
    s = LoginSession(user_id=user.id, ip=(ip or "")[:64], user_agent=(agent or "")[:200])
    Session.add(s)
    Session.flush()
    return s


TOKEN_PREFIX = "yfu_"


def issue_api_token(user, ip, agent):
    """Jeton d'accès du front-end / de l'application mobile : une connexion = un appareil révocable."""
    raw = TOKEN_PREFIX + token(32)
    days = int(current_app.config.get("API_TOKEN_TTL_DAYS") or 30)
    s = LoginSession(user_id=user.id, ip=(ip or "")[:64], user_agent=(agent or "")[:200], token_hash=sha256(raw),
                     expires_at=utcnow() + timedelta(days=days))
    Session.add(s)
    Session.flush()
    return raw, s


def user_for_token(raw):
    if not raw or not raw.startswith(TOKEN_PREFIX) or len(raw) > 100:
        return None, None
    s = Session.scalar(select(LoginSession).where(LoginSession.token_hash == sha256(raw)))
    if not s or s.revoked_at or (s.expires_at and s.expires_at < utcnow()):
        return None, None
    user = Session.get(User, s.user_id)
    if not user or user.state not in ("active", "active_incomplete"):
        return None, None
    now = utcnow()
    if not s.last_seen_at or (now - s.last_seen_at).total_seconds() > 300:
        s.last_seen_at = user.last_seen_at = now
    return user, s


def session_valid(session_id, user_id):
    s = Session.get(LoginSession, session_id or "")
    if not s or s.user_id != user_id or s.revoked_at:
        return False
    if (utcnow() - (s.last_seen_at or s.created_at)).total_seconds() > 60:
        s.last_seen_at = utcnow()
    return True


def revoke_session(user, session_id):
    s = Session.get(LoginSession, session_id or "")
    if not s or s.user_id != user.id:
        raise NotFound("Appareil introuvable.")
    s.revoked_at = s.revoked_at or utcnow()
    audit(user, "account.session_revoked", "login_session", s.id)


def sessions(user):
    return Session.scalars(select(LoginSession).where(LoginSession.user_id == user.id,
                                                      LoginSession.revoked_at.is_(None))
                           .order_by(LoginSession.last_seen_at.desc())).all()


def request_password_reset(identifier, base_url, explicit=False, path="/mot-de-passe/reinitialiser"):
    """Lien de réinitialisation envoyé à l'adresse du compte. Pages serveur : réponse identique que le compte existe
    ou non. Front-end (explicit) : la personne apprend pourquoi rien ne part. Retourne (envoyé, cause)."""
    user = user_by_login(identifier)
    if not user or user.state not in ("active", "active_incomplete"):
        if explicit:
            raise DomainError("Aucun compte actif n'utilise cette adresse e-mail. Vérifiez-la, ou créez un compte.")
        return False, ""
    if explicit and not user.email:
        raise DomainError("Ce compte n'a pas d'adresse e-mail : demandez au responsable de votre établissement.")
    raw = issue_token(user, "reset")
    link = f"{base_url}{path}/{raw}"
    sent, reason = mailer.deliver(user.email, "Réinitialisation de votre mot de passe Y-Food", "reset", link=link,
                                  text=f"Réinitialisez votre mot de passe : {link}")
    return sent, reason


def reset_password(raw, password, password2):
    tok = get_token(raw, "reset")
    validate_password(password, password2)
    user = Session.get(User, tok.user_id)
    user.password_hash = generate_password_hash(password)
    tok.used_at = utcnow()
    for s in sessions(user):  # toutes les sessions sont fermées
        s.revoked_at = utcnow()
    audit(user, "account.password_reset", "user", user.id)
    return user


def change_password(user, current, password, password2):
    if not check_password_hash(user.password_hash or "", current or ""):
        raise DomainError("Mot de passe actuel incorrect.")
    validate_password(password, password2)
    user.password_hash = generate_password_hash(password)
    audit(user, "account.password_changed", "user", user.id)


# ------------------------------------------------------------------ comptes d'exploitation
def ensure_owner(config):
    email = (config.get("OWNER_EMAIL") or "").strip().lower()
    if not email or not config.get("OWNER_PASSWORD"):
        return None
    user = user_by_login(email)
    if user is None:
        user = User(email=email, pseudo=(config.get("OWNER_PSEUDO") or None), state="active", is_owner=True,
                    password_hash=generate_password_hash(config["OWNER_PASSWORD"]),
                    first_name=(config.get("OWNER_NAME") or "")[:80], phone=config.get("OWNER_PHONE") or "",
                    email_verified_at=utcnow())
        Session.add(user)
        Session.flush()
        Session.add(RoleAssignment(user_id=user.id, role="admin"))
    else:
        user.is_owner = True
    return user


def invite_staff(actor, email, role, scope_type, scope_id, base_url, expires_at=None):
    access.require(access.has_role(actor, "admin"), "Seul un administrateur invite des équipes.")
    if role not in access.ROLES:
        raise DomainError("Rôle inconnu.")
    if scope_type not in access.ROLE_SCOPES[role]:
        raise DomainError("Périmètre incompatible avec ce rôle.")
    if scope_type == "global":
        scope_id = None
    else:
        raise DomainError("Les rôles de la plateforme sont globaux.")
    email = clean_email(email)
    user = user_by_login(email)
    created = user is None
    if created:
        user = User(email=email, state="pending_activation")
        Session.add(user)
        Session.flush()
    elif user.state in ("disabled", "closed", "suspended"):
        raise Conflict("Ce compte n'est pas actif.")
    if any(r.role == role and r.scope_id == scope_id and r in access.active_roles(user) for r in user.roles):
        raise Conflict("Ce rôle est déjà attribué.")
    if expires_at is not None and expires_at <= utcnow():
        raise DomainError("La date d'expiration doit être dans le futur.")
    Session.add(RoleAssignment(user_id=user.id, role=role, scope_type=scope_type, scope_id=scope_id,
                               granted_by_id=actor.id, expires_at=expires_at))
    if created:
        raw = issue_token(user, "activation")
        _send_link(user, raw, base_url, "Votre accès à l'administration Y-Food", access.ROLES[role])
    audit(actor, "staff.role_granted", "user", user.id, after={"role": role, "scope": scope_id or "global",
                                                              "expires_at": expires_at})
    return user


TIMEZONES = ("Africa/Dakar", "Africa/Abidjan", "Africa/Bamako", "Africa/Conakry", "Africa/Nouakchott",
             "Africa/Banjul", "Africa/Lagos", "Africa/Casablanca", "Europe/Paris", "Europe/London",
             "America/New_York", "UTC")


def set_regional(user, language, timezone, languages_config):
    """Langue et fuseau préférés (readme_cons §33) ; stockage interne toujours en UTC."""
    from ..socle import regional
    if language not in regional.available(languages_config):
        raise DomainError("Langue non disponible.")
    if timezone not in TIMEZONES:
        raise DomainError("Fuseau horaire non pris en charge.")
    before = {"language": user.language, "timezone": user.timezone}
    user.language, user.timezone = language, timezone
    audit(user, "account.regional_updated", "user", user.id, before=before,
          after={"language": language, "timezone": timezone})


def revoke_role(actor, assignment_id):
    access.require(access.has_role(actor, "admin"), "Réservé à l'administration.")
    ra = Session.get(RoleAssignment, assignment_id or "")
    if not ra or not ra.active:
        raise NotFound("Rôle introuvable.")
    if ra.user_id == actor.id and ra.role == "admin":
        raise DomainError("Vous ne pouvez pas retirer votre propre rôle d'administrateur.")
    ra.active = False
    audit(actor, "staff.role_revoked", "user", ra.user_id, before={"role": ra.role})


def set_account_state(actor, user_id, state, reason):
    access.require(access.has_role(actor, "admin", "support"), "Réservé à l'administration.")
    user = Session.get(User, user_id or "")
    if not user:
        raise NotFound("Compte introuvable.")
    if state not in ("active", "suspended", "disabled"):
        raise DomainError("État invalide.")
    if len((reason or "").strip()) < 5:
        raise DomainError("Motif obligatoire.")
    if user.id == actor.id:
        raise DomainError("Vous ne pouvez pas modifier votre propre compte.")
    before = user.state
    user.state, user.state_reason = state, reason.strip()
    if state != "active":
        for s in sessions(user):
            s.revoked_at = utcnow()
    audit(actor, f"account.{state}", "user", user.id, {"state": before}, {"state": state}, reason)
    return user
