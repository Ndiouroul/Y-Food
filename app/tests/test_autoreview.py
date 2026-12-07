"""Tout élément créé ou modifié (structure, établissement…) est soumis à Y-GPU avec le contexte du site."""
from sqlalchemy import select

from yfood.db import Session
from yfood.models import AIReview, Notification
from yfood.services import reviews
from yfood.socle import ygpu_client


def _enable(app):
    app.config.update(YGPU_ENABLED=True, YGPU_BASE_URL="http://ygpu.test/api/v1", YGPU_API_KEY="k" * 40,
                      YGPU_CALLBACK_SECRET="c" * 40, YGPU_MEDIA_BASE_URL="http://y-food:8000")


def test_establishment_change_is_reviewed(app, world, monkeypatch):
    _enable(app)
    est = world["resto"]
    sent = []

    def fake(method, path, payload=None, timeout=30, request_id="", idempotency=""):
        sent.append((method, path, payload))
        return {"analysis_status": "COMPLETED", "coherence": "INCOHERENT", "category_match": False,
                "image_description_match": None, "status": "rejected", "confidence": 0.9,
                "detected_issues": ["Concession automobile : hors sujet pour Y-Food."], "findings": []}
    monkeypatch.setattr(ygpu_client, "_request", fake)
    Session.query(AIReview).delete()
    Session.commit()
    est.description = "Vente de voitures d'occasion, révision et pièces détachées."
    Session.commit()
    row = Session.scalar(select(AIReview).where(AIReview.entity_type == "establishment",
                                                AIReview.entity_id == est.id))
    assert row is not None and row.status == "queued" and row.operation == "UPDATE"
    est.views_count = (getattr(est, "views_count", 0) or 0)  # champ non examiné : pas de nouvelle revue
    reviews.process()
    Session.commit()
    method, path, payload = sent[0]
    assert (method, path) == ("POST", "/validation/requests")
    assert payload["entity"]["type"] == "establishment" and "voitures" in payload["entity"]["description"]
    assert "restauration" in payload["context"]["site_context"]
    Session.expire_all()
    row = Session.get(AIReview, row.id)
    assert row.status == "rejected"
    owner = est.account.owner_user_id
    assert Session.scalar(select(Notification).where(Notification.user_id == owner,
                                                     Notification.title.like("%refusé par l'IA%")))
    # Même contenu : pas de nouvelle analyse ; contenu modifié : nouvelle révision.
    est.description = "Restaurant de cuisine sénégalaise : thiéboudienne, yassa, mafé."
    Session.commit()
    Session.expire_all()
    row = Session.get(AIReview, row.id)
    assert row.status == "queued" and row.revision == 2


def test_new_structure_is_queued(app, world):
    from yfood.models import BusinessAccount
    acc = BusinessAccount(owner_user_id=world["owner"].id, name="Traiteur Ndeye", seller_class="establishment",
                          activity_codes=["restaurant"])
    Session.add(acc)
    Session.commit()
    row = Session.scalar(select(AIReview).where(AIReview.entity_type == "structure", AIReview.entity_id == acc.id))
    assert row and row.operation == "CREATE" and row.status == "queued"
