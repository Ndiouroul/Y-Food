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
                f"{base}/comptabilite", f"{base}/statistiques", f"{base}/appareils", "/compte/gpu",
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
