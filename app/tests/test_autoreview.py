"""Structures et établissements : enregistrés inactifs, envoyés à Y-GPU, activés (ou non) à son verdict."""
from sqlalchemy import select

from yfood.db import Session
from yfood.models import AIReview, BusinessAccount, Establishment, Notification, User
from yfood.services import accounts, reviews
from yfood.socle import ygpu_client


def _enable(app):
    Session.query(AIReview).delete()  # revues des données de démonstration : hors sujet ici
    Session.commit()
    app.config.update(YGPU_ENABLED=True, YGPU_BASE_URL="http://ygpu.test/api/v1", YGPU_API_KEY="k" * 40,
                      YGPU_CALLBACK_SECRET="c" * 40, YGPU_MEDIA_BASE_URL="http://y-food:8000")


def _answer(monkeypatch, status, issues=(), sent=None, findings=()):
    def fake(method, path, payload=None, timeout=30, request_id="", idempotency=""):
        if sent is not None:
            sent.append((method, path, payload))
        return {"analysis_status": "COMPLETED", "status": status, "confidence": 0.9,
                "coherence": "COHERENT" if status == "accepted" else "INCOHERENT",
                "detected_issues": list(issues), "findings": list(findings)}
    monkeypatch.setattr(ygpu_client, "_request", fake)


def _new_establishment(world):
    acc = world["resto"].account
    est = Establishment(account_id=acc.id, name="Dibiterie Fass", slug="dibiterie-fass", activity_codes=["restaurant"],
                        description="Dibiterie : agneau grillé, frites, oignons.", address="Rue 10, Fass, Dakar",
                        lat=14.68, lng=-17.45, phone="+221770000000", pickup=True,
                        opening_hours={str(d): [["08:00", "23:00"]] for d in range(7)})
    Session.add(est)
    Session.commit()
    return est


def _notes(user_id, like):
    return Session.scalars(select(Notification).where(Notification.user_id == user_id,
                                                      Notification.title.like(like))).all()


def test_new_establishment_is_inactive_until_accepted(app, world, monkeypatch):
    _enable(app)
    sent = []
    _answer(monkeypatch, "accepted", sent=sent)
    est = _new_establishment(world)
    assert (est.status, est.validation_status) == ("draft", "pending")
    assert "Validation en cours" in " ".join(accounts.publication_issues(est))
    reviews.process()
    Session.commit()
    method, path, payload = sent[0]
    assert (method, path) == ("POST", "/validation/requests")
    assert payload["entity"]["type"] == "establishment" and "agneau" in payload["entity"]["description"]
    assert "pornographie" in payload["context"]["site_context"]
    Session.refresh(est)
    assert (est.validation_status, est.status) == ("accepted", "published")
    assert _notes(est.account.owner_user_id, "%est en ligne%")


def test_rejected_change_takes_establishment_offline_and_tells_creator(app, world, monkeypatch):
    _enable(app)
    est = world["resto"]
    assert est.status == "published"
    _answer(monkeypatch, "rejected", issues=["Concession automobile : hors sujet pour Y-Food."])
    est.description = "Vente de voitures d'occasion, révision et pièces détachées."
    Session.commit()
    row = Session.scalar(select(AIReview).where(AIReview.entity_type == "establishment", AIReview.entity_id == est.id))
    assert row is not None and row.status == "queued" and row.operation == "UPDATE"
    assert est.validation_status == "pending" and est.status == "published"  # en ligne jusqu'au verdict
    reviews.process()
    Session.commit()
    Session.refresh(est)
    assert (est.validation_status, est.status) == ("rejected", "draft")
    notes = _notes(est.account.owner_user_id, "%à corriger%")
    assert notes and "automobile" in notes[0].body
    # Correction : nouvelle révision, puis acceptation → remise en ligne automatique.
    _answer(monkeypatch, "accepted")
    est.description = "Restaurant de cuisine sénégalaise : thiéboudienne, yassa, mafé."
    Session.commit()
    Session.expire_all()
    row = Session.get(AIReview, row.id)
    assert row.status == "queued" and row.revision == 2
    reviews.process()
    Session.commit()
    Session.refresh(est)
    assert (est.validation_status, est.status) == ("accepted", "published")


def test_undetermined_goes_to_dashwood_who_decides(app, world, monkeypatch):
    _enable(app)
    _answer(monkeypatch, "review_required", issues=["Logo illisible."])
    est = _new_establishment(world)
    reviews.process()
    Session.commit()
    Session.refresh(est)
    assert est.validation_status == "review" and est.status == "draft"
    dashwood = Session.scalar(select(User).where(User.is_system.is_(True)))
    assert _notes(dashwood.id, "%à trancher%")
    assert [r.entity_id for r in reviews.to_decide()] == [est.id]
    reviews.decide(dashwood, "establishment", est.id, "accepted", "Logo vérifié.")
    Session.commit()
    Session.refresh(est)
    assert (est.validation_status, est.status) == ("accepted", "published")


def test_ygpu_down_keeps_waiting(app, world, monkeypatch):
    _enable(app)

    def down(*a, **k):
        raise ygpu_client.YGPUUnavailable("HTTP 503")
    monkeypatch.setattr(ygpu_client, "_request", down)
    est = _new_establishment(world)
    reviews.process()
    Session.commit()
    Session.refresh(est)
    row = Session.scalar(select(AIReview).where(AIReview.entity_id == est.id))
    assert row.status == "unavailable" and est.status == "draft" and est.validation_status == "pending"


def test_new_structure_is_queued(app, world):
    acc = BusinessAccount(owner_user_id=world["owner"].id, name="Traiteur Ndeye", seller_class="establishment",
                          activity_codes=["restaurant"])
    Session.add(acc)
    Session.commit()
    row = Session.scalar(select(AIReview).where(AIReview.entity_type == "structure", AIReview.entity_id == acc.id))
    assert row is not None and row.status == "queued" and acc.validation_status == "pending"


def test_rejected_cover_is_deleted_without_new_review(app, world, monkeypatch):
    _enable(app)
    est = _new_establishment(world)
    est.logo_key, est.cover_key = "establishments/x/logo.png", "establishments/x/cover.jpg"
    Session.commit()
    _answer(monkeypatch, "rejected", issues=["La deuxième image montre une voiture."], findings=[
        {"basis": "visual", "category": "IMAGE_MISMATCH", "description": "La deuxième image montre une voiture.",
         "severity": "HIGH"}])
    reviews.process()
    Session.commit()
    Session.expire_all()
    est = Session.get(Establishment, est.id)
    assert (est.logo_key, est.cover_key, est.validation_status) == ("establishments/x/logo.png", "", "rejected")
    row = Session.scalar(select(AIReview).where(AIReview.entity_type == "establishment", AIReview.entity_id == est.id))
    assert row.status == "rejected"  # le retrait de l'image ne relance pas de revue : le motif reste affiché
    notes = _notes(est.account.owner_user_id, "%image refusée supprimée%")
    assert notes and "couverture" in notes[0].body
