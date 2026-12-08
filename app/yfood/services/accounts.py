"""Comptes professionnels, qualification alimentaire, établissements, abonnements (README 1 §3, §5, §11 ;
README 2 §3–4).

- un compte = une identité commune ; chaque établissement a ses paramètres, employés, offres et opérations ;
- un établissement n'est publié que si le compte est qualifié comme acteur alimentaire ;
- l'expiration d'un abonnement ne supprime aucune donnée : les capacités excédentaires sont masquées et
  réapparaissent au renouvellement.
"""
import re
from decimal import Decimal
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import func, select

from ..db import Session, lock_row
from ..models import (BusinessAccount, DailyMenu, Establishment, Item, LocalDevice, Plan, StaffMember, Subscription,
                      Workstation)
from ..utils import Conflict, DomainError, NotFound, clean_phone, slugify, utcnow
from . import access, referentials
from .common import audit, emit, next_number, notify, notify_many

DAYS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
OVERRIDES = {"none": "Selon les horaires", "closed": "Fermé", "temporarily_unavailable": "Temporairement indisponible",
             "orders_suspended": "Commandes suspendues"}
MODES = {"dine_in": "Sur place", "pickup": "À emporter (retrait)", "delivery": "Livraison (Y-Transit)"}
PAYMENT_MODES = {"online": "Paiement mobile (Wave / Orange Money) avant préparation",
                 "at_counter": "Paiement à la caisse", "on_pickup": "Paiement au retrait",
                 "on_delivery": "Paiement à la livraison (collecté par Y-Transit)"}
RULE_DEFAULTS = {"min_order": "0", "prep_minutes": 20, "payment_modes": ["at_counter", "on_pickup"],
                 "prepay_online": True, "service_fee": "0", "auto_decrement": False, "conditions": "",
                 "reservation_ttl_min": None, "proposal_ttl_min": None, "supply_enabled": False,
                 "supply_terms": "", "supply_min_total": "0"}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def tz():
    return ZoneInfo(current_app.config.get("TIMEZONE", "Africa/Dakar"))


def local_now():
    return datetime.now(tz())


# ------------------------------------------------------------------ comptes
def check_pro_declaration(data):
    name = (data.get("name") or "").strip()[:160]
    if len(name) < 2:
        raise DomainError("Nom commercial requis.")
    seller_class = data.get("seller_class") or "establishment"
    if seller_class not in referentials.SELLER_CLASSES:
        raise DomainError("Catégorie professionnelle invalide.")
    known = referentials.activity_map()
    # Les activités se choisissent par établissement ; la structure n'en déclare plus (facultatif, anciennes pages).
    codes = [c for c in (data.get("activity_codes") or []) if c in known and known[c].active]
    if seller_class in referentials.SUPPLY_CLASSES and any(known[c].family == "restauration" for c in codes) \
            and seller_class != "producer":
        raise DomainError("Un fournisseur, grossiste ou distributeur déclare des activités de commerce ou de "
                          "fourniture de denrées.")
    return {"name": name, "seller_class": seller_class, "activity_codes": codes,
            "legal_id": (data.get("legal_id") or "").strip()[:60], "phone": clean_phone(data.get("phone"))}


def create_account(user, pro):
    acc = BusinessAccount(owner_user_id=user.id, name=pro["name"], seller_class=pro["seller_class"],
                          activity_codes=pro["activity_codes"], legal_id=pro["legal_id"], phone=pro.get("phone", ""))
    Session.add(acc)
    Session.flush()
    emit("business_account.created", acc.id, account_id=acc.id, seller_class=acc.seller_class)
    return acc


def accounts_of(user):
    if not user:
        return []
    return Session.scalars(select(BusinessAccount).where(BusinessAccount.owner_user_id == user.id)
                           .order_by(BusinessAccount.created_at)).all()


def get_account(user, account_id):
    acc = Session.get(BusinessAccount, account_id or "")
    if not acc or acc.owner_user_id != getattr(user, "id", None):
        raise NotFound("Compte introuvable.")
    return acc


def add_account(user, form):
    pro = check_pro_declaration({"name": form.get("name"), "seller_class": form.get("seller_class"),
                                 "activity_codes": form.getlist("activity_codes"), "legal_id": form.get("legal_id"),
                                 "phone": form.get("phone")})
    acc = create_account(user, pro)
    audit(user, "account.business_created", "business_account", acc.id)
    return acc


def _check_structure_emails(fields, account_id=None):
    """Les deux adresses de la structure : différentes entre elles et pas déjà utilisées par une autre structure."""
    mails = [fields[f] for f in ("email", "email2") if fields.get(f)]
    if len(mails) == 2 and mails[0] == mails[1]:
        raise DomainError("Email 2 : identique à l'email principal.")
    for f, label in (("email", "Email"), ("email2", "Email 2")):
        mail = fields.get(f)
        if not mail:
            continue
        clash = Session.scalar(select(BusinessAccount.id).where(
            (func.lower(BusinessAccount.email) == mail) | (func.lower(BusinessAccount.email2) == mail),
            BusinessAccount.id != (account_id or "")))
        if clash:
            raise Conflict(f"{label} : l'adresse {mail} est déjà utilisée par une autre structure.")


def _structure_fields(data):
    from .emails import check_address
    out = {}
    if "address" in data:
        out["address"] = (data.get("address") or "").strip()[:255]
    for f in ("phone", "phone2"):
        if f in data:
            out[f] = clean_phone(data.get(f)) if data.get(f) else ""
    for f, label in (("email", "Email"), ("email2", "Email 2")):
        if f in data:
            out[f] = check_address(data.get(f), label) if (data.get(f) or "").strip() else ""
    if "legal_id" in data:
        out["legal_id"] = (data.get("legal_id") or "").strip()[:60]  # registre de commerce : facultatif
    if "ninea" in data:
        ninea = re.sub(r"\s+", "", data.get("ninea") or "").upper()[:30]
        if ninea and not re.fullmatch(r"[0-9A-Z]{7,30}", ninea):
            raise DomainError("NINEA : chiffres et lettres seulement (ex. 012345678 2G3).")
        out["ninea"] = ninea
    if "lat" in data or "lng" in data:
        out["lat"] = _float(data.get("lat"), "Latitude", 12.0, 16.8)
        out["lng"] = _float(data.get("lng"), "Longitude", -17.6, -11.3)
    for k in ("logo_key", "cover_key"):
        if k in data:
            out[k] = (data.get(k) or "")[:255]
    return out


def become_seller(user, data):
    """« Devenir revendeur / créer une boutique » : profil complet, puis structure (logo, adresse, téléphones,
    emails propres à la structure, registre de commerce facultatif). La structure part en validation (Y-GPU)."""
    from . import identity
    missing = identity.profile_issues(user)
    if missing:
        raise DomainError("Complétez d'abord votre profil : " + ", ".join(missing) + ".")
    pro = check_pro_declaration({"name": data.get("name"), "seller_class": data.get("seller_class") or "establishment",
                                 "activity_codes": data.get("activity_codes") or [], "legal_id": data.get("legal_id"),
                                 "phone": data.get("phone")})
    fields = _structure_fields(data)
    _check_structure_emails(fields)
    if not fields.get("address"):
        raise DomainError("Adresse de la structure requise.")
    if not (fields.get("phone") or pro["phone"]):
        raise DomainError("Au moins un téléphone de la structure.")
    acc = BusinessAccount(owner_user_id=user.id, name=pro["name"], seller_class=pro["seller_class"],
                          activity_codes=pro["activity_codes"], **{**fields, "phone": fields.get("phone") or pro["phone"],
                                                                   "legal_id": pro["legal_id"]})
    Session.add(acc)
    Session.flush()
    emit("business_account.created", acc.id, account_id=acc.id, seller_class=acc.seller_class)
    audit(user, "account.business_created", "business_account", acc.id)
    return acc


def update_structure(user, acc, data):
    if acc.owner_user_id != user.id:
        raise NotFound("Structure introuvable.")
    if "name" in data:
        name = (data.get("name") or "").strip()[:160]
        if len(name) < 2:
            raise DomainError("Nom commercial requis.")
        acc.name = name
    fields = _structure_fields(data)
    merged = {"email": fields.get("email", acc.email), "email2": fields.get("email2", acc.email2)}
    _check_structure_emails(merged, acc.id)
    for k, v in fields.items():
        setattr(acc, k, v)
    audit(user, "account.structure_updated", "business_account", acc.id)
    return acc


def qualify(actor, account_id, decision, note):
    """Qualification alimentaire par un responsable habilité (README 2 §3.2)."""
    access.require(access.can_moderate(actor), "Réservé à la modération.")
    acc = Session.get(BusinessAccount, account_id or "")
    if not acc:
        raise NotFound("Compte introuvable.")
    if decision not in ("qualified", "review", "rejected", "suspended"):
        raise DomainError("Décision invalide.")
    if decision != "qualified" and len((note or "").strip()) < 5:
        raise DomainError("Motivez la décision.")
    before = acc.qualification_status
    acc.qualification_status, acc.qualification_note = decision, (note or "").strip()[:2000]
    acc.qualified_by_id, acc.qualified_at = actor.id, utcnow()
    if decision in ("rejected", "suspended"):
        for est in acc.establishments:
            if est.status == "published":
                est.status = "suspended"
    labels = {"qualified": "qualifié", "review": "en vérification", "rejected": "refusé", "suspended": "suspendu"}
    notify(acc.owner_user_id, "account", f"Compte {acc.name} : {labels[decision]}", note or "", link="/pro/etablissements",
           email=True)
    audit(actor, f"account.{decision}", "business_account", acc.id, {"status": before}, {"status": decision}, note)
    emit("business_account.qualification", acc.id, account_id=acc.id, status=decision)
    return acc


def accounts_to_qualify():
    return Session.scalars(select(BusinessAccount).where(BusinessAccount.qualification_status.in_(("pending", "review")))
                           .order_by(BusinessAccount.created_at)).all()


# ------------------------------------------------------------------ horaires
def parse_hours(text):
    """« 08:00-14:00, 18:00-23:00 » → [["08:00","14:00"],["18:00","23:00"]] (une plage peut passer minuit)."""
    ranges = []
    for part in (text or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        bits = [b.strip() for b in part.split("-")]
        if len(bits) != 2 or not all(TIME_RE.match(b) for b in bits) or bits[0] == bits[1]:
            raise DomainError(f"Plage horaire invalide : « {part} » (heures sur 24 h, de 00:00 à 23:59, ex. 08:00-14:00).")
        ranges.append(bits)
    if len(ranges) > 4:
        raise DomainError("Quatre plages au plus par jour.")
    return ranges


def format_hours(ranges):
    return ", ".join(f"{a}-{b}" for a, b in ranges or [])


def _in_ranges(ranges, hm):
    for a, b in ranges or []:
        if (a <= hm < b) if a < b else (hm >= a or hm < b):
            return True
    return False


def in_hours(hours, when=None):
    when = when or local_now()
    hm = when.strftime("%H:%M")
    if _in_ranges((hours or {}).get(str(when.weekday())), hm):
        return True
    # plage commencée la veille et passant minuit
    prev = (hours or {}).get(str((when.weekday() - 1) % 7)) or []
    return any(a > b and hm < b for a, b in prev)


def rules(est):
    data = dict(RULE_DEFAULTS)
    data.update(est.order_rules or {})
    return data


def public_status(est, when=None):
    """(code, libellé) : ouvert, fermé, temporairement indisponible, commandes suspendues (README 1 §3)."""
    if est.status != "published" or est.hidden_by_capacity:
        return "unpublished", "Non publié"
    if est.override != "none":
        return est.override, OVERRIDES[est.override]
    if not in_hours(est.opening_hours, when):
        return "closed", "Fermé"
    if est.ordering_hours and not in_hours(est.ordering_hours, when):
        return "orders_closed", "Ouvert — prise de commande fermée"
    return "open", "Ouvert"


def can_order(est, when=None):
    code, label = public_status(est, when)
    if code != "open":
        return False, label
    if est.account.qualification_status != "qualified":
        return False, "Établissement en cours de qualification"
    return True, ""


# ------------------------------------------------------------------ établissements
def _unique_slug(name, exclude_id=None):
    base = slugify(name, "etablissement")[:60]
    slug, n = base, 2
    while Session.scalar(select(Establishment.id).where(Establishment.slug == slug,
                                                        Establishment.id != (exclude_id or ""))):
        slug, n = f"{base}-{n}", n + 1
    return slug


def create_establishment(user, account, form):
    access.require(account.owner_user_id == user.id, "Seul le titulaire du compte crée un établissement.")
    # Chaque établissement a son propre package (Classique au départ) : pas de limite au niveau de la structure.
    name = (form.get("name") or "").strip()[:160]
    if len(name) < 2:
        raise DomainError("Nom de l'établissement requis.")
    codes = _activity_codes(form)
    if not codes:
        raise DomainError("Choisissez le type d'établissement (restaurant, fast-food, bar, glacier…).")
    est = Establishment(account_id=account.id, name=name, slug=_unique_slug(name), activity_codes=codes,
                        order_rules=dict(RULE_DEFAULTS))
    set_location(est, form)
    est.phone = clean_phone(form.get("phone")) if form.get("phone") else (account.phone or "")
    if (form.get("email") or "").strip():
        from .emails import check_address
        est.email = check_address(form.get("email"), "Email")
    Session.add(est)
    Session.flush()
    _sync_account_activities(account)
    from .staff import ensure_standard_posts
    ensure_standard_posts(est)
    audit(user, "establishment.created", "establishment", est.id, after={"name": name})
    emit("establishment.created", est.id, establishment_id=est.id, account_id=account.id)
    return est


def _activity_codes(form):
    """Type(s) d'établissement choisis parmi toutes les activités alimentaires actives."""
    known = referentials.activity_map()
    return [c for c in dict.fromkeys(form.getlist("activity_codes")) if c in known and known[c].active]


def _sync_account_activities(account):
    """La structure récapitule les activités de ses établissements (recherche, validation, contrôles)."""
    codes = []
    for e in account.establishments:
        codes += [c for c in (e.activity_codes or []) if c not in codes]
    account.activity_codes = codes


def set_location(est, form):
    """Localisation : région → département → commune (référentiel national partagé avec Y-Transit), adresse avec
    repère, et position sur la carte (épingle ou « utiliser ma position ») — indispensable au calcul de la
    distance réelle de livraison (OSRM)."""
    from ..socle import senegal
    found = senegal.resolve(form.get("region"), form.get("department"), form.get("commune_code"))
    if not found:
        raise DomainError("Choisissez la région, le département et la commune de l'établissement.")
    address = (form.get("address") or "").strip()
    if len(address) < 8:
        raise DomainError("Indiquez l'adresse complète (rue ou quartier, numéro, repère).")
    est.region, est.department, _, est.commune_code = found
    est.address = address[:255]
    if form.get("lat") not in (None, "") or form.get("lng") not in (None, ""):
        est.lat = _float(form.get("lat"), "Latitude", 12.0, 16.8)
        est.lng = _float(form.get("lng"), "Longitude", -17.6, -11.3)


def _float(value, field, lo, hi):
    if value in (None, ""):
        return None
    try:
        number = float(str(value).replace(",", "."))
    except ValueError:
        raise DomainError(f"{field} invalide.")
    if not lo <= number <= hi:
        raise DomainError(f"{field} hors limites.")
    return number


def update_establishment(user, est, form, files=None):
    """Seuls les champs envoyés sont modifiés : l'onglet « Informations » ne touche ni à l'adresse ni à la
    position (onglet « Adresse et position »), et inversement."""
    access.require_perm(user, est, "establishment.manage")
    before = {"name": est.name, "address": est.address}
    if "name" in form:
        name = (form.get("name") or "").strip()[:160]
        if len(name) < 2:
            raise DomainError("Nom requis.")
        if name != est.name:
            est.name, est.slug = name, _unique_slug(name, est.id)
    codes = _activity_codes(form)
    if codes and codes != est.activity_codes:
        est.activity_codes = codes
        _sync_account_activities(est.account)
    if "description" in form:
        est.description = (form.get("description") or "").strip()[:4000]
    if "specialties" in form:
        est.specialties = (form.get("specialties") or "").strip()[:255]
    if any(k in form for k in ("region", "department", "commune_code", "address")):
        set_location(est, form)
    for field in ("phone", "whatsapp", "pickup_contact_phone"):
        if field in form:
            setattr(est, field, clean_phone(form.get(field)))
    if "email" in form:
        from .emails import check_address
        est.email = check_address(form.get("email"), "Email") if (form.get("email") or "").strip() else ""
    if "show_phone" in form:
        est.show_phone = form.get("show_phone") in ("1", "on", "true", True)
    if "access_instructions" in form:
        est.access_instructions = (form.get("access_instructions") or "").strip()[:500]
    if "pickup_contact_name" in form:
        est.pickup_contact_name = (form.get("pickup_contact_name") or "").strip()[:120]
    accent = (form.get("accent") or "").strip()
    if re.match(r"^#[0-9a-fA-F]{6}$", accent):
        est.accent = accent.lower()
    if files:
        from .storage import save_upload
        for field, attr in (("logo", "logo_key"), ("cover", "cover_key")):
            f = files.get(field)
            if f and f.filename:
                setattr(est, attr, save_upload(f, f"establishments/{est.id}", max_mb=5))
    audit(user, "establishment.updated", "establishment", est.id, before=before, after={"name": est.name})
    maybe_publish(est)
    return est


def update_hours(user, est, form):
    access.require_perm(user, est, "establishment.manage")
    opening, ordering = {}, {}
    for d in range(7):
        opening[str(d)] = parse_hours(form.get(f"open_{d}"))
        ordering[str(d)] = parse_hours(form.get(f"order_{d}"))
    est.opening_hours = opening
    # Prise de commande vide partout = identique aux horaires d'ouverture.
    est.ordering_hours = ordering if any(ordering.values()) else {}
    audit(user, "establishment.hours_updated", "establishment", est.id)
    maybe_publish(est)
    return est


def update_modes(user, est, form):
    """Modes de réception, zone de livraison proposée à Y-Transit, règles de commande, paiement."""
    access.require_perm(user, est, "establishment.manage")
    est.dine_in = form.get("dine_in") in ("1", "on")
    est.pickup = form.get("pickup") in ("1", "on")
    est.delivery = form.get("delivery") in ("1", "on")
    if not (est.dine_in or est.pickup or est.delivery):
        raise DomainError("Activez au moins un mode de réception.")
    if est.delivery:
        if est.lat is None or est.lng is None:
            raise DomainError("Pour la livraison : enregistrez d'abord la position de l'établissement (onglet "
                              "« Adresse et position »), elle sert au calcul des frais.")
        if not est.commune_code or not est.address or not est.pickup_contact_phone:
            raise DomainError("Pour la livraison : commune, adresse complète et téléphone de remise obligatoires.")
    from ..socle import senegal
    est.delivery_communes = [c for c in dict.fromkeys(c.strip().upper() for c in form.getlist("delivery_communes"))
                             if senegal.commune(c)][:200]
    from ..utils import money
    modes = [m for m in form.getlist("payment_modes") if m in PAYMENT_MODES]
    if not modes:
        raise DomainError("Choisissez au moins un mode de paiement.")
    if "online" in modes and not (form.get("wave_number") or form.get("orange_money_number")):
        raise DomainError("Paiement mobile : indiquez votre numéro marchand Wave ou Orange Money.")
    if "on_delivery" in modes and not est.delivery:
        modes.remove("on_delivery")
    est.wave_number = clean_phone(form.get("wave_number"))
    est.orange_money_number = clean_phone(form.get("orange_money_number"))
    try:
        prep = int(form.get("prep_minutes") or 20)
        ttl = int(form.get("reservation_ttl_min") or 0) or None
    except ValueError:
        raise DomainError("Durées invalides.")
    if not 1 <= prep <= 600 or (ttl is not None and not 1 <= ttl <= 240):
        raise DomainError("Durées hors limites.")
    fee = money(form.get("service_fee") or 0)
    if fee < 0 or fee > 5000:
        raise DomainError("Frais de service : 0 à 5 000 FCFA.")
    est.order_rules = {**rules(est), "min_order": str(money(form.get("min_order") or 0)), "prep_minutes": prep,
                       "payment_modes": modes, "prepay_online": True, "service_fee": str(fee),
                       "reservation_ttl_min": ttl, "auto_decrement": form.get("auto_decrement") in ("1", "on"),
                       "conditions": (form.get("conditions") or "").strip()[:1000],
                       "supply_enabled": form.get("supply_enabled") in ("1", "on"),
                       "supply_terms": (form.get("supply_terms") or "").strip()[:2000],
                       "supply_min_total": str(money(form.get("supply_min_total") or 0))}
    audit(user, "establishment.modes_updated", "establishment", est.id, after={"modes": modes})
    maybe_publish(est)
    return est


def set_override(user, est, override, note=""):
    access.require_perm(user, est, "establishment.manage", "availability.update")
    if override not in OVERRIDES:
        raise DomainError("Statut invalide.")
    before = est.override
    est.override, est.override_note = override, (note or "").strip()[:255]
    audit(user, "establishment.status_changed", "establishment", est.id, {"override": before}, {"override": override})
    emit("availability.changed", est.id, establishment_id=est.id, override=override)
    return est


def publication_issues(est):
    """Ce qui manque pour mettre l'établissement en ligne. La qualification légale (registre de commerce) est
    facultative ; la validation de Y-GPU, elle, est obligatoire."""
    issues = []
    if est.account.validation_status == "rejected":
        issues.append("La structure doit être corrigée (refusée à la validation).")
    if est.validation_status != "accepted":
        issues.append({"pending": "Validation en cours : mise en ligne automatique dès qu'elle est terminée.",
                       "review": "En vérification par l'administrateur.",
                       "rejected": "Refusé à la validation : corrigez les éléments signalés."}
                      .get(est.validation_status, "Validation en attente."))
        if est.validation_status == "rejected":
            from .reviews import verdict
            issues += [f"À corriger : {r}" for r in ((verdict("establishment", est.id) or {}).get("reasons") or [])]
    if not est.address:
        issues.append("Adresse manquante : onglet « Adresse et position ».")
    if est.lat is None or est.lng is None:
        issues.append("Position manquante : onglet « Adresse et position », touchez « Utiliser ma position actuelle » "
                      "en étant sur place, dans l'établissement, puis « Enregistrer la position ».")
    if not any((est.opening_hours or {}).values()):
        issues.append("Horaires d'ouverture manquants : onglet « Horaires » (ex. 08:00-22:00).")
    if not (est.dine_in or est.pickup or est.delivery):
        issues.append("Aucun mode de réception : onglet « Réception et paiement » (sur place, à emporter ou "
                      "livraison).")
    if not (est.phone or est.whatsapp or est.email):
        issues.append("Aucun moyen de contact : onglet « Informations » (téléphone, WhatsApp ou e-mail).")
    return issues


def maybe_publish(est):
    """Publication automatique (validé + complet + souhaité par le titulaire). Jamais pour un établissement suspendu."""
    if est.status == "draft" and est.auto_publish and not publication_issues(est):
        est.status, est.published_at = "published", est.published_at or utcnow()
        emit("establishment.published", est.id, establishment_id=est.id)
        notify(est.account.owner_user_id, "account", f"{est.name} est en ligne",
               "Votre établissement est validé et visible par les clients.", link=f"/pro/etablissements/{est.id}")
        return True
    return False


def publish(user, est, publish=True):
    """Le titulaire demande la mise en ligne (immédiate si tout est prêt, sinon automatique dès que possible) ou
    retire l'établissement."""
    access.require_perm(user, est, "establishment.manage")
    if publish:
        if est.status == "suspended" and not access.can_moderate(user):
            raise DomainError("Établissement suspendu par Y-Food : contactez le support.")
        est.auto_publish = True
        blocking = [i for i in publication_issues(est) if not i.startswith(("Validation", "En vérification"))]
        if blocking:
            raise DomainError("Publication impossible : " + " ".join(blocking))
        if est.status == "suspended":
            est.status = "draft"
        maybe_publish(est)
    else:
        est.auto_publish, est.status = False, "draft" if est.status == "published" else est.status
    audit(user, "establishment.published" if publish else "establishment.unpublished", "establishment", est.id)
    return est


def suspend(actor, est_id, reason):
    access.require(access.can_moderate(actor), "Réservé à la modération.")
    est = Session.get(Establishment, est_id or "")
    if not est:
        raise NotFound("Établissement introuvable.")
    if len((reason or "").strip()) < 5:
        raise DomainError("Motif obligatoire.")
    est.status = "suspended"
    notify(est.account.owner_user_id, "account", f"{est.name} suspendu", reason, link=f"/pro/etablissements/{est.id}", email=True)
    audit(actor, "establishment.suspended", "establishment", est.id, reason=reason)
    return est


def by_slug(slug):
    return Session.scalar(select(Establishment).where(Establishment.slug == (slug or "")))


def search(q="", activity="", commune="", mode="", limit=60):
    query = select(Establishment).where(Establishment.status == "published",
                                        Establishment.hidden_by_capacity.is_(False))
    if q:
        like = f"%{q.strip()[:60].lower()}%"
        query = query.where(func.lower(Establishment.name).like(like) | func.lower(Establishment.specialties).like(like)
                            | func.lower(Establishment.description).like(like))
    if commune:
        query = query.where(Establishment.commune_code == commune.upper()[:20])
    if mode in MODES:
        query = query.where(getattr(Establishment, mode).is_(True))
    # Visibilité : package de l'établissement (Privilège, Élite, Supérieur, Extra, Classique) ; à package égal,
    # les plus votés (étoiles), puis les mieux notés.
    query = query.outerjoin(Plan, Plan.code == Establishment.plan_code)
    rows = Session.scalars(query.order_by(func.coalesce(Plan.position, 0).desc(), Establishment.vote_count.desc(),
                                          Establishment.rating_avg.desc(), Establishment.name).limit(300)).all()
    if activity:
        rows = [e for e in rows if activity in (e.activity_codes or [])]
    return rows[:limit]


QR_NAVY, QR_ORANGE = "#021d4a", "#f97316"


def qr_svg(url):
    """Code QR aux couleurs Y-Food : modules bleu nuit, repères orange et un « Y » au centre.

    Correction d'erreur maximale (H, 30 %) : le médaillon central (≈ 22 % du côté, ≈ 5 % de la surface)
    masque des modules sans empêcher la lecture."""
    import io
    import segno
    qr = segno.make(url, error="h", boost_error=False)
    scale, border = 8, 3
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=scale, border=border, xmldecl=False, svgns=True,
            dark=QR_NAVY, light="#ffffff", finder_dark=QR_ORANGE, finder_light="#ffffff")
    size = qr.symbol_size(scale=scale, border=border)[0]
    svg = buf.getvalue().decode().replace(f'width="{size}" height="{size}"', f'width="{size}" height="{size}" viewBox="0 0 {size} {size}"', 1)
    badge = round(size * 0.22)
    x = (size - badge) / 2
    k = badge / 100  # le « Y » est dessiné dans une boîte de 100 × 100
    logo = (f'<g transform="translate({x:.2f} {x:.2f})">'
            f'<rect x="{-badge * .08:.2f}" y="{-badge * .08:.2f}" width="{badge * 1.16:.2f}" height="{badge * 1.16:.2f}" '
            f'rx="{badge * .3:.2f}" fill="#ffffff"/>'
            f'<rect width="{badge}" height="{badge}" rx="{badge * .24:.2f}" fill="{QR_ORANGE}"/>'
            f'<path transform="scale({k:.4f})" d="M28 24 L50 52 L72 24 M50 52 L50 80" fill="none" stroke="#ffffff" '
            f'stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/></g>')
    return svg.replace("</svg>", logo + "</svg>").encode()


# ------------------------------------------------------------------ packages par établissement (README 1 §11)
# Le package appartient à l'établissement, pas à la structure : chaque établissement souscrit, paie (charge de
# SA comptabilité) et dispose de ses propres capacités. Le package caché « Privilège » n'est accordé que par
# l'administrateur système « dashwood ».
def _est(target):
    if isinstance(target, Establishment):
        return target
    raise DomainError("Le package se gère par établissement.")


def active_subscription(est):
    return Session.scalar(select(Subscription).where(Subscription.establishment_id == _est(est).id,
                                                     Subscription.status == "active",
                                                     Subscription.end_at > utcnow())
                          .order_by(Subscription.end_at.desc()))


def effective_plan(est):
    sub = active_subscription(est)
    return referentials.plan(sub.plan_code if sub else referentials.DEFAULT_PLAN)


def usage(est):
    est = _est(est)
    items = Session.scalar(select(func.count()).select_from(Item).where(
        Item.establishment_id == est.id, Item.validated_version > 0,
        Item.availability.notin_(("archived", "hidden")))) or 0
    staff = Session.scalar(select(func.count()).select_from(StaffMember).where(
        StaffMember.establishment_id == est.id, StaffMember.status == "active")) or 0
    devices = Session.scalar(select(func.count()).select_from(LocalDevice).where(
        LocalDevice.establishment_id == est.id, LocalDevice.status == "active")) or 0
    menus = Session.scalar(select(func.count()).select_from(DailyMenu).where(
        DailyMenu.establishment_id == est.id, DailyMenu.status != "archived")) or 0
    return {"items": items, "staff": staff, "devices": devices, "menus": menus,
            "live_menus": active_menu_count(est)}


def check_capacity(est, what, extra=1):
    plan = effective_plan(est)
    limit = {"items": plan.max_items, "staff": plan.max_staff, "devices": plan.max_devices}[what]
    if usage(est)[what] + extra > limit:
        labels = {"items": "plats publiés", "staff": "employés", "devices": "appareils locaux"}
        raise DomainError(f"Capacité du package {plan.name} de {est.name} atteinte : {limit} {labels[what]}.")


def active_menu_count(est):
    return Session.scalar(select(func.count()).select_from(DailyMenu).where(
        DailyMenu.establishment_id == est.id, DailyMenu.status.in_(("published", "scheduled")))) or 0


def enforce_capacity(est):
    """Masque (sans rien supprimer) ce qui dépasse le package de l'établissement ; restaure ce qui rentre."""
    est = _est(est)
    plan = effective_plan(est)
    est.plan_code = plan.code
    est.hidden_by_capacity = False
    items = Session.scalars(select(Item).where(Item.establishment_id == est.id, Item.validated_version > 0,
                                               Item.availability.notin_(("archived", "hidden")))
                            .order_by(Item.created_at)).all()
    hidden = 0
    for i, item in enumerate(items):
        item.capacity_hidden = i >= plan.max_items
        hidden += int(item.capacity_hidden)
    # Menus publiés au-delà du package : les plus anciens restent, les autres repassent en brouillon.
    live = Session.scalars(select(DailyMenu).where(DailyMenu.establishment_id == est.id,
                                                   DailyMenu.status.in_(("published", "scheduled")))
                           .order_by(DailyMenu.created_at)).all()
    for m in live[plan.max_daily_menus:]:
        m.status = "draft"
        hidden += 1
    return hidden


def plan_rank(est):
    """Rang de visibilité du package de l'établissement (0 = Classique … Privilège tout en haut)."""
    try:
        return referentials.plan(est.plan_code).position
    except Exception:
        return 0


def request_subscription(user, est, plan_code, method=None, phone_reference=""):
    """Souscription payée en ligne par l'établissement (PayDunya, ou simulation) ; active au paiement confirmé."""
    from ..models import Payment
    from . import paygate
    est = _est(est)
    access.require(est.account.owner_user_id == user.id, "Seul le titulaire souscrit un package.")
    plan = referentials.plan(plan_code)
    if not plan.active or plan.hidden or plan.price <= 0:
        raise DomainError("Ce package ne se souscrit pas.")
    current = active_subscription(est)
    if current and current.granted_by_id and referentials.plan(current.plan_code).hidden:
        raise DomainError("Cet établissement bénéficie d'un package accordé par l'administration.")
    for old in Session.scalars(select(Subscription).where(Subscription.establishment_id == est.id,
                                                          Subscription.status == "pending_payment")):
        old.status = "cancelled"
    sub = Subscription(account_id=est.account_id, establishment_id=est.id, plan_code=plan.code, price=plan.price)
    Session.add(sub)
    Session.flush()
    pay = Payment(reference=next_number("PAY"), purpose="subscription", purpose_id=sub.id, account_id=est.account_id,
                  establishment_id=est.id, payer_user_id=user.id, method="platform", provider=paygate.provider(),
                  amount=plan.price)
    Session.add(pay)
    Session.flush()
    pay.checkout_url, pay.provider_token = paygate.create_invoice(pay, f"Package {plan.name} — {est.name}")
    sub.payment_id = pay.id
    audit(user, "subscription.requested", "subscription", sub.id, after={"plan": plan.code, "establishment": est.id})
    return sub, pay


def _start(est, sub, plan, days=None):
    current = active_subscription(est)
    start = utcnow()
    if current and current.id != sub.id:
        if current.plan_code == sub.plan_code:
            start = current.end_at  # même package : prolongé
        current.status = "replaced"
    sub.start_at, sub.end_at, sub.status = start, start + timedelta(days=days or plan.duration_days), "active"
    est.plan_code = plan.code
    Session.flush()
    enforce_capacity(est)


def activate_subscription(sub, payment):
    """Paiement confirmé → package actif pour l'établissement ; la dépense entre dans SA comptabilité."""
    sub = Session.scalar(lock_row(select(Subscription).where(Subscription.id == sub.id)))
    if sub.status == "active":
        return sub
    est = Session.get(Establishment, sub.establishment_id or "")
    if est is None:
        raise DomainError("Abonnement sans établissement.")
    plan = referentials.plan(sub.plan_code)
    _start(est, sub, plan)
    notify(est.account.owner_user_id, "billing", f"Package {plan.name} actif pour {est.name}",
           f"Jusqu'au {sub.end_at:%d/%m/%Y}.", link=f"/pro/etablissements/{est.id}")
    # Livres de la plateforme (recette) et livres de l'établissement (charge) : jamais ceux de la structure.
    emit("subscription.activated", sub.id, amount=sub.price, method=payment.method, reference=payment.reference,
         dims={"scope_id": "platform", "party_id": est.id, "item_id": sub.id, "category": "subscription"})
    emit("subscription.charged", sub.id, amount=sub.price, method="bank", reference=payment.reference,
         dims={"scope_id": est.id, "item_id": sub.id, "category": "subscription"})
    return sub


def grant_plan(actor, est, plan_code, days=365, note=""):
    """Package accordé sans paiement : réservé à l'administrateur système « dashwood » (package caché compris)."""
    access.require(bool(getattr(actor, "is_system", False)), "Réservé à l'administrateur système.")
    est = _est(est)
    plan = referentials.plan(plan_code)
    try:
        days = int(days or plan.duration_days)
    except (TypeError, ValueError):
        raise DomainError("Durée invalide.")
    if not 1 <= days <= 3650:
        raise DomainError("Durée : 1 à 3650 jours.")
    sub = Subscription(account_id=est.account_id, establishment_id=est.id, plan_code=plan.code, price=Decimal("0"),
                       granted_by_id=actor.id, note=(note or "").strip()[:255])
    Session.add(sub)
    Session.flush()
    current = active_subscription(est)
    if current:
        current.status = "replaced"
    sub.start_at, sub.end_at, sub.status = utcnow(), utcnow() + timedelta(days=days), "active"
    est.plan_code = plan.code
    Session.flush()
    enforce_capacity(est)
    audit(actor, "subscription.granted", "establishment", est.id, after={"plan": plan.code, "days": days},
          reason=note)
    notify(est.account.owner_user_id, "billing", f"Package {plan.name} accordé à {est.name}",
           f"Jusqu'au {sub.end_at:%d/%m/%Y}.", link=f"/pro/etablissements/{est.id}")
    return sub


def revoke_grant(actor, est, note=""):
    """Retire un package accordé : l'établissement revient au Classique (ce qui dépasse est masqué)."""
    access.require(bool(getattr(actor, "is_system", False)), "Réservé à l'administrateur système.")
    est = _est(est)
    sub = active_subscription(est)
    if not sub or not sub.granted_by_id:
        raise DomainError("Aucun package accordé en cours.")
    sub.status, sub.end_at = "expired", utcnow()
    est.plan_code = referentials.DEFAULT_PLAN
    Session.flush()
    enforce_capacity(est)
    audit(actor, "subscription.revoked", "establishment", est.id, reason=note)
    return est


def expire_subscriptions():
    """Expiration : notification préalable (7 jours), puis retour au package Classique sans perte de données."""
    now, done = utcnow(), 0
    for sub in Session.scalars(select(Subscription).where(Subscription.status == "active",
                                                          Subscription.establishment_id.is_not(None),
                                                          Subscription.end_at <= now + timedelta(days=7))):
        est = Session.get(Establishment, sub.establishment_id)
        if est is None:
            continue
        owner, link = est.account.owner_user_id, f"/pro/etablissements/{est.id}"
        if sub.end_at <= now:
            sub.status = "expired"
            est.plan_code = referentials.DEFAULT_PLAN
            Session.flush()
            hidden = enforce_capacity(est)
            notify(owner, "billing", f"Package de {est.name} expiré",
                   "Vos données sont conservées. Ce qui dépasse le package Classique est masqué ou retiré jusqu'au "
                   f"renouvellement ({hidden} fiche(s)).", link=link, email=True, dedup_key=f"sub-expired:{sub.id}")
            done += 1
        elif not sub.reminder_sent:
            sub.reminder_sent = True
            notify(owner, "billing", f"Package de {est.name} : expiration proche",
                   f"Échéance le {sub.end_at:%d/%m/%Y}.", link=link, email=True, dedup_key=f"sub-reminder:{sub.id}")
    return done


def subscriptions(est):
    return Session.scalars(select(Subscription).where(Subscription.establishment_id == _est(est).id)
                           .order_by(Subscription.created_at.desc()).limit(50)).all()


def notify_establishment(est, perms, title, body="", link="", dedup_key=None, whatsapp=False):
    """Notifie les personnes habilitées (titulaire + employés dont un poste porte l'une des permissions)."""
    users = {est.account.owner_user_id}
    for m in Session.scalars(select(StaffMember).where(StaffMember.establishment_id == est.id,
                                                       StaffMember.status == "active")):
        for post in m.posts:
            if post.workstation.active and set(post.workstation.permissions) & set(perms):
                users.add(m.user_id)
    notify_many(users, "order", title, body, link=link, dedup_key=dedup_key, whatsapp=whatsapp)
    return users


def workstation_codes(est):
    return {w.code: w for w in Session.scalars(select(Workstation).where(Workstation.establishment_id == est.id))}


__all__ = ["Conflict"]
