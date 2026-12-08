"""Toutes les pages s'affichent (rendu des gabarits) pour chaque profil."""
from yfood.db import Session
from yfood.models import Item

from .conftest import login


def _ok(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.status_code, r.data[:500])
    return r


def test_public_pages(client, world):
    est = world["resto"]
    item = Session.query(Item).filter_by(establishment_id=est.id).first()
    for url in ("/", "/?q=thie", "/?mode=pickup", f"/e/{est.slug}", f"/e/{est.slug}?src=qr",
                f"/e/{est.slug}/article/{item.id}", f"/e/{est.slug}/panier", f"/e/{est.slug}/qr.svg",
                "/connexion", "/inscription", "/inscription?pro=1", "/mot-de-passe/oublie", "/sante",
                "/api/v1/health"):
        _ok(client, url)
    assert client.get("/e/inconnu").status_code == 404
    assert client.get("/pro/").status_code == 302


def test_pro_pages(client, world):
    est = world["resto"]
    login(client, "resto@demo.yfood.local")
    item = Session.query(Item).filter_by(establishment_id=est.id).first()
    base = f"/pro/{est.id}"
    for url in ("/pro/", f"/pro/compte/{est.account_id}", "/pro/consolide", f"{base}/", f"{base}/caisse",
                f"{base}/cuisine", f"{base}/service", f"{base}/retrait", f"{base}/livraisons", f"{base}/commandes",
                f"{base}/catalogue", f"{base}/catalogue/nouveau", f"{base}/catalogue/{item.id}", f"{base}/menus",
                f"{base}/parametres", f"{base}/equipe", f"{base}/stocks", f"{base}/achats",
                f"{base}/approvisionnement", f"{base}/approvisionnement/fournisseur/{world['depot'].id}",
                f"{base}/comptabilite", f"{base}/statistiques", f"{base}/appareils",
                "/compte/notifications", "/compte/securite", "/mes-commandes"):
        _ok(client, url)
    # Isolation : l'établissement d'un autre professionnel est introuvable.
    assert client.get(f"/pro/{world['depot'].id}/").status_code == 404
    assert client.get("/admin/").status_code == 404


def test_admin_pages(client, world):
    login(client, "direction@test.local")
    for url in ("/admin/", "/admin/qualification", "/admin/validations", "/admin/referentiels", "/admin/parametres",
                "/admin/etablissements", "/admin/commandes", "/admin/transit", "/admin/paiements", "/admin/avis",
                "/admin/comptabilite", "/admin/equipe", "/admin/comptes", "/admin/audit", "/admin/observabilite"):
        _ok(client, url)


def test_accountant_restricted(client, world):
    login(client, "compta@test.local")
    _ok(client, "/admin/comptabilite")
    assert client.get("/admin/equipe").status_code == 403
    assert client.get("/admin/qualification").status_code == 403


def test_expired_activation_link_can_be_resent(client, app, monkeypatch):
    """Lien expiré ou jamais reçu : nouveau lien envoyé à l'adresse du compte (page du lien ou formulaire)."""
    from datetime import timedelta
    from sqlalchemy import select
    from yfood.db import Session
    from yfood.models import ActivationToken, User
    from yfood.services import identity
    from yfood.utils import utcnow
    sent = []
    monkeypatch.setattr("yfood.services.identity.mailer.deliver",
                        lambda to, subject, tpl, **ctx: (sent.append((to, ctx.get("link"))), (True, ""))[1])
    u = User(email="lent@test.local", first_name="Lent", last_name="Test", state="pending_activation")
    Session.add(u)
    Session.flush()
    raw = identity.issue_token(u, "activation")
    tok = Session.scalar(select(ActivationToken).where(ActivationToken.user_id == u.id))
    tok.expires_at = tok.created_at = utcnow() - timedelta(days=5)
    Session.commit()
    page = client.get(f"/activation/{raw}")
    assert page.status_code == 400 and "nouveau-lien" in page.get_data(as_text=True)
    assert client.post(f"/activation/{raw}/nouveau-lien").status_code == 302
    assert sent and sent[-1][0] == "lent@test.local"
    new = sent[-1][1].rsplit("/", 1)[-1]
    assert client.get(f"/activation/{new}").status_code == 200
    n = len(sent)
    client.post("/activation/renvoyer", data={"email": "lent@test.local"})
    assert len(sent) == n  # moins de 2 minutes : pas de rafale
    client.post("/activation/renvoyer", data={"email": "inconnu@test.local"})
    assert len(sent) == n  # compte inconnu : rien, et réponse identique
    assert client.get("/activation/renvoyer").status_code == 200


def test_signup_pseudo_email_then_completion_then_structures(client, app, monkeypatch):
    """Inscription : pseudo + email → lien → prénom, nom, mot de passe ; puis une ou plusieurs structures."""
    from sqlalchemy import select
    from yfood.db import Session
    from yfood.models import BusinessAccount, User
    sent = []
    monkeypatch.setattr("yfood.services.identity.mailer.deliver",
                        lambda to, subject, tpl, **ctx: (sent.append((to, ctx.get("link"))), (True, ""))[1])
    page = client.get("/inscription").get_data(as_text=True)
    assert 'name="pseudo"' in page and 'name="first_name"' not in page
    r = client.post("/inscription", data={"pseudo": "awa_d", "email": "awa@test.local", "pro": "1"})
    assert r.status_code == 200 and sent[-1][0] == "awa@test.local" and sent[-1][1].endswith("?pro=1")
    n = len(sent)
    client.post("/inscription", data={"pseudo": "AWA_D", "email": "autre@test.local"})  # pseudo déjà pris
    assert len(sent) == n and not Session.scalar(select(User).where(User.email == "autre@test.local"))
    raw = sent[-1][1].split("/activation/")[1].split("?")[0]
    form = client.get(f"/activation/{raw}?pro=1").get_data(as_text=True)
    assert "awa_d" in form and 'name="first_name"' in form and 'name="pseudo"' not in form
    r = client.post(f"/activation/{raw}?pro=1", data={"first_name": "Awa", "last_name": "Diop", "password": "abcd1234efgh",
                                                     "password2": "abcd1234efgh"})
    assert r.status_code == 302 and r.headers["Location"].endswith("#d-structure")
    u = Session.scalar(select(User).where(User.pseudo == "awa_d"))
    assert u.state == "active" and u.first_name == "Awa"
    from yfood.services import referentials
    code = referentials.activities()[0].code
    for name in ("Chez Awa", "Awa Fast"):
        r = client.post("/pro/", data={"action": "account", "name": name, "seller_class": "establishment",
                                       "activity_codes": [code]})
        assert r.status_code == 302
    assert Session.scalar(select(func_count()).select_from(BusinessAccount).where(
        BusinessAccount.owner_user_id == u.id)) == 2


def func_count():
    from sqlalchemy import func
    return func.count()


def test_legacy_pages_point_to_frontend():
    from yfood import legacy_target
    assert legacy_target("/") == "/" and legacy_target("/inscription") == "/connexion?inscription=1"
    assert legacy_target("/pro/") == "/pro/etablissements"
    assert legacy_target("/pro/est_1/") == "/pro/etablissements/est_1"
    assert legacy_target("/pro/est_1/parametres") == "/pro/etablissements/est_1"
    assert legacy_target("/pro/est_1/caisse") == "/pro/postes/est_1/caisse"
    assert legacy_target("/e/chez-awa") == "/r/chez-awa"
    assert legacy_target("/mot-de-passe/oublie") == "/mot-de-passe-oublie"
    assert legacy_target("/mot-de-passe/reinitialiser/abc") == "/mot-de-passe/reinitialiser/abc"
    for kept in ("/activation/abc", "/pro/est_1/stocks", "/pro/est_1/achats", "/media/x.png", "/api/v1/me",
                 "/admin/"):
        assert legacy_target(kept) is None
