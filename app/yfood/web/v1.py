"""API applicative /api/v1 : tout ce dont le front-end séparé (yfood-frontend, Vue) et l'application mobile
(Y-Mobile, Capacitor) ont besoin. Aucune page n'est rendue ici ; toute la logique reste dans services/.

Authentification : ``Authorization: Bearer yfu_…`` (jeton révocable obtenu par /auth/google ou /auth/login).
Données : JSON, ou ``multipart/form-data`` pour les envois de fichiers (photos, logo, facture).
Enveloppe : {success, code, message, data, error, request_id} (identique aux autres routes /api/v1).

Carte des routes (préfixe /api/v1) :
- auth : POST /auth/google, POST /auth/login, POST /auth/logout, GET /me, PATCH /me, POST /me/avatar,
  GET /me/notifications, POST /me/notifications/read
- catalogue : GET /catalog (plats du jour de tous les restaurants), GET /establishments, GET /establishments/<slug>
- panier : POST /checkout/quote, POST /checkout, GET /checkouts/<number>?t=…, GET /me/checkouts,
  POST /orders/<number>/cancel, POST /payments/simulate/<token>, POST /webhooks/paydunya
- pro : GET /pro, POST /pro/structures, PATCH /pro/structures/<id>, POST /pro/structures/<id>/logo,
  POST /pro/establishments, GET|PATCH /pro/establishments/<id> (+ /location, /hours, /modes, /publish, /images),
  GET /pro/team, POST /pro/team, POST /pro/team/<member>/approve, POST /pro/team/<member>/status,
  GET /pro/establishments/<id>/workstations
- catalogue pro : GET|POST /pro/establishments/<id>/items, PATCH /pro/establishments/<id>/items/<item>,
  GET|POST /pro/establishments/<id>/menus, PATCH /pro/…/menus/<menu>, PUT /pro/…/menus/<menu>/entries,
  POST /pro/…/menus/<menu>/<publish|unpublish|archive>
- postes : GET /pro/establishments/<id>/orders?board=caisse|cuisine|service|retrait|toutes,
  POST /pro/establishments/<id>/orders/<order>/<action>
- comptabilité : GET /pro/establishments/<id>/accounting, GET|POST /pro/establishments/<id>/purchases,
  POST /pro/establishments/<id>/expenses, GET|POST /pro/establishments/<id>/suppliers
- administration (« dashwood ») : GET /admin/to-decide, POST /admin/decide
"""
import json

from flask import Blueprint, abort, current_app, g, request
from sqlalchemy import func, select
from werkzeug.datastructures import MultiDict

from ..db import Session
from ..models import BusinessAccount, Checkout, Establishment, Item, Notification, Order
from ..services import (access, accounting_client, accounts, catalog, checkout, identity, inventory, orders,
                        payments, quality, referentials, reviews, settlement, staff, storage, transit, validation,
                        votes)
from ..utils import DomainError, Forbidden, NotFound, utcnow
from .api import envelope
from .helpers import auth_limiter, client_ip

bp = Blueprint("v1", __name__, url_prefix="/api/v1")


# ------------------------------------------------------------------ outils
class Unauthorized(DomainError):
    status = 401


def _user():
    if not g.get("user"):
        raise Unauthorized("Connectez-vous.")
    return g.user


def _json():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _form():
    """Données de la requête au format attendu par les services (get / getlist), JSON ou multipart."""
    if not request.is_json:
        return request.form
    md = MultiDict()
    for k, v in _json().items():
        if isinstance(v, list):
            for x in v:
                md.add(k, x if isinstance(x, str) else json.dumps(x) if isinstance(x, (dict, list)) else str(x))
        elif isinstance(v, bool):
            md.add(k, "1" if v else "")
        elif isinstance(v, (dict,)):
            md.add(k, json.dumps(v))
        elif v is not None:
            md.add(k, str(v))
    return md


def _idem():
    return request.headers.get("Idempotency-Key") or _json().get("idempotency_key") or ""


def _media(key):
    """Chemin relatif : le front-end web le sert via son relais /media ; l'application mobile le préfixe de
    l'adresse de l'API."""
    return f"/media/{key}" if key else ""


def _private(key):
    """Image pas encore publique (fiche en validation, facture) montrée à son propriétaire : lien signé, 1 h."""
    if not key:
        return ""
    from ..socle import medialink
    return medialink.url("", "/media/t", current_app.config["SECRET_KEY"], key, ttl=3600)


def _s(v):
    return None if v is None else str(v)


def _dt(v):
    return v.isoformat() + "Z" if v else None


def _est_for(est_id, *perms):
    return access.establishment_for(_user(), est_id, *perms)


# ------------------------------------------------------------------ sérialisation
def user_json(u):
    return {"id": u.id, "email": u.email, "pseudo": u.pseudo, "first_name": u.first_name, "last_name": u.last_name,
            "display_name": u.display_name, "phone": u.phone, "whatsapp_opt_in": u.whatsapp_opt_in, "bio": u.bio,
            "address": u.address, "lat": u.lat, "lng": u.lng, "avatar_url": _media(u.avatar_key), "state": u.state,
            "profile_issues": identity.profile_issues(u), "is_admin": access.can_moderate(u),
            "is_system": bool(getattr(u, "is_system", False)),
            "has_structure": bool(accounts.accounts_of(u)),
            "workplaces": [{"id": e.id, "name": e.name, "owner": access.is_owner(u, e),
                            "permissions": sorted(access.permissions(u, e))} for e in access.my_establishments(u)]}


def est_card(e):
    status = accounts.public_status(e)
    ok, why = accounts.can_order(e)
    acc = e.account
    return {"id": e.id, "slug": e.slug, "name": e.name, "description": e.description, "address": e.address,
            "commune_code": e.commune_code, "lat": e.lat, "lng": e.lng,
            # Sans photo propre, l'établissement montre le logo et la couverture de sa structure.
            "logo_url": _media(e.logo_key or (acc.logo_key if acc else "")),
            "cover_url": _media(e.cover_key or (acc.cover_key if acc else "")),
            "structure_logo_url": _media(acc.logo_key) if acc else "", "rating": e.rating_avg, "rating_count": e.rating_count,
            "modes": {"dine_in": e.dine_in, "pickup": e.pickup, "delivery": bool(e.delivery)},
            "status": status, "can_order": ok, "why": why, "activity_codes": e.activity_codes,
            "uses_menus": referentials.uses_menus(e.activity_codes),
            "votes": e.vote_count, "stars": votes.stars(e.vote_count)}


def item_public(it, entry=None, menu=None):
    pub = it.public or {}
    ok, why = catalog.orderable(it, entry, menu)
    left = catalog.remaining(it, entry)
    return {"id": it.id, "entry_id": entry.id if entry else None, "establishment_id": it.establishment_id,
            "name": pub.get("name", it.name), "description": pub.get("description", ""),
            "price": _s(catalog.unit_price(it, entry)), "unit_label": pub.get("unit_label") or "",
            "images": [_media(k) for k in pub.get("images", [])], "category_code": pub.get("category_code"),
            "ingredients": pub.get("ingredients", ""), "halal": pub.get("halal", True),
            "cuisine": pub.get("cuisine", ""), "cuisine_label": referentials.CUISINES.get(pub.get("cuisine", ""), ""),
            "orderable": ok, "why": why, "remaining": _s(left),
            "min_order_qty": _s(it.min_order_qty), "options": catalog.public_options(it)}


def item_pro(it):
    """Plat générique : nom, catégorie, nature, prix, unité de vente, photos, ingrédients, description, halal."""
    return {"id": it.id, "name": it.name, "description": it.description, "price": _s(it.price),
            "category_code": it.category_code, "kind": it.kind, "sale_unit": it.sale_unit, "halal": bool(it.halal),
            "cuisine": it.cuisine,
            "ingredients": it.ingredients, "availability": it.availability,
            "images": [{"key": k, "url": _private(k)} for k in it.images or []],
            "validation_status": it.validation_status, "version": it.version, "validated_version": it.validated_version,
            "public": bool(catalog.is_public(it)), "verdict": validation.last_verdict(it)}


def order_json(o, staff_view=False):
    mission = transit.mission_of(o) if o.mode == "delivery" else None
    data = {"id": o.id, "number": o.number, "establishment": {"id": o.establishment_id, "name": o.establishment.name},
            "mode": o.mode, "status": o.status, "status_label": orders.LABELS.get(o.status, o.status),
            "subtotal": _s(o.subtotal), "service_fee": _s(o.service_fee), "delivery_fee": _s(o.delivery_fee),
            "total": _s(o.total), "payment_mode": o.payment_mode, "payment_status": o.payment_status,
            "table_label": o.table_label, "notes": o.notes, "created_at": _dt(o.created_at),
            "can_cancel": o.status in ("created", "received", "availability_check", "awaiting_customer_confirmation"),
            "lines": [{"id": l.id, "name": l.name, "quantity": _s(l.quantity), "unit_price": _s(l.unit_price),
                       "total": _s(l.line_total), "status": l.status, "prepared": l.prepared, "notes": l.notes}
                      for l in o.lines],
            "delivery": {"status": mission.status, "label": transit.STATUS_LABELS.get(mission.status, mission.status),
                         "courier": mission.courier or {}} if mission else
            ({"status": "waiting", "label": "Livraison en cours de traitement"} if o.mode == "delivery" else None)}
    if staff_view:
        data.update({"customer_name": o.customer_name, "customer_phone": o.customer_phone,
                     "delivery_address": o.delivery_address, "group_id": o.group_id})
    return data


def checkout_json(c):
    pay = checkout.payment_of(c)
    return {"number": c.number, "mode": c.mode, "status": c.status, "payment_status": c.payment_status,
            "items_total": _s(c.items_total), "service_fee": _s(c.service_fee), "delivery_fee": _s(c.delivery_fee),
            "total": _s(c.total), "delivery_address": c.delivery_address, "created_at": _dt(c.created_at),
            "payment_url": pay.checkout_url if pay and pay.status == "pending" else "",
            "orders": [order_json(o) for o in Session.scalars(select(Order).where(Order.group_id == c.id)
                                                            .order_by(Order.created_at))]}


def structure_json(a):
    return {"id": a.id, "name": a.name, "seller_class": a.seller_class, "activity_codes": a.activity_codes,
            "address": a.address, "phone": a.phone, "phone2": a.phone2, "email": a.email, "email2": a.email2,
            "legal_id": a.legal_id, "ninea": a.ninea, "logo_url": _media(a.logo_key), "cover_url": _media(a.cover_key),
            "lat": a.lat, "lng": a.lng, "validation_status": a.validation_status,
            "verdict": reviews.verdict("structure", a.id) if a.validation_status in ("rejected", "review") else None,
            "establishments": [{"id": e.id, "name": e.name, "status": e.status,
                                "validation_status": e.validation_status} for e in a.establishments]}


def est_pro(e):
    acc = e.account
    return {**est_card(e), "logo_url": _private(e.logo_key), "cover_url": _private(e.cover_key),
            "inherited_logo_url": _media(acc.logo_key) if acc and not e.logo_key else "",
            "inherited_cover_url": _media(acc.cover_key) if acc and not e.cover_key else "",
            "account_id": e.account_id, "region": e.region, "department": e.department,
            "phone": e.phone, "whatsapp": e.whatsapp, "email": e.email, "specialties": e.specialties,
            "pickup_contact_name": e.pickup_contact_name, "pickup_contact_phone": e.pickup_contact_phone,
            "access_instructions": e.access_instructions, "delivery_enabled": e.delivery,
            "opening_hours": e.opening_hours, "ordering_hours": e.ordering_hours,
            "hours_text": {str(d): accounts.format_hours((e.opening_hours or {}).get(str(d), [])) for d in range(7)},
            "order_rules": accounts.rules(e), "delivery_communes": e.delivery_communes,
            "wave_number": e.wave_number, "orange_money_number": e.orange_money_number,
            "state": e.status, "validation_status": e.validation_status, "auto_publish": e.auto_publish,
            "issues": accounts.publication_issues(e), "balance": _s(settlement.balance(e))}


# ------------------------------------------------------------------ authentification et profil
@bp.route("/auth/config")
def auth_config():
    ids = [c.strip() for c in (current_app.config.get("GOOGLE_CLIENT_IDS") or "").split(",") if c.strip()]
    return envelope({"google_client_id": ids[0] if ids else "", "payment_provider": current_app.config.get(
        "PAYMENT_PROVIDER"), "delivery": transit.configured()})


def _signed_in(user, created=False):
    raw, _s = identity.issue_api_token(user, client_ip(), request.headers.get("User-Agent", ""))
    return envelope({"token": raw, "user": user_json(user), "created": created})


@bp.route("/auth/google", methods=["POST"])
def auth_google():
    auth_limiter.check(f"google:{client_ip()}")
    user, created = identity.google_sign_in(_json().get("credential") or _json().get("id_token"))
    return _signed_in(user, created)


@bp.route("/auth/login", methods=["POST"])
def auth_login():
    auth_limiter.check(f"login:{client_ip()}")
    user = identity.authenticate(_json().get("identifier"), _json().get("password"))
    return _signed_in(user)


@bp.route("/auth/signup", methods=["POST"])
def auth_signup():
    """Inscription par e-mail (sans Google) : un lien d'activation part à l'adresse ; la personne est avertie si
    l'adresse n'est pas acceptable, déjà utilisée, ou si le lien n'a pas pu partir."""
    auth_limiter.check(f"signup:{client_ip()}")
    d = _json()
    base = current_app.config.get("FRONTEND_BASE_URL") or current_app.config.get("PUBLIC_BASE_URL") or ""
    res = identity.start_signup(d.get("email"), d.get("pseudo"), base, d.get("pro") in (True, "1"))
    return envelope({"email": res["user"].email, "sent": res["sent"], "resent": res["resent"],
                     "failure": identity.SEND_FAILURES.get(res["reason"], "")}, status=201)


# Lien d'activation reçu par e-mail (personnel invité, inscription) : page /activation/<code> du front-end.
@bp.route("/auth/activation/<tok>")
def activation_info(tok):
    _, user = identity.get_activation(tok)
    return envelope({"email": user.email, "pseudo_needed": not user.pseudo,
                     "first_name": user.first_name, "last_name": user.last_name})


@bp.route("/auth/activation/<tok>", methods=["POST"])
def activation_complete(tok):
    auth_limiter.check(f"activate:{client_ip()}")
    user = identity.activate(tok, _form())
    return _signed_in(user)


@bp.route("/auth/activation/<tok>/resend", methods=["POST"])
def activation_resend(tok):
    auth_limiter.check(f"resend:{client_ip()}")
    base = current_app.config.get("FRONTEND_BASE_URL") or current_app.config.get("PUBLIC_BASE_URL") or ""
    identity.resend_from_token(tok, base)
    return envelope({"ok": True, "message": "Si ce compte attend encore son activation, un nouveau lien vient "
                                            "d'être envoyé à son adresse."})


# Mot de passe oublié : l'e-mail ne sert qu'à recevoir le lien ; la connexion se fait par pseudo + mot de passe.
@bp.route("/auth/password/forgot", methods=["POST"])
def password_forgot():
    auth_limiter.check(f"reset:{client_ip()}")
    email = (_json().get("email") or "").strip()
    if "@" not in email:
        raise DomainError("Saisissez l'adresse e-mail de votre compte.")
    base = current_app.config.get("FRONTEND_BASE_URL") or current_app.config.get("PUBLIC_BASE_URL") or ""
    sent, reason = identity.request_password_reset(email, base, explicit=True)
    return envelope({"sent": sent, "failure": identity.SEND_FAILURES.get(reason, "") if not sent else ""})


@bp.route("/auth/password/reset/<tok>", methods=["POST"])
def password_reset(tok):
    auth_limiter.check(f"reset-do:{client_ip()}")
    d = _json()
    return _signed_in(identity.reset_password(tok, d.get("password"), d.get("password2")))


@bp.route("/auth/logout", methods=["POST"])
def auth_logout():
    _user()
    if g.get("api_session"):
        g.api_session.revoked_at = utcnow()
    return envelope({"ok": True})


@bp.route("/me")
def me():
    return envelope(user_json(_user()))


@bp.route("/me", methods=["PATCH"])
def me_update():
    return envelope(user_json(identity.update_profile(_user(), _json())))


@bp.route("/me/avatar", methods=["POST"])
def me_avatar():
    u = _user()
    key = storage.save_upload(request.files.get("file"), f"avatars/{u.id}")
    if not key:
        raise DomainError("Choisissez une photo.")
    return envelope(user_json(identity.update_profile(u, {"avatar_key": key})))


# Lieux de livraison enregistrés (« Chez moi », « Travail »…).
@bp.route("/me/places")
def my_places():
    from ..services import places
    return envelope({"items": [places.as_json(p) for p in places.of_user(_user())]})


@bp.route("/me/places", methods=["POST"])
def place_create():
    from ..services import places
    return envelope(places.as_json(places.save(_user(), _json())), status=201)


@bp.route("/me/places/<place_id>", methods=["PATCH", "DELETE"])
def place_change(place_id):
    from ..services import places
    u = _user()
    if request.method == "DELETE":
        places.delete(u, place_id)
        return envelope({"ok": True})
    return envelope(places.as_json(places.save(u, _json(), places.get(u, place_id))))


@bp.route("/me/notifications")
def my_notifications():
    rows = Session.scalars(select(Notification).where(Notification.user_id == _user().id)
                           .order_by(Notification.created_at.desc()).limit(100)).all()
    return envelope({"unread": sum(1 for n in rows if not n.read_at),
                     "items": [{"id": n.id, "category": n.category, "title": n.title, "body": n.body,
                                "link": n.link, "read": bool(n.read_at), "created_at": _dt(n.created_at)}
                               for n in rows]})


@bp.route("/me/notifications/read", methods=["POST"])
def my_notifications_read():
    ids = _json().get("ids")
    q = select(Notification).where(Notification.user_id == _user().id, Notification.read_at.is_(None))
    if ids:
        q = q.where(Notification.id.in_([str(i) for i in ids][:200]))
    for n in Session.scalars(q):
        n.read_at = utcnow()
    return envelope({"ok": True})


# ------------------------------------------------------------------ catalogue public
@bp.route("/referentials")
def referentials_api():
    from ..socle import senegal
    territory = {r: {d: [{"name": n, "code": c} for n, c in senegal.communes(d)] for d in senegal.departments(r)}
                 for r in senegal.regions()}
    return envelope({"activities": [{"code": a.code, "label": a.name, "family": a.family}
                                    for a in referentials.activities()],
                     "menu_activities": list(referentials.MENU_ACTIVITIES),
                     "seller_classes": referentials.SELLER_CLASSES, "modes": accounts.MODES,
                     "territory": territory, "cuisines": referentials.CUISINES})


@bp.route("/catalog")
def catalog_feed():
    """Fil des plats, paginé par 20 (?offset=) : filtrage, recherche et tri faits en base. Ordre : établissements
    suivis par le client, package (Privilège, Élite, Supérieur, Extra, Classique), votes. Un plat présent dans
    plusieurs menus n'apparaît qu'une fois (le menu ouvert en priorité). Recherche : plat, ingrédients, cuisine,
    établissement. Réponse : dishes, next_offset (None quand tout est chargé)."""
    try:
        offset = max(0, int(request.args.get("offset") or 0))
    except ValueError:
        offset = 0
    rows, more = catalog.feed_page(quality.followed_ids(g.get("user")), q=request.args.get("q", ""),
                                   cuisine=request.args.get("cuisine", ""), activity=request.args.get("activite", ""),
                                   commune=request.args.get("commune", ""), mode=request.args.get("mode", ""),
                                   offset=offset)
    cards, out = {}, []
    for it, est in rows:
        if est.id not in cards:
            cards[est.id] = est_card(est)
        entry, menu = catalog.best_entry(it, est)
        out.append({**item_public(it, entry, menu), "menu": menu.title if menu else "", "establishment": cards[est.id]})
    return envelope({"dishes": out, "next_offset": offset + len(rows) if more else None,
                     "page_size": catalog.FEED_PAGE})


@bp.route("/dishes/<item_id>")
def dish_detail(item_id):
    """Fiche complète d'un plat publié : toutes ses informations, ses menus du jour et son établissement."""
    it = Session.get(Item, item_id)
    est = Session.get(Establishment, it.establishment_id) if it else None
    if not it or not catalog.is_public(it) or not est or est.status != "published" or est.hidden_by_capacity:
        raise NotFound("Plat introuvable.")
    menus, best = [], None
    for m in catalog.current_menus(est, include_closed=True):
        for e in m.entries:
            if e.item_id == it.id:
                row = item_public(it, e, m)
                menus.append({"title": m.title, "available_from": m.available_from, "available_until": m.available_until,
                              "open_now": catalog.menu_open(m), "entry_id": e.id})
                if best is None or (row["orderable"] and not best["orderable"]):
                    best = {**row, "menu": m.title}
    if best is None:
        best = {**item_public(it), "menu": ""}
    pub = it.public or {}
    return envelope({**best, "establishment": est_card(est), "menus": menus,
                     "unit_label": pub.get("unit_label") or "",
                     "category_label": next((c.name for c in referentials.categories() if c.code == pub.get("category_code")), "")})


@bp.route("/establishments")
def establishments_list():
    rows = accounts.search(request.args.get("q", ""), request.args.get("activite", ""),
                           request.args.get("commune", ""), request.args.get("mode", ""))
    followed = quality.followed_ids(g.get("user"))
    rows = sorted(rows, key=lambda e: e.id not in followed)  # abonnements d'abord, puis l'ordre des packages
    return envelope({"items": [{**est_card(e), "following": e.id in followed} for e in rows]})


@bp.route("/establishments/<slug>")
def establishment_detail(slug):
    est = accounts.by_slug(slug)
    if not est or est.status != "published" or est.hidden_by_capacity:
        raise NotFound("Établissement introuvable.")
    menus = []
    for m in catalog.current_menus(est, include_closed=True):  # tous les menus en ligne, ouverts ou non
        entries = [item_public(e.item, e, m) for e in m.entries if e.item and catalog.is_public(e.item)]
        if entries:
            menus.append({"id": m.id, "title": m.title, "note": m.note, "items": entries,
                          "open_now": catalog.menu_open(m), "available_from": m.available_from,
                          "available_until": m.available_until})
    groups = []
    for section, items in catalog.public_catalog(est):
        groups.append({"section": getattr(section, "name", section) if section else "Nos produits",
                       "items": [item_public(it) for it in items]})
    user = g.get("user")
    return envelope({**est_card(est), "menus": menus, "catalog": groups, "rules": accounts.rules(est),
                     "structure": est.account.name, "specialties": est.specialties,
                     "followers": quality.followers_count(est), "following": quality.is_favorite(user, est),
                     "voted": votes.has_voted(user, est),
                     "qr_url": f"/api/v1/establishments/{est.slug}/qr.svg",
                     "hours": {str(d): accounts.format_hours((est.opening_hours or {}).get(str(d), []))
                               for d in range(7)},
                     "phone": est.phone if est.show_phone else "", "whatsapp": est.whatsapp,
                     "ratings": [{"score": r.score, "comment": r.comment, "created_at": _dt(r.created_at)}
                                 for r in quality.ratings(est, limit=10)]})


@bp.route("/establishments/<slug>/qr.svg")
def establishment_qr(slug):
    """Code QR de l'espace de l'établissement (affiche, table, vitrine)."""
    from flask import Response
    est = accounts.by_slug(slug)
    if not est or est.status != "published":
        raise NotFound("Établissement introuvable.")
    base = (current_app.config.get("FRONTEND_BASE_URL") or current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    resp = Response(accounts.qr_svg(f"{base}/r/{est.slug}?src=qr"), mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    if request.args.get("download"):
        resp.headers["Content-Disposition"] = f'attachment; filename="qr-{est.slug}.svg"'
    return resp


@bp.route("/establishments/<slug>/follow", methods=["POST"])
def establishment_follow(slug):
    """S'abonner / se désabonner de l'établissement (nouveautés, menus du jour)."""
    est = accounts.by_slug(slug)
    if not est or est.status != "published":
        raise NotFound("Établissement introuvable.")
    following = quality.toggle_favorite(_user(), est)
    return envelope({"following": following, "followers": quality.followers_count(est)})


@bp.route("/establishments/<slug>/vote", methods=["POST"])
def establishment_vote(slug):
    """Voter (ou retirer son vote) : la position sur l'échelle de 9 étoiles suit le nombre de votes."""
    est = accounts.by_slug(slug)
    if not est or est.status != "published":
        raise NotFound("Établissement introuvable.")
    voted, count = votes.toggle(_user(), est)
    return envelope({"voted": voted, "votes": count, "stars": votes.stars(count)})


# ------------------------------------------------------------------ panier, paiement, suivi
def _checkout_data():
    """Livraison vers un lieu enregistré du client (« Chez moi »…) : la position vient du lieu, pas du navigateur."""
    data = _json()
    dest = data.get("delivery") if isinstance(data.get("delivery"), dict) else None
    if dest and dest.get("place_id"):
        from ..services import places
        p = places.get(_user(), dest["place_id"])
        data = {**data, "delivery": {**dest, "lat": p.lat, "lng": p.lng, "accuracy": p.accuracy_m,
                                     "landmark": dest.get("landmark") or p.landmark, "place_label": p.label,
                                     "location_consent": True}}
    return data


@bp.route("/checkout/quote", methods=["POST"])
def checkout_quote():
    return envelope(checkout.quote(_checkout_data()))


@bp.route("/checkout", methods=["POST"])
def checkout_place():
    auth_limiter.check(f"order:{client_ip()}")
    chk, raw, url = checkout.place(g.get("user"), _checkout_data(), _idem())
    return envelope({"number": chk.number, "tracking_token": raw, "payment_url": url,
                     "checkout": checkout_json(chk)}, status=201)


@bp.route("/checkouts/<number>")
def checkout_track(number):
    chk = Session.scalar(select(Checkout).where(Checkout.number == number))
    user = g.get("user")
    if not (chk and user and chk.customer_user_id == user.id):
        chk = checkout.by_tracking(number, request.args.get("t"))
    return envelope(checkout_json(chk))


@bp.route("/me/checkouts")
def my_checkouts():
    return envelope({"items": [checkout_json(c) for c in checkout.of_customer(_user())]})


@bp.route("/orders/<number>/cancel", methods=["POST"])
def order_cancel(number):
    order = Session.scalar(select(Order).where(Order.number == number))
    if not order or not order.group_id:
        raise NotFound("Commande introuvable.")
    chk = Session.get(Checkout, order.group_id)
    user = g.get("user")
    if not (user and chk.customer_user_id == user.id):
        checkout.by_tracking(chk.number, _json().get("tracking_token"))
    orders.cancel_by_customer(order, _json().get("reason") or "Annulée par le client", getattr(user, "id", None))
    return envelope(checkout_json(chk))


@bp.route("/orders/<number>/rate", methods=["POST"])
def order_rate(number):
    order = Session.scalar(select(Order).where(Order.number == number))
    user = _user()
    if not order or order.customer_user_id != user.id:
        raise NotFound("Commande introuvable.")
    quality.rate(order, _form())
    return envelope({"ok": True})


@bp.route("/payments/simulate/<tok>", methods=["POST"])
def payment_simulate(tok):
    pay = checkout.simulate(tok, _json().get("outcome") or "success")
    chk = Session.get(Checkout, pay.purpose_id) if pay.purpose == "checkout" else None
    return envelope({"status": pay.status, "purpose": pay.purpose, "checkout": chk.number if chk else ""})


@bp.route("/payments/simulate/<tok>")
def payment_simulate_info(tok):
    from ..models import Payment
    if not current_app.config.get("PAYMENT_PROVIDER", "simulated") == "simulated":
        raise NotFound("Simulation désactivée.")
    pay = Session.scalar(select(Payment).where(Payment.provider_token == tok))
    if not pay:
        raise NotFound("Paiement introuvable.")
    chk = Session.get(Checkout, pay.purpose_id) if pay.purpose == "checkout" else None
    return envelope({"amount": _s(pay.amount), "reference": pay.reference, "status": pay.status,
                     "purpose": pay.purpose, "checkout": chk.number if chk else ""})


@bp.route("/webhooks/paydunya", methods=["POST"])
def paydunya_ipn():
    pay = checkout.paydunya_ipn(request.form)
    return envelope({"status": pay.status})


# ------------------------------------------------------------------ espace pro : structure, établissements
def _own_media(e):
    """Pour le vendeur : son logo et sa couverture même pas encore validés (liens signés), sinon ceux de la structure."""
    acc = e.account
    return {"logo_url": _private(e.logo_key) if e.logo_key else _media(acc.logo_key if acc else ""),
            "cover_url": _private(e.cover_key) if e.cover_key else _media(acc.cover_key if acc else "")}


def _activity_label(code):
    return next((a.name for a in referentials.activities() if a.code == code), code)


@bp.route("/pro")
def pro_home():
    u = _user()
    owned = accounts.accounts_of(u)
    return envelope({"structures": [structure_json(a) for a in owned],
                     "workplaces": [{**est_card(e), **_own_media(e), "state": e.status, "validation_status": e.validation_status,
                                     "type_label": ", ".join(_activity_label(c) for c in (e.activity_codes or [])),
                                     "structure_name": e.account.name if e.account else "",
                                     "owner": access.is_owner(u, e), "permissions": sorted(access.permissions(u, e)),
                                     "counts": orders.counts(e) if access.can(u, e, "orders.view") else {}}
                                    for e in access.my_establishments(u)],
                     "pending_staff": len(staff.pending_approvals(u)) if owned else 0})


def _structure(acc_id):
    return accounts.get_account(_user(), acc_id)


@bp.route("/pro/structures", methods=["POST"])
def structure_create():
    return envelope(structure_json(accounts.become_seller(_user(), _json())), status=201)


def plan_json(p):
    return {"code": p.code, "name": p.name, "price": _s(p.price), "duration_days": p.duration_days,
            "rank": p.position, "max_daily_menus": p.max_daily_menus, "max_menus": p.max_menus,
            "max_menu_entries": p.max_menu_entries, "max_items": p.max_items,
            "max_establishments": p.max_establishments, "max_staff": p.max_staff, "max_followers": p.max_followers}


@bp.route("/plans")
def plans_list():
    return envelope({"items": [plan_json(p) for p in referentials.plans()]})


def sub_json(sub):
    return {"id": sub.id, "plan_code": sub.plan_code, "price": _s(sub.price), "status": sub.status,
            "start_at": _dt(sub.start_at), "end_at": _dt(sub.end_at), "granted": bool(sub.granted_by_id),
            "note": sub.note if sub.granted_by_id else ""}


@bp.route("/pro/establishments/<est_id>/plan")
def establishment_plan(est_id):
    """Package de l'établissement : actuel, capacités utilisées, offres et historique (le caché n'est jamais
    proposé ; il n'apparaît que s'il est accordé)."""
    est = _est_for(est_id)
    sub = accounts.active_subscription(est)
    current = accounts.effective_plan(est)
    return envelope({"current": plan_json(current), "ends_at": _dt(sub.end_at) if sub else None,
                     "granted": bool(sub and sub.granted_by_id), "usage": accounts.usage(est),
                     "plans": [plan_json(p) for p in referentials.plans()],
                     "history": [sub_json(x) for x in accounts.subscriptions(est)],
                     "can_subscribe": access.is_owner(_user(), est)})


@bp.route("/pro/establishments/<est_id>/subscribe", methods=["POST"])
def establishment_subscribe(est_id):
    est = _est_for(est_id)
    sub, pay = accounts.request_subscription(_user(), est, _json().get("plan_code"))
    return envelope({"subscription": sub.id, "payment_url": pay.checkout_url, "amount": _s(pay.amount)}, status=201)


@bp.route("/pro/structures/<acc_id>", methods=["PATCH"])
def structure_update(acc_id):
    return envelope(structure_json(accounts.update_structure(_user(), _structure(acc_id), _json())))


@bp.route("/pro/structures/<acc_id>/<kind>", methods=["POST"])
def structure_image(acc_id, kind):
    """Logo ou photo de couverture de la structure."""
    if kind not in ("logo", "cover"):
        raise NotFound("Introuvable.")
    acc = _structure(acc_id)
    key = storage.save_upload(request.files.get("file"), f"structures/{acc.id}")
    if not key:
        raise DomainError("Choisissez une image.")
    return envelope(structure_json(accounts.update_structure(_user(), acc, {f"{kind}_key": key})))


@bp.route("/pro/establishments", methods=["POST"])
def establishment_create():
    data = _json()
    acc = _structure(data.get("account_id"))
    est = accounts.create_establishment(_user(), acc, _form())
    return envelope(est_pro(est), status=201)


@bp.route("/pro/establishments/<est_id>")
def establishment_get(est_id):
    return envelope(est_pro(_est_for(est_id)))


@bp.route("/pro/establishments/<est_id>", methods=["PATCH", "POST"])
def establishment_update(est_id):
    est = _est_for(est_id, "establishment.manage")
    accounts.update_establishment(_user(), est, _form(), request.files if request.files else None)
    return envelope(est_pro(est))


@bp.route("/pro/establishments/<est_id>/location", methods=["POST"])
def establishment_location(est_id):
    est = _est_for(est_id, "establishment.manage")
    accounts.set_location(est, _form())
    accounts.maybe_publish(est)
    return envelope(est_pro(est))


@bp.route("/pro/establishments/<est_id>/hours", methods=["POST"])
def establishment_hours(est_id):
    est = _est_for(est_id, "establishment.manage")
    accounts.update_hours(_user(), est, _form())
    return envelope(est_pro(est))


@bp.route("/pro/establishments/<est_id>/modes", methods=["POST"])
def establishment_modes(est_id):
    est = _est_for(est_id, "establishment.manage")
    accounts.update_modes(_user(), est, _form())
    return envelope(est_pro(est))


@bp.route("/pro/establishments/<est_id>/publish", methods=["POST"])
def establishment_publish(est_id):
    est = _est_for(est_id, "establishment.manage")
    accounts.publish(_user(), est, bool(_json().get("publish", True)))
    return envelope(est_pro(est))


# ------------------------------------------------------------------ personnel
@bp.route("/pro/team")
def team_list():
    u = _user()
    return envelope({"members": staff.team(u),
                     "establishments": [{"id": e.id, "name": e.name,
                                         "workstations": [{"id": w.id, "code": w.code, "name": w.name}
                                                          for w in staff.workstations(e, True)]}
                                        for e in access.my_establishments(u) if access.can(u, e, "staff.manage")]})


@bp.route("/pro/team", methods=["POST"])
def team_invite():
    data = _json()
    est = _est_for(data.get("establishment_id"), "staff.manage")
    staff.ensure_standard_posts(est)
    ws = data.get("workstation_ids") or []
    if data.get("role") and not ws:
        ws = [w.id for w in staff.workstations(est, True) if w.code == data["role"]]
    base = current_app.config.get("FRONTEND_BASE_URL") or current_app.config.get("PUBLIC_BASE_URL") or ""
    delivery = {}
    member = staff.invite(_user(), est, data.get("email"), ws, base, delivery=delivery)
    return envelope({"id": member.id, "status": member.status, "email_sent": delivery.get("sent", True),
                     "email_reason": delivery.get("reason", ""), "new_account": delivery.get("new_account", False)},
                    status=201)


def _member_est(member_id):
    from ..models import StaffMember
    m = Session.get(StaffMember, member_id or "")
    if not m:
        raise NotFound("Membre introuvable.")
    return Session.get(Establishment, m.establishment_id)


@bp.route("/pro/team/<member_id>/approve", methods=["POST"])
def team_approve(member_id):
    est = _member_est(member_id)
    m = staff.approve(_user(), est, member_id, bool(_json().get("approved", True)), _json().get("note") or "")
    return envelope({"id": m.id, "status": m.status})


@bp.route("/pro/team/<member_id>/status", methods=["POST"])
def team_status(member_id):
    est = _member_est(member_id)
    m = staff.set_member_status(_user(), est, member_id, _json().get("status"))
    return envelope({"id": m.id, "status": m.status})


@bp.route("/pro/team/<member_id>/posts", methods=["POST"])
def team_posts(member_id):
    est = _member_est(member_id)
    m = staff.set_posts(_user(), est, member_id, _json().get("workstation_ids") or [])
    return envelope({"id": m.id, "posts": [p.workstation.name for p in m.posts]})


# ------------------------------------------------------------------ catalogue et menus du jour
@bp.route("/pro/establishments/<est_id>/items")
def items_list(est_id):
    est = _est_for(est_id)
    return envelope({"items": [item_pro(i) for i in catalog.items(est)],
                     "units": catalog.SALE_UNITS, "kinds": referentials.KINDS, "cuisines": referentials.CUISINES,
                     "activities": [{"code": a.code, "label": a.name} for a in referentials.activities()],
                     "categories": [{"code": c.code, "label": c.name, "kind": c.kind}
                                    for c in referentials.categories()]})


@bp.route("/pro/establishments/<est_id>/items", methods=["POST"])
@bp.route("/pro/establishments/<est_id>/items/<item_id>", methods=["PATCH", "POST"])
def item_save(est_id, item_id=None):
    est = _est_for(est_id, "catalog.manage")
    if item_id:
        catalog.get_item(est, item_id)
    item = catalog.save_item(_user(), est, _form(), request.files if request.files else None, item_id)
    return envelope(item_pro(item), status=200 if item_id else 201)


@bp.route("/pro/establishments/<est_id>/items/<item_id>", methods=["DELETE"])
def item_delete(est_id, item_id):
    est = _est_for(est_id, "catalog.manage")
    catalog.delete_item(_user(), est, catalog.get_item(est, item_id))
    return envelope({"deleted": item_id})


@bp.route("/pro/establishments/<est_id>/items/<item_id>/availability", methods=["POST"])
def item_availability(est_id, item_id):
    est = _est_for(est_id)
    item = catalog.get_item(est, item_id)
    catalog.set_availability(_user(), est, item, _json().get("availability"), _json().get("quantity"))
    return envelope(item_pro(item))


@bp.route("/pro/establishments/<est_id>/items/<item_id>/resubmit", methods=["POST"])
def item_resubmit(est_id, item_id):
    est = _est_for(est_id, "catalog.manage")
    item = catalog.get_item(est, item_id)
    validation.resubmit(_user(), est, item)
    return envelope(item_pro(item))


def menu_json(m):
    return {"id": m.id, "title": m.title, "note": m.note, "status": m.status, "start_date": _s(m.start_date),
            "end_date": _s(m.end_date), "available_from": _s(m.available_from), "available_until": _s(m.available_until),
            "open_now": catalog.menu_open(m),
            "entries": [{"id": e.id, "item_id": e.item_id, "name": e.item.name if e.item else "", "price": _s(e.price),
                         "quantity_limit": _s(e.quantity_limit), "sold": _s(e.sold), "sold_out": e.sold_out}
                        for e in m.entries]}


@bp.route("/pro/establishments/<est_id>/menus")
def menus_list(est_id):
    est = _est_for(est_id)
    return envelope({"items": [menu_json(m) for m in catalog.menus(est, include_archived=False)]})


@bp.route("/pro/establishments/<est_id>/menus", methods=["POST"])
@bp.route("/pro/establishments/<est_id>/menus/<menu_id>", methods=["PATCH"])
def menu_save(est_id, menu_id=None):
    est = _est_for(est_id, "catalog.manage")
    if menu_id:
        catalog.get_menu(est, menu_id)
    m = catalog.save_menu(_user(), est, _form(), menu_id)
    return envelope(menu_json(m), status=200 if menu_id else 201)


@bp.route("/pro/establishments/<est_id>/menus/<menu_id>/entries", methods=["PUT"])
def menu_entries(est_id, menu_id):
    est = _est_for(est_id, "catalog.manage")
    menu = catalog.get_menu(est, menu_id)
    md = MultiDict()
    for e in _json().get("entries") or []:
        md.add("item_id", str(e.get("item_id")))
        if e.get("price") not in (None, ""):
            md.add(f"price_{e['item_id']}", str(e["price"]))
        if e.get("quantity_limit") not in (None, ""):
            md.add(f"limit_{e['item_id']}", str(e["quantity_limit"]))
    catalog.save_entries(_user(), est, menu, md)
    Session.flush()
    Session.refresh(menu)
    return envelope(menu_json(menu))


@bp.route("/pro/establishments/<est_id>/menus/<menu_id>/<action>", methods=["POST"])
def menu_action(est_id, menu_id, action):
    est = _est_for(est_id)
    menu = catalog.get_menu(est, menu_id)
    if action == "sold_out":
        catalog.set_entry_sold_out(_user(), est, _json().get("entry_id"), bool(_json().get("value", True)))
    elif action in ("publish", "unpublish", "archive"):
        catalog.publish_menu(_user(), est, menu, action)
    else:
        raise NotFound("Action inconnue.")
    return envelope(menu_json(menu))


# ------------------------------------------------------------------ postes : caisse, cuisine, service, retrait
BOARDS = {"caisse": ("orders.check", ("received", "availability_check", "awaiting_customer_confirmation")),
          "cuisine": ("kitchen.prepare", ("confirmed", "in_preparation")),
          "service": ("service.serve", ("awaiting_service",)),
          "retrait": ("pickup.handoff", ("ready_for_pickup",)),
          "livraison": ("transit.supervise", ("handoff_to_transit", "delivering", "incident"))}


@bp.route("/pro/establishments/<est_id>/orders")
def board(est_id):
    name = request.args.get("board") or "toutes"
    if name in BOARDS:
        perm, statuses = BOARDS[name]
        est = _est_for(est_id, perm)
        rows = orders.queue(est, statuses)
    else:
        est = _est_for(est_id, "orders.view")
        rows = orders.search(est, request.args.get("status") or None, request.args.get("q", ""))
    return envelope({"items": [order_json(o, staff_view=True) for o in rows], "counts": orders.counts(est)})


ACTIONS = {
    "start_check": lambda u, e, o, d: orders.start_check(u, e, o),
    "confirm": lambda u, e, o, d: orders.confirm(u, e, o),
    "reject": lambda u, e, o, d: orders.reject(u, e, o, d.get("reason")),
    "start_preparation": lambda u, e, o, d: orders.start_preparation(u, e, o),
    "toggle_line": lambda u, e, o, d: orders.toggle_line(u, e, o, d.get("line_id")),
    "complete_preparation": lambda u, e, o, d: orders.complete_preparation(u, e, o),
    "serve": lambda u, e, o, d: orders.serve(u, e, o),
    "hand_pickup": lambda u, e, o, d: orders.hand_pickup(u, e, o),
    "transit_handoff": lambda u, e, o, d: orders.record_transit_handoff(u, e, o, d.get("note")),
    "cancel": lambda u, e, o, d: orders.cancel_by_staff(u, e, o, d.get("reason")),
    "incident": lambda u, e, o, d: orders.declare_incident(u, e, o, d.get("reason")),
}


@bp.route("/pro/establishments/<est_id>/orders/<order_id>/<action>", methods=["POST"])
def order_action(est_id, order_id, action):
    est = _est_for(est_id)
    fn = ACTIONS.get(action)
    if fn is None:
        raise NotFound("Action inconnue.")
    fn(_user(), est, order_id, _json())
    Session.flush()
    order = Session.get(Order, order_id)
    return envelope(order_json(order, staff_view=True))


# ------------------------------------------------------------------ comptabilité, achats, dépenses
@bp.route("/pro/establishments/<est_id>/accounting")
def accounting(est_id):
    est = _est_for(est_id, "reports.view")
    filters = accounting_client.establishment_filters(_user(), est)
    params = {"start": request.args.get("start"), "end": request.args.get("end"), **filters}
    data = accounting_client.call("dashboard", params, _user())
    journal = accounting_client.call("journal", {"limit": 50, **filters}, _user())
    return envelope({"dashboard": data, "journal": journal,
                     "payouts": [{"reference": p.reference, "amount": _s(p.amount), "gross": _s(p.gross),
                                  "commission": _s(p.commission), "status": p.status, "method": p.method,
                                  "created_at": _dt(p.created_at), "paid_at": _dt(p.paid_at)}
                                 for p in settlement.for_establishment(est, 50)],
                     "balance": _s(settlement.balance(est))})


def purchase_json(p):
    return {"id": p.id, "number": p.number, "status": p.status, "total": _s(p.total), "paid": p.paid,
            "method": p.method, "supplier": p.supplier.name if p.supplier else "", "note": p.note,
            "supplier_reference": p.supplier_reference, "lines": p.lines, "created_at": _dt(p.created_at),
            "invoice_url": _private(p.invoice_key)}


@bp.route("/pro/establishments/<est_id>/purchases")
def purchases_list(est_id):
    est = _est_for(est_id, "purchases.manage")
    return envelope({"items": [purchase_json(p) for p in inventory.purchases(est)],
                     "expenses": [{"id": x.id, "label": x.label, "amount": _s(x.amount), "category": x.category,
                                   "method": x.method, "created_at": _dt(x.created_at)}
                                  for x in inventory.expenses(est)],
                     "suppliers": [{"id": s.id, "name": s.name, "phone": s.phone, "active": s.active}
                                   for s in inventory.suppliers(est, True)],
                     "ingredients": [{"id": i.id, "name": i.name, "unit": i.unit} for i in inventory.ingredients(est)],
                     "units": inventory.UNIT_LABELS, "purchase_units": inventory.PURCHASE_UNITS,
                     "pay_methods": inventory.PAY_METHODS, "expense_categories": inventory.EXPENSE_CATEGORIES})


@bp.route("/pro/establishments/<est_id>/purchases", methods=["POST"])
def purchase_new(est_id):
    est = _est_for(est_id, "purchases.manage")
    return envelope(purchase_json(inventory.new_invoice(_user(), est)), status=201)


PURCHASE_ACTIONS = {
    "supplier": lambda u, e, p, f: inventory.invoice_supplier(u, e, p, f),
    "details": lambda u, e, p, f: inventory.invoice_details(u, e, p, f),
    "line": lambda u, e, p, f: inventory.invoice_add_line(u, e, p, f),
    "remove_line": lambda u, e, p, f: inventory.invoice_remove_line(u, e, p, f.get("index", -1)),
    "invoice": lambda u, e, p, f: inventory.attach_invoice(u, e, p, request.files.get("file")),
    "receive": lambda u, e, p, f: inventory.receive_purchase(u, e, p, f.get("paid") in ("1", "true"), f.get("method")),
    "pay": lambda u, e, p, f: inventory.pay_purchase(u, e, p, f.get("method")),
    "cancel": lambda u, e, p, f: inventory.cancel_purchase(u, e, p),
}


@bp.route("/pro/establishments/<est_id>/purchases/<purchase_id>/<action>", methods=["POST"])
def purchase_action(est_id, purchase_id, action):
    est = _est_for(est_id, "purchases.manage")
    fn = PURCHASE_ACTIONS.get(action)
    if fn is None:
        raise NotFound("Action inconnue.")
    p = inventory._purchase(est, purchase_id)
    fn(_user(), est, p.id, _form())
    Session.flush()
    return envelope(purchase_json(inventory._purchase(est, purchase_id)))


@bp.route("/pro/establishments/<est_id>/expenses", methods=["POST"])
def expense_new(est_id):
    est = _est_for(est_id)
    inventory.record_expense(_user(), est, _form())
    return envelope({"ok": True}, status=201)


@bp.route("/pro/establishments/<est_id>/suppliers", methods=["POST"])
def supplier_save(est_id):
    est = _est_for(est_id)
    s = inventory.save_supplier(_user(), est, _form(), _json().get("id") or None)
    return envelope({"id": s.id, "name": s.name}, status=201)


# ------------------------------------------------------------------ administrateur système (« dashwood »)
@bp.route("/admin/to-decide")
def admin_to_decide():
    u = _user()
    if not access.can_moderate(u):
        raise Forbidden("Réservé à l'administrateur système.")
    rows = reviews.to_decide()
    return envelope({"reviews": [{"entity_type": r.entity_type, "entity_id": r.entity_id, "review": r.review,
                                  "result": r.result, "updated_at": _dt(r.updated_at)} for r in rows],
                     "items": [{"job_id": j.id, "item_id": j.item_id, "name": Session.get(Item, j.item_id).name,
                                "establishment_id": j.establishment_id, "version": j.item_version,
                                "reasons": j.reasons, "checks": j.checks} for j in validation.review_queue()]})


def _system_admin():
    u = _user()
    if not getattr(u, "is_system", False):
        raise Forbidden("Réservé à l'administrateur système.")
    return u


@bp.route("/admin/establishments")
def admin_establishments():
    """Établissements et leur package (pour accorder ou retirer un package, dont le caché)."""
    _system_admin()
    q = (request.args.get("q") or "").strip().lower()[:60]
    stmt = select(Establishment).order_by(Establishment.name).limit(200)
    if q:
        stmt = stmt.where(func.lower(Establishment.name).like(f"%{q}%"))
    rows = Session.scalars(stmt).all()
    out = []
    for e in rows:
        sub = accounts.active_subscription(e)
        out.append({"id": e.id, "name": e.name, "structure": e.account.name if e.account else "", "state": e.status,
                    "plan": plan_json(accounts.effective_plan(e)), "ends_at": _dt(sub.end_at) if sub else None,
                    "granted": bool(sub and sub.granted_by_id), "votes": e.vote_count, "stars": votes.stars(e.vote_count)})
    return envelope({"items": out, "plans": [plan_json(p) | {"hidden": p.hidden}
                                             for p in referentials.plans(include_hidden=True)]})


@bp.route("/admin/establishments/<est_id>/grant", methods=["POST"])
def admin_grant(est_id):
    u = _system_admin()
    est = Session.get(Establishment, est_id) or abort(404)
    d = _json()
    sub = accounts.grant_plan(u, est, d.get("plan_code"), d.get("days") or 365, d.get("note") or "")
    return envelope(sub_json(sub), status=201)


@bp.route("/admin/establishments/<est_id>/grant", methods=["DELETE"])
def admin_revoke(est_id):
    u = _system_admin()
    est = Session.get(Establishment, est_id) or abort(404)
    accounts.revoke_grant(u, est, _json().get("note") or "")
    return envelope({"plan": plan_json(accounts.effective_plan(est))})


@bp.route("/admin/decide", methods=["POST"])
def admin_decide():
    d = _json()
    u = _user()
    if d.get("entity_type") == "item":
        validation.human_review(u, d.get("job_id"), "accept" if d.get("status") == "accepted" else "reject",
                                d.get("note") or "")
    else:
        reviews.decide(u, d.get("entity_type"), d.get("entity_id"), d.get("status"), d.get("note") or "")
    return envelope({"ok": True})


__all__ = ["BusinessAccount", "payments"]
