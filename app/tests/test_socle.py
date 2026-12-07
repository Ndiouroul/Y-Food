"""Exigences communes readme_cons §21–§27, §33 : migrations, identifiants de requête, versions des clients,
métriques, rôles temporaires, préférences régionales, sauvegardes, reprise d'événements comptables."""
from datetime import timedelta

from sqlalchemy import select

from yfood.db import Session, get_engine
from yfood.models import JobRun, RoleAssignment, User
from yfood.socle import migrations
from yfood.utils import utcnow

from .conftest import PWD, login, make_staff


def test_migrations_registered(app):
    ids = {m["id"] for m in migrations.history(get_engine())}
    assert {"0001_user_regional", "0002_role_expiry"} <= ids
    from yfood.services import platform
    assert platform.upgrade() == []  # jamais rejouées


def test_request_and_correlation_ids(client):
    r = client.get("/api/v1/health", headers={"X-Request-ID": "abc-123", "X-Correlation-ID": "corr-9"})
    assert r.headers["X-Request-ID"] == "abc-123" and r.headers["X-Correlation-ID"] == "corr-9"
    r = client.get("/api/v1/health", headers={"X-Request-ID": "bad id <script>"})
    assert r.headers["X-Request-ID"] != "bad id <script>" and len(r.headers["X-Request-ID"]) == 32


def test_client_version_refused(app, client):
    from yfood.socle import versioning
    app.config["MIN_CLIENT_VERSIONS"] = "desktop=2.0.0"
    app.before_request_funcs[None] = [f for f in app.before_request_funcs[None]
                                      if f.__name__ != "_client_version"]
    versioning.install(app)
    r = client.get("/api/v1/health", headers={"X-Client-Version": "desktop/1.9.9"})
    assert r.status_code == 426 and r.json["code"] == "CLIENT_VERSION_UNSUPPORTED"
    assert client.get("/api/v1/health", headers={"X-Client-Version": "desktop/2.0.1"}).status_code == 200
    assert client.get("/api/v1/health", headers={"X-Client-Version": "mobile/0.1"}).status_code == 200


def test_metrics(app, client):
    client.get("/api/v1/health")
    r = client.get("/api/v1/metrics", headers={"Authorization": "Bearer " + "s" * 40})
    body = r.get_data(as_text=True)
    assert r.status_code == 200
    for name in ("yfood_http_requests_total", "yfood_http_request_duration_seconds_bucket",
                 "yfood_backup_last_success_timestamp_seconds", "yfood_outbox_events_total"):
        assert name in body, name
    assert client.get("/api/v1/metrics").status_code in (401, 403)


def test_temporary_role_expires(app):
    from yfood.services import access
    user = make_staff("temp@test.local", "support")
    assert access.has_role(user, "support")
    ra = Session.scalar(select(RoleAssignment).where(RoleAssignment.user_id == user.id))
    ra.expires_at = utcnow() - timedelta(minutes=1)
    Session.commit()
    Session.refresh(user)
    assert not access.has_role(user, "support")


def test_grant_temporary_role_from_admin(client, app):
    login(client, "direction@test.local")
    r = client.post("/admin/equipe", data={"action": "invite", "email": "renfort@test.local", "role": "support",
                                           "expires_on": (utcnow() + timedelta(days=3)).strftime("%Y-%m-%d")})
    assert r.status_code == 302
    u = Session.scalar(select(User).where(User.email == "renfort@test.local"))
    assert u.roles[0].expires_at is not None
    r = client.post("/admin/equipe", data={"action": "invite", "email": "x@test.local", "role": "support",
                                           "expires_on": "2000-01-01"})
    assert Session.scalar(select(User).where(User.email == "x@test.local")) is None


def test_regional_preferences(client, app):
    login(client, "direction@test.local")
    r = client.post("/compte/securite", data={"action": "regional", "language": "en", "timezone": "Europe/Paris"})
    assert r.status_code == 302
    u = Session.scalar(select(User).where(User.email == "direction@test.local"))
    assert (u.language, u.timezone) == ("en", "Europe/Paris")
    assert b'lang="en"' in client.get("/compte/securite").data
    client.post("/compte/securite", data={"action": "regional", "language": "xx", "timezone": "Mars/Base"})
    Session.refresh(u)
    assert u.language == "en"
    from yfood.services import mailer
    assert mailer._template("reset", "en") == "emails/reset.en.html"
    assert mailer._template("reset", "wo") == "emails/reset.html"


def test_backup_request_and_page(client, app):
    login(client, "direction@test.local")
    assert client.get("/admin/observabilite").status_code == 200
    client.post("/admin/observabilite", data={"action": "verify", "name": "../../etc/passwd"})
    assert not Session.scalars(select(JobRun).where(JobRun.job == "backup_request")).all()
    client.post("/admin/observabilite", data={"action": "backup"})
    rows = Session.scalars(select(JobRun).where(JobRun.job == "backup_request")).all()
    assert len(rows) == 1 and rows[0].status == "pending"


def test_accounting_replay(app):
    from yfood.accounting import consumer
    from yfood.accounting.db import AccSession
    from yfood.accounting.models import ProcessedEvent
    from yfood.services import accounting_client
    from yfood.services.common import emit
    ev = emit("test.unknown_event", "x1", amount="1")
    Session.commit()
    accounting_client.sync()
    accounting_client._local()
    row = AccSession.get(ProcessedEvent, ev.id)
    row.status, row.error = "error", "cause corrigée"
    AccSession.commit()
    assert accounting_client.call("replay", {"event_id": ev.id}, None)["event_id"] == ev.id
    accounting_client.sync()
    accounting_client._local()
    assert AccSession.get(ProcessedEvent, ev.id).status in ("ignored", "posted")
    AccSession.remove()


def test_login_by_pseudo_only(client, app):
    """L'email ne sert qu'à la validation de l'inscription : la connexion se fait par nom d'utilisateur."""
    client.post("/connexion", data={"identifier": "direction@test.local", "password": PWD})
    with client.session_transaction() as sess:
        assert "uid" not in sess
    r = client.post("/connexion", data={"identifier": "DashWood", "password": PWD})
    assert r.status_code == 302 and "/connexion" not in r.headers["Location"]
