"""Parcours métier : commande sur place / retrait / livraison, propositions, quantités, paiements, stocks,
approvisionnement entre professionnels, synchronisation locale, rémunération GPU, comptabilité."""
import hashlib
import hmac
import json
import time
from decimal import Decimal

import pytest
from sqlalchemy import select

from yfood.db import Session
from yfood.models import (DailyMenuEntry, Ingredient, Item, Order, Payment, StockMovement, TransitMission)


class F(dict):
    """Formulaire minimal (MultiDict) : les listes sont passées sous « clé[] »."""
    def getlist(self, k):
        return self.get(k + "[]", [])


from yfood.services import accounting_client, inventory, local, orders, payments, supply, transit
from yfood.utils import Conflict, DomainError

from .conftest import login


def item(est, name):
    return Session.scalar(select(Item).where(Item.establishment_id == est.id, Item.name == name))


def place(client, est, lines, **data):
    with client.session_transaction() as s:
        s["cart"] = {est.id: lines}
    form = {"idem": data.pop("idem", "ck_" + "x" * 20), "customer_name": "Client Test",
            "customer_phone": "+221770001122", **data}
    r = client.post(f"/e/{est.slug}/commander", data=form)
    assert r.status_code == 302, r.data[:400]
    with client.session_transaction() as s:
        flashes = s.get("_flashes")
    assert "/commande/" in r.headers["Location"], (r.headers["Location"], flashes)
    Session.expire_all()
    return Session.scalar(select(Order).order_by(Order.created_at.desc()))


def journal_types():
    return [e["type"] for e in accounting_client.call("journal", {"limit": 200})["entries"]]


def test_pickup_flow_end_to_end(client, world):
    est, owner = world["resto"], world["owner"]
    thieb = item(est, "Thiéboudienne")
    order = place(client, est, [{"item_id": thieb.id, "quantity": "2"}], mode="pickup", payment_mode="on_pickup",
                  idem="ck_pickup_000000001")
    assert order.status == "received" and order.total == Decimal("5000")
    # Double soumission : même clé → même commande.
    again = place(client, est, [{"item_id": thieb.id, "quantity": "2"}], mode="pickup", payment_mode="on_pickup",
                  idem="ck_pickup_000000001")
    assert again.id == order.id and Session.query(Order).count() == 1
    # Suivi client (jeton conservé en session).
    assert client.get(f"/commande/{order.number}").status_code == 200

    orders.confirm(owner, est, order.id)
    orders.start_preparation(owner, est, order.id)
    with pytest.raises(Conflict):
        orders.serve(owner, est, order.id)  # mauvais poste / mauvais état
    orders.complete_preparation(owner, est, order.id)
    assert order.status == "ready_for_pickup"
    with pytest.raises(Conflict):
        orders.hand_pickup(owner, est, order.id)  # non réglée
    payments.record_counter_payment(owner, est, order, "cash", "6000")
    orders.hand_pickup(owner, est, order.id)
    Session.commit()
    assert order.status == "collected" and order.sale_recorded and order.payment_status == "paid"
    # Décrémentation automatique (recette : 200 g de riz × 2).
    rice = Session.scalar(select(Ingredient).where(Ingredient.name == "Riz brisé"))
    assert rice.stock == Decimal("24.6")
    types = journal_types()
    assert "order.completed" in types and "order.payment.confirmed" in types
    data = accounting_client.call("dashboard", {"scope_id": est.id})
    assert Decimal(data["sales_revenue"]) == Decimal("5000")
    assert Decimal(data["customer_balance"]) == 0
    # Avis : une seule fois.
    r = client.post(f"/commande/{order.number}/avis", data={"score": "5", "comment": "Excellent"})
    assert r.status_code == 302
    Session.expire_all()
    assert Session.get(type(est), est.id).rating_count == 1
    client.post(f"/commande/{order.number}/avis", data={"score": "1"})
    assert Session.get(type(est), est.id).rating_count == 1


def test_staff_permissions_by_post(client, world, app):
    from yfood.services import staff
    est, owner = world["resto"], world["owner"]
    cook_ws = next(w for w in staff.workstations(est) if w.code == "cook")
    cook = staff.invite(owner, est, "cuisinier@test.local", [cook_ws.id], "http://t")
    Session.commit()
    order0 = place(client, est, [{"item_id": item(est, "Yassa poulet").id, "quantity": "1"}], mode="pickup",
                   payment_mode="on_pickup", idem="ck_perm_00000000000")
    orders.confirm(owner, est, order0.id)
    with pytest.raises(DomainError):
        orders.start_preparation(cook.user, est, order0.id)  # invitation non activée : aucun droit
    cook.user.state = "active"
    Session.commit()
    Session.expire_all()
    order = place(client, est, [{"item_id": item(est, "Yassa poulet").id, "quantity": "1"}], mode="dine_in",
                  table_label="T4", payment_mode="at_counter", idem="ck_perm_00000000001")
    with pytest.raises(DomainError):
        orders.confirm(cook.user, est, order.id)  # la cuisine ne confirme pas en caisse
    orders.confirm(owner, est, order.id)
    orders.start_preparation(cook.user, est, order.id)
    orders.complete_preparation(cook.user, est, order.id)
    assert order.status == "awaiting_service"
    orders.serve(owner, est, order.id)
    assert order.status == "served"


def test_proposal_accept_changes_total(client, world):
    est, owner = world["resto"], world["owner"]
    thieb, yassa = item(est, "Thiéboudienne"), item(est, "Yassa poulet")
    order = place(client, est, [{"item_id": thieb.id, "quantity": "1"}, {"item_id": yassa.id, "quantity": "2"}],
                  mode="pickup", payment_mode="on_pickup", idem="ck_prop_00000000001")
    line = next(l for l in order.lines if l.name == "Yassa poulet")
    form = {f"action_{line.id}": "quantity", f"qty_{line.id}": "1", "message": "Plus qu'un yassa"}

    class F(dict):
        def getlist(self, k):
            return []
    prop = orders.propose(owner, est, order.id, F(form))
    assert order.status == "awaiting_customer_confirmation" and prop.new_total == Decimal("4500")
    with pytest.raises(Conflict):
        orders.start_preparation(owner, est, order.id)
    r = client.post(f"/commande/{order.number}/proposition", data={"decision": "accept"})
    assert r.status_code == 302
    Session.expire_all()
    order = Session.get(Order, order.id)
    assert order.status == "confirmed" and order.total == Decimal("4500") and order.version == 2


def test_proposal_decline_cancels(client, world):
    est, owner = world["resto"], world["owner"]
    order = place(client, est, [{"item_id": item(est, "Thiéboudienne").id, "quantity": "1"},
                                {"item_id": item(est, "Yassa poulet").id, "quantity": "1"}],
                  mode="pickup", payment_mode="on_pickup", idem="ck_prop_00000000002")
    first = order.lines[0]

    class F(dict):
        def getlist(self, k):
            return []
    orders.propose(owner, est, order.id, F({f"action_{first.id}": "remove"}))
    orders.respond(order, accept=False)
    assert order.status == "cancelled"


def test_limited_quantity_and_holds(client, world):
    est, owner = world["resto"], world["owner"]
    bissap = item(est, "Jus de bissap")  # 40 disponibles
    o1 = place(client, est, [{"item_id": bissap.id, "quantity": "30"}], mode="pickup", payment_mode="on_pickup",
               idem="ck_hold_00000000001")
    with pytest.raises(DomainError):
        orders.price_line(est, {"item_id": bissap.id, "quantity": "15"})  # 10 restants (30 réservés)
    orders.reject(owner, est, o1.id, "Fermeture anticipée")
    assert orders.price_line(est, {"item_id": bissap.id, "quantity": "40"})
    o2 = place(client, est, [{"item_id": bissap.id, "quantity": "40"}], mode="pickup", payment_mode="on_pickup",
               idem="ck_hold_00000000002")
    orders.confirm(owner, est, o2.id)
    Session.flush(); Session.refresh(bissap)
    assert bissap.quantity_available == 0 and bissap.availability == "sold_out"
    orders.cancel_by_staff(owner, est, o2.id, "Client injoignable")
    Session.flush(); Session.refresh(bissap)
    assert bissap.quantity_available == Decimal("40")


def test_daily_menu_limit(client, world):
    est, owner = world["resto"], world["owner"]
    entry = Session.scalar(select(DailyMenuEntry).where(DailyMenuEntry.quantity_limit.is_not(None)))
    order = place(client, est, [{"item_id": entry.item_id, "entry_id": entry.id, "quantity": "3"}],
                  mode="pickup", payment_mode="on_pickup", idem="ck_menu_00000000001")
    assert order.lines[0].unit_price == Decimal("2000")  # prix du menu
    orders.confirm(owner, est, order.id)
    Session.flush(); Session.refresh(entry)
    assert entry.sold == 3
    # Sans entry_id, le plat est rattaché au menu ouvert qui le propose (prix et quantité du menu).
    line = orders.price_line(est, {"item_id": entry.item_id, "quantity": "1"})
    assert line["entry"].id == entry.id and line["unit_price"] == Decimal("2000")


def test_generic_dish_only_sold_through_open_menu(client, world):
    from datetime import datetime
    from yfood.services import catalog
    est, owner = world["resto"], world["owner"]
    dish = catalog.save_item(owner, est, F({"name": "Soupe kandia", "category_code": "plat", "price": "2500",
                                            "description": "Soupe de gombo à l'huile de palme.", "halal": "1",
                                            "ingredients": "Gombo, huile de palme, poisson fumé"}))
    assert dish.in_catalog is False and dish.halal is True and dish.section_id is None
    dish.validated_version, dish.validation_status = dish.version, "accepted"
    dish.public = catalog.snapshot(dish)
    Session.flush()
    with pytest.raises(DomainError):  # dans aucun menu
        orders.price_line(est, {"item_id": dish.id, "quantity": "1"})
    for m in catalog.menus(est):  # le package Classique permet 3 menus : on libère la place
        if m.title != "Déjeuner et dîner":
            m.status = "archived"
    dinner = catalog.save_menu(owner, est, F({"title": "Dîner", "available_from": "19:00", "available_until": "23:00"}))
    catalog.save_entries(owner, est, dinner, F({"item_id[]": [dish.id]}))
    dinner.status = "published"  # (le package Découverte limite le nombre de menus publiés via publish_menu)
    Session.flush()
    at = lambda h: datetime.combine(catalog.accounts.local_now().date(), datetime.min.time()).replace(hour=h)
    assert catalog.menu_open(dinner, at(20)) and not catalog.menu_open(dinner, at(12))
    assert dinner not in catalog.current_menus(est, at(12)) and dinner in catalog.current_menus(est, at(20))
    late = catalog.save_menu(owner, est, F({"title": "Nuit", "available_from": "22:00", "available_until": "02:00"}))
    late.status = "published"
    assert catalog.menu_open(late, at(1)) and catalog.menu_open(late, at(23)) and not catalog.menu_open(late, at(3))
    with pytest.raises(DomainError):  # 4e menu refusé (Classique : 3 menus)
        catalog.save_menu(owner, est, F({"title": "Goûter"}))
    with pytest.raises(DomainError):
        catalog.save_menu(owner, est, F({"title": ""}))


def test_online_payment_webhook_gates_kitchen(client, world, app):
    est, owner = world["resto"], world["owner"]
    est.wave_number = "+221770009999"
    est.order_rules = {**est.order_rules, "payment_modes": ["online", "on_pickup"]}
    Session.commit()
    order = place(client, est, [{"item_id": item(est, "Yassa poulet").id, "quantity": "1"}], mode="pickup",
                  payment_mode="online", method="wave", idem="ck_pay_000000000001")
    pay = payments.pending_for_order(order)
    orders.confirm(owner, est, order.id)
    with pytest.raises(Conflict):
        orders.start_preparation(owner, est, order.id)
    Session.commit()
    body = json.dumps({"reference": pay.reference, "transaction_id": "WAVE-TX-1", "amount": "2000",
                       "status": "succeeded"}).encode()
    bad = client.post("/api/v1/webhooks/payments/wave", data=body, headers={"X-Signature": "00"})
    assert bad.status_code == 403
    sig = hmac.new(b"w" * 40, body, hashlib.sha256).hexdigest()
    r = client.post("/api/v1/webhooks/payments/wave", data=body, headers={"X-Signature": sig,
                                                                         "Content-Type": "application/json"})
    assert r.status_code == 200, r.data
    r = client.post("/api/v1/webhooks/payments/wave", data=body, headers={"X-Signature": sig})
    assert r.status_code == 200  # rejeu idempotent
    Session.expire_all()
    order = Session.get(Order, order.id)
    assert order.payment_status == "paid" and order.amount_paid == Decimal("2000")
    orders.start_preparation(owner, est, order.id)
    # Remboursement partiel après encaissement, puis double remboursement impossible.
    payments.refund(owner, est, pay.id, "500", "Plat incomplet", key="rk_1")
    with pytest.raises(Conflict):
        payments.refund(owner, est, pay.id, "500", "Plat incomplet", key="rk_1")
    assert Session.get(Payment, pay.id).status == "partially_refunded"


class FakeTransit:
    def __init__(self):
        self.calls = []
        self.status = "requested"

    def __call__(self, method, path, payload=None, idempotency_key=None):
        self.calls.append((method, path, idempotency_key))
        if path == "/deliveries/estimate":
            return {"fee": "1500", "distance_km": 3.2, "estimated_duration_min": 18}
        if method == "POST" and path == "/deliveries":
            return {"id": "dlv_ext_1", "number": "YT-1", "status": self.status, "fee": "1500",
                    "pickup_code": "4821", "delivery_code": "7710",
                    "courier": {"display_name": "Moussa", "transport_type": "moto", "phone": "secret"}}
        if path.startswith("/deliveries/dlv_ext_1"):
            return {"id": "dlv_ext_1", "status": self.status}
        raise AssertionError(path)


def _signed(client, payload):
    body = json.dumps(payload).encode()
    ts = str(int(time.time()))
    sig = hmac.new(b"y" * 40, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    return client.post("/api/v1/webhooks/ytransit", data=body, headers={"X-YTransit-Signature": f"t={ts},v1={sig}"})


def test_delivery_with_ytransit(client, world, monkeypatch):
    est, owner = world["resto"], world["owner"]
    fake = FakeTransit()
    monkeypatch.setattr(transit, "_call", fake)
    est.delivery = True
    est.lat, est.lng = 14.7190, -17.4500  # ≈ 4,34 km du client : 6,5 km estimés → 500 + 150 × 6,5 = 1 475 → 1 500 F
    est.order_rules = {**est.order_rules, "payment_modes": ["on_delivery", "on_pickup"]}
    Session.commit()
    dest = {"address": "Rue 10, Médina", "region": "Dakar", "department": "Dakar", "commune_code": "DAK-MEDINA",
            "recipient_name": "Fatou", "recipient_phone": "+221770002233",
            "lat": "14.6800", "lng": "-17.4500", "landmark": "Derrière la mosquée"}
    order = place(client, est, [{"item_id": item(est, "Yassa poulet").id, "quantity": "1"}], mode="delivery",
                  payment_mode="on_delivery", quoted_fee="1500", idem="ck_dlv_000000000001", **dest)
    assert order.delivery_fee == Decimal("1500") and order.total == Decimal("3500")
    orders.confirm(owner, est, order.id)
    orders.start_preparation(owner, est, order.id)
    orders.complete_preparation(owner, est, order.id)
    Session.commit()
    mission = Session.scalar(select(TransitMission))
    assert mission.external_id is None  # « livraison en cours de traitement » : le worker transmet
    transit.process_pending()
    Session.commit()
    Session.refresh(mission)
    assert order.status == "handoff_to_transit" and mission.external_id == "dlv_ext_1"
    assert mission.pickup_code == "4821" and "phone" not in mission.courier and mission.cod_amount == Decimal("3500")
    assert [c[2] for c in fake.calls if c[:2] == ("POST", "/deliveries")] == [f"yfood-{order.id}"]
    # Renvoi : pas de deuxième mission.
    transit.request_for(order)
    assert Session.query(TransitMission).count() == 1 and sum(1 for c in fake.calls if c[1] == "/deliveries") == 1
    ev = {"id": "evt_1", "type": "delivery.picked_up",
          "data": {"delivery": {"id": "dlv_ext_1", "status": "picked_up"}}}
    assert _signed(client, ev).status_code == 200
    assert _signed(client, ev).get_json()["data"]["result"] == "duplicate"
    bad = client.post("/api/v1/webhooks/ytransit", data=json.dumps(ev), headers={"X-YTransit-Signature": "t=1,v1=0"})
    assert bad.status_code == 403
    Session.expire_all()
    assert Session.get(Order, order.id).status == "delivering"
    _signed(client, {"id": "evt_2", "type": "delivery.completed",
                     "data": {"delivery": {"id": "dlv_ext_1", "status": "delivered"}}})
    Session.expire_all()
    order = Session.get(Order, order.id)
    assert order.status == "delivered" and order.sale_recorded and order.payment_status == "collected_by_transit"
    data = accounting_client.call("dashboard", {"scope_id": est.id})
    assert Decimal(data["delivery_fees_due"]) == Decimal("1500")  # jamais un revenu de l'établissement
    assert Decimal(data["sales_revenue"]) == Decimal("2000") and Decimal(data["cod_receivable"]) == Decimal("3500")
    payments.cod_remitted(owner, est, order, "bank", "VIR-001")
    data = accounting_client.call("dashboard", {"scope_id": est.id})
    assert Decimal(data["cod_receivable"]) == 0


def test_transit_unreachable_retries_without_duplicate(client, world, monkeypatch):
    est, owner = world["resto"], world["owner"]
    est.delivery = True
    est.order_rules = {**est.order_rules, "payment_modes": ["on_delivery", "on_pickup"]}
    Session.commit()
    fake = FakeTransit()
    monkeypatch.setattr(transit, "_call", fake)
    order = place(client, est, [{"item_id": item(est, "Yassa poulet").id, "quantity": "1"}], mode="delivery",
                  payment_mode="on_delivery", idem="ck_dlv_000000000002", address="Rue 2, Plateau",
                  region="Dakar", department="Dakar", commune_code="DAK-DAKARPLATEAU", recipient_name="Ali", recipient_phone="+221770004455",
                  lat="14.67", lng="-17.43", landmark="Face à la pharmacie")

    def down(*a, **k):
        raise transit.TransitUnavailable("réseau")
    monkeypatch.setattr(transit, "_call", down)
    orders.confirm(owner, est, order.id)
    orders.start_preparation(owner, est, order.id)
    orders.complete_preparation(owner, est, order.id)
    transit.process_pending()
    mission = Session.scalar(select(TransitMission))
    assert mission.external_id is None and mission.next_attempt_at is not None
    monkeypatch.setattr(transit, "_call", fake)
    mission.next_attempt_at = None
    Session.commit()
    transit.process_pending()
    Session.commit()
    assert Session.scalar(select(TransitMission)).external_id == "dlv_ext_1"


def test_local_sync_is_idempotent(client, world):
    est, owner = world["resto"], world["owner"]
    order = place(client, est, [{"item_id": item(est, "Yassa poulet").id, "quantity": "1"}], mode="pickup",
                  payment_mode="on_pickup", idem="ck_loc_000000000001")
    dev, token = local.register_device(owner, est, "Tablette caisse")
    Session.commit()
    h = {"Authorization": f"Bearer {token}"}
    snap = client.get("/api/v1/local/snapshot", headers=h).get_json()["data"]
    assert any(o["number"] == order.number for o in snap["orders"])
    ops = {"batch_key": "b1", "operations": [
        {"key": "op1", "op": "order.confirm", "order_id": order.id, "expected_status": "received"},
        {"key": "op2", "op": "order.start_preparation", "order_id": order.id}]}
    r = client.post("/api/v1/local/sync", json=ops, headers=h).get_json()["data"]
    assert r["applied"] == 2 and not r["rejected"]
    ops2 = {"batch_key": "b2", "operations": [{"key": "op1", "op": "order.confirm", "order_id": order.id}]}
    r = client.post("/api/v1/local/sync", json=ops2, headers=h).get_json()["data"]
    assert r["applied"] == 0
    Session.expire_all()
    assert Session.get(Order, order.id).status == "in_preparation"
    local.revoke_device(owner, est, dev.id)
    Session.commit()
    assert client.get("/api/v1/local/snapshot", headers=h).status_code == 403


def test_inventory_and_purchases(world):
    est, owner = world["resto"], world["owner"]
    rice = Session.scalar(select(Ingredient).where(Ingredient.name == "Riz brisé"))
    sup = inventory.save_supplier(owner, est, {"name": "Marché Sandaga", "phone": ""})

    class F(dict):
        def getlist(self, k):
            return []
    p = inventory.create_purchase(owner, est, F({"supplier_id": sup.id, "ing_0": rice.id, "qty_0": "10",
                                                 "unit_0": "kg", "cost_0": "500"}))
    inventory.receive_purchase(owner, est, p.id, paid=False)
    assert rice.stock == Decimal("35")
    with pytest.raises(Conflict):
        inventory.receive_purchase(owner, est, p.id)
    inventory.pay_purchase(owner, est, p.id, "wave")
    with pytest.raises(DomainError):
        inventory.movement(owner, est, rice.id, "loss", "1", "")  # motif obligatoire
    inventory.movement(owner, est, rice.id, "loss", "500", "Sac percé", unit="g")
    assert rice.stock == Decimal("34.5")
    with pytest.raises(DomainError):
        inventory.convert(1, "kg", "l")
    inv = inventory.start_count(owner, est)
    inventory.save_count(owner, est, inv.id, F({f"counted_{i.id}": "30" for i in inventory.ingredients(est)}),
                         validate=True)
    assert rice.stock == Decimal("30")
    inventory.record_expense(owner, est, {"category": "gas", "label": "Bouteille de gaz", "amount": "6500",
                                          "method": "cash"})
    Session.commit()
    types = journal_types()
    assert {"purchase.received", "purchase.paid", "expense.recorded"} <= set(types)
    assert Session.query(StockMovement).filter_by(kind="inventory").count() >= 1


def test_b2b_supply(world):
    resto, depot, owner, wholesaler = world["resto"], world["depot"], world["owner"], world["wholesaler"]
    riz = item(depot, "Riz brisé parfumé")
    rice = Session.scalar(select(Ingredient).where(Ingredient.name == "Riz brisé"))

    class F(dict):
        def getlist(self, k):
            return []
    with pytest.raises(DomainError):
        supply.request(owner, resto, depot.id, F({f"qty_{riz.id}": "100"}))  # conditions non acceptées
    with pytest.raises(DomainError):
        supply.request(owner, resto, depot.id, F({f"qty_{riz.id}": "10", "accept_terms": "1"}))  # minimum 25
    so = supply.request(owner, resto, depot.id, F({f"qty_{riz.id}": "100", "accept_terms": "1"}))
    assert so.total == Decimal("42000")  # tarif par volume
    with pytest.raises(Exception):
        supply.accept(owner, resto, so.id)  # l'acheteur n'accepte pas sa propre demande
    supply.accept(wholesaler, depot, so.id)
    supply.ship(wholesaler, depot, so.id)
    supply.receive(owner, resto, so.id, {riz.id: rice.id})
    assert rice.stock == Decimal("125")
    supply.declare_payment(owner, resto, so.id, "wave", "WV-55")
    supply.confirm_payment(wholesaler, depot, so.id)
    Session.commit()
    seller = accounting_client.call("dashboard", {"scope_id": depot.id})
    buyer = accounting_client.call("dashboard", {"scope_id": resto.id})
    assert Decimal(seller["b2b_revenue"]) == Decimal("42000") and Decimal(buyer["purchases"]) == Decimal("42000")


def test_accounting_access_isolation(client, world):
    login(client, "resto@demo.yfood.local")
    assert client.get(f"/pro/{world['resto'].id}/comptabilite").status_code == 200
    r = client.get(f"/pro/{world['depot'].id}/comptabilite")
    assert r.status_code == 404
    with pytest.raises(DomainError):
        accounting_client.establishment_filters(world["wholesaler"], world["resto"])


def test_structured_purchase_invoice_and_fifo_cost(world, app):
    """Facture vide → fournisseur, ingrédient (sacs de 25 kg), pièce → réception : un lot par ligne à son coût ;
    racheté plus cher, l'ingrédient garde deux lots et le plus ancien est consommé d'abord."""
    import io
    from werkzeug.datastructures import FileStorage
    from yfood.models import StockLot
    est, owner = world["resto"], world["owner"]
    onion = inventory.save_ingredient(owner, est, {"name": "Oignon", "unit": "kg", "alert_threshold": "1"})
    start = onion.stock

    def buy(price_bag):
        p = inventory.new_invoice(owner, est)
        assert p.supplier_id is None and not p.lines
        assert inventory.new_invoice(owner, est).id == p.id  # brouillon vide repris
        with pytest.raises(DomainError):
            inventory.receive_purchase(owner, est, p.id)  # pas encore de fournisseur
        inventory.invoice_supplier(owner, est, p.id, {"name": "Grossiste Tilène", "phone": ""})
        inventory.invoice_add_line(owner, est, p.id, {"ingredient_id": onion.id, "purchase_unit": "Sac",
                                                      "pack_count": "4", "qty_per_unit": "25", "unit": "kg",
                                                      "price_per_unit": price_bag})
        inventory.attach_invoice(owner, est, p.id, FileStorage(io.BytesIO(b"%PDF-1.4 x"), filename="f.pdf",
                                                               content_type="application/pdf"))
        inventory.receive_purchase(owner, est, p.id, paid=True, method="cash")
        return p

    p1 = buy("15000")
    assert p1.status == "received" and p1.invoice_key and Decimal(p1.lines[0]["quantity"]) == 100
    buy("20000")
    assert onion.stock == start + 200
    lots = Session.scalars(select(StockLot).where(StockLot.ingredient_id == onion.id, StockLot.unit_cost.isnot(None))
                           .order_by(StockLot.created_at)).all()
    assert [l.unit_cost for l in lots] == [Decimal("600"), Decimal("800")]
    inventory.movement(owner, est, onion.id, "loss", str(start + 110), "Contrôle FIFO")
    Session.flush()
    assert [l.quantity_remaining for l in lots] == [0, 90]  # le lot ancien est épuisé avant le récent


def test_location_from_national_referential(world):
    """Région → département → commune obligatoires (référentiel partagé avec Y-Transit), sans coordonnées GPS."""
    import pytest
    from yfood.services import accounts
    from yfood.utils import DomainError
    est = world["resto"]
    with pytest.raises(DomainError):
        accounts.set_location(est, {"region": "Thiès", "department": "Pikine", "commune_code": "PIK-MBAO",
                                    "address": "Cité Mbao, villa 12"})
    with pytest.raises(DomainError):
        accounts.set_location(est, {"region": "Dakar", "department": "Pikine", "commune_code": "PIK-MBAO",
                                    "address": "Mbao"})
    accounts.set_location(est, {"region": "Dakar", "department": "Pikine", "commune_code": "PIK-MBAO",
                                "address": "Cité Mbao, villa 12"})
    assert (est.region, est.department, est.commune_code) == ("Dakar", "Pikine", "PIK-MBAO")
