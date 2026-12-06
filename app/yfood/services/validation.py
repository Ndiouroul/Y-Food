"""Validation alimentaire spécialisée par IA (README 1 §6, README 2 §6, README 3 §10).

Pipeline : version de travail → tâche de validation (outbox ``food_item.validation_requested``) → worker →
moteur d'inférence → score, décision, motifs → politique de publication → publication, refus ou revue
humaine → notification du vendeur.

Moteurs :
- ``ygpu`` : serveur GPU mutualisé Cons (readme_cons §11), appelé serveur à serveur via le client commun ;
  son résultat est une proposition d'analyse combinée aux règles de Y-Food, qui décide ;
- ``local`` : moteur de repli à règles (lexiques par catégorie, cohérence vendeur/catégorie/variantes,
  qualité de publication). Il ne voit pas le contenu des images : la cohérence image-produit reste
  « non vérifiée » et, par défaut, il ne peut pas accepter seul une fiche (revue humaine).

L'IA n'atteste jamais l'hygiène, la fraîcheur, l'origine ni la sécurité sanitaire. Une validation ne
s'applique qu'à la version exacte qu'elle a examinée. Une tentative échouée n'est jamais facturée.
"""
import json
import logging
import re
import unicodedata
from datetime import timedelta
from decimal import Decimal

from flask import current_app
from sqlalchemy import func, select

from ..db import Session, lock_row
from ..models import AIUsage, BusinessAccount, Establishment, Item, Payment, User, ValidationJob
from ..utils import DomainError, NotFound, money, new_id, utcnow
from . import access, catalog, referentials, settings
from .common import audit, emit, notify, notify_many

log = logging.getLogger("yfood.validation")
ENGINE_VERSION = "yfood-local-rules-1.2"
CHECKS = {
    "food_nature": "Nature alimentaire",
    "image_product": "Cohérence image-produit",
    "description_product": "Cohérence description-produit",
    "category_product": "Cohérence catégorie-produit",
    "seller_context": "Cohérence avec le vendeur",
    "variants": "Cohérence des options",
    "publication_quality": "Qualité de publication",
}
STATUS_SCORE = {"ok": 1.0, "warning": 0.6, "unverified": 0.5, "unknown": 0.5, "fail": 0.0}
NON_FOOD = ["téléphone", "telephone", "smartphone", "portable", "iphone", "samsung", "chaussure", "basket",
            "sandale", "vêtement", "vetement", "chemise", "pantalon", "robe", "t-shirt", "tshirt", "jean", "sac à main",
            "montre", "bijou", "collier", "bracelet", "ordinateur", "laptop", "tablette", "télévision", "tv ",
            "chargeur", "écouteur", "câble", "parfum", "cosmétique", "maquillage", "savon", "shampoing", "lessive",
            "détergent", "javel", "médicament", "comprimé", "cigarette", "tabac", "chicha", "meuble", "chaise",
            "matelas", "voiture", "moto", "pneu", "ciment", "peinture", "outil", "perceuse", "jouet", "poupée",
            "crème éclaircissante", "mèche", "perruque", "tissu", "wax", "bazin", "arme", "munition"]
REVIEW_WORDS = ["alcool", "bière", "vin ", "whisky", "liqueur", "complément alimentaire", "minceur", "miracle",
                "guérit", "soigne", "médicinal"]
GENERIC_FOOD = ["plat", "repas", "cuisine", "maison", "frais", "fraîche", "délicieux", "saveur", "sauce", "épicé",
                "grillé", "frit", "cuit", "kg", "litre", "portion", "menu", "recette", "ingrédient", "goût",
                "manger", "boire", "boisson", "aliment", "alimentaire", "nourriture", "bio", "local", "produit frais"]


def _norm(text):
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _has(text, words):
    t = f" {_norm(text)} "
    return [w for w in words if _norm(w).strip() and re.search(rf"(?<![a-z]){re.escape(_norm(w).strip())}(?![a-z])", t)]


def _price_per_validation():
    return money(settings.current()["validation"]["price_per_validation"])


def _period(dt=None):
    return (dt or utcnow()).strftime("%Y-%m")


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
                        item_version=item.version, request_id=new_id("vreq_"))
    Session.add(job)
    item.validation_status = "pending"
    Session.flush()
    emit("food_item.validation_requested", item.id, item_id=item.id, version=item.version, job_id=job.id,
         reason=reason)
    return job


def resubmit(user, est, item):
    access.require_perm(user, est, "catalog.manage")
    if item.validation_status not in ("rejected", "review", "draft"):
        raise DomainError("Cette fiche n'est pas à resoumettre.")
    if item.validation_status == "review":
        raise DomainError("La fiche est déjà en revue humaine.")
    return request_validation(user, item, "resoumission")


# ------------------------------------------------------------------ moteur local
def _local_engine(item, est, account):
    cats = {c.code: c for c in referentials.categories(False)}
    chosen = cats.get(item.category_code)
    text_name = item.name
    text_all = " ".join([item.name, item.description, item.ingredients, item.unit_label, item.packaging])
    option_names = [o.name for g in item.option_groups for o in g.options if o.available] + \
                   [g.name for g in item.option_groups if g.max_choices > 0]
    food_lex = set(GENERIC_FOOD)
    for c in cats.values():
        food_lex.update(c.keywords or [])
    checks, reasons = {}, []

    def put(key, status, detail):
        checks[key] = {"status": status, "detail": detail}
        if status in ("fail", "warning"):
            reasons.append(f"{CHECKS[key]} : {detail}")

    # 1. nature alimentaire
    bad = _has(text_all, NON_FOOD)
    review = _has(text_all, REVIEW_WORDS)
    good = _has(text_all, sorted(food_lex))
    if bad:
        put("food_nature", "fail", f"termes non alimentaires détectés ({', '.join(bad[:4])}).")
    elif review:
        put("food_nature", "warning", f"termes nécessitant un contrôle humain ({', '.join(review[:3])}).")
    elif good:
        put("food_nature", "ok", "vocabulaire alimentaire reconnu.")
    else:
        put("food_nature", "unknown", "aucun terme alimentaire reconnu : précisez le nom ou la description.")
    # 2. image-produit : non vérifiable sans modèle de vision
    put("image_product", "unverified" if item.images else "fail",
        "contenu des photos non vérifiable par le moteur local." if item.images else "aucune photo fournie.")
    # 3. description-produit
    name_words = {w for w in re.findall(r"[a-z]{4,}", _norm(text_name))}
    desc = _norm(item.description)
    if not item.description.strip():
        put("description_product", "warning", "description absente.")
    else:
        other = [c for c in cats.values() if c.code != item.category_code and c.kind != (chosen.kind if chosen else "")]
        foreign = [c.name for c in other if len(_has(item.description, c.keywords or [])) >= 3
                   and not _has(item.description, (chosen.keywords if chosen else []))]
        if name_words and not any(w in desc for w in name_words) and not _has(item.description, sorted(food_lex)):
            put("description_product", "warning", "la description ne reprend pas le produit annoncé.")
        elif foreign:
            put("description_product", "warning", f"la description évoque plutôt : {foreign[0]}.")
        else:
            put("description_product", "ok", "description cohérente avec le nom.")
    # 4. catégorie-produit
    if not chosen:
        put("category_product", "fail", "catégorie inconnue.")
    else:
        mine = _has(text_name + " " + item.description, chosen.keywords or [])
        elsewhere = [c for c in cats.values() if c.code != chosen.code and c.kind != chosen.kind
                     and _has(text_name, c.keywords or [])]
        if item.kind != chosen.kind and not (item.kind == "prepared" and chosen.kind in ("prepared", "bakery")):
            put("category_product", "warning", f"nature « {referentials.KINDS.get(item.kind)} » différente de la "
                                               f"catégorie « {chosen.name} ».")
        elif mine:
            put("category_product", "ok", f"correspond à « {chosen.name} ».")
        elif elsewhere:
            put("category_product", "fail", f"le nom correspond plutôt à « {elsewhere[0].name} ».")
        else:
            put("category_product", "unknown", f"rattachement à « {chosen.name} » non confirmé.")
    # 5. contexte vendeur
    try:
        catalog.check_kind_allowed(est, item.kind)
        if account.seller_class in referentials.SUPPLY_CLASSES and bad:
            raise DomainError("fournisseur alimentaire publiant un article non alimentaire.")
        put("seller_context", "ok", "compatible avec les activités déclarées.")
    except DomainError as exc:
        put("seller_context", "fail", str(exc))
    # 6. variantes
    bad_opts = _has(" ".join(option_names), NON_FOOD)
    if bad_opts:
        put("variants", "fail", f"options sans rapport avec l'article ({', '.join(bad_opts[:3])}).")
    elif item.kind in ("raw", "grocery") and _has(" ".join(option_names), ["cuisson", "saignant", "à point", "piment"]):
        put("variants", "warning", "options de préparation sur un produit brut ou emballé.")
    else:
        put("variants", "ok", "options cohérentes." if option_names else "aucune option.")
    # 7. qualité de publication
    problems = []
    if len(item.name) < 3 or item.name.isupper() and len(item.name) > 12:
        problems.append("nom trop court ou entièrement en majuscules")
    if len(item.description.strip()) < 15:
        problems.append("description trop succincte")
    if settings.current()["validation"].get("require_image") and not item.images:
        problems.append("photo obligatoire")
    put("publication_quality", "warning" if problems and item.images else ("fail" if problems else "ok"),
        "; ".join(problems) + "." if problems else "fiche exploitable.")
    weights = {"food_nature": 3, "image_product": 2, "description_product": 1, "category_product": 2,
               "seller_context": 2, "variants": 1, "publication_quality": 1}
    score = sum(STATUS_SCORE[checks[k]["status"]] * w for k, w in weights.items()) / sum(weights.values())
    return {"score": round(score, 3), "checks": checks, "reasons": reasons, "model_version": ENGINE_VERSION,
            "gpu_seconds": 0.0}


def _ygpu_payload(item, est, account, request_id):
    """Éléments strictement nécessaires (readme_cons §11.5) : texte de la fiche, contexte vendeur, et des liens
    temporaires signés vers les images (un lien par fichier, 15 minutes) — jamais d'accès au stockage."""
    from ..socle import medialink
    cfg = current_app.config
    base = cfg.get("YGPU_MEDIA_BASE_URL") or cfg.get("PUBLIC_BASE_URL") or ""
    images = [{"reference": key, "url": medialink.url(base, "/media/t", cfg["SECRET_KEY"], key, 900)}
              for key in (item.images or [])[:3]]
    options = [{"group": g.name, "options": [o.name for o in g.options if o.available]}
               for g in item.option_groups if g.max_choices > 0]
    return {"request_id": request_id,
            "entity": {"type": "food_item", "id": item.id, "version": item.version, "owner_type": account.seller_class,
                       "description": item.description or "",
                       "texts": [t for t in (item.name, item.ingredients, item.unit_label, item.packaging) if t],
                       "data": {"name": item.name, "category": item.category_code, "kind": item.kind,
                                "sale_unit": item.sale_unit, "options": options,
                                "seller_activities": est.activity_codes},
                       "images": images},
            "context": {"operation": "UPDATE" if item.validated_version else "CREATE", "task": "coherence",
                        "category": item.category_code, "domain": "alimentation"}}


def _worst(a, b):
    return a if STATUS_SCORE.get(a, 0.5) <= STATUS_SCORE.get(b, 0.5) else b


def _merge(local, data):
    """Le résultat du serveur GPU est une proposition d'analyse (§11.3) : il complète les contrôles à règles de
    Y-Food (contexte vendeur, variantes…), qui restent appliqués ; la décision reste celle de `decide`."""
    checks = {k: dict(v) for k, v in local["checks"].items()}
    img = data.get("image_description_match")
    if img is not None and data.get("images_analyzed"):
        checks["image_product"] = {"status": "ok" if img else "fail",
                                   "detail": "Images examinées par le modèle de vision."}
    if data.get("category_match") is False:
        checks["category_product"] = {"status": "fail", "detail": "Catégorie incohérente selon l'analyse IA."}
    coherence = str(data.get("coherence") or "UNKNOWN").upper()
    gpu_desc = {"COHERENT": "ok", "PARTIAL": "warning", "INCOHERENT": "fail"}.get(coherence)
    if gpu_desc:
        cur = checks.get("description_product", {"status": "unknown"})["status"]
        checks["description_product"] = {"status": _worst(cur, gpu_desc),
                                         "detail": str(data.get("summary") or "")[:300]}
    if any(f.get("severity") == "CRITICAL" for f in data.get("findings") or []):
        checks["food_nature"] = {"status": "fail", "detail": "Contenu interdit ou non alimentaire signalé."}
    try:
        conf = max(0.0, min(1.0, float(data.get("confidence") or 0)))
    except (TypeError, ValueError):
        conf = 0.0
    weight = {"COHERENT": 1.0, "PARTIAL": 0.6, "INCOHERENT": 0.2}.get(coherence)
    score = local["score"] if weight is None else round((local["score"] + conf * weight) / 2, 3)
    reasons = list(local["reasons"]) + [str(x)[:300] for x in (data.get("detected_issues") or [])][:10]
    return {"score": score, "checks": checks, "reasons": reasons[:20],
            "model_version": str(data.get("model_version") or data.get("model") or "ygpu")[:40],
            "gpu_seconds": 0.0, "suggested": data.get("status")}


def _ygpu_engine(item, est, account, job):
    """None si l'analyse est en attente (résultat par rappel signé ou à l'interrogation suivante)."""
    from ..socle import ygpu_client
    if job.engine == "ygpu-pending":
        data = ygpu_client.validation_status(job.request_id)
    else:
        data = ygpu_client.validate(_ygpu_payload(item, est, account, job.request_id))
    status = str(data.get("analysis_status") or "").upper()
    if status in ("PENDING", "RUNNING"):
        return None
    if status != "COMPLETED":
        raise RuntimeError(f"analyse Y-GPU en échec : {data.get('error') or status}"[:200])
    return _merge(_local_engine(item, est, account), data)


def decide(result, engine):
    """Politique de publication (README 1 §6.2) appliquée par le backend, pas par le moteur."""
    policy = settings.current()["validation"]
    checks = result["checks"]
    hard = [k for k in ("food_nature", "seller_context", "variants", "category_product")
            if checks.get(k, {}).get("status") == "fail"]
    score = result["score"]
    if checks.get("food_nature", {}).get("status") == "fail" or score <= policy["auto_reject_max_score"]:
        return "reject"
    if hard or any(c["status"] in ("fail", "warning", "unknown") for c in checks.values()):
        return "review"
    if checks.get("image_product", {}).get("status") != "ok" and not (
            engine == "local" and policy.get("local_engine_can_auto_accept")):
        return "review"
    if score >= policy["auto_accept_min_score"]:
        return "accept"
    return "review"


# ------------------------------------------------------------------ worker
def _bill(job, account):
    plan_code = account.plan_code
    from .referentials import plan as get_plan
    try:
        included = get_plan(plan_code).included_validations
    except NotFound:
        included = 0
    used = Session.scalar(select(func.count()).select_from(AIUsage).where(
        AIUsage.account_id == account.id, AIUsage.kind == "validation", AIUsage.status == "succeeded",
        AIUsage.period == _period(), AIUsage.included.is_(True))) or 0
    is_included = used < included
    cost = Decimal("0") if is_included else _price_per_validation()
    Session.add(AIUsage(request_id=job.request_id, account_id=account.id, kind="validation", cost=cost,
                        included=is_included, status="succeeded", engine=job.engine,
                        gpu_seconds=job.gpu_seconds, period=_period()))
    job.cost = cost
    emit("gpu.job.completed", job.id, request_id=job.request_id, kind="validation", account_id=account.id,
         cost=cost, gpu_seconds=job.gpu_seconds)


def run_job(job):
    item = Session.scalar(lock_row(select(Item).where(Item.id == job.item_id)))
    if item.version != job.item_version:
        job.status, job.finished_at = "stale", utcnow()
        return job
    est = Session.get(Establishment, item.establishment_id)
    account = Session.get(BusinessAccount, est.account_id)
    from ..socle import ygpu_client
    engine = "ygpu" if ygpu_client.enabled() else "local"
    pending = job.engine == "ygpu-pending"
    job.status, job.attempts = "running", job.attempts + (0 if pending else 1)
    try:
        if engine == "ygpu":
            try:
                result = _ygpu_engine(item, est, account, job)
            except (ygpu_client.YGPUUnavailable, ygpu_client.YGPURefused) as exc:
                # Serveur GPU indisponible (aucune instance : 503) : moteur local de repli, jamais facturé en échec.
                log.info("Y-GPU indisponible pour %s (%s) : moteur local", job.request_id, exc)
                engine, result = "local", _local_engine(item, est, account)
            if result is None:
                job.status, job.engine = "queued", "ygpu-pending"
                return job
        else:
            result = _local_engine(item, est, account)
        job.engine = engine
    except Exception as exc:  # aucune facturation en cas d'échec
        log.warning("Validation %s en échec : %s", job.request_id, exc)
        job.last_error = str(exc)[:255]
        if job.attempts >= settings.current()["validation"]["max_attempts"]:
            job.status, job.finished_at, job.decision = "failed", utcnow(), "review"
            item.validation_status = "review"
            _notify_moderators(item, "Validation automatique indisponible : revue humaine requise.")
        else:
            job.status = "queued"
        return job
    job.score, job.checks, job.reasons = result["score"], result["checks"], result["reasons"]
    job.model_version, job.gpu_seconds = result["model_version"], result["gpu_seconds"]
    job.decision = decide(result, engine)
    job.status, job.finished_at = "done", utcnow()
    _bill(job, account)
    _apply(job, item, est)
    emit("food_item.validation_completed", item.id, item_id=item.id, version=job.item_version,
         decision=job.decision, score=job.score, engine=engine, settings_version=settings.version_number())
    return job


def _apply(job, item, est):
    owner = est.account.owner_user_id
    if job.decision == "accept":
        catalog.publish_version(item, job.item_version)
        notify(owner, "catalog", f"« {item.name} » est publié", "Validation automatique réussie.",
               link=f"/pro/{est.id}/catalogue/{item.id}")
    elif job.decision == "reject":
        item.validation_status = "rejected"
        notify(owner, "catalog", f"« {item.name} » refusé", "; ".join(job.reasons)[:500] or "Fiche non conforme.",
               link=f"/pro/{est.id}/catalogue/{item.id}", email=True)
    else:
        item.validation_status = "review"
        _notify_moderators(item, "; ".join(job.reasons)[:300])
        notify(owner, "catalog", f"« {item.name} » en vérification",
               "Un responsable Y-Food examine la fiche.", link=f"/pro/{est.id}/catalogue/{item.id}")


def _notify_moderators(item, body):
    from ..models import RoleAssignment
    ids = Session.scalars(select(RoleAssignment.user_id).where(RoleAssignment.role.in_(("admin", "moderator")),
                                                               RoleAssignment.active.is_(True))).all()
    notify_many(ids, "moderation", f"Fiche à vérifier : {item.name}", body, link="/admin/validations",
                dedup_key=f"review:{item.id}:{item.version}")


def process_queue(limit=20):
    done = 0
    jobs = Session.scalars(lock_row(select(ValidationJob).where(ValidationJob.status == "queued")
                                    .order_by(ValidationJob.created_at).limit(limit), skip_locked=True)).all()
    for job in jobs:
        try:
            with Session.begin_nested():
                run_job(job)
            done += 1
        except Exception:
            log.exception("Tâche de validation %s", job.id)
    return done


# ------------------------------------------------------------------ revue humaine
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
    notify(est.account.owner_user_id, "catalog",
           f"« {item.name} » {'publié' if decision == 'accept' else 'refusé'} après vérification",
           note or "", link=f"/pro/{est.id}/catalogue/{item.id}", email=decision == "reject")
    audit(actor, f"validation.human_{decision}", "item", item.id, after={"version": item.version}, reason=note)
    emit("food_item.validation_completed", item.id, item_id=item.id, version=item.version, decision=decision,
         engine="human", reviewer=actor.id)
    return job


def history(item, limit=20):
    return Session.scalars(select(ValidationJob).where(ValidationJob.item_id == item.id)
                           .order_by(ValidationJob.created_at.desc()).limit(limit)).all()


# ------------------------------------------------------------------ génération de description (facturée au mot)
def _local_description(fields):
    name = (fields.get("name") or "Cette spécialité").strip()
    cat = referentials.category(fields.get("category_code"))
    parts = [f"{name}, {('de notre rayon ' + cat.name.lower()) if cat else 'préparé par notre équipe'}."]
    if fields.get("ingredients"):
        parts.append(f"Ingrédients déclarés : {fields['ingredients'].strip()[:200]}.")
    parts.append("Disponibilité confirmée par l'établissement au moment de la commande.")
    return " ".join(parts)


def generate_description(user, est, fields, request_id=None):
    access.require_perm(user, est, "catalog.manage")
    request_id = (request_id or new_id("greq_"))[:40]
    existing = Session.scalar(select(AIUsage).where(AIUsage.request_id == request_id))
    if existing:
        raise DomainError("Requête déjà traitée.")
    from ..socle import ygpu_client
    engine = "ygpu" if ygpu_client.enabled() else "local"
    try:
        text = ""
        if engine == "ygpu":
            facts = {k: str(fields.get(k) or "")[:500] for k in ("name", "category_code", "ingredients", "kind")}
            prompt = ("Rédige en français une description commerciale de 60 à 120 mots pour cette fiche Y-Food. "
                      "N'invente jamais origine, fraîcheur, composition ou conformité sanitaire non déclarées. "
                      "Réponds uniquement par la description.\n" + json.dumps(facts, ensure_ascii=False))
            try:
                data = ygpu_client.converse(f"gen-{request_id}", prompt, context={"task": "food_description"},
                                            user=user.id, idempotency=request_id)
                text = str(data.get("reply") or "").strip()[:2000]
            except (ygpu_client.YGPUUnavailable, ygpu_client.YGPURefused) as exc:
                log.info("Génération Y-GPU indisponible (%s) : moteur local", exc)
                engine = "local"
        if engine == "local":
            text = _local_description(fields)
        if not text:
            raise RuntimeError("réponse vide")
    except Exception as exc:
        log.warning("Génération %s en échec : %s", request_id, exc)
        Session.add(AIUsage(request_id=request_id, account_id=est.account_id, user_id=user.id, kind="generation",
                            status="failed", engine=engine, period=_period()))
        raise DomainError("Service de génération indisponible. Aucun montant n'a été facturé.")
    words = len(re.findall(r"\b[\w'’-]+\b", text))
    cost = money(Decimal(str(settings.current()["ai_generation_price_per_word"])) * words)
    Session.add(AIUsage(request_id=request_id, account_id=est.account_id, user_id=user.id, kind="generation",
                        words=words, cost=cost, status="succeeded", engine=engine, period=_period()))
    audit(user, "ai.generation", "establishment", est.id, after={"words": words})
    return text, words, cost


# ------------------------------------------------------------------ relevés mensuels (suivi des consommations GPU)
def statement(account, period=None):
    period = period or _period()
    rows = Session.execute(select(AIUsage.kind, func.count(), func.coalesce(func.sum(AIUsage.words), 0),
                                  func.coalesce(func.sum(AIUsage.cost), 0),
                                  func.coalesce(func.sum(AIUsage.gpu_seconds), 0))
                           .where(AIUsage.account_id == account.id, AIUsage.period == period,
                                  AIUsage.status == "succeeded").group_by(AIUsage.kind)).all()
    data = {"period": period, "validation": {"count": 0, "cost": Decimal("0"), "gpu_seconds": 0.0},
            "generation": {"count": 0, "words": 0, "cost": Decimal("0"), "gpu_seconds": 0.0}}
    for kind, n, words, cost, gpu in rows:
        data[kind] = {"count": n, "words": int(words), "cost": money(cost), "gpu_seconds": float(gpu)}
    data["included"] = Session.scalar(select(func.count()).select_from(AIUsage).where(
        AIUsage.account_id == account.id, AIUsage.period == period, AIUsage.included.is_(True))) or 0
    data["total"] = data["validation"]["cost"] + data["generation"]["cost"]
    paid = Session.scalar(select(Payment).where(Payment.account_id == account.id, Payment.purpose == "ai_statement",
                                                Payment.purpose_id == f"{account.id}:{period}",
                                                Payment.status == "confirmed"))
    data["paid"] = bool(paid)
    return data


def periods(account):
    return [p for (p,) in Session.execute(select(AIUsage.period).where(AIUsage.account_id == account.id)
                                          .group_by(AIUsage.period).order_by(AIUsage.period.desc()))]


def usage_history(account, limit=100):
    return Session.scalars(select(AIUsage).where(AIUsage.account_id == account.id)
                           .order_by(AIUsage.created_at.desc()).limit(limit)).all()


def monthly_statements():
    """Notifie chaque compte de son relevé du mois écoulé (une seule fois)."""
    prev = (utcnow().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    n = 0
    for (acc_id,) in Session.execute(select(AIUsage.account_id).where(AIUsage.period == prev,
                                                                      AIUsage.status == "succeeded")
                                     .group_by(AIUsage.account_id)):
        account = Session.get(BusinessAccount, acc_id)
        st = statement(account, prev)
        if st["total"] > 0:
            notify(account.owner_user_id, "billing", f"Relevé IA {prev} : {st['total']} FCFA",
                   f"{st['validation']['count']} validation(s), {st['generation']['words']} mot(s) générés.",
                   link="/pro/compte", email=True, dedup_key=f"ai-statement:{acc_id}:{prev}")
            n += 1
    return n


__all__ = ["User"]
