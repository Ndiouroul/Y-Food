"""Adaptateur Y-Transit (README 3 §11, README 4).

Contrat utilisé : l'API partenaires v1 de Y-Transit (projet Cons Y-Transit, ``/api/v1``), authentification
``Authorization: Bearer <client_id.secret>``, clé ``Idempotency-Key``, webhooks signés
``X-YTransit-Signature: t=<ts>,v1=<HMAC-SHA256(secret, ts + "." + corps)>``.

- Y-Food transmet la mission (collecte, destination, colis, éventuel montant à collecter) et ne choisit jamais
  le livreur : la sélection appartient à Y-Transit ;
- une même commande ne crée jamais deux missions : clé d'idempotence stable ``yfood-<commande>``, référence
  externe = numéro de commande, réconciliation sans recréation ;
- les événements entrants sont authentifiés, validés, associés à une mission connue, dédupliqués,
  enregistrés, et n'appliquent une transition que si elle est valide ;
- données transmises limitées au besoin logistique : points de collecte, plats (nom, photo, description,
  quantité), destination avec repère et position, destinataire — jamais de donnée de paiement ;
- envoi asynchrone par le worker (``process_pending``) : l'utilisateur n'attend jamais Y-Transit ;
- panier multi-restaurants : une seule mission, un point de collecte par restaurant (``pickups``).
Sans ``YTRANSIT_URL`` / ``YTRANSIT_API_KEY`` la livraison n'est simplement pas proposée.
"""
import hashlib
import hmac
import json
import logging
import math
import time
from datetime import timedelta
from decimal import Decimal

import requests
from flask import current_app
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..db import Session, lock_row
from ..models import Order, TransitEvent, TransitMission
from ..utils import Conflict, DomainError, Forbidden, NotFound, clean_phone, money, utcnow
from . import settings
from .common import audit, emit

log = logging.getLogger("yfood.transit")
STATUS_LABELS = {
    "pending": "Livraison en cours de traitement", "requested": "Demande reçue par Y-Transit",
    "searching_courier": "Recherche d'un livreur", "courier_assigned": "Livreur affecté",
    "courier_arriving": "Livreur en route vers l'établissement", "at_pickup": "Livreur à l'établissement",
    "picked_up": "Commande récupérée", "in_transit": "Livraison en cours", "at_destination": "Livreur à destination",
    "delivered": "Livrée", "delivery_failed": "Livraison échouée", "cancelled": "Mission annulée",
    "incident": "Incident", "failed_to_request": "Transmission impossible",
}
FINAL = ("delivered", "delivery_failed", "cancelled")
KNOWN = set(STATUS_LABELS) - {"pending", "failed_to_request"}
SIGNATURE_TOLERANCE = 300


class TransitUnavailable(Exception):
    """Erreur réseau ou serveur : nouvel essai plus tard (sans risque de doublon grâce à l'idempotence)."""


def configured():
    cfg = current_app.config
    return bool(cfg.get("YTRANSIT_URL") and cfg.get("YTRANSIT_API_KEY"))


def _call(method, path, payload=None, idempotency_key=None):
    cfg = current_app.config
    headers = {"Authorization": f"Bearer {cfg['YTRANSIT_API_KEY']}", "Accept": "application/json",
               "X-Correlation-ID": (payload or {}).get("external_reference", "")[:40]}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    try:
        resp = requests.request(method, f"{cfg['YTRANSIT_URL'].rstrip('/')}/api/v1{path}", json=payload,
                                headers=headers, timeout=float(cfg.get("YTRANSIT_TIMEOUT", 10)))
    except requests.RequestException as exc:
        raise TransitUnavailable(f"réseau : {type(exc).__name__}")
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 500 or resp.status_code == 429:
        raise TransitUnavailable(f"HTTP {resp.status_code}")
    if resp.status_code >= 400:
        message = (data.get("message") or (data.get("error") or {}).get("message") if isinstance(data, dict) else "")
        err = DomainError(f"Y-Transit : {message or 'requête refusée'} (HTTP {resp.status_code}).")
        err.status = resp.status_code
        raise err
    return data.get("data") if isinstance(data, dict) and "data" in data else data


# ------------------------------------------------------------------ préparation de la mission
def destination(data):
    """Destination du client : nom, téléphone et **position** (géolocalisation acceptée par le client pour la
    livraison, ou épingle). Adresse, repère et commune sont facultatifs : ils aident le livreur."""
    from ..socle import senegal
    if data.get("location_consent") in (False, "0", "false"):
        raise DomainError("Acceptez d'être localisé pour la livraison : votre position sert au livreur et au calcul "
                          "des frais.")
    lat, lng = _coord(data.get("lat"), 12.0, 16.8), _coord(data.get("lng"), -17.6, -11.3)
    if lat is None or lng is None:
        raise DomainError("Position de livraison manquante : acceptez la localisation (« Utiliser ma position "
                          "actuelle »), ou choisissez un lieu enregistré (Chez moi, Travail…).")
    name = (data.get("recipient_name") or "").strip()[:120]
    phone = clean_phone(data.get("recipient_phone"), required=True)
    if len(name) < 2:
        raise DomainError("Indiquez votre nom.")
    region = department = commune_name = commune = ""
    if data.get("commune_code"):
        found = senegal.resolve(data.get("region"), data.get("department"), data.get("commune_code"))
        if found:
            region, department, commune_name, commune = found
    return {"address": (data.get("address") or "").strip()[:240], "landmark": (data.get("landmark") or "").strip()[:200],
            "commune_code": commune, "commune": commune_name, "department": department, "region": region,
            "lat": lat, "lng": lng, "recipient_name": name, "recipient_phone": phone,
            "accuracy_m": _coord(data.get("accuracy"), 0, 100000),
            "location_consent": data.get("location_consent") in (True, "1", "true", "on"),
            "place_label": (data.get("place_label") or "").strip()[:40],
            "instructions": (data.get("instructions") or "").strip()[:300]}


def _coord(value, lo, hi):
    try:
        v = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def check_destination(est, data):
    """Destination pour une commande d'un seul établissement (contrôle des communes desservies)."""
    if not est.delivery:
        raise DomainError("La livraison n'est pas disponible pour cet établissement.")
    dest = destination(data)
    if est.delivery_communes and dest["commune_code"] and dest["commune_code"] not in est.delivery_communes:
        raise DomainError("Cette commune n'est pas desservie par l'établissement.")
    return dest


def _pickup(est):
    return {"name": est.name[:120], "address": est.address, "commune_code": est.commune_code, "lat": est.lat,
            "lng": est.lng, "contact_name": est.pickup_contact_name or est.name[:120],
            "contact_phone": est.pickup_contact_phone or est.phone, "instructions": est.access_instructions}


def _dropoff(dest):
    note = " — ".join(x for x in (dest.get("landmark"), dest.get("instructions")) if x)
    return {"address": dest["address"], "commune_code": dest.get("commune_code", ""), "lat": dest.get("lat"),
            "lng": dest.get("lng"), "contact_name": dest["recipient_name"], "contact_phone": dest["recipient_phone"],
            "landmark": dest.get("landmark", ""), "instructions": note[:300]}


def estimate(est, dest):
    """Frais pour un seul point de collecte (voir ``estimate_route``)."""
    return estimate_route([est], dest)


def distance_km(lat1, lng1, lat2, lng2):
    """Distance à vol d'oiseau (formule de haversine), en km."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def estimate_route(ests, dest):
    """Frais de la tournée calculés par Y-Food : le livreur passe par chaque restaurant (du plus éloigné au plus
    proche du client) puis chez le client. Distance = vol d'oiseau × facteur route (1,5 par défaut) ;
    frais = forfait + prix au km + supplément par restaurant en plus, arrondi aux 50 F supérieurs."""
    p = settings.current()["transit"]
    missing = [e.name for e in ests if e.lat is None or e.lng is None]
    if missing:
        raise DomainError(f"{', '.join(missing)} : position de l'établissement non renseignée, livraison "
                          "indisponible pour le moment.")
    here = (dest["lat"], dest["lng"])
    ordered = sorted(ests, key=lambda e: distance_km(e.lat, e.lng, *here), reverse=True)
    points = [(e.lat, e.lng) for e in ordered] + [here]
    straight = sum(distance_km(*points[i], *points[i + 1]) for i in range(len(points) - 1))
    factor = Decimal(str(p.get("road_factor", 1.5)))
    km = (Decimal(str(straight)) * factor).quantize(Decimal("0.1"))
    if km > Decimal(str(p.get("max_km", 30))):
        raise DomainError(f"Trop loin pour être livré ({km} km estimés, maximum {p.get('max_km', 30)} km).")
    stops = len(ests)
    raw = (Decimal(str(p.get("base_fee", 500))) + Decimal(str(p.get("per_km", 150))) * km
           + Decimal(str(p.get("extra_stop_fee", 200))) * (stops - 1))
    fee = money((raw / 50).to_integral_value(rounding="ROUND_CEILING") * 50)
    minutes = int(math.ceil(float(km) / max(float(p.get("speed_kmh", 20)), 1) * 60)) + 5 * stops
    return {"fee": fee, "distance_km": float(km), "duration_min": minutes, "stops": stops,
            "breakdown": {"straight_km": round(straight, 2), "road_factor": float(factor), "base_fee": str(p.get("base_fee")),
                          "per_km": str(p.get("per_km")), "extra_stops": stops - 1},
            "routing": "vol d'oiseau × facteur route"}


def _image_url(key):
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    return f"{base}/media/{key}" if key else ""


def _goods(order):
    """Ce que le livreur récupère : plat, photo, description, quantité (aucune donnée de paiement)."""
    from .catalog import snapshot_of
    out = []
    for l in order.lines:
        if l.status != "confirmed":
            continue
        pub = snapshot_of(l.item_id)
        out.append({"name": l.name[:120], "quantity": float(l.quantity), "unit": l.unit_label[:40],
                    "description": (pub.get("description") or "")[:300],
                    "image_url": _image_url((pub.get("images") or [""])[0])})
    return out


def _parcel(orders):
    goods = [g for o in orders for g in _goods(o)]
    qty = sum(g["quantity"] for g in goods) or 1
    return {"count": max(1, min(10, len(orders) + int(qty) // 4)), "weight_kg": float(min(20, 1 + qty * 0.4)),
            "description": "Repas Y-Food : " + ", ".join(f"{g['quantity']:g} × {g['name']}" for g in goods)[:240],
            "fragile": True, "items": goods}


def _orders_of(mission):
    if mission.group_id:
        return [o for o in Session.scalars(select(Order).where(Order.group_id == mission.group_id)
                                           .order_by(Order.created_at)) if o.status not in ("cancelled", "rejected")]
    return [Session.get(Order, mission.order_id)]


def _payload(lead, mission):
    orders = _orders_of(mission)
    parcel = _parcel(orders)
    # Valeur des repas transportés : Y-Transit la compare au niveau du coursier (photo seule → petites livraisons).
    parcel["declared_value"] = str(money(sum((o.subtotal or 0) for o in orders)))
    if mission.cod_amount > 0:
        parcel["cod_amount"] = str(mission.cod_amount)
    pickups = [{**_pickup(o.establishment), "reference": o.number, "items": _goods(o)} for o in orders]
    reference = _reference(lead)
    return {"external_reference": reference, "pickup": pickups[0], "pickups": pickups,
            "dropoff": _dropoff(lead.delivery_address), "parcel": parcel,
            "constraints": {"priority": "express", "notes": "Repas : à transporter à plat."},
            "metadata": {"source": "y-food", "order_id": lead.id, "group_id": mission.group_id or "",
                         "orders": [o.number for o in orders]}}


def _reference(order):
    if order.group_id:
        from ..models import Checkout
        return Session.get(Checkout, order.group_id).number
    return order.number


# ------------------------------------------------------------------ demande de mission
def request_for(order):
    """Enregistre (une seule fois) la demande de livraison : la commande affiche « livraison en cours de
    traitement » et le worker la transmet à Y-Transit (aucune attente côté utilisateur). Pour un panier
    multi-restaurants, une seule mission pour tout le panier, envoyée quand tous les plats sont prêts."""
    if order.group_id:
        if not group_ready(order.group_id):
            return None
        mission = Session.scalar(select(TransitMission).where(TransitMission.group_id == order.group_id))
    else:
        mission = Session.scalar(select(TransitMission).where(TransitMission.order_id == order.id))
    if mission is None:
        cod = order.total if order.payment_mode == "on_delivery" and order.payment_status != "paid" else Decimal("0")
        fee = order.delivery_fee
        if order.group_id:
            from ..models import Checkout
            fee = Session.get(Checkout, order.group_id).delivery_fee
        try:
            with Session.begin_nested():
                mission = TransitMission(order_id=order.id, group_id=order.group_id, establishment_id=order.establishment_id,
                                         idempotency_key=f"yfood-{order.group_id or order.id}", cod_amount=money(cod),
                                         fee=fee, next_attempt_at=utcnow())
                Session.add(mission)
                Session.flush()
        except IntegrityError:
            mission = mission_of(order)
        emit("delivery.requested", mission.id, order_id=order.id, number=_reference(order))
    return mission


def group_ready(group_id):
    """Toutes les commandes encore actives du panier sont prêtes (ou déjà remises à Y-Transit)."""
    active = [o for o in Session.scalars(select(Order).where(Order.group_id == group_id))
              if o.status not in ("cancelled", "rejected")]
    return bool(active) and all(o.status in ("handoff_to_transit", "delivering") for o in active)


def send(mission):
    mission = Session.scalar(lock_row(select(TransitMission).where(TransitMission.id == mission.id)))
    if mission.external_id or mission.status in ("failed_to_request", "cancelled"):
        return mission
    order = Session.get(Order, mission.order_id)
    reference = _reference(order)
    mission.attempts += 1
    try:
        data = _call("POST", "/deliveries", _payload(order, mission), mission.idempotency_key)
    except TransitUnavailable as exc:
        return _retry_later(mission, order, str(exc))
    except DomainError as exc:
        if getattr(exc, "status", 0) == 409:
            # Référence déjà connue de Y-Transit (réponse perdue) : on la retrouve, sans recréer.
            try:
                found = _call("GET", f"/deliveries?q={reference}&per_page=5")
                data = next((d for d in (found or {}).get("items", []) if d.get("external_reference") == reference),
                            None)
            except (TransitUnavailable, DomainError):
                data = None
            if not data:
                return _retry_later(mission, order, "référence déjà enregistrée, réconciliation en attente")
        else:
            mission.status, mission.last_error = "failed_to_request", str(exc)[:255]
            from . import orders
            for o in _orders_of(mission):
                orders.apply_transit_status(o, "incident", "transmission refusée par Y-Transit")
            return mission
    _absorb(mission, data, source="request")
    mission.requested_at = mission.requested_at or utcnow()
    mission.last_error, mission.next_attempt_at = "", None
    emit("delivery.accepted", mission.id, order_id=order.id, external_id=mission.external_id)
    return mission


def _retry_later(mission, order, error):
    limit = settings.current()["transit"]["max_attempts"]
    mission.last_error = error[:255]
    if mission.attempts >= limit:
        mission.status = "failed_to_request"
        from . import orders
        for o in _orders_of(mission):
            orders.apply_transit_status(o, "incident", "Y-Transit injoignable")
    else:
        mission.next_attempt_at = utcnow() + timedelta(minutes=min(30, 2 ** mission.attempts))
    log.warning("Transmission Y-Transit %s différée : %s", mission.id, error)
    return mission


def _absorb(mission, data, source):
    """Recopie l'état de la mission Y-Transit (identifiants, codes, livreur autorisé, frais)."""
    if not isinstance(data, dict):
        return None
    if data.get("id") and not mission.external_id:
        mission.external_id = str(data["id"])[:40]
    mission.external_number = str(data.get("number") or mission.external_number)[:30]
    mission.pickup_code = str(data.get("pickup_code") or mission.pickup_code)[:12]
    mission.delivery_code = str(data.get("delivery_code") or mission.delivery_code)[:12]
    if isinstance(data.get("courier"), dict):
        mission.courier = {k: str(v)[:60] for k, v in data["courier"].items() if k in ("display_name", "transport_type")}
    status = data.get("status")
    if status in KNOWN:
        return _set_status(mission, status, data.get("failure_reason") or data.get("cancel_reason") or "", source)
    return None


def _set_status(mission, status, detail, source):
    if status == mission.status:
        return None
    previous = mission.status
    if previous in FINAL and status != "delivered":
        return None  # un état final ne revient jamais en arrière
    mission.status, mission.last_status_at = status, utcnow()
    now = utcnow()
    if status in ("courier_assigned",) and not mission.assigned_at:
        mission.assigned_at = now
    if status == "requested" or status == "searching_courier":
        mission.accepted_at = mission.accepted_at or now
    if status in ("picked_up", "in_transit") and not mission.picked_up_at:
        mission.picked_up_at = now
    if status == "delivered":
        mission.delivered_at = now
    emit("delivery.status_updated", mission.id, order_id=mission.order_id, status=status, previous=previous,
         source=source)
    from . import orders
    for order in _orders_of(mission):
        orders.apply_transit_status(order, status, detail)
    return status


# ------------------------------------------------------------------ webhooks Y-Transit (README 4 §9.2)
def verify_signature(raw_body, header):
    secret = current_app.config.get("YTRANSIT_WEBHOOK_SECRET") or ""
    if not secret:
        raise Forbidden("Webhooks Y-Transit non configurés.")
    parts = dict(p.split("=", 1) for p in (header or "").split(",") if "=" in p)
    try:
        ts = int(parts.get("t", ""))
    except ValueError:
        raise Forbidden("Signature invalide.")
    if abs(time.time() - ts) > SIGNATURE_TOLERANCE:
        raise Forbidden("Signature expirée.")
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, parts.get("v1", "")):
        raise Forbidden("Signature invalide.")


def handle_webhook(raw_body, header):
    verify_signature(raw_body, header)
    try:
        event = json.loads(raw_body)
        event_id = str(event["id"])[:64]
        delivery = event["data"]["delivery"]
        external_id = str(delivery["id"])[:40]
        status = str(delivery.get("status") or "")
        event_type = str(event.get("type") or "")[:40]
    except (ValueError, KeyError, TypeError):
        raise DomainError("Événement mal formé.")
    try:
        with Session.begin_nested():
            ev = TransitEvent(event_id=event_id, external_id=external_id, event_type=event_type, status=status[:20],
                              payload={"type": event_type, "status": status, "number": delivery.get("number")})
            Session.add(ev)
            Session.flush()
    except IntegrityError:
        return "duplicate"
    mission = Session.scalar(lock_row(select(TransitMission).where(TransitMission.external_id == external_id)))
    if mission is None and delivery.get("external_reference"):
        from ..models import Checkout
        ref = str(delivery["external_reference"])[:24]
        chk = Session.scalar(select(Checkout).where(Checkout.number == ref))
        order = None if chk else Session.scalar(select(Order).where(Order.number == ref))
        mission = Session.scalar(lock_row(select(TransitMission).where(
            TransitMission.group_id == chk.id if chk else TransitMission.order_id == (order.id if order else "")))) \
            if (chk or order) else None
    if mission is None:
        ev.note = "Mission inconnue : événement conservé, sans effet."
        return "unknown_mission"
    ev.mission_id = mission.id
    if status not in KNOWN:
        ev.note = "État inconnu : sans effet."
        return "ignored"
    applied = _absorb(mission, delivery, source="webhook")
    ev.applied = applied is not None
    if not ev.applied:
        ev.note = "Aucun changement (déjà appliqué ou transition invalide)."
    return "applied" if ev.applied else "noop"


# ------------------------------------------------------------------ réconciliation (README 2 §15, README 4 §9.3)
def process_pending():
    """Nouvelles tentatives de transmission + réconciliation des missions silencieuses. Jamais de recréation."""
    if not configured():
        return {"sent": 0, "reconciled": 0}
    now, sent, reconciled = utcnow(), 0, 0
    for m in Session.scalars(lock_row(select(TransitMission).where(
            TransitMission.external_id.is_(None), TransitMission.status == "pending",
            (TransitMission.next_attempt_at.is_(None)) | (TransitMission.next_attempt_at <= now)).limit(20),
            skip_locked=True)):
        with Session.begin_nested():
            send(m)
        sent += 1
    stale = now - timedelta(minutes=settings.current()["transit"]["reconcile_after_min"])
    for m in Session.scalars(select(TransitMission).where(
            TransitMission.external_id.is_not(None), TransitMission.status.notin_(FINAL),
            (TransitMission.last_reconciled_at.is_(None)) | (TransitMission.last_reconciled_at <= stale)).limit(20)):
        try:
            with Session.begin_nested():
                reconcile(m)
            reconciled += 1
        except (TransitUnavailable, DomainError) as exc:
            log.info("Réconciliation %s reportée : %s", m.id, exc)
    return {"sent": sent, "reconciled": reconciled}


def reconcile(mission):
    mission = Session.scalar(lock_row(select(TransitMission).where(TransitMission.id == mission.id)))
    mission.last_reconciled_at = utcnow()
    data = _call("GET", f"/deliveries/{mission.external_id}")
    before = mission.status
    applied = _absorb(mission, data, source="reconcile")
    if applied:
        Session.add(TransitEvent(event_id=f"rec:{mission.id}:{utcnow().timestamp():.0f}", mission_id=mission.id,
                                 external_id=mission.external_id, event_type="reconciliation", status=applied,
                                 source="reconcile", applied=True, note=f"{before} → {applied}"))
    return mission


def manual_reconcile(user, est, order):
    from . import access
    access.require_perm(user, est, "transit.supervise")
    mission = mission_of(order)
    if not mission:
        raise NotFound("Aucune mission.")
    if not mission.external_id:
        mission.next_attempt_at = None
        if mission.status == "failed_to_request":
            mission.status, mission.attempts = "pending", 0
        send(mission)
    else:
        try:
            reconcile(mission)
        except TransitUnavailable:
            raise DomainError("Y-Transit injoignable : nouvel essai automatique plus tard.")
    audit(user, "transit.reconciled", "transit_mission", mission.id)
    return mission


def cancel_for(order, reason):
    mission = mission_of(order)
    if not mission or mission.status in FINAL:
        return None
    if not mission.external_id:
        mission.status = "cancelled"
        return mission
    if mission.status in ("picked_up", "in_transit", "at_destination"):
        raise Conflict("Le livreur a déjà récupéré la commande : contactez l'exploitation Y-Transit.")
    try:
        data = _call("POST", f"/deliveries/{mission.external_id}/cancel", {"reason": reason[:200]})
    except TransitUnavailable:
        raise DomainError("Y-Transit injoignable : annulation impossible pour le moment.")
    mission.status = "cancelled"
    _ = data
    return mission


def cancel_group(group_id, reason):
    """Toutes les commandes d'un panier sont annulées : la mission groupée (si elle existe) est annulée."""
    mission = Session.scalar(select(TransitMission).where(TransitMission.group_id == group_id))
    if not mission or mission.status in FINAL:
        return None
    if mission.external_id:
        try:
            _call("POST", f"/deliveries/{mission.external_id}/cancel", {"reason": reason[:200]})
        except (TransitUnavailable, DomainError) as exc:
            log.warning("Annulation Y-Transit %s reportée : %s", mission.external_id, exc)
            return mission
    mission.status = "cancelled"
    return mission


def regroup(group_id):
    """Une commande du panier a été retirée : si les autres sont déjà prêtes, la livraison part sans attendre."""
    active = [o for o in Session.scalars(select(Order).where(Order.group_id == group_id))
              if o.status not in ("cancelled", "rejected")]
    if active and group_ready(group_id) and configured():
        return request_for(active[0])
    return None


def forward_rating(order, score, comment=""):
    """Note de livraison transmise à Y-Transit : jamais imputée à l'établissement (README 1 §12)."""
    mission = mission_of(order)
    if not mission or not mission.external_id or not configured():
        return False
    try:
        _call("POST", f"/deliveries/{mission.external_id}/rating", {"score": int(score), "comment": comment[:300]})
        return True
    except (TransitUnavailable, DomainError):
        return False


def mission_of(order):
    if order.group_id:
        return Session.scalar(select(TransitMission).where(TransitMission.group_id == order.group_id))
    return Session.scalar(select(TransitMission).where(TransitMission.order_id == order.id))


def missions(est=None, status=None, limit=200):
    q = select(TransitMission).order_by(TransitMission.created_at.desc()).limit(limit)
    if est is not None:
        q = q.where(TransitMission.establishment_id == est.id)
    if status:
        q = q.where(TransitMission.status == status)
    return Session.scalars(q).all()


def events_of(mission, limit=50):
    return Session.scalars(select(TransitEvent).where(TransitEvent.mission_id == mission.id)
                           .order_by(TransitEvent.received_at.desc()).limit(limit)).all()
