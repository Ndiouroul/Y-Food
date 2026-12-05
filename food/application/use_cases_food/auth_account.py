import os
import time
import uuid

from werkzeug.security import generate_password_hash

from domaine.entities.admin import Admin
from domaine.dtos.admin_dto import AdminDTO
from exceptions.exceptions import DomainException
from tools.mailer import send_mail


class AuthAccountService:
    def __init__(self, token_adapter, signup_port_postgres, signup_port_arango):
        self.token_adapter = token_adapter
        self.signup_port_postgres = signup_port_postgres
        self.signup_port_arango = signup_port_arango

    def _base_url(self, fallback: str = "") -> str:
        base = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
        return base or (fallback or "").rstrip("/")

    # ---------- SIGNUP STEP 1 ----------
    def request_signup(self, *, email: str, pseudo: str, base_url: str | None = None) -> dict:
        email = (email or "").strip().lower()
        pseudo = (pseudo or "").strip()

        if not email:
            raise DomainException("Une adresse email est obligatoire.")
        if not pseudo:
            raise DomainException("Un pseudo est requis.")
        if len(pseudo) < 5:
            raise DomainException("Le pseudo doit contenir au moins 5 caractères.")
        # basic email format
        import re
        if not re.match(r'^[\w\.-]+@[\w\.-]+\.\w+$', email):
            raise DomainException("Adresse mail invalide.")

        # check duplicates
        existing = self.signup_port_postgres.check_admin(email, pseudo)
        if existing:
            if existing.get('email') == email:
                raise DomainException("Cette adresse email est déjà associée à un compte existant.")
            raise DomainException("Ce pseudo est déjà associé à un compte existant.")

        self.token_adapter.invalidate_previous(email, 'signup')
        token = self.token_adapter.create_token(email=email, token_type='signup', pseudo=pseudo, ttl_minutes=60)

        root = self._base_url(base_url or "")
        link = f"{root}/inscription/confirmer/{token}"

        subject = "Confirmez votre inscription - Y-Food"
        html = f"""
        <div style=\"font-family:Arial,sans-serif;line-height:1.6;color:#1f2937\">
          <h2 style=\"color:#1d4ed8\">Confirmez votre inscription</h2>
          <p>Bonjour <strong>{pseudo}</strong>,</p>
          <p>Nous avons reçu une demande d'inscription avec cette adresse email.</p>
          <p>Cliquez sur le bouton ci-dessous pour valider votre email et compléter votre inscription :</p>
          <p style=\"margin:24px 0\">
            <a href=\"{link}\" style=\"background:#2563eb;color:#fff;padding:12px 20px;border-radius:8px;text-decoration:none;display:inline-block\">Confirmer mon email</a>
          </p>
          <p>Si le bouton ne fonctionne pas, copiez ce lien dans votre navigateur :</p>
          <p><a href=\"{link}\">{link}</a></p>
          <p style=\"color:#6b7280;font-size:13px\">Ce lien expire dans 60 minutes. Si vous n'êtes pas à l'origine de cette demande, ignorez cet email.</p>
        </div>
        """
        text = f"Confirmez votre inscription Y-Food en ouvrant ce lien : {link} (valide 60 minutes)"
        try:
            send_mail(email, subject, html, text)
        except Exception as e:
            # avoid leaving an unusable token as the only visible state? keep it simple
            raise DomainException(f"Impossible d'envoyer l'email de confirmation : {e}")

        return {"status": "verification_sent"}

    # ---------- SIGNUP STEP 2 (confirm link) ----------
    def confirm_signup(self, token: str) -> dict:
        row = self.token_adapter.get_valid_token(token, 'signup')
        if not row:
            raise DomainException("Lien de confirmation invalide ou expiré.")
        # mark verified (email validated) but not used yet
        self.token_adapter.mark_verified(token)
        return {
            "token": token,
            "email": row.get("email"),
            "pseudo": row.get("pseudo"),
        }

    # ---------- SIGNUP STEP 3 (complete) ----------
    def complete_signup(self, *, token: str, nom: str, prenom: str, pwd1: str, pwd2: str) -> dict:
        row = self.token_adapter.get_verified_unused_token(token, 'signup')
        if not row:
            # maybe it exists but not verified
            raw = self.token_adapter.get_valid_token(token, 'signup')
            if raw and raw.get('verified_at') is None:
                raise DomainException("Veuillez d'abord confirmer votre email via le lien reçu.")
            raise DomainException("Lien d'inscription invalide ou expiré.")

        email = row.get("email")
        pseudo = row.get("pseudo")

        owner = Admin(
            nom=nom or "",
            prenom=prenom or "",
            email=email,
            pseudo=pseudo,
            pwd1=pwd1 or "",
            pwd2=pwd2 or "",
            role="admin",
        )
        owner.valider()

        # re-check duplicates (in case someone registered meanwhile)
        existing = self.signup_port_postgres.check_admin(email, pseudo)
        if existing:
            if existing.get('email') == email:
                raise DomainException("Cette adresse email est déjà associée à un compte existant.")
            raise DomainException("Ce pseudo est déjà associé à un compte existant.")

        doc = {k: v for k, v in owner.__dict__.items() if not k.startswith('_')}
        doc['matricule'] = f"user-{uuid.uuid4().hex[:10]}-{int(time.time())}"
        doc['pwd'] = generate_password_hash(doc['pwd1'])

        self.signup_port_postgres.signup(doc)
        doc2 = {k: v for k, v in doc.items() if not k.startswith("pwd")}
        self.signup_port_arango.insert_admin(doc2)

        self.token_adapter.mark_used(token)
        return {"status": "created", "user_matricule": doc['matricule']}

    # ---------- PASSWORD RESET REQUEST ----------
    def request_password_reset(self, *, email: str, base_url: str | None = None) -> dict:
        email = (email or "").strip().lower()
        if not email:
            raise DomainException("Une adresse email est obligatoire.")
        import re
        if not re.match(r'^[\w\.-]+@[\w\.-]+\.\w+$', email):
            raise DomainException("Adresse mail invalide.")

        user = self.signup_port_postgres.get_by_email(email)
        # Always behave the same to avoid leaking existence, but only send if exists
        if not user:
            return {"status": "reset_sent"}

        self.token_adapter.invalidate_previous(email, 'password_reset')
        token = self.token_adapter.create_token(email=email, token_type='password_reset', pseudo=user.get('pseudo'), ttl_minutes=30)

        root = self._base_url(base_url or "")
        link = f"{root}/mot-de-passe/reinitialiser/{token}"

        subject = "Réinitialisation de votre mot de passe - Y-Food"
        html = f"""
        <div style=\"font-family:Arial,sans-serif;line-height:1.6;color:#1f2937\">
          <h2 style=\"color:#1d4ed8\">Réinitialisation du mot de passe</h2>
          <p>Bonjour <strong>{user.get('pseudo','')}</strong>,</p>
          <p>Vous avez demandé la réinitialisation de votre mot de passe.</p>
          <p>Cliquez sur le bouton ci-dessous pour choisir un nouveau mot de passe :</p>
          <p style=\"margin:24px 0\">
            <a href=\"{link}\" style=\"background:#2563eb;color:#fff;padding:12px 20px;border-radius:8px;text-decoration:none;display:inline-block\">Réinitialiser mon mot de passe</a>
          </p>
          <p>Si le bouton ne fonctionne pas, copiez ce lien dans votre navigateur :</p>
          <p><a href=\"{link}\">{link}</a></p>
          <p style=\"color:#6b7280;font-size:13px\">Ce lien expire dans 30 minutes. Si vous n'êtes pas à l'origine de cette demande, ignorez cet email.</p>
        </div>
        """
        text = f"Réinitialisez votre mot de passe Y-Food en ouvrant ce lien : {link} (valide 30 minutes)"
        try:
            send_mail(email, subject, html, text)
        except Exception as e:
            raise DomainException(f"Impossible d'envoyer l'email de réinitialisation : {e}")

        return {"status": "reset_sent"}

    def verify_reset_token(self, token: str) -> dict:
        row = self.token_adapter.get_valid_token(token, 'password_reset')
        if not row:
            raise DomainException("Lien de réinitialisation invalide ou expiré.")
        return {"token": token, "email": row.get("email")}

    def reset_password(self, *, token: str, pwd1: str, pwd2: str) -> dict:
        row = self.token_adapter.get_valid_token(token, 'password_reset')
        if not row:
            raise DomainException("Lien de réinitialisation invalide ou expiré.")

        pwd1 = (pwd1 or "").strip()
        pwd2 = (pwd2 or "").strip()
        if not pwd1 or not pwd2:
            raise DomainException("Le mot de passe est obligatoire.")
        if pwd1 != pwd2:
            raise DomainException("Les mots de passe ne correspondent pas.")
        import re
        if not re.match(r'^(?=.*[a-z])(?=.*[A-Z]).{7,}$', pwd1):
            raise DomainException("Mot de passe invalide : minimum 7 caractères requis, avec au moins une majuscule (A-Z) et une minuscule (a-z).")

        email = row.get("email")
        hashed = generate_password_hash(pwd1)
        updated = self.signup_port_postgres.update_password_by_email(email, hashed)
        if not updated:
            raise DomainException("Aucun compte associé à cet email.")
        self.token_adapter.mark_used(token)
        return {"status": "password_reset"}
