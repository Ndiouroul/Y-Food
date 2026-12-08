"""Validation des fiches du menu par Y-GPU (readme_cons §11, README 1 §6) — aucun modèle dans Y-Food.

Circuit asynchrone, jamais bloquant pour l'utilisateur :

1. une fiche créée ou modifiée garde sa version publiée précédente (ou reste invisible si c'est une création) ;
   la nouvelle version part dans une tâche ``queued`` ;
2. le worker envoie à Y-GPU tout ce qui compose la fiche : textes, catégorie, options et liens signés temporaires
   vers les photos (§11.5) — Y-GPU juge la cohérence image / texte / site et le contenu interdit ;
3. Y-GPU répond (rappel signé ``/api/v1/ygpu/callback`` ou relecture par le worker) :
   - ``accepted``        → la version est publiée (la fiche devient visible) ;
   - ``rejected``        → la fiche reste non publiée, son créateur est avisé avec les motifs à corriger ;
   - ``review_required`` → Y-GPU n'a pas su trancher : l'administrateur système « dashwood » est avisé et décide.
4. Y-GPU injoignable : la tâche est réessayée plus tard (jamais de moteur local de repli). Au-delà du seuil
   ``validation.escalate_after_attempts``, « dashwood » est avisé une fois ; les essais continuent.

Une validation ne s'applique qu'à la version exacte qu'elle a examinée.
"""
import logging
import re
from datetime import timedelta

from flask import current_app
from sqlalchemy import or_, select

from ..db import Session, lock_row
from ..models import Establishment, Item, ValidationJob
from ..utils import DomainError, NotFound, new_id, utcnow
from . import access, catalog, referentials, settings
from .common import audit, emit, notify, notify_many, system_admin_ids

log = logging.getLogger("yfood.validation")
DECISIONS = {"accepted": "accept", "rejected": "reject", "review_required": "review"}


# ------------------------------------------------------------------ demandes
def request_validation(user, item, reason="modification"):
    """Crée la tâche pour la version courante ; les tâches en attente d'anciennes versions deviennent caduques."""
    for old in Session.scalars(select(ValidationJob).where(ValidationJob.item_id == item.id,
                                                           ValidationJob.status.in_(("queued", "running")))):
        if old.item_version != item.version:
            old.status = "stale"
        else:
            return old
    est = Session.get(Establishment, item.establishment_id)
    job = ValidationJob(item_id=item.id, establishment_id=est.id, account_id=est.account_id,
                        item_version=item.version, request_id=new_id("vreq_"),
                        requested_by_id=getattr(user, "id", None), next_attempt_at=utcnow())
    Session.add(job)
    item.validation_status = "pending"
    Session.flush()
    emit("food_item.validation_requested", item.id, item_id=item.id, version=item.version, job_id=job.id,
         reason=reason)
    return job


def resubmit(user, est, item):
    access.require_perm(user, est, "catalog.manage")
    if item.validation_status not in ("rejected", "draft"):
        raise DomainError("Cette fiche n'est pas à resoumettre.")
    return request_validation(user, item, "resoumission")


# ------------------------------------------------------------------ envoi à Y-GPU
def _payload(item, est, job):
    """Éléments strictement nécessaires (§11.5) : textes de la fiche, contexte de l'établissement et un lien signé
    temporaire par photo (15 minutes) — Y-GPU n'accède jamais au stockage de Y-Food."""
    from ..socle import medialink
    cfg = current_app.config
    base = cfg.get("YGPU_MEDIA_BASE_URL") or cfg.get("PUBLIC_BASE_URL") or ""
    images = [{"reference": key, "url": medialink.url(base, "/media/t", cfg["SECRET_KEY"], key, 900)}
              for key in (item.images or [])[:4]]
    options = [{"group": g.name, "options": [o.name for o in g.options if o.available]}
               for g in item.option_groups if g.max_choices > 0]
    return {"request_id": job.request_id,
            "entity": {"type": "food_item", "id": item.id, "version": item.version,
                       "owner_type": est.account.seller_class if est.account else "",
                       "description": item.description or "",
                       "texts": [t for t in (item.name, item.ingredients, item.unit_label, item.packaging) if t],
                       "data": {"name": item.name, "category": item.category_code, "kind": item.kind,
                                "price": str(item.price), "sale_unit": item.sale_unit, "options": options,
                                "ingredients": item.ingredients or "", "halal": bool(item.halal),
                                "cuisine": referentials.CUISINES.get(item.cuisine, ""),
                                "establishment": est.name, "seller_activities": est.activity_codes},
                       "images": images},
            "context": {"operation": "UPDATE" if item.validated_version else "CREATE", "task": "coherence",
                        "category": item.category_code, "domain": "alimentation", "site": "yfood"}}


def _result(data):
    """Normalise la réponse de Y-GPU. None tant que l'analyse est en cours."""
    status = str(data.get("analysis_status") or "").upper()
    if status in ("PENDING", "RUNNING", "QUEUED"):
        return None
    if status and status != "COMPLETED":
        raise RuntimeError(f"analyse Y-GPU en échec : {data.get('error') or status}"[:200])
    verdict = str(data.get("status") or "").lower()
    if any(str(f.get("severity") or "").upper() == "CRITICAL" for f in data.get("findings") or []):
        verdict = "rejected"
    reasons = [str(x)[:300] for x in (data.get("detected_issues") or [])][:10]
    if not reasons and data.get("summary"):
        reasons = [str(data["summary"])[:300]]
    try:
        confidence = max(0.0, min(1.0, float(data.get("confidence") or 0)))
    except (TypeError, ValueError):
        confidence = 0.0
    return {"decision": DECISIONS.get(verdict, "review"), "score": confidence, "reasons": reasons,
            "checks": {k: data.get(k) for k in ("coherence", "image_description_match", "category_match",
                                                 "images_analyzed", "findings") if k in data},
            "model_version": str(data.get("model_version") or data.get("model") or "ygpu")[:40]}


def _backoff(attempts):
    return timedelta(seconds=min(1800, 30 * 2 ** min(attempts, 6)))


def run_job(job):
    """Fait avancer une tâche d'un cran : envoi, relecture d'une analyse en cours ou application du résultat."""
    from ..socle import ygpu_client
    item = Session.scalar(lock_row(select(Item).where(Item.id == job.item_id)))
    if item is None or item.version != job.item_version:
        job.status, job.finished_at = "stale", utcnow()
        return job
    est = Session.get(Establishment, item.establishment_id)
    cfg = settings.current()["validation"]
    if cfg.get("require_image") and not item.images:
        return _finish(job, item, est, {"decision": "reject", "score": None, "checks": {}, "model_version": "",
                                        "reasons": ["Ajoutez au moins une photo du plat."]})
    if not ygpu_client.enabled():
        job.last_error, job.next_attempt_at = "Y-GPU non configuré", utcnow() + timedelta(minutes=10)
        _escalate_if_stuck(job, item)
        return job
    job.status = "running"
    try:
        if job.engine == "ygpu-pending":
            data = ygpu_client.validation_status(job.request_id)
        else:
            job.attempts += 1
            data = ygpu_client.validate(_payload(item, est, job))
        result = _result(data)
    except ygpu_client.YGPURefused as exc:
        # Requête refusée (erreur technique définitive, jamais un rejet métier) : « dashwood » décide.
        job.last_error = str(exc)[:255]
        return _finish(job, item, est, {"decision": "review", "score": None, "checks": {}, "model_version": "",
                                        "reasons": [f"Requête refusée par Y-GPU : {exc}"[:300]]})
    except Exception as exc:  # Y-GPU injoignable, sans instance ou analyse en échec : nouvel essai plus tard
        log.info("Validation %s reportée : %s", job.request_id, exc)
        job.status, job.engine = "queued", ""
        job.last_error, job.next_attempt_at = str(exc)[:255], utcnow() + _backoff(job.attempts)
        _escalate_if_stuck(job, item)
        return job
    if result is None:
        job.status, job.engine = "queued", "ygpu-pending"
        job.next_attempt_at = utcnow() + timedelta(seconds=15)
        return job
    job.engine = "ygpu"
    return _finish(job, item, est, result)


def _finish(job, item, est, result):
    job.score, job.checks, job.reasons = result["score"], result["checks"], result["reasons"]
    job.model_version, job.decision = result["model_version"], result["decision"]
    job.status, job.finished_at = "done", utcnow()
    _apply(job, item, est)
    emit("food_item.validation_completed", item.id, item_id=item.id, version=job.item_version,
         decision=job.decision, engine=job.engine or "rules", settings_version=settings.version_number())
    return job


def _creator(job, est):
    return job.requested_by_id or (est.account.owner_user_id if est.account else None)


def _apply(job, item, est):
    link = f"/pro/{est.id}/catalogue/{item.id}"
    creator = _creator(job, est)
    if job.decision == "accept":
        catalog.publish_version(item, job.item_version)
        notify(creator, "catalog", f"« {item.name} » est en ligne", "Votre plat a été validé et publié.", link=link)
    elif job.decision == "reject":
        item.validation_status = "rejected"
        removed = drop_rejected_images(item, job)
        advice = (f" {removed} photo(s) refusée(s) supprimée(s) : ajoutez-en une autre." if removed else "")
        notify(creator, "catalog", f"« {item.name} » n'a pas été publié",
               "À corriger : " + ("; ".join(job.reasons)[:500] or "la fiche ne correspond pas à un plat.") + advice,
               link=link, email=True)
    else:
        item.validation_status = "review"
        notify_many(system_admin_ids(), "moderation", f"Validation à trancher : {item.name}",
                    "Y-GPU n'arrive pas à déterminer si la fiche est cohérente (photo, texte, site). "
                    + "; ".join(job.reasons)[:300], link="/admin/a-trancher",
                    dedup_key=f"review:{item.id}:{item.version}")
        notify(creator, "catalog", f"« {item.name} » en vérification",
               "Un responsable Y-Food examine votre plat.", link=link)


def last_verdict(item):
    """Dernier verdict rendu sur la fiche : décision, motifs et photos retirées (affichés au vendeur)."""
    job = Session.scalar(select(ValidationJob).where(ValidationJob.item_id == item.id,
                                                     ValidationJob.status == "done")
                         .order_by(ValidationJob.finished_at.desc()).limit(1))
    if not job:
        return None
    return {"decision": job.decision, "reasons": job.reasons or [], "version": job.item_version,
            "removed_images": len((job.checks or {}).get("removed_images") or []),
            "at": job.finished_at.isoformat() if job.finished_at else None}


# Y-GPU désigne la photo en toutes lettres (« la deuxième image ») : on retrouve son rang.
ORDINALS = [(r"premi[eè]re|1(?:re|ère|ere)\b", 0), (r"deuxi[eè]me|seconde|2e\b|2ème", 1),
            (r"troisi[eè]me|3e\b|3ème", 2), (r"quatri[eè]me|4e\b|4ème", 3)]
VISUAL = {"IMAGE_MISMATCH", "OFF_TOPIC", "FORBIDDEN_CONTENT", "NSFW", "PROHIBITED", "ADULT", "VIOLENCE"}


def _flagged_images(findings, images):
    """Rangs des photos mises en cause par les constats visuels de Y-GPU. Constat visuel sans rang identifiable :
    toutes les photos examinées sont en cause (le client en remettra une correcte)."""
    flagged = set()
    for f in findings or []:
        if not isinstance(f, dict):
            continue
        visual = str(f.get("basis") or "").lower() == "visual" or str(f.get("category") or "").upper() in VISUAL
        if not visual:
            continue
        text = str(f.get("description") or "").lower()
        ranks = {rank for pattern, rank in ORDINALS if re.search(pattern + r"\s+(?:image|photo)", text)}
        if re.search(r"derni[eè]re\s+(?:image|photo)", text):
            ranks.add(len(images) - 1)
        if not ranks and len(images) == 1:
            ranks = {0}
        flagged |= ranks if ranks else set(range(len(images)))
    return sorted(r for r in flagged if 0 <= r < len(images))


def drop_rejected_images(item, job):
    """Une photo refusée (hors sujet, interdite, sans rapport avec la description) est retirée de la fiche et
    effacée du stockage tout de suite ; la prochaine photo envoyée la remplace. Les photos de la version déjà
    publiée ne sont jamais effacées."""
    from . import storage
    examined = list(item.images or [])[:4]  # Y-GPU reçoit au plus 4 photos, dans cet ordre
    flagged = [examined[r] for r in _flagged_images((job.checks or {}).get("findings"), examined)]
    published = set((item.public or {}).get("images") or [])
    doomed = [k for k in flagged if k not in published]
    if not doomed:
        return 0
    item.images = [k for k in (item.images or []) if k not in doomed]
    for key in doomed:
        storage.delete(key)
    job.checks = {**(job.checks or {}), "removed_images": doomed}
    audit(None, "food_item.images_removed", "item", item.id, after={"removed": len(doomed)},
          reason="photo refusée par la validation", actor_type="system")
    return len(doomed)


def _escalate_if_stuck(job, item):
    limit = int(settings.current()["validation"].get("escalate_after_attempts") or 0)
    if limit and job.attempts >= limit:
        notify_many(system_admin_ids(), "moderation", f"Validation bloquée : {item.name}",
                    f"Y-GPU ne répond pas depuis {job.attempts} essais ({job.last_error}). La fiche attend.",
                    link="/admin/a-trancher", dedup_key=f"stuck:{job.id}")


def process_queue(limit=20):
    done, now = 0, utcnow()
    jobs = Session.scalars(lock_row(
        select(ValidationJob).where(ValidationJob.status == "queued",
                                    or_(ValidationJob.next_attempt_at.is_(None), ValidationJob.next_attempt_at <= now))
        .order_by(ValidationJob.created_at).limit(limit), skip_locked=True)).all()
    for job in jobs:
        try:
            with Session.begin_nested():
                run_job(job)
            done += 1
        except Exception:
            log.exception("Tâche de validation %s", job.id)
    return done


def on_callback(request_id):
    """Rappel signé de Y-GPU : la tâche concernée est relue immédiatement par le prochain cycle du worker."""
    job = Session.scalar(select(ValidationJob).where(ValidationJob.request_id == (request_id or "")))
    if not job or job.status not in ("queued", "running"):
        return False
    job.status, job.engine, job.next_attempt_at = "queued", "ygpu-pending", utcnow()
    return True


# ------------------------------------------------------------------ décision de « dashwood »
def review_queue():
    return Session.scalars(select(ValidationJob).join(Item, Item.id == ValidationJob.item_id)
                           .where(Item.validation_status == "review", ValidationJob.item_version == Item.version,
                                  ValidationJob.status.in_(("done", "failed")), ValidationJob.review_decision == "")
                           .order_by(ValidationJob.created_at)).all()


def human_review(actor, job_id, decision, note):
    access.require(access.can_moderate(actor), "Réservé aux responsables habilités.")
    job = Session.scalar(lock_row(select(ValidationJob).where(ValidationJob.id == (job_id or ""))))
    if not job:
        raise NotFound("Validation introuvable.")
    item = Session.scalar(lock_row(select(Item).where(Item.id == job.item_id)))
    if item.version != job.item_version:
        raise DomainError("La fiche a été modifiée depuis : cette revue porte sur une ancienne version.")
    if decision not in ("accept", "reject"):
        raise DomainError("Décision invalide.")
    if decision == "reject" and len((note or "").strip()) < 5:
        raise DomainError("Motivez le refus pour que le vendeur puisse corriger.")
    job.review_decision, job.review_note = decision, (note or "").strip()[:2000]
    job.reviewed_by_id, job.reviewed_at = actor.id, utcnow()
    est = Session.get(Establishment, item.establishment_id)
    if decision == "accept":
        catalog.publish_version(item, job.item_version)
    else:
        item.validation_status = "rejected"
    notify(_creator(job, est), "catalog",
           f"« {item.name} » {'publié' if decision == 'accept' else 'refusé'} après vérification",
           note or "", link=f"/pro/etablissements/{est.id}", email=decision == "reject")
    audit(actor, f"validation.human_{decision}", "item", item.id, after={"version": item.version}, reason=note)
    emit("food_item.validation_completed", item.id, item_id=item.id, version=item.version, decision=decision,
         engine="human", reviewer=actor.id)
    return job


def history(item, limit=20):
    return Session.scalars(select(ValidationJob).where(ValidationJob.item_id == item.id)
                           .order_by(ValidationJob.created_at.desc()).limit(limit)).all()
