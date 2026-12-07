"""Comptes professionnels, qualification alimentaire, établissements, abonnements (README 1 §3, §5, §11 ;
README 2 §3–4).

- un compte = une identité commune ; chaque établissement a ses paramètres, employés, offres et opérations ;
- un établissement n'est publié que si le compte est qualifié comme acteur alimentaire ;
- l'expiration d'un abonnement ne supprime aucune donnée : les capacités excédentaires sont masquées et
  réapparaissent au renouvellement.
"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import current_app
from sqlalchemy import func, select

from ..db import Session, lock_row
from ..models import (BusinessAccount, DailyMenu, Establishment, Item, LocalDevice, StaffMember, Subscription,
                      Workstation)
from ..utils import Conflict, DomainError, NotFound, clean_email, clean_phone, slugify, utcnow
from . import access, referentials
from .common import audit, emit, notify, notify_many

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
    seller_class = data.get("seller_class")
    if seller_class not in referentials.SELLER_CLASSES:
        raise DomainError("Catégorie professionnelle invalide.")
    known = referentials.activity_map()
    codes = [c for c in (data.get("activity_codes") or []) if c in known and known[c].active]
    if not codes:
        raise DomainError("Déclarez au moins une activité alimentaire autorisée.")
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
    notify(acc.owner_user_id, "account", f"Compte {acc.name} : {labels[decision]}", note or "", link="/pro/",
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
            raise DomainError(f"Plage horaire invalide : « {part} » (format 08:00-14:00).")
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
    plan = effective_plan(account)
    count = Session.scalar(select(func.count()).select_from(Establishment)
                           .where(Establishment.account_id == account.id)) or 0
    if count >= plan.max_establishments:
        raise DomainError(f"Votre package {plan.name} permet {plan.max_establishments} établissement(s).")
    name = (form.get("name") or "").strip()[:160]
    if len(name) < 2:
        raise DomainError("Nom de l'établissement requis.")
    codes = [c for c in form.getlist("activity_codes") if c in account.activity_codes]
    if not codes:
        raise DomainError("Choisissez au moins une activité déclarée sur le compte.")
    est = Establishment(account_id=account.id, name=name, slug=_unique_slug(name), activity_codes=codes,
                        order_rules=dict(RULE_DEFAULTS))
    set_location(est, form)
    Session.add(est)
    Session.flush()
    from .staff import ensure_standard_posts
    ensure_standard_posts(est)
    audit(user, "establishment.created", "establishment", est.id, after={"name": name})
    emit("establishment.created", est.id, establishment_id=est.id, account_id=account.id)
    return est


def set_location(est, form):
    """Localisation obligatoire : région → département → commune (référentiel national partagé avec Y-Transit,
    qui organise toutes les livraisons) et adresse complète. Plus de saisie de coordonnées GPS."""
    from ..socle import senegal
    found = senegal.resolve(form.get("region"), form.get("department"), form.get("commune_code"))
    if not found:
        raise DomainError("Choisissez la région, le département et la commune de l'établissement.")
    address = (form.get("address") or "").strip()
    if len(address) < 8:
        raise DomainError("Indiquez l'adresse complète (rue ou quartier, numéro, repère).")
    est.region, est.department, _, est.commune_code = found
    est.address = address[:255]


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
    access.require_perm(user, est, "establishment.manage")
    before = {"name": est.name, "address": est.address}
    name = (form.get("name") or est.name).strip()[:160]
    if len(name) < 2:
        raise DomainError("Nom requis.")
    if name != est.name:
        est.name, est.slug = name, _unique_slug(name, est.id)
    codes = [c for c in form.getlist("activity_codes") if c in est.account.activity_codes]
    if codes:
        est.activity_codes = codes
    est.description = (form.get("description") or "").strip()[:4000]
    est.specialties = (form.get("specialties") or "").strip()[:255]
    set_location(est, form)
    est.phone = clean_phone(form.get("phone"))
    est.whatsapp = clean_phone(form.get("whatsapp"))
    est.email = clean_email(form.get("email")) if form.get("email") else ""
    est.show_phone = form.get("show_phone") in ("1", "on")
    est.access_instructions = (form.get("access_instructions") or "").strip()[:500]
    est.pickup_contact_name = (form.get("pickup_contact_name") or "").strip()[:120]
    est.pickup_contact_phone = clean_phone(form.get("pickup_contact_phone"))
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
        from . import transit
        if not transit.configured():
            raise DomainError("La livraison n'est pas encore raccordée à Y-Transit sur cette plateforme.")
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
    issues = []
    if est.account.qualification_status != "qualified":
        issues.append("Le compte doit être qualifié comme acteur alimentaire par Y-Food.")
    if not est.address:
        issues.append("Adresse manquante.")
    if not any((est.opening_hours or {}).values()):
        issues.append("Horaires d'ouverture manquants.")
    if not (est.dine_in or est.pickup or est.delivery):
        issues.append("Aucun mode de réception.")
    if not (est.phone or est.whatsapp or est.email):
        issues.append("Aucun moyen de contact.")
    return issues


def publish(user, est, publish=True):
    access.require_perm(user, est, "establishment.manage")
    if publish:
        issues = publication_issues(est)
        if issues:
            raise DomainError("Publication impossible : " + " ".join(issues))
        if est.status == "suspended" and not access.can_moderate(user):
            raise DomainError("Établissement suspendu par Y-Food : contactez le support.")
        est.status, est.published_at = "published", est.published_at or utcnow()
        emit("establishment.published", est.id, establishment_id=est.id)
    else:
        est.status = "draft"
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
    notify(est.account.owner_user_id, "account", f"{est.name} suspendu", reason, link=f"/pro/{est.id}/", email=True)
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
    rows = Session.scalars(query.order_by(Establishment.rating_avg.desc(), Establishment.name).limit(300)).all()
    if activity:
        rows = [e for e in rows if activity in (e.activity_codes or [])]
    return rows[:limit]


def qr_svg(url):
    import io
    import segno
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=8, border=2, dark="#1b1b1b")
    return buf.getvalue()


# ------------------------------------------------------------------ abonnements et capacités (README 1 §11)
def active_subscription(account):
    return Session.scalar(select(Subscription).where(Subscription.account_id == account.id,
                                                     Subscription.status == "active",
                                                     Subscription.end_at > utcnow())
                          .order_by(Subscription.end_at.desc()))


def effective_plan(account):
    sub = active_subscription(account)
    return referentials.plan(sub.plan_code if sub else "decouverte")


def usage(account):
    est_ids = [e.id for e in account.establishments]
    items = Session.scalar(select(func.count()).select_from(Item).where(
        Item.establishment_id.in_(est_ids or [""]), Item.in_catalog.is_(True), Item.validated_version > 0,
        Item.availability.notin_(("archived", "hidden")))) or 0
    staff = Session.scalar(select(func.count()).select_from(StaffMember).where(
        StaffMember.establishment_id.in_(est_ids or [""]), StaffMember.status == "active")) or 0
    devices = Session.scalar(select(func.count()).select_from(LocalDevice).where(
        LocalDevice.establishment_id.in_(est_ids or [""]), LocalDevice.status == "active")) or 0
    return {"establishments": len(est_ids), "items": items, "staff": staff, "devices": devices}


def check_capacity(account, what, extra=1):
    plan = effective_plan(account)
    limit = {"items": plan.max_items, "staff": plan.max_staff, "devices": plan.max_devices,
             "establishments": plan.max_establishments}[what]
    if usage(account)[what] + extra > limit:
        labels = {"items": "fiches permanentes publiées", "staff": "employés", "devices": "appareils locaux",
                  "establishments": "établissements"}
        raise DomainError(f"Capacité du package {plan.name} atteinte : {limit} {labels[what]}.")


def active_menu_count(est):
    return Session.scalar(select(func.count()).select_from(DailyMenu).where(
        DailyMenu.establishment_id == est.id, DailyMenu.status.in_(("published", "scheduled")))) or 0


def enforce_capacity(account):
    """Masque (sans rien supprimer) ce qui dépasse le package courant ; restaure ce qui rentre à nouveau."""
    plan = effective_plan(account)
    ests = sorted(account.establishments, key=lambda e: (e.published_at or e.created_at))
    for i, est in enumerate(ests):
        est.hidden_by_capacity = i >= plan.max_establishments
    est_ids = [e.id for e in ests]
    items = Session.scalars(select(Item).where(Item.establishment_id.in_(est_ids or [""]), Item.in_catalog.is_(True),
                                               Item.validated_version > 0,
                                               Item.availability.notin_(("archived", "hidden")))
                            .order_by(Item.created_at)).all()
    hidden = 0
    for i, item in enumerate(items):
        item.capacity_hidden = i >= plan.max_items
        hidden += int(item.capacity_hidden)
    return hidden


def request_subscription(user, account, plan_code, method, phone_reference=""):
    from . import payments
    access.require(account.owner_user_id == user.id, "Seul le titulaire du compte souscrit.")
    plan = referentials.plan(plan_code)
    if not plan.active or plan.price <= 0:
        raise DomainError("Ce package ne se souscrit pas.")
    for old in Session.scalars(select(Subscription).where(Subscription.account_id == account.id,
                                                          Subscription.status == "pending_payment")):
        old.status = "cancelled"
    sub = Subscription(account_id=account.id, plan_code=plan.code, price=plan.price)
    Session.add(sub)
    Session.flush()
    pay = payments.create_platform_payment(user, account, "subscription", sub.id, plan.price, method, phone_reference)
    sub.payment_id = pay.id
    audit(user, "subscription.requested", "subscription", sub.id, after={"plan": plan.code})
    return sub, pay


def activate_subscription(sub, payment):
    """Paiement confirmé → abonnement actif (prolonge l'abonnement en cours du même package)."""
    sub = Session.scalar(lock_row(select(Subscription).where(Subscription.id == sub.id)))
    if sub.status == "active":
        return sub
    account = Session.get(BusinessAccount, sub.account_id)
    plan = referentials.plan(sub.plan_code)
    current = active_subscription(account)
    start = utcnow()
    if current and current.plan_code == sub.plan_code:
        start = current.end_at
        current.status = "replaced"
    elif current:
        current.status = "replaced"
    sub.start_at, sub.end_at, sub.status = start, start + timedelta(days=plan.duration_days), "active"
    account.plan_code = plan.code
    Session.flush()
    enforce_capacity(account)
    notify(account.owner_user_id, "billing", f"Package {plan.name} actif", f"Jusqu'au {sub.end_at:%d/%m/%Y}.",
           link="/pro/compte")
    emit("subscription.activated", sub.id, amount=sub.price, method=payment.method, reference=payment.reference,
         dims={"scope_id": "platform", "party_id": account.id, "item_id": sub.id, "category": "subscription"})
    return sub


def expire_subscriptions():
    """Expiration : notification préalable (7 jours), puis retour au package Découverte sans perte de données."""
    now, done = utcnow(), 0
    for sub in Session.scalars(select(Subscription).where(Subscription.status == "active",
                                                          Subscription.end_at <= now + timedelta(days=7))):
        account = Session.get(BusinessAccount, sub.account_id)
        if sub.end_at <= now:
            sub.status = "expired"
            account.plan_code = "decouverte"
            Session.flush()
            hidden = enforce_capacity(account)
            notify(account.owner_user_id, "billing", "Votre package a expiré",
                   "Vos données sont conservées. Ce qui dépasse le package Découverte est masqué jusqu'au "
                   f"renouvellement ({hidden} fiche(s)).", link="/pro/compte", email=True,
                   dedup_key=f"sub-expired:{sub.id}")
            done += 1
        elif not sub.reminder_sent:
            sub.reminder_sent = True
            notify(account.owner_user_id, "billing", "Votre package expire bientôt",
                   f"Échéance le {sub.end_at:%d/%m/%Y}.", link="/pro/compte", email=True,
                   dedup_key=f"sub-reminder:{sub.id}")
    return done


def subscriptions(account):
    return Session.scalars(select(Subscription).where(Subscription.account_id == account.id)
                           .order_by(Subscription.created_at.desc()).limit(50)).all()


def notify_establishment(est, perms, title, body="", link="", dedup_key=None):
    """Notifie les personnes habilitées (titulaire + employés dont un poste porte l'une des permissions)."""
    users = {est.account.owner_user_id}
    for m in Session.scalars(select(StaffMember).where(StaffMember.establishment_id == est.id,
                                                       StaffMember.status == "active")):
        for post in m.posts:
            if post.workstation.active and set(post.workstation.permissions) & set(perms):
                users.add(m.user_id)
    notify_many(users, "order", title, body, link=link, dedup_key=dedup_key)
    return users


def workstation_codes(est):
    return {w.code: w for w in Session.scalars(select(Workstation).where(Workstation.establishment_id == est.id))}


__all__ = ["Conflict"]
