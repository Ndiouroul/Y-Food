"""Validation des plats par Y-GPU (readme_cons §11.4–§11.5) : verdicts, « dashwood », essais sans repli local,
rappel signé, liens temporaires vers les images."""
import hashlib
import hmac
import json
import time

from sqlalchemy import select

from yfood.db import Session
from yfood.models import Notification, ValidationJob
from yfood.socle import medialink, ygpu_client


class F(dict):
    def getlist(self, k):
        return self.get(k + "[]", [])


def _item(world, name="Poulet braisé", photo=True):
    from yfood.services import catalog
    it = catalog.save_item(world["owner"], world["resto"], F({
        "name": name, "category_code": "plat", "price": "3000",
        "description": "Poulet mariné et braisé au feu de bois.", "ingredients": "Poulet, oignon, citron"}))
    if photo:
        it.images = ["items/demo/poulet.jpg"]
    Session.commit()
    return it


def _enable(app):
    app.config.update(YGPU_ENABLED=True, YGPU_BASE_URL="http://ygpu.test/api/v1", YGPU_API_KEY="k" * 40,
                      YGPU_CALLBACK_SECRET="c" * 40, YGPU_MEDIA_BASE_URL="http://y-food:8000")


def _verdict(status, issues=(), findings=()):
    return lambda *a, **k: {"analysis_status": "COMPLETED", "status": status, "confidence": 0.9,
                            "coherence": "COHERENT" if status == "accepted" else "INCOHERENT",
                            "detected_issues": list(issues), "findings": list(findings),
                            "model_version": "qwen3.5-vl@v1"}


def _notes(user_id, like):
    return Session.scalars(select(Notification).where(Notification.user_id == user_id,
                                                      Notification.title.like(like))).all()


def test_accepted_item_is_published_and_creator_told(app, world, monkeypatch):
    from yfood.services import catalog, validation
    _enable(app)
    sent = []

    def fake(method, path, payload=None, timeout=30, request_id="", idempotency=""):
        sent.append((method, path, payload))
        return _verdict("accepted")()
    monkeypatch.setattr(ygpu_client, "_request", fake)
    it = _item(world)
    assert not catalog.is_public(it)  # enregistrée, invisible jusqu'au verdict
    validation.process_queue()
    Session.commit()
    job = Session.scalar(select(ValidationJob).where(ValidationJob.item_id == it.id))
    assert (job.engine, job.status, job.decision, job.model_version) == ("ygpu", "done", "accept", "qwen3.5-vl@v1")
    method, path, payload = sent[0]
    assert (method, path) == ("POST", "/validation/requests")
    assert payload["entity"]["type"] == "food_item" and payload["entity"]["images"][0]["url"].startswith(
        "http://y-food:8000/media/t")
    Session.refresh(it)
    assert catalog.is_public(it) and _notes(world["owner"].id, "%est en ligne%")


def test_rejected_item_stays_offline_and_creator_gets_reasons(app, world, monkeypatch):
    from yfood.services import catalog, validation
    _enable(app)
    monkeypatch.setattr(ygpu_client, "_request", _verdict("accepted", findings=[
        {"severity": "CRITICAL", "message": "Image à caractère pornographique."}],
        issues=["Image à caractère pornographique."]))
    it = _item(world)
    validation.process_queue()
    Session.commit()
    Session.refresh(it)
    assert it.validation_status == "rejected" and not catalog.is_public(it)  # CRITICAL l'emporte sur le statut
    notes = _notes(world["owner"].id, "%n'a pas été publié%")
    assert notes and "pornographique" in notes[0].body


def test_undetermined_item_goes_to_dashwood(app, world, monkeypatch):
    from yfood.models import User
    from yfood.services import catalog, validation
    _enable(app)
    monkeypatch.setattr(ygpu_client, "_request", _verdict("review_required",
                                                          issues=["Image floue : impossible de reconnaître le plat."]))
    it = _item(world)
    validation.process_queue()
    Session.commit()
    Session.refresh(it)
    assert it.validation_status == "review" and not catalog.is_public(it)
    dashwood = Session.scalar(select(User).where(User.is_system.is_(True)))
    assert dashwood and dashwood.pseudo == "dashwood"
    assert _notes(dashwood.id, "Validation à trancher%")
    job = validation.review_queue()[0]
    validation.human_review(dashwood, job.id, "accept", "Photo vérifiée.")
    Session.commit()
    Session.refresh(it)
    assert catalog.is_public(it)


def test_ygpu_unavailable_retries_without_local_engine(app, world, monkeypatch):
    from yfood.services import catalog, validation
    _enable(app)

    def down(*a, **k):
        raise ygpu_client.YGPUUnavailable("HTTP 503")
    monkeypatch.setattr(ygpu_client, "_request", down)
    it = _item(world)
    validation.process_queue()
    Session.commit()
    job = Session.scalar(select(ValidationJob).where(ValidationJob.item_id == it.id))
    assert job.status == "queued" and job.engine == "" and job.next_attempt_at is not None and job.attempts == 1
    assert validation.process_queue() == 0  # rien avant l'heure du prochain essai
    Session.refresh(it)
    assert it.validation_status == "pending" and not catalog.is_public(it)


def test_item_without_photo_rejected_without_calling_ygpu(app, world, monkeypatch):
    from yfood.services import validation
    _enable(app)
    calls = []
    monkeypatch.setattr(ygpu_client, "_request", lambda *a, **k: calls.append(a) or {})
    it = _item(world, photo=False)
    validation.process_queue()
    Session.commit()
    Session.refresh(it)
    assert it.validation_status == "rejected" and not calls


def test_ygpu_pending_then_callback(app, world, client, monkeypatch):
    from yfood.services import validation
    _enable(app)
    state = {"status": "PENDING"}
    monkeypatch.setattr(ygpu_client, "_request", lambda *a, **k: {
        "analysis_status": state["status"], "status": "accepted", "confidence": 0.8, "findings": []})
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
    assert job.engine == "ygpu" and job.status == "done" and job.decision == "accept"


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


def test_rejected_photo_is_deleted_and_reason_shown(app, world, monkeypatch):
    from yfood.services import validation
    _enable(app)
    monkeypatch.setattr(ygpu_client, "_request", _verdict("rejected", issues=["La deuxième image montre une salade."],
        findings=[{"basis": "visual", "category": "IMAGE_MISMATCH", "severity": "HIGH",
                   "description": "La deuxième image montre une salade, pas un poulet braisé."}]))
    it = _item(world)
    it.images = ["items/demo/poulet.jpg", "items/demo/salade.jpg"]
    Session.commit()
    validation.process_queue()
    Session.commit()
    Session.refresh(it)
    assert it.validation_status == "rejected" and it.images == ["items/demo/poulet.jpg"]
    verdict = validation.last_verdict(it)
    assert verdict["decision"] == "reject" and verdict["removed_images"] == 1
    assert "salade" in " ".join(verdict["reasons"])
    notes = _notes(world["owner"].id, "%n'a pas été publié%")
    assert notes and "supprimée" in notes[0].body


def test_flagged_images_ranks():
    from yfood.services.validation import _flagged_images
    imgs = ["a", "b", "c"]
    v = lambda d: [{"basis": "visual", "description": d}]
    assert _flagged_images(v("La première image est indécente."), imgs) == [0]
    assert _flagged_images(v("La dernière photo est floue."), imgs) == [2]
    assert _flagged_images(v("Les images ne montrent pas le plat."), imgs) == [0, 1, 2]
    assert _flagged_images([{"basis": "textual", "description": "Description hors sujet."}], imgs) == []


def test_new_photo_replaces_all_old_ones(app, world, monkeypatch):
    from io import BytesIO
    from werkzeug.datastructures import FileStorage, MultiDict
    from yfood.services import catalog, storage
    deleted = []
    monkeypatch.setattr(storage, "delete", lambda k: deleted.append(k) or True)
    monkeypatch.setattr(storage, "save_upload", lambda f, prefix, max_mb=6: f"{prefix}/new.jpg")
    it = _item(world)
    it.images = ["items/demo/a.jpg", "items/demo/b.jpg", "items/demo/c.jpg"]
    Session.commit()
    version = it.version
    files = MultiDict([("images", FileStorage(BytesIO(b"x"), filename="nouvelle.jpg"))])
    catalog.save_item(world["owner"], world["resto"], F({
        "name": it.name, "category_code": "plat", "price": "3000", "description": it.description,
        "ingredients": it.ingredients}), files, it.id)
    Session.commit()
    assert it.images == [f"items/{world['resto'].id}/new.jpg"] and it.version == version + 1
    assert sorted(deleted) == ["items/demo/a.jpg", "items/demo/b.jpg", "items/demo/c.jpg"]
    assert it.validation_status == "pending"


def test_seller_deletes_dish(app, world, client):
    from yfood.models import DailyMenuEntry, Item
    from yfood.services import catalog
    it = Session.scalars(select(Item).where(Item.establishment_id == world["resto"].id,
                                            Item.availability != "archived")).first()
    catalog.delete_item(world["owner"], world["resto"], it)
    Session.commit()
    assert it.availability == "archived" and it.images == [] and not catalog.is_public(it)
    assert it not in catalog.items(world["resto"])
    left = Session.scalars(select(DailyMenuEntry).where(DailyMenuEntry.item_id == it.id)).all()
    assert all(e.sold_out for e in left)
