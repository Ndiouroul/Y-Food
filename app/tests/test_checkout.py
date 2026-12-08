"""Panier multi-restaurants, paiement centralisé, livraison groupée, répartition et reversements."""
from decimal import Decimal

import pytest
from sqlalchemy import select

from yfood.db import Session
from yfood.models import Checkout, Item, Order, Payout, Refund, Settlement, TransitMission
from yfood.services import accounting_client, checkout, orders, settlement, transit
from yfood.utils import Conflict

DEST = {"address": "Rue 10, Médina", "region": "Dakar", "department": "Dakar", "commune_code": "DAK-MEDINA",
        "recipient_name": "Fatou", "recipient_phone": "+221770002233", "lat": "14.68", "lng": "-17.45",
        "landmark": "Derrière la mosquée, portail bleu"}


class FakeTransit:
    def __init__(self):
        self.calls = []

    def __call__(self, method, path, payload=None, idempotency_key=None):
        self.calls.append((method, path, payload, idempotency_key))
        if path == "/deliveries/estimate":
            stops = len(payload.get("pickups") or [1])
            return {"fee": str(1000 + 300 * stops), "distance_km": 4.1, "estimated_duration_min": 22}
        if method == "POST" and path == "/deliveries":
            return {"id": "dlv_grp_1", "number": "YT-9", "status": "requested", "fee": "1600"}
        if path.startswith("/deliveries/dlv_grp_1"):
            return {"id": "dlv_grp_1", "status": "requested"}
        raise AssertionError(path)


def _item(est, name):
    return Session.scalar(select(Item).where(Item.establishment_id == est.id, Item.name == name))


@pytest.fixture
def two(world, monkeypatch):
    fake = FakeTransit()
    monkeypatch.setattr(transit, "_call", fake)
    resto, depot = world["resto"], world["depot"]
    for est in (resto, depot):
        est.delivery, est.delivery_communes = True, []
    resto.lat, resto.lng = 14.70, -17.45
    depot.lat, depot.lng = 14.71, -17.44
    depot.wave_number = "+221770009999"
    resto.wave_number = ""
    Session.commit()
    lines = [{"item_id": _item(resto, "Yassa poulet").id, "quantity": "2"},
             {"item_id": _item(depot, "Riz brisé parfumé").id, "quantity": "25"}]
    return {"fake": fake, "resto": resto, "depot": depot, "lines": lines}


def _place(customer, two, idem="chk_test_0000000001"):
    data = {"mode": "delivery", "lines": two["lines"], "delivery": DEST,
            "contact": {"name": "Fatou Diop", "phone": "+221770002233"}}
    q = checkout.quote(data)
    chk, tok, url = checkout.place(customer, {**data, "quote": q}, idem)
    Session.commit()
    return q, chk, tok, url


def _prepare(world, order):
    est = Session.get(type(world["resto"]), order.establishment_id)
    owner = est.account.owner
    orders.confirm(owner, est, order.id)
    orders.start_preparation(owner, est, order.id)
    orders.complete_preparation(owner, est, order.id)
    Session.commit()


def test_multi_restaurant_cart_one_payment_one_delivery(app, world, two):
    customer = world["admin"]
    q, chk, tok, url = _place(customer, two)
    # Devis : une seule livraison pour 2 arrêts, calculée par Y-Food : dépôt (le plus loin) → restaurant → client,
    # vol d'oiseau × 1,5 ; 500 + 150/km + 200 par arrêt en plus, arrondi aux 50 F supérieurs.
    straight = (transit.distance_km(14.71, -17.44, 14.70, -17.45) + transit.distance_km(14.70, -17.45, 14.68, -17.45))
    km = Decimal(str(straight * 1.5)).quantize(Decimal("0.1"))
    expected = ((500 + 150 * km + 200) / 50).to_integral_value(rounding="ROUND_CEILING") * 50
    assert len(q["restaurants"]) == 2 and Decimal(q["delivery_fee"]) == expected
    assert q["route"]["distance_km"] == float(km) and q["route"]["stops"] == 2
    assert Decimal(q["total"]) == Decimal(q["items_total"]) + Decimal(q["service_fee"]) + expected
    assert not any(c[1] == "/deliveries/estimate" for c in two["fake"].calls)  # plus d'appel à Y-Transit
    assert "/paiement/simulation/sim_" in url and chk.payment_status == "pending"
    group = Session.scalars(select(Order).where(Order.group_id == chk.id)).all()
    assert len(group) == 2 and all(o.payment_mode == "online" and o.delivery_fee == 0 for o in group)
    # Même clé : même panier.
    again, _, url2 = checkout.place(customer, {"mode": "delivery", "lines": two["lines"], "delivery": DEST}, "chk_test_0000000001")
    assert again.id == chk.id and url2 == url
    # Paiement (simulation) : tout le panier est payé, chaque commande arrive en caisse.
    pay = checkout.payment_of(chk)
    checkout.simulate(pay.provider_token, "success")
    Session.commit()
    assert chk.payment_status == "paid" and all(o.payment_status == "paid" for o in group)
    # Premier restaurant prêt : on attend l'autre, aucune demande à Y-Transit.
    _prepare(world, group[0])
    assert Session.query(TransitMission).count() == 0
    _prepare(world, group[1])
    transit.process_pending()
    Session.commit()
    posts = [c for c in two["fake"].calls if c[:2] == ("POST", "/deliveries")]
    assert len(posts) == 1 and posts[0][3] == f"yfood-{chk.id}"
    payload = posts[0][2]
    assert len(payload["pickups"]) == 2 and payload["external_reference"] == chk.number
    assert all(p["items"] for p in payload["pickups"])
    # Livré : répartition (restaurant + Y-Transit), commission de la plateforme.
    m = Session.scalar(select(TransitMission))
    transit._set_status(m, "delivered", {}, "webhook")
    Session.commit()
    Session.expire_all()
    assert {o.status for o in Session.scalars(select(Order).where(Order.group_id == chk.id))} == {"delivered"}
    rows = Session.scalars(select(Settlement)).all()
    assert sorted(r.beneficiary_type for r in rows) == ["establishment", "establishment", "ytransit"]
    yt = next(r for r in rows if r.beneficiary_type == "ytransit")
    assert (yt.gross, yt.commission, yt.net) == (expected, Decimal("100"), expected - 100)
    assert Session.get(Checkout, chk.id).status == "completed"
    # Reversements : le dépôt (numéro Wave) est payé ; le restaurant sans numéro attend.
    app.config.update(YTRANSIT_PAYOUT_ACCOUNT="+221770001111")
    settlement.build_payouts(force=True)
    settlement.send_payouts()
    Session.commit()
    payouts = {p.beneficiary_id: p for p in Session.scalars(select(Payout))}
    assert payouts[two["depot"].id].status == "paid"
    assert payouts[two["resto"].id].status == "on_hold"
    assert payouts["ytransit"].status == "paid" and payouts["ytransit"].amount == Decimal("1500")
    # Livres de la plateforme : tout ce qui a été encaissé est reversé ou constaté en produit.
    assert accounting_client.call("anomalies", {})["anomalies"] == []
    data = accounting_client.call("dashboard", {"scope_id": two["depot"].id})
    assert Decimal(data["sales_revenue"]) == Decimal("11250")
    assert Decimal(data["receivables"]["4675"][1]) == 0  # la plateforme ne doit plus rien au dépôt
    resto = accounting_client.call("dashboard", {"scope_id": two["resto"].id})
    assert Decimal(resto["receivables"]["4675"][1]) == payouts[two["resto"].id].amount  # en attente du numéro
    plat = accounting_client.call("dashboard", {"scope_id": "platform"})
    assert Decimal(plat["revenue"]) >= Decimal("300")  # 3 commissions de 100 F (+ frais de service)
    assert Decimal(plat["treasury"]["5217"][1]) == chk.total - payouts[two["depot"].id].amount - Decimal("1500")


def test_cancel_before_cashier_refunds_and_delivery_leaves_with_the_rest(app, world, two):
    customer = world["admin"]
    _, chk, _, _ = _place(customer, two, idem="chk_test_0000000002")
    checkout.simulate(checkout.payment_of(chk).provider_token, "success")
    Session.commit()
    first, second = Session.scalars(select(Order).where(Order.group_id == chk.id).order_by(Order.created_at)).all()
    _prepare(world, first)
    assert Session.query(TransitMission).count() == 0
    orders.cancel_by_customer(second, "Je n'en veux plus", customer.id)
    Session.commit()
    ref = Session.scalar(select(Refund))
    assert ref.amount == second.total and second.payment_status == "refunded"
    assert Session.get(Checkout, chk.id).payment_status == "partially_refunded"
    # Le restaurant restant est prêt : la livraison part sans attendre.
    assert Session.scalar(select(TransitMission)) is not None
    # Après validation caisse : plus d'annulation possible.
    with pytest.raises(Conflict):
        orders.cancel_by_customer(first, "Trop tard", customer.id)


def test_failed_payment_cancels_the_cart(app, world, two):
    _, chk, _, _ = _place(world["admin"], two, idem="chk_test_0000000003")
    checkout.simulate(checkout.payment_of(chk).provider_token, "failure")
    Session.commit()
    assert chk.status == "cancelled"
    assert {o.status for o in Session.scalars(select(Order).where(Order.group_id == chk.id))} == {"cancelled"}


def test_pickup_cannot_mix_restaurants(app, world, two):
    from yfood.utils import DomainError
    with pytest.raises(DomainError):
        checkout.quote({"mode": "pickup", "lines": two["lines"]})


def test_guest_orders_with_name_phone_and_position_only(client, app, world, two):
    """Client sans compte : nom, téléphone et position (géolocalisation acceptée) suffisent."""
    body = {"mode": "delivery", "lines": two["lines"][:1],
            "contact": {"name": "Awa Ndiaye", "phone": "77 123 45 67"},
            "delivery": {"recipient_name": "Awa Ndiaye", "recipient_phone": "77 123 45 67",
                         "lat": "14.6900", "lng": "-17.4500", "accuracy": "18",
                         "location_consent": True}}
    q = client.post("/api/v1/checkout/quote", json=body).get_json()["data"]
    assert Decimal(q["delivery_fee"]) >= 500 and q["route"]["distance_km"] > 0
    r = client.post("/api/v1/checkout", json={**body, "quote": q}, headers={"Idempotency-Key": "guest_chk_00000001"})
    assert r.status_code == 201, r.get_json()
    chk = Session.scalar(select(Checkout).where(Checkout.number == r.get_json()["data"]["number"]))
    assert chk.customer_user_id is None and chk.customer_name == "Awa Ndiaye" and chk.customer_phone.endswith("771234567")
    assert (chk.delivery_address["lat"], chk.delivery_address["lng"]) == (14.69, -17.45)
    assert chk.delivery_address["location_consent"] is True
    refused = {**body, "delivery": {**body["delivery"], "location_consent": False}}
    assert "Acceptez d'être localisé" in client.post("/api/v1/checkout/quote", json=refused).get_json()["message"]
    no_pos = {**body, "delivery": {**body["delivery"], "lat": "", "lng": ""}}
    r = client.post("/api/v1/checkout/quote", json=no_pos)
    assert r.status_code == 400 and "acceptez la localisation" in r.get_json()["message"]


def test_quote_menu_dishes_sent_by_entry_only_or_with_item(client, world):
    """Plats pris dans un menu : le panier peut n'envoyer que la ligne du menu (ancien panier) ou ligne + plat."""
    from yfood.services import catalog
    resto = world["resto"]
    menu = next(m for m in catalog.current_menus(resto, include_closed=True) if len(m.entries) >= 2)
    menu.available_from = menu.available_until = ""  # servi toute la journée
    menu.start_date = menu.end_date = None
    Session.commit()
    e1, e2 = menu.entries[0], menu.entries[1]
    for lines in ([{"entry_id": e1.id, "quantity": "1"}, {"entry_id": e2.id, "quantity": "2"}],
                  [{"item_id": e1.item_id, "entry_id": e1.id, "quantity": "1"},
                   {"item_id": e2.item_id, "entry_id": e2.id, "quantity": "2"}]):
        r = client.post("/api/v1/checkout/quote", json={"mode": "pickup", "lines": lines})
        assert r.status_code == 200, r.get_json()
        q = r.get_json()["data"]
        assert [l["quantity"] for l in q["restaurants"][0]["lines"]] == ["1.000", "2.000"]


def test_quote_signature_survives_browser_number_rewriting(app):
    """JSON côté navigateur : 20.0 devient 20 ; le devis doit rester valide."""
    q = {"route": {"distance_km": 6.0, "breakdown": {"road_factor": 1.5}}, "delivery": {"accuracy_m": 20.0, "lat": 14.7},
         "total": "2850.00", "expires_at": 1796751847}
    sig = checkout._sign(q)
    rewritten = {"route": {"distance_km": 6, "breakdown": {"road_factor": 1.5}}, "delivery": {"accuracy_m": 20, "lat": 14.7},
                 "total": "2850.00", "expires_at": 1796751847}
    assert checkout._sign(rewritten) == sig
    assert checkout._sign({**rewritten, "total": "1.00"}) != sig


def test_saved_places_and_delivery_to_a_saved_place(client, world, two):
    """« Chez moi » enregistré sur place, puis commande livrée là-bas depuis ailleurs."""
    from yfood.services import identity
    user = world["owner"]
    raw, _ = identity.issue_api_token(user, "127.0.0.1", "test")
    Session.commit()
    h = {"Authorization": f"Bearer {raw}"}
    r = client.post("/api/v1/me/places", json={"label": "Chez moi", "lat": 14.69, "lng": -17.45, "accuracy": 12,
                                                 "landmark": "Portail bleu"}, headers=h)
    assert r.status_code == 201, r.get_json()
    place = r.get_json()["data"]
    dup = client.post("/api/v1/me/places", json={"label": "chez moi", "lat": 14.7, "lng": -17.4}, headers=h)
    assert dup.status_code == 409
    assert client.post("/api/v1/me/places", json={"label": "Paris", "lat": 48.85, "lng": 2.35}, headers=h).status_code == 400
    body = {"mode": "delivery", "lines": two["lines"][:1], "contact": {"name": "Awa", "phone": "77 123 45 67"},
            "delivery": {"place_id": place["id"], "recipient_name": "Awa", "recipient_phone": "77 123 45 67"}}
    q = client.post("/api/v1/checkout/quote", json=body, headers=h).get_json()["data"]
    assert (q["delivery"]["lat"], q["delivery"]["landmark"], q["delivery"]["place_label"]) == (14.69, "Portail bleu", "Chez moi")
    other = client.post("/api/v1/checkout/quote", json=body)  # sans connexion : le lieu d'un autre n'est pas lisible
    assert other.status_code in (401, 404)
    assert client.delete(f"/api/v1/me/places/{place['id']}", headers=h).get_json()["data"]["ok"] is True
    assert client.get("/api/v1/me/places", headers=h).get_json()["data"]["items"] == []
