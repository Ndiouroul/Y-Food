"""API applicative /api/v1 (front-end séparé et application mobile) : jeton Bearer, parcours complet."""
import time

from sqlalchemy import select

from yfood.db import Session
from yfood.models import Item
from yfood.services import transit
from tests.test_checkout import DEST, FakeTransit


class _Resp:
    def __init__(self, data):
        self.status_code, self._data = 200, data

    def json(self):
        return self._data


def _google(monkeypatch, sub, email, given="Awa", family="Ndiaye"):
    import requests
    data = {"aud": "web.apps.googleusercontent.com", "iss": "accounts.google.com", "exp": str(int(time.time()) + 600),
            "email_verified": "true", "sub": sub, "email": email, "given_name": given, "family_name": family}
    monkeypatch.setattr(requests, "get", lambda url, params=None, timeout=None: _Resp(data))


def _login(client, app, monkeypatch, sub, email):
    app.config["GOOGLE_CLIENT_IDS"] = "web.apps.googleusercontent.com"
    _google(monkeypatch, sub, email)
    r = client.post("/api/v1/auth/google", json={"credential": "x"})
    assert r.status_code == 200, r.get_json()
    return {"Authorization": f"Bearer {r.get_json()['data']['token']}"}


def _ok(r, code=200):
    body = r.get_json()
    assert r.status_code == code, body
    return body["data"]


def test_customer_journey_over_api(client, app, world, monkeypatch):
    monkeypatch.setattr(transit, "_call", FakeTransit())
    resto = world["resto"]
    resto.delivery, resto.delivery_communes = True, []
    Session.commit()
    assert client.get("/api/v1/me").status_code == 401
    h = _login(client, app, monkeypatch, "g-1", "client@example.test")
    me = _ok(client.get("/api/v1/me", headers=h))
    assert me["email"] == "client@example.test" and "Téléphone" in me["profile_issues"]
    catalog = _ok(client.get("/api/v1/establishments/chez-awa"))
    assert catalog["name"] == "Chez Awa" and catalog["menus"] and not catalog["catalog"]
    assert {"Thiéboudienne", "Yassa poulet"} <= {i["name"] for m in catalog["menus"] for i in m["items"]}
    yassa = Session.scalar(select(Item).where(Item.establishment_id == resto.id, Item.name == "Yassa poulet"))
    body = {"mode": "delivery", "lines": [{"item_id": yassa.id, "quantity": "1"}], "delivery": DEST,
            "contact": {"name": "Fatou Diop", "phone": "+221770002233"}}
    quote = _ok(client.post("/api/v1/checkout/quote", json=body))
    placed = _ok(client.post("/api/v1/checkout", json={**body, "quote": quote},
                             headers={**h, "Idempotency-Key": "api-chk-000000001"}), 201)
    tok = placed["payment_url"].rsplit("/", 1)[-1]
    assert _ok(client.get(f"/api/v1/payments/simulate/{tok}"))["amount"] == quote["total"]
    assert _ok(client.post(f"/api/v1/payments/simulate/{tok}", json={"outcome": "success"}))["status"] == "confirmed"
    mine = _ok(client.get("/api/v1/me/checkouts", headers=h))["items"]
    assert mine[0]["payment_status"] == "paid" and mine[0]["orders"][0]["delivery"]["label"].startswith("Livraison")
    # Suivi sans compte : jeton de suivi.
    assert _ok(client.get(f"/api/v1/checkouts/{placed['number']}?t={placed['tracking_token']}"))["number"]
    assert client.get(f"/api/v1/checkouts/{placed['number']}?t=faux").status_code == 404
    # Caisse puis cuisine (propriétaire connecté par Google sur son compte existant).
    owner = world["owner"]
    oh = _login(client, app, monkeypatch, "g-owner", owner.email)
    board = _ok(client.get(f"/api/v1/pro/establishments/{resto.id}/orders?board=caisse", headers=oh))
    oid = board["items"][0]["id"]
    for action in ("confirm", "start_preparation", "complete_preparation"):
        _ok(client.post(f"/api/v1/pro/establishments/{resto.id}/orders/{oid}/{action}", json={}, headers=oh))
    # Annulation refusée après la caisse.
    num = board["items"][0]["number"]
    r = client.post(f"/api/v1/orders/{num}/cancel", json={"reason": "Trop tard"}, headers=h)
    assert r.status_code == 409
    # Déconnexion : le jeton est révoqué.
    _ok(client.post("/api/v1/auth/logout", headers=h))
    assert client.get("/api/v1/me", headers=h).status_code == 401


def test_seller_onboarding_over_api(client, app, world, monkeypatch):
    h = _login(client, app, monkeypatch, "g-2", "vendeur@example.test")
    r = client.post("/api/v1/pro/structures", headers=h, json={"name": "Chez Moussa", "activity_codes": ["restaurant"],
                                                                "address": "Grand Yoff", "phone": "+221770101010"})
    assert r.status_code == 422 or r.status_code == 400, r.get_json()
    _ok(client.patch("/api/v1/me", headers=h, json={"first_name": "Moussa", "last_name": "Fall",
                                                    "phone": "+221770202020", "address": "Grand Yoff",
                                                    "lat": 14.73, "lng": -17.45, "avatar_key": "avatars/x.jpg",
                                                    "whatsapp_opt_in": True}))
    acc = _ok(client.post("/api/v1/pro/structures", headers=h, json={
        "name": "Chez Moussa", "activity_codes": ["restaurant"], "address": "Grand Yoff",
        "phone": "+221770101010", "email": "contact@moussa.test"}), 201)
    est = _ok(client.post("/api/v1/pro/establishments", headers=h, json={
        "account_id": acc["id"], "name": "Chez Moussa Grand Yoff", "activity_codes": ["restaurant"],
        "address": "Rue GY-12", "region": "Dakar", "department": "Dakar", "commune_code": "DAK-GRANDYOFF",
        "lat": 14.73, "lng": -17.45}), 201)
    assert est["state"] == "draft" and any("Validation" in i for i in est["issues"])
    team = _ok(client.get("/api/v1/pro/team", headers=h))
    assert team["establishments"][0]["id"] == est["id"]
    m = _ok(client.post("/api/v1/pro/team", headers=h, json={"establishment_id": est["id"], "role": "cashier",
                                                             "email": "caisse@moussa.test"}), 201)
    assert m["status"] == "active"
    rows = _ok(client.get("/api/v1/pro/team", headers=h))["members"]
    assert rows[0]["roles"] == ["Caissier"] and rows[0]["establishment"] == "Chez Moussa Grand Yoff"
    assert client.get("/api/v1/admin/to-decide", headers=h).status_code == 403


def test_referentials_and_catalog_feed(client, world):
    ref = _ok(client.get("/api/v1/referentials"))
    assert "Dakar" in ref["territory"] and ref["activities"]
    assert "dishes" in _ok(client.get("/api/v1/catalog"))


def test_catalog_feed_is_paginated_in_database(client, world):
    from yfood.services import catalog
    everything = _ok(client.get("/api/v1/catalog"))
    assert everything["page_size"] == 20
    ids = [d["id"] for d in everything["dishes"]]
    assert ids and len(ids) == len(set(ids)) and len(ids) <= 20
    # Pages d'un plat : on parcourt tout, sans doublon, dans le même ordre, puis plus rien.
    seen, offset = [], 0
    while offset is not None:
        rows, more = catalog.feed_page(offset=offset, limit=1)
        seen += [it.id for it, _est in rows]
        offset = offset + len(rows) if more else None
    assert seen[:len(ids)] == ids and len(seen) == len(set(seen))
    if len(seen) <= 20:
        assert everything["next_offset"] is None
    # Recherche filtrée en base : nom du plat ou de l'établissement.
    hit = _ok(client.get("/api/v1/catalog?q=thi%C3%A9bou"))["dishes"]
    assert hit and all("thiébou" in d["name"].lower() for d in hit)
    assert _ok(client.get("/api/v1/catalog?q=zzzz-introuvable")) == {"dishes": [], "next_offset": None, "page_size": 20}
