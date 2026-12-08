"""Validation par Y-GPU de tout élément créé ou modifié (socle/autoreview.py) — asynchrone, jamais bloquante.

Les plats ont leur propre circuit versionné (services/validation.py). Ici :

- **structure** et **établissement** : enregistrés inactifs (``validation_status = pending``) ; au verdict de Y-GPU,
  ``accepted`` active l'élément (l'établissement complet est publié automatiquement), ``rejected`` le garde ou le
  remet hors ligne et avise son créateur des points à corriger, ``review_required`` avise « dashwood » qui tranche ;
- rubriques, menus du jour, ingrédients, fournisseurs : contrôlés de la même façon (alerte au créateur en cas de
  refus, « dashwood » en cas de doute), sans état d'activation propre.
"""
from ..db import Session
from ..models import BusinessAccount, DailyMenu, Establishment, Ingredient, MenuSection, Supplier
from ..socle import autoreview
from .common import system_admin_ids

SITE = ("Y-Food : plateforme de restauration au Sénégal (restaurants, fast-foods, traiteurs, pâtisseries, "
        "boissons, commerces alimentaires : plats, menus, ingrédients). Tout ce qui n'est ni alimentaire ni lié à la "
        "restauration est hors sujet (véhicules, vêtements, électronique, immobilier…). Contenu interdit : tout ce "
        "qui est interdit aux mineurs (sexe, pornographie, nudité, contenu indécent), violence, arnaque.")
STATES = {"accepted": "accepted", "rejected": "rejected", "review_required": "review"}


def _est_owner(est):
    return est.account.owner_user_id if est and est.account else None


def _by_est(obj):
    return _est_owner(Session.get(Establishment, obj.establishment_id))


def _notify(user_id, title, body, link):
    from .common import notify
    notify(user_id, "moderation", title, body, link=link)


def _link(kind, obj):
    if kind == "structure":
        return "/pro/structure"
    if kind == "establishment":
        return f"/pro/etablissements/{obj.id}"
    return "/pro/"


# La qualification de la structure suit le verdict de Y-GPU (ou la décision de « dashwood » quand Y-GPU est indécis) :
# plus d'étape de qualification manuelle séparée. Une suspension décidée par la modération n'est jamais levée ici.
QUALIFICATION = {"accepted": "qualified", "rejected": "rejected", "review": "review"}


def drop_rejected_media(obj, attrs, result):
    """Logo ou couverture refusés par Y-GPU (constat visuel) : retirés de la fiche et effacés du stockage tout de
    suite, pour qu'une nouvelle image les remplace. Écriture directe (sans historique ORM) : le retrait ne relance
    pas une revue, le motif du refus reste affiché. Renvoie la liste des attributs vidés."""
    from sqlalchemy import update
    from sqlalchemy.orm.attributes import set_committed_value
    from . import storage
    from .validation import _flagged_images
    present = [a for a in attrs if getattr(obj, a, None)]
    keys = [getattr(obj, a) for a in present]
    doomed = [present[r] for r in _flagged_images((result or {}).get("findings"), keys)]
    if not doomed:
        return []
    Session.execute(update(type(obj)).where(type(obj).id == obj.id).values({a: "" for a in doomed}))
    for a in doomed:
        storage.delete(getattr(obj, a))
        set_committed_value(obj, a, "")
    return doomed


LABELS = {"logo_key": "le logo", "cover_key": "la photo de couverture"}


def _media_advice(owner, name, link, doomed):
    if owner and doomed:
        what = " et ".join(LABELS[a] for a in doomed)
        _notify(owner, f"« {name} » : image refusée supprimée",
                f"Image supprimée car refusée : {what}. Envoyez une autre image pour la remplacer.", link)


def _structure_decided(acc, status, result):
    from ..utils import utcnow
    if status == "rejected":
        _media_advice(acc.owner_user_id, acc.name, "/pro/structure", drop_rejected_media(acc, ("logo_key", "cover_key"), result))
    acc.validation_status = STATES.get(status, "review")
    if acc.qualification_status != "suspended":
        acc.qualification_status = QUALIFICATION.get(acc.validation_status, "review")
        if acc.qualification_status == "qualified":
            acc.qualified_at = utcnow()
    if acc.validation_status == "accepted":
        from .accounts import maybe_publish
        for est in acc.establishments:
            maybe_publish(est)
        _notify(acc.owner_user_id, f"Structure « {acc.name} » validée",
                "Vous pouvez créer vos établissements et publier vos plats.", "/pro/structure")


def _establishment_decided(est, status, result):
    from .accounts import maybe_publish
    if status == "rejected":
        _media_advice(_est_owner(est), est.name, f"/pro/etablissements/{est.id}",
                      drop_rejected_media(est, ("logo_key", "cover_key"), result))
    est.validation_status = STATES.get(status, "review")
    if est.validation_status == "accepted":
        maybe_publish(est)
        _notify(_est_owner(est), f"Établissement « {est.name} » validé",
                "En ligne dès que sa fiche est complète (adresse, horaires, modes de commande).",
                f"/pro/etablissements/{est.id}")
    elif est.validation_status == "rejected" and est.status == "published":
        est.status = "draft"  # le contenu modifié n'est plus conforme : hors ligne jusqu'à correction


def _pending_again(session, flush_context, instances):
    """Toute modification examinée remet la structure ou l'établissement « en validation » (sans le dépublier :
    la version déjà validée reste en ligne jusqu'au nouveau verdict)."""
    for obj, spec, _op in (session.info.get("autoreview") or {}).values():
        if isinstance(obj, (BusinessAccount, Establishment)) and obj.validation_status != "pending":
            obj.validation_status = "pending"


def setup():
    from sqlalchemy import event
    autoreview.configure("yfood", SITE, notify=_notify, link=_link, escalate=system_admin_ids)
    autoreview.register(BusinessAccount, "structure", "structure",
                        {"name": "Nom", "seller_class": "Type de vendeur", "activity_codes": "Activités",
                         "address": "Adresse"},
                        images=("logo_key", "cover_key"), owner=lambda a: a.owner_user_id, on_decision=_structure_decided)
    autoreview.register(Establishment, "establishment", "établissement",
                        {"name": "Nom", "description": "Description", "specialties": "Spécialités",
                         "activity_codes": "Activités", "address": "Adresse"},
                        images=("logo_key", "cover_key"), owner=_est_owner, on_decision=_establishment_decided)
    autoreview.register(MenuSection, "menu_section", "rubrique du menu", {"name": "Nom"}, owner=_by_est)
    autoreview.register(DailyMenu, "daily_menu", "menu du jour", {"title": "Titre", "note": "Note"},
                        owner=_by_est)
    autoreview.register(Ingredient, "ingredient", "ingrédient", {"name": "Nom", "unit": "Unité"}, owner=_by_est)
    autoreview.register(Supplier, "supplier", "fournisseur", {"name": "Nom"}, owner=_by_est)
    autoreview.install(Session)
    factory = getattr(Session, "session_factory", Session)
    if not getattr(factory, "_yfood_pending_again", False):
        event.listen(factory, "before_flush", _pending_again)
        factory._yfood_pending_again = True


def verdict(entity_type, entity_id):
    """Dernier verdict de Y-GPU sur une structure ou un établissement : motifs du refus et images retirées."""
    from sqlalchemy import select
    from ..models import AIReview
    row = Session.scalar(select(AIReview).where(AIReview.entity_type == entity_type, AIReview.entity_id == entity_id))
    if row is None or row.status not in ("rejected", "review_required", "accepted"):
        return None
    res = row.result or {}
    reasons = [str(x) for x in (res.get("detected_issues") or [])][:6] or ([res["summary"]] if res.get("summary") else [])
    return {"status": row.status, "reasons": reasons, "revision": row.revision}


def process(limit=10):
    return autoreview.process(Session, limit)


def on_callback(request_id):
    return autoreview.on_callback(Session, request_id)


def to_decide():
    """Éléments que Y-GPU n'a pas su trancher : file de « dashwood »."""
    return autoreview.recent(Session, 200, "review_required")


def decide(actor, entity_type, entity_id, status, note=""):
    from . import access
    from .common import audit
    access.require(access.can_moderate(actor), "Réservé à l'administrateur système.")
    row = autoreview.decide(Session, entity_type, entity_id, status, note or "")
    audit(actor, f"review.{status}", entity_type, entity_id, reason=note)
    return row
