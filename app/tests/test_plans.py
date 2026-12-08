"""Packages de visibilité, produits sans menu (bars, glaciers…), espace de l'établissement."""
from decimal import Decimal

import pytest
from sqlalchemy import select

from yfood.db import Session
from yfood.models import Subscription
from yfood.services import accounts, catalog, checkout, referentials
from yfood.utils import DomainError


class F(dict):
    def getlist(self, k):
        return self.get(k + "[]", [])


def _publish(item):
    item.validated_version, item.validation_status = item.version, "accepted"
    item.public = catalog.snapshot(item)


def test_default_plans():
    plans = {p.code: p for p in referentials.plans()}
    assert list(plans) == ["classique", "extra", "superieur", "elite"]
    assert [plans[c].price for c in plans] == [0, 5000, 10000, 15000]
    assert plans["classique"].max_daily_menus == 1 and plans["classique"].max_menu_entries == 8
    assert plans["classique"].max_menus == 3
    assert all(plans[c].max_daily_menus == 3 for c in ("extra", "superieur", "elite"))
    assert referentials.plan("decouverte").code == "classique"  # ancien code
    assert [plans[c].max_followers for c in plans] == [100, 5000, 50000, 0]


def test_classique_one_menu_online_at_a_time(world):
    est, owner = world["resto"], world["owner"]
    assert accounts.effective_plan(est).code == "classique"
    for m in catalog.menus(est):
        m.status = "draft"
    first, second = catalog.menus(est)[:2]
    catalog.publish_menu(owner, est, first, "publish")
    with pytest.raises(DomainError, match="retirez d'abord"):
        catalog.publish_menu(owner, est, second, "publish")
    catalog.publish_menu(owner, est, first, "unpublish")
    catalog.publish_menu(owner, est, second, "publish")
    assert second.status == "published"


def test_bar_sells_products_without_menu(world):
    est, owner = world["resto"], world["owner"]
    est.activity_codes = ["bar"]
    beer = catalog.save_item(owner, est, F({"name": "Bière locale", "category_code": "boisson", "price": "1500",
                                            "halal": "0", "description": "Bouteille 33 cl bien fraîche."}))
    assert beer.in_catalog is True and beer.halal is False
    _publish(beer)
    assert catalog.orderable(beer)[0]
    with pytest.raises(DomainError, match="réservés aux restaurants"):
        catalog.save_menu(owner, est, F({"title": "Carte du soir"}))


def test_search_ranks_dishes_by_plan(client, world):
    resto = world["resto"]
    assert resto.plan_code == "classique"
    rival = accounts.by_slug("fall-denrees")
    rival.plan_code = "elite"  # le package est celui de l'établissement
    rival.activity_codes = ["glacier"]
    Session.commit()
    dishes = client.get("/api/v1/catalog").get_json()["data"]["dishes"]
    owners = [d["establishment"]["slug"] for d in dishes]
    assert "fall-denrees" in owners and "chez-awa" in owners
    assert owners.index("chez-awa") > max(i for i, o in enumerate(owners) if o == "fall-denrees")
    found = client.get("/api/v1/catalog?q=arachide").get_json()["data"]["dishes"]
    assert [d["name"] for d in found] == ["Mafé bœuf"]  # trouvé par ses ingrédients


def test_shop_page_qr_and_follow(client, app, world, monkeypatch):
    from tests.test_api_v1 import _login
    page = client.get("/api/v1/establishments/chez-awa").get_json()["data"]
    assert page["uses_menus"] and page["qr_url"] and page["followers"] == 0 and page["following"] is False
    titles = {m["title"] for m in page["menus"]}
    assert {"Déjeuner et dîner", "Menu du jour", "Petit-déjeuner"} <= titles  # même hors horaire
    assert all(i["orderable"] is False for m in page["menus"] if not m["open_now"] for i in m["items"])
    qr = client.get(page["qr_url"])
    assert qr.status_code == 200 and qr.mimetype == "image/svg+xml"
    h = _login(client, app, monkeypatch, "g-9", "fan@example.test")
    r = client.post("/api/v1/establishments/chez-awa/follow", headers=h).get_json()["data"]
    assert r == {"following": True, "followers": 1}


def test_subscription_paid_online(client, world):
    owner, est = world["owner"], world["resto"]
    sub, pay = accounts.request_subscription(owner, est, "superieur")
    assert pay.amount == Decimal("10000") and pay.method == "platform" and "/paiement/simulation/" in pay.checkout_url
    checkout.simulate(pay.provider_token, "success")
    Session.flush()
    assert Session.get(Subscription, sub.id).status == "active"
    assert est.plan_code == "superieur" and sub.establishment_id == est.id
    assert accounts.effective_plan(est).max_daily_menus == 3
    with pytest.raises(DomainError):
        accounts.effective_plan(est.account)  # jamais au niveau de la structure
    # Expiration : retour au Classique, les menus en trop repassent en brouillon.
    for m in catalog.menus(world["resto"]):
        m.status = "published"
    sub.end_at = sub.start_at
    accounts.expire_subscriptions()
    live = [m for m in catalog.menus(world["resto"]) if m.status == "published"]
    assert est.plan_code == "classique" and len(live) == 1
    assert Session.scalar(select(Subscription.status).where(Subscription.id == sub.id)) == "expired"


def test_cuisine_filter_and_search(client, world):
    est, owner = world["resto"], world["owner"]
    with pytest.raises(DomainError):
        catalog.save_item(owner, est, F({"name": "Plat", "category_code": "plat", "price": "1000", "cuisine": "lunaire"}))
    feed = lambda qs: [d["name"] for d in client.get(f"/api/v1/catalog?{qs}").get_json()["data"]["dishes"]]
    assert "Yassa poulet" in feed("cuisine=senegalaise") and feed("cuisine=chinoise") == []
    assert "Yassa poulet" in feed("q=sénégal")
    assert "chinoise" in client.get("/api/v1/referentials").get_json()["data"]["cuisines"]


def test_followed_establishments_come_first(client, app, world, monkeypatch):
    from tests.test_api_v1 import _login
    rival = accounts.by_slug("fall-denrees")
    rival.plan_code, rival.activity_codes = "elite", ["glacier"]
    Session.commit()
    h = _login(client, app, monkeypatch, "g-10", "habitue@example.test")
    client.post("/api/v1/establishments/chez-awa/follow", headers=h)
    owners = [d["establishment"]["slug"] for d in client.get("/api/v1/catalog", headers=h).get_json()["data"]["dishes"]]
    assert owners[0] == "chez-awa" and owners.index("fall-denrees") > max(i for i, o in enumerate(owners) if o == "chez-awa")
    ests = client.get("/api/v1/establishments", headers=h).get_json()["data"]["items"]
    assert ests[0]["slug"] == "chez-awa" and ests[0]["following"]


def test_followers_limited_by_plan(world):
    from yfood.models import User
    from yfood.services import quality
    est = world["resto"]
    referentials.plan("classique").max_followers = 2
    fans = []
    for i in range(3):
        u = User(email=f"fan{i}@example.test", pseudo=f"fan{i}", first_name="F", last_name="A", state="active")
        Session.add(u)
        fans.append(u)
    Session.flush()
    assert quality.toggle_favorite(fans[0], est) and quality.toggle_favorite(fans[1], est)
    with pytest.raises(DomainError, match="nombre maximal d'abonnés"):
        quality.toggle_favorite(fans[2], est)
    acc = est.account  # Élite : illimité (le package effectif vient de l'abonnement actif de l'établissement)
    sub = Subscription(account_id=acc.id, establishment_id=est.id, plan_code="elite", price=Decimal("15000"), status="active",
                       start_at=accounts.utcnow(), end_at=accounts.utcnow() + accounts.timedelta(days=30))
    Session.add(sub)
    Session.flush()
    assert quality.toggle_favorite(fans[2], est) and quality.followers_count(est) == 3


def test_catalog_lists_dishes_of_closed_published_menus_and_dish_page(client, world):
    from yfood.models import DailyMenu
    resto = world["resto"]
    menus = [m for m in catalog.current_menus(resto, include_closed=True) if m.entries]
    later = (accounts.local_now().hour + 12) % 24
    for m in menus:  # tous les menus fermés à cette heure : leurs plats restent visibles
        m.available_from, m.available_until = f"{later:02d}:00", f"{(later + 1) % 24:02d}:00"
    Session.commit()
    dishes = client.get("/api/v1/catalog").get_json()["data"]["dishes"]
    mine = [d for d in dishes if d["establishment"]["slug"] == "chez-awa"]
    assert mine and all(not d["orderable"] and d["why"].startswith("Servi de") for d in mine)
    assert len({d["id"] for d in mine}) == len(mine)  # un plat dans plusieurs menus n'apparaît qu'une fois
    assert all("structure_logo_url" in d["establishment"] for d in mine)
    detail = client.get(f"/api/v1/dishes/{mine[0]['id']}").get_json()["data"]
    assert detail["name"] == mine[0]["name"] and detail["menus"] and not detail["menus"][0]["open_now"]
    assert "ingredients" in detail and detail["establishment"]["slug"] == "chez-awa"
    assert Session.scalar(select(DailyMenu).where(DailyMenu.id == menus[0].id)).status == "published"
    assert client.get("/api/v1/dishes/inconnu").status_code == 404


def test_info_tab_saves_only_its_fields_and_structure_cover_is_served(client, world):
    resto, owner = world["resto"], world["owner"]
    address, commune = resto.address, resto.commune_code
    accounts.update_establishment(owner, resto, F({"name": resto.name, "description": "Cuisine de maman.",
                                                   "email": "chezawa.contact@gmail.com"}))
    assert (resto.address, resto.commune_code) == (address, commune) and resto.description == "Cuisine de maman."
    acc = resto.account
    acc.logo_key, acc.cover_key = f"structures/{acc.id}/logo.png", f"structures/{acc.id}/cover.png"
    Session.commit()
    # Une clé de couverture de structure n'est plus refusée (404 seulement parce que le fichier n'existe pas ici).
    from yfood.web import public
    seen = []
    real = public._send
    public._send = lambda key, cache: (seen.append(key), ("", 204))[1]
    try:
        client.get(f"/media/structures/{acc.id}/cover.png")
        client.get(f"/media/structures/{acc.id}/autre.png")
    finally:
        public._send = real
    assert seen == [f"structures/{acc.id}/cover.png"]


def test_each_establishment_has_its_own_package_and_books(client, world):
    """Deux établissements d'une même structure : packages, capacités et charges séparés."""
    from yfood.models import Establishment
    owner, resto = world["owner"], world["resto"]
    other = Establishment(account_id=resto.account_id, name="Chez Awa Almadies", slug="chez-awa-almadies",
                          activity_codes=["restaurant"])
    Session.add(other)
    Session.flush()
    sub, pay = accounts.request_subscription(owner, other, "elite")
    checkout.simulate(pay.provider_token, "success")
    Session.flush()
    assert (other.plan_code, resto.plan_code) == ("elite", "classique")
    assert accounts.effective_plan(resto).code == "classique"
    from yfood.models import OutboxEvent
    charged = Session.scalars(select(OutboxEvent).where(OutboxEvent.event_type == "subscription.charged")).all()
    assert charged and charged[-1].payload["dims"]["scope_id"] == other.id  # charge de CET établissement


def test_hidden_plan_granted_only_by_dashwood(client, world):
    from yfood.models import User
    plans = [p.code for p in referentials.plans()]
    assert "privilege" not in plans  # jamais proposé
    owner, est = world["owner"], world["resto"]
    with pytest.raises(DomainError):
        accounts.request_subscription(owner, est, "privilege")
    with pytest.raises(DomainError, match="administrateur système"):
        accounts.grant_plan(owner, est, "privilege")
    dash = Session.scalar(select(User).where(User.is_system.is_(True)))
    sub = accounts.grant_plan(dash, est, "privilege", 30, "Partenaire historique")
    assert sub.granted_by_id == dash.id and est.plan_code == "privilege"
    priv, elite = referentials.plan("privilege"), referentials.plan("elite")
    for f in ("max_items", "max_daily_menus", "max_menu_entries", "max_menus", "max_staff", "max_devices", "position"):
        assert getattr(priv, f) > getattr(elite, f), f
    assert priv.max_followers == 0  # illimité
    rival = accounts.by_slug("fall-denrees")
    rival.plan_code, rival.activity_codes = "elite", ["glacier"]
    Session.commit()
    owners = [d["establishment"]["slug"] for d in client.get("/api/v1/catalog").get_json()["data"]["dishes"]]
    assert owners[0] == "chez-awa"  # Privilège avant Élite
    accounts.revoke_grant(dash, est)
    assert est.plan_code == "classique"


def test_votes_place_establishments_on_nine_star_scale(client, app, world, monkeypatch):
    from tests.test_api_v1 import _login
    from yfood.services import votes
    assert votes.stars(0, 10) == 0 and votes.stars(10, 10) == 9 and votes.stars(5, 10) == 4.5
    assert votes.stars(1, 10) == 1 and votes.stars(3, 7) == 4 and votes.stars(4, 0) == 0
    assert {votes.stars(v, 36) for v in range(37)} == {i / 2 for i in range(19)}  # 18 pas d'une demi-étoile
    rival = accounts.by_slug("fall-denrees")
    rival.status = "published"
    Session.commit()
    voters = [_login(client, app, monkeypatch, f"g-v{i}", f"votant{i}@example.test") for i in range(3)]
    for h in voters:
        r = client.post("/api/v1/establishments/chez-awa/vote", headers=h).get_json()["data"]
    assert r == {"voted": True, "votes": 3, "stars": 9.0}
    r = client.post("/api/v1/establishments/fall-denrees/vote", headers=voters[0]).get_json()["data"]
    assert r["votes"] == 1 and r["stars"] == 3.0  # 1/3 du plus voté → 3 étoiles
    r = client.post("/api/v1/establishments/chez-awa/vote", headers=voters[0]).get_json()["data"]
    assert r == {"voted": False, "votes": 2, "stars": 9.0}  # vote retiré, toujours le plus voté
    page = client.get("/api/v1/establishments/fall-denrees", headers=voters[0]).get_json()["data"]
    assert page["voted"] is True and page["stars"] == 4.5  # 1/2 du plus voté
    own = _login(client, app, monkeypatch, "g-owner", world["owner"].email)
    assert client.post("/api/v1/establishments/chez-awa/vote", headers=own).status_code == 400
