"""Client du serveur GPU Cons (readme_cons §11.4–§11.5) : contrat, repli local, attente, rappel signé, liens
temporaires vers les images."""
import hashlib
import hmac
import json
import time

from sqlalchemy import select

from yfood.db import Session
from yfood.models import ValidationJob
from yfood.socle import medialink, ygpu_client


class F(dict):
    def getlist(self, k):
        return self.get(k + "[]", [])


def _item(world, name="Poulet braisé"):
    from yfood.services import catalog
    it = catalog.save_item(world["owner"], world["resto"], F({
        "name": name, "category_code": "plat", "price": "3000",
        "description": "Poulet mariné et braisé au feu de bois.", "ingredients": "Poulet, oignon, citron"}))
    Session.commit()
    return it


def _enable(app):
    app.config.update(YGPU_ENABLED=True, YGPU_BASE_URL="http://ygpu.test/api/v1", YGPU_API_KEY="k" * 40,
                      YGPU_CALLBACK_SECRET="c" * 40, YGPU_MEDIA_BASE_URL="http://y-food:8000")


def test_ygpu_result_combined_with_business_rules(app, world, monkeypatch):
    from yfood.services import validation
    _enable(app)
    sent = []

    def fake(method, path, payload=None, timeout=30, request_id="", idempotency=""):
        sent.append((method, path, payload))
        return {"analysis_status": "COMPLETED", "coherence": "COHERENT", "category_match": True,
                "image_description_match": None, "images_analyzed": 0, "findings": [], "confidence": 0.9,
                "detected_issues": [], "model_version": "qwen-vl@v3", "status": "accepted"}
    monkeypatch.setattr(ygpu_client, "_request", fake)
    it = _item(world)
    validation.process_queue()
    Session.commit()
    job = Session.scalar(select(ValidationJob).where(ValidationJob.item_id == it.id))
    assert job.engine == "ygpu" and job.model_version == "qwen-vl@v3" and job.status == "done"
    method, path, payload = sent[0]
    assert (method, path) == ("POST", "/validation/requests")
    assert payload["entity"]["type"] == "food_item" and payload["context"]["operation"] in ("CREATE", "UPDATE")
    assert "seller_context" in job.checks  # règles métier de Y-Food toujours appliquées


def test_ygpu_unavailable_falls_back_to_local(app, world, monkeypatch):
    from yfood.services import validation
    _enable(app)

    def down(*a, **k):
        raise ygpu_client.YGPUUnavailable("HTTP 503")
    monkeypatch.setattr(ygpu_client, "_request", down)
    it = _item(world)
    validation.process_queue()
    Session.commit()
    job = Session.scalar(select(ValidationJob).where(ValidationJob.item_id == it.id))
    assert job.engine == "local" and job.status == "done"


def test_ygpu_pending_then_callback(app, world, client, monkeypatch):
    from yfood.services import validation
    _enable(app)
    state = {"status": "PENDING"}
    monkeypatch.setattr(ygpu_client, "_request", lambda *a, **k: {
        "analysis_status": state["status"], "coherence": "COHERENT", "confidence": 0.8, "findings": []})
    it = _item(world)
    validation.process_queue()
    Session.commit()
    job = Session.scalar(select(ValidationJob).where(ValidationJob.item_id == it.id))
    assert (job.status, job.engine) == ("queued", "ygpu-pending")
    body = json.dumps({"request_id": job.request_id, "analysis_status": "COMPLETED"}).encode()
    ts = str(int(time.time()))
    sig = hmac.new(b"c" * 40, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    assert client.post("/api/v1/ygpu/callback", data=body, headers={"X-YGPU-Timestamp": ts,
                       "X-YGPU-Signature": "0" * 64, "Content-Type": "application/json"}).status_code == 403
    r = client.post("/api/v1/ygpu/callback", data=body, headers={"X-YGPU-Timestamp": ts, "X-YGPU-Signature": sig,
                                                                  "Content-Type": "application/json"})
    assert r.status_code == 200 and r.json["data"]["known"] is True
    state["status"] = "COMPLETED"
    validation.process_queue()
    Session.commit()
    Session.refresh(job)
    assert job.engine == "ygpu" and job.status == "done"


def test_signed_media_link(app, client):
    from yfood.services import storage
    storage.put_bytes("items/est1/photo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 50, "image/png")
    secret = app.config["SECRET_KEY"]
    url = medialink.url("", "/media/t", secret, "items/est1/photo.png", 60)
    assert client.get(url).status_code == 200
    assert client.get(url.replace("photo.png", "autre.png")).status_code == 404  # un seul fichier
    assert client.get(url[:-4] + "0000").status_code == 404
    expired = medialink.url("", "/media/t", secret, "items/est1/photo.png", -10)
    assert client.get(expired).status_code == 404
