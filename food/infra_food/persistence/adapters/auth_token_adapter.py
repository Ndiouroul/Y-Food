from datetime import datetime, timedelta
import secrets

from exceptions.exceptions import DomainException


class AuthTokenAdapter:
    def __init__(self, conn, executor):
        self.conn = conn
        self.executor = executor
        self.ensure_table()

    def ensure_table(self):
        query = """
        CREATE TABLE IF NOT EXISTS auth_tokens (
            id SERIAL PRIMARY KEY,
            token VARCHAR(128) UNIQUE NOT NULL,
            token_type VARCHAR(30) NOT NULL,
            email VARCHAR(255) NOT NULL,
            pseudo VARCHAR(100),
            verified_at TIMESTAMP NULL,
            used_at TIMESTAMP NULL,
            expires_at TIMESTAMP NOT NULL,
            created_at TIMESTAMP NOT NULL DEFAULT NOW()
        );
        """
        try:
            self.executor.fetch(query, None, self.conn)
            self.executor.fetch(
                "CREATE INDEX IF NOT EXISTS idx_auth_tokens_token ON auth_tokens(token);",
                None,
                self.conn,
            )
        except Exception as e:
            # Ne pas bloquer l'app si la table existe déjà ou droits limités
            print(f"[auth_tokens] ensure_table: {e}")

    def _new_token(self) -> str:
        return secrets.token_urlsafe(32)

    def invalidate_previous(self, email: str, token_type: str):
        query = """
            UPDATE auth_tokens
            SET used_at = NOW()
            WHERE email = %s AND token_type = %s AND used_at IS NULL
        """
        self.executor.fetch(query, (email.lower().strip(), token_type), self.conn)

    def create_token(self, *, email: str, token_type: str, pseudo: str | None = None, ttl_minutes: int = 30) -> str:
        token = self._new_token()
        now = datetime.utcnow()
        expires_at = now + timedelta(minutes=ttl_minutes)
        query = """
            INSERT INTO auth_tokens (token, token_type, email, pseudo, expires_at, created_at)
            VALUES (%s, %s, %s, %s, %s, %s)
        """
        params = (token, token_type, email.lower().strip(), pseudo, expires_at, now)
        try:
            self.executor.fetch(query, params, self.conn)
        except Exception as e:
            raise DomainException(f"Impossible de créer le lien de vérification : {e}")
        return token

    def get_valid_token(self, token: str, token_type: str):
        query = """
            SELECT * FROM auth_tokens
            WHERE token = %s AND token_type = %s AND used_at IS NULL AND expires_at > NOW()
            LIMIT 1
        """
        row = self.executor.fetch_one(query, (token, token_type), self.conn)
        if not row:
            return None
        return row

    def mark_verified(self, token: str):
        query = "UPDATE auth_tokens SET verified_at = NOW() WHERE token = %s AND used_at IS NULL"
        self.executor.fetch(query, (token,), self.conn)

    def mark_used(self, token: str):
        query = "UPDATE auth_tokens SET used_at = NOW() WHERE token = %s AND used_at IS NULL"
        self.executor.fetch(query, (token,), self.conn)

    def get_verified_unused_token(self, token: str, token_type: str):
        row = self.get_valid_token(token, token_type)
        if not row:
            return None
        if row.get("verified_at") is None:
            return None
        return row
