"""Connexion Google, profil, « devenir revendeur », personnel approuvé par le propriétaire, WhatsApp."""
import time

import pytest
from sqlalchemy import select

from yfood.db import Session
from yfood.models import Notification, StaffMember, User, Workstation
from yfood.services import accounts, common, identity, staff
from yfood.socle import whatsapp
from yfood.utils import DomainError


class _Resp:
    def __init__(self, status, data):
        self.status_code, self._data = status, data

    def json(self):
        return self._data


def _google(monkeypatch, **claims):
    import requests
    base = {"aud": "web-client.apps.googleusercontent.com", "iss": "https://accounts.google.com",
            "exp": str(int(time.time()) + 600), "email_verified": "true", "sub": "1122334455",
            "email": "awa.ndiaye@example.test", "given_name": "Awa", "family_name": "Ndiaye", **claims}
    monkeypatch.setattr(requests, "get", lambda url, params=None, timeout=None: _Resp(200, base))


def test_google_sign_in_creates_then_finds_account(app, monkeypatch):
    app.config["GOOGLE_CLIENT_IDS"] = "web-client.apps.googleusercontent.com,android.apps.googleusercontent.com"
    _google(monkeypatch)
    user, created = identity.google_sign_in("tok")
    Session.commit()
    assert created and user.state == "active" and user.google_sub == "1122334455" and user.email_verified_at
    again, created2 = identity.google_sign_in("tok")
    assert again.id == user.id and not created2
    _google(monkeypatch, aud="someone-else")
    with pytest.raises(DomainError):
        identity.google_sign_in("tok")
    _google(monkeypatch, exp=str(int(time.time()) - 5))
    with pytest.raises(DomainError):
        identity.google_sign_in("tok")


def test_become_seller_requires_complete_profile(app, world, monkeypatch):
    app.config["GOOGLE_CLIENT_IDS"] = "web-client.apps.googleusercontent.com"
    _google(monkeypatch, sub="999", email="moussa.fall@example.test")
    user, _ = identity.google_sign_in("tok")
    data = {"name": "Chez Moussa", "seller_class": "establishment", "activity_codes": ["restaurant"],
            "address": "Rue 12, Grand Yoff", "phone": "+221770101010", "email": "contact@chezmoussa.test"}
    with pytest.raises(DomainError, match="profil"):
        accounts.become_seller(user, data)
    identity.update_profile(user, {"first_name": "Moussa", "last_name": "Fall", "phone": "+221770202020",
                                   "whatsapp_opt_in": "on", "address": "Grand Yoff", "lat": "14.73",
                                   "lng": "-17.45", "avatar_key": "avatars/moussa.jpg", "bio": "Cuisinier."})
    acc = accounts.become_seller(user, data)
    Session.commit()
    assert acc.validation_status == "pending" and acc.email == "contact@chezmoussa.test" and acc.legal_id == ""
    assert acc.phone == "+221770101010" and user.phone == "+221770202020"  # coordonnées séparées


def test_staff_added_by_manager_waits_for_owner(app, world):
    est, owner = world["resto"], world["owner"]
    staff.ensure_standard_posts(est)
    ws = {w.code: w for w in Session.scalars(select(Workstation).where(Workstation.establishment_id == est.id))}
    manager_member = staff.invite(owner, est, "gerant@example.test", [ws["manager"].id], "http://t")
    assert manager_member.status == "active"
    manager = Session.get(User, manager_member.user_id)
    manager.state = "active"
    Session.commit()
    cook = staff.invite(manager, est, "cuisine@example.test", [ws["cook"].id], "http://t")
    Session.commit()
    assert cook.status == "pending_approval"
    note = Session.scalar(select(Notification).where(Notification.user_id == owner.id,
                                                     Notification.title.like("Personnel à approuver%")))
    assert note is not None and note.whatsapp_status == "pending"
    assert [m.id for m in staff.pending_approvals(owner)] == [cook.id]
    with pytest.raises(Exception):
        staff.approve(manager, est, cook.id, True)  # seul le propriétaire
    staff.approve(owner, est, cook.id, True)
    Session.commit()
    assert Session.get(StaffMember, cook.id).status == "active"
    rows = staff.team(owner)
    assert {r["email"] for r in rows} >= {"gerant@example.test", "cuisine@example.test"}
    # Une même personne peut travailler dans plusieurs restaurants.
    depot = world["depot"]
    staff.ensure_standard_posts(depot)
    dws = Session.scalar(select(Workstation).where(Workstation.establishment_id == depot.id,
                                                   Workstation.code == "cook"))
    staff.invite(world["wholesaler"], depot, "cuisine@example.test", [dws.id], "http://t")
    Session.commit()
    assert Session.query(StaffMember).filter_by(user_id=cook.user_id).count() == 2


def test_whatsapp_copies_are_sent_by_the_worker(app, world, monkeypatch):
    app.config.update(WHATSAPP_TOKEN="t", WHATSAPP_PHONE_NUMBER_ID="123", FRONTEND_BASE_URL="https://yfood.test")
    sent = []
    monkeypatch.setattr(whatsapp, "send_template", lambda cfg, phone, tpl, params: sent.append((phone, tpl, params))
                        or True)
    owner = world["owner"]
    owner.phone, owner.whatsapp_opt_in = "+221770303030", True
    common.notify(owner.id, "order", "Commande payée YF-1", "2 plats", link="/pro/x", whatsapp=True)
    common.notify(world["admin"].id, "order", "Sans WhatsApp", whatsapp=True)
    Session.commit()
    assert common.send_whatsapp_pending() == 1
    Session.commit()
    assert sent == [("+221770303030", "notification", ["Commande payée YF-1", "2 plats", "https://yfood.test/pro/x"])]
    assert common.send_whatsapp_pending() == 0


def test_email_checks_on_staff_invite(app, world):
    import pytest
    from yfood.services import emails, staff
    from yfood.utils import DomainError
    for bad, why in (("prenom.gmail.com", "un seul @"), ("a b@gmail.com", "espace"), ("ami@gmial.com", "gmail.com"),
                     ("x@yopmail.com", "jetables"), ("x@example.com", "ne reçoit pas"), ("x@domaine", "pas valide")):
        with pytest.raises(DomainError, match=why):
            emails.check_address(bad)
    assert emails.check_address(" Awa.Diop@Gmail.com ") == "awa.diop@gmail.com"
    est, owner = world["resto"], world["owner"]
    staff.ensure_standard_posts(est)
    cashier = [w.id for w in staff.workstations(est, True) if w.code == "cashier"]
    with pytest.raises(DomainError, match="propre adresse"):
        staff.invite(owner, est, owner.email, cashier, "http://front")
    delivery = {}
    staff.invite(owner, est, "nouvelle.caissiere@gmail.com", cashier, "http://front", delivery=delivery)
    assert delivery == {"sent": False, "reason": "not_configured", "new_account": True}
    from sqlalchemy import select
    from yfood.models import Notification
    assert Session.scalar(select(Notification).where(Notification.user_id == owner.id,
                                                     Notification.title.like("Invitation non envoyée%")))
    with pytest.raises(DomainError, match="déjà utilisée par un membre"):
        staff.invite(owner, est, "Nouvelle.Caissiere@gmail.com", cashier, "http://front")


def test_structure_email_already_used(app, world):
    import pytest
    from yfood.services import accounts
    from yfood.utils import DomainError
    a, b = world["resto"].account, world["depot"].account
    accounts.update_structure(world["owner"], a, {"email": "contact@chezawa.sn"})
    with pytest.raises(DomainError, match="déjà utilisée par une autre structure"):
        accounts.update_structure(world["wholesaler"], b, {"email": "contact@chezawa.sn"})
    with pytest.raises(DomainError, match="identique"):
        accounts.update_structure(world["owner"], a, {"email2": "contact@chezawa.sn"})


def test_invited_staff_activates_from_frontend_link(client, app, world, monkeypatch):
    from yfood.services import staff
    sent = []
    monkeypatch.setattr("yfood.services.identity.mailer.deliver",
                        lambda to, subject, tpl, *a, **ctx: (sent.append((tpl, ctx.get("link"))), (True, ""))[1])
    est, owner = world["resto"], world["owner"]
    staff.ensure_standard_posts(est)
    cook = [w.id for w in staff.workstations(est, True) if w.code == "cook"]
    staff.invite(owner, est, "cuisinier.awa@gmail.com", cook, "http://front.test")
    Session.commit()
    link = next(l for t, l in sent if t == "activation")
    assert link.startswith("http://front.test/activation/")  # page du front-end, pas de l'API
    tok = link.rsplit("/", 1)[-1]
    info = client.get(f"/api/v1/auth/activation/{tok}").get_json()["data"]
    assert info["email"] == "cuisinier.awa@gmail.com" and info["pseudo_needed"]
    r = client.post(f"/api/v1/auth/activation/{tok}", json={"first_name": "Modou", "last_name": "Sarr",
                    "pseudo": "modou.cuisine", "password": "Cuisine-2026-sur!", "password2": "Cuisine-2026-sur!"})
    data = r.get_json()["data"]
    assert r.status_code == 200 and data["token"].startswith("yfu_")
    assert data["user"]["workplaces"][0]["id"] == est.id
    assert client.get(f"/api/v1/auth/activation/{tok}").status_code == 400  # lien à usage unique


def test_notification_email_links_point_to_frontend(app):
    from flask import render_template
    app.config["FRONTEND_BASE_URL"] = "http://front.test"
    with app.test_request_context():
        html = render_template("emails/notification.html", subject="s", title="t", body="b", link="/pro/personnel")
    assert 'href="http://front.test/pro/personnel"' in html


def test_signup_tells_why_no_link(client, app, world, monkeypatch):
    import pytest
    from yfood.services import identity
    from yfood.utils import DomainError
    sent = []
    monkeypatch.setattr("yfood.services.identity.mailer.deliver",
                        lambda to, subject, tpl, *a, **ctx: (sent.append(ctx.get("link")), (True, ""))[1])
    with pytest.raises(DomainError, match="déjà utilisée par un compte"):
        identity.start_signup(world["owner"].email, "nouveau_pseudo", "http://front")
    with pytest.raises(DomainError, match="gmail.com"):
        identity.start_signup("fatou@gmial.com", "fatou_d", "http://front")
    r = client.post("/api/v1/auth/signup", json={"email": "fatou.diop@gmail.com", "pseudo": "fatou_d"})
    assert r.status_code == 201 and r.get_json()["data"]["sent"] is True
    assert sent[-1].startswith("http://localhost") or "/activation/" in sent[-1]
    again = client.post("/api/v1/auth/signup", json={"email": "fatou.diop@gmail.com", "pseudo": "fatou_d"})
    assert again.status_code == 409 and "vient déjà d'être envoyé" in again.get_json()["message"]
    monkeypatch.setattr("yfood.services.identity.mailer.deliver", lambda *a, **k: (False, "error"))
    r = client.post("/api/v1/auth/signup", json={"email": "moussa.ba@gmail.com", "pseudo": "moussa_b"})
    assert r.get_json()["data"]["sent"] is False and "n'a pas pu" in r.get_json()["data"]["failure"]


def test_ygpu_verdict_qualifies_structure(app, world):
    from yfood.models import BusinessAccount, Notification
    from yfood.services import reviews
    acc = BusinessAccount(owner_user_id=world["owner"].id, name="Chez Binta", seller_class="establishment",
                          activity_codes=["restaurant"])
    Session.add(acc)
    Session.flush()
    assert acc.qualification_status == "pending"
    reviews._structure_decided(acc, "accepted", {})
    assert acc.validation_status == "accepted" and acc.qualification_status == "qualified" and acc.qualified_at
    assert Session.scalar(select(Notification).where(Notification.user_id == world["owner"].id,
                                                     Notification.title == "Structure « Chez Binta » validée"))
    reviews._structure_decided(acc, "review_required", {})
    assert acc.qualification_status == "review"
    acc.qualification_status = "suspended"  # une suspension de la modération n'est jamais levée par le verdict
    reviews._structure_decided(acc, "accepted", {})
    assert acc.qualification_status == "suspended"


def test_forgot_password_by_email_then_login_by_pseudo(client, app, world, monkeypatch):
    sent = []
    monkeypatch.setattr("yfood.services.identity.mailer.deliver",
                        lambda to, subject, tpl, *a, **ctx: (sent.append((to, ctx.get("link"))), (True, ""))[1])
    app.config["FRONTEND_BASE_URL"] = "http://front.test"
    owner = world["owner"]
    r = client.post("/api/v1/auth/password/forgot", json={"email": "personne.inconnue@gmail.com"})
    assert r.status_code == 400 and "Aucun compte actif" in r.get_json()["message"]
    r = client.post("/api/v1/auth/password/forgot", json={"email": owner.email})
    assert r.status_code == 200 and r.get_json()["data"]["sent"] is True
    to, link = sent[-1]
    assert to == owner.email and link.startswith("http://front.test/mot-de-passe/reinitialiser/")
    tok = link.rsplit("/", 1)[-1]
    pwd = "Nouveau-Passe-2026!"
    r = client.post(f"/api/v1/auth/password/reset/{tok}", json={"password": pwd, "password2": pwd})
    assert r.status_code == 200 and r.get_json()["data"]["token"].startswith("yfu_")
    ok = client.post("/api/v1/auth/login", json={"identifier": owner.pseudo, "password": pwd})
    assert ok.status_code == 200
    by_mail = client.post("/api/v1/auth/login", json={"identifier": owner.email, "password": pwd})
    assert by_mail.status_code == 400  # connexion par pseudo uniquement
    assert client.post(f"/api/v1/auth/password/reset/{tok}", json={"password": pwd, "password2": pwd}).status_code == 400


def test_structure_is_identity_only_and_establishment_picks_its_type(app, world):
    from werkzeug.datastructures import MultiDict
    owner = world["owner"]
    owner.address, owner.lat, owner.lng, owner.avatar_key = "Médina", 14.69, -17.45, "avatars/awa.jpg"
    acc = accounts.become_seller(owner, {"name": "Groupe Awa", "address": "Médina, Dakar", "phone": "77 111 22 33",
                                         "email": "contact.groupeawa@gmail.com", "ninea": "0123456 2G3",
                                         "legal_id": "SN-DKR-2026-B-123", "lat": "14.69", "lng": "-17.45"})
    assert acc.activity_codes == [] and acc.ninea == "01234562G3" and (acc.lat, acc.lng) == (14.69, -17.45)
    with pytest.raises(DomainError, match="NINEA"):
        accounts.update_structure(owner, acc, {"ninea": "12-34"})
    form = MultiDict({"name": "Awa Pizza", "activity_codes": "pizzeria", "region": "Dakar", "department": "Dakar",
                      "commune_code": "DAK-MEDINA", "address": "Rue 10 angle 15, Médina", "lat": "14.69",
                      "lng": "-17.45", "phone": "77 111 22 44"})
    with pytest.raises(DomainError, match="type d'établissement"):
        accounts.create_establishment(owner, acc, MultiDict({**form, "name": "Sans type", "activity_codes": ""}))
    est = accounts.create_establishment(owner, acc, form)
    assert est.activity_codes == ["pizzeria"] and acc.activity_codes == ["pizzeria"] and est.phone.endswith("771112244")
    from yfood.services import referentials
    assert referentials.uses_menus(est.activity_codes)  # une pizzeria publie par menus
