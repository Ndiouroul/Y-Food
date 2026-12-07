import os

import pytest
from sqlalchemy import select
from werkzeug.security import generate_password_hash

from yfood import create_app
from yfood.db import Session
from yfood.models import Establishment, RoleAssignment, User
from yfood.utils import utcnow

PWD = "motdepasse-test-2026"
DEMO_PWD = "demo-yfood-2026"
PG_URL, PG_ACC_URL = os.getenv("TEST_PG_URL"), os.getenv("TEST_PG_ACC_URL")


def _reset_pg(url):
    from sqlalchemy import create_engine, text
    eng = create_engine(url)
    with eng.begin() as cx:
        cx.execute(text("DROP SCHEMA public CASCADE"))
        cx.execute(text("CREATE SCHEMA public"))
    eng.dispose()


@pytest.fixture
def app(tmp_path):
    if PG_URL:
        _reset_pg(PG_URL)
        _reset_pg(PG_ACC_URL)
        from yfood.services import accounting_client
        accounting_client._local_ready["url"] = None
    app = create_app(
        TESTING=True, ENV="testing", SECRET_KEY="t" * 40, WTF_CSRF_ENABLED=False,
        DATABASE_URL=PG_URL or f"sqlite:///{tmp_path}/ops.sqlite3",
        ACCOUNTING_DATABASE_URL=PG_ACC_URL or f"sqlite:///{tmp_path}/acc.sqlite3", ACCOUNTING_URL="",
        STORAGE_PATH=str(tmp_path / "storage"), PUBLIC_BASE_URL="http://test.local",
        OWNER_EMAIL="direction@test.local", OWNER_PSEUDO="direction", OWNER_PASSWORD=PWD, OWNER_NAME="Awa",
        SERVICE_TOKEN="s" * 40, WAVE_WEBHOOK_SECRET="w" * 40, REDIS_URL="",
        YTRANSIT_URL="http://ytransit.test", YTRANSIT_API_KEY="cid.secret", YTRANSIT_WEBHOOK_SECRET="y" * 40,
        KAFKA_BROKERS="",
    )
    os.environ["STORAGE_BACKEND"] = "local"
    os.environ.pop("DEMO_PASSWORD", None)
    from yfood.web.api import anon_limiter, device_limiter
    from yfood.web.helpers import LIMITERS
    with app.app_context():
        for limiter in (*LIMITERS, anon_limiter, device_limiter):
            limiter.reset()
        yield app
        Session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


def make_staff(email, role):
    user = User(email=email, pseudo=email.split("@")[0].replace(".", "_"), password_hash=generate_password_hash(PWD),
                state="active", email_verified_at=utcnow(), first_name="Staff", last_name=role)
    Session.add(user)
    Session.flush()
    Session.add(RoleAssignment(user_id=user.id, role=role, scope_type="global"))
    Session.flush()
    return user


def login(client, identifier):
    pwd = DEMO_PWD if identifier.endswith("@demo.yfood.local") else PWD
    if "@" in identifier:  # la connexion se fait par pseudo uniquement : on retrouve celui du compte
        from sqlalchemy import func, select
        from yfood.db import Session
        from yfood.models import User
        identifier = Session.scalar(select(User.pseudo).where(func.lower(User.email) == identifier.lower())) or identifier
    r = client.post("/connexion", data={"identifier": identifier, "password": pwd})
    assert r.status_code == 302 and "/connexion" not in r.headers["Location"], r.data[:300]
    return r


@pytest.fixture
def world(app):
    from yfood.seed import seed_demo
    seed_demo()
    w = {"resto": Session.scalar(select(Establishment).where(Establishment.slug == "chez-awa")),
         "depot": Session.scalar(select(Establishment).where(Establishment.slug == "fall-denrees")),
         "owner": Session.scalar(select(User).where(User.email == "resto@demo.yfood.local")),
         "wholesaler": Session.scalar(select(User).where(User.email == "grossiste@demo.yfood.local")),
         "admin": Session.scalar(select(User).where(User.email == "direction@test.local")),
         "compta": make_staff("compta@test.local", "accountant"),
         "modo": make_staff("modo@test.local", "moderator")}
    always = {str(d): [["00:00", "23:59"], ["23:59", "00:00"]] for d in range(7)}  # ouvert à toute heure
    for est in (w["resto"], w["depot"]):
        est.opening_hours = est.ordering_hours = always
    Session.commit()
    return w
