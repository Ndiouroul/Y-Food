"""Parcours client : découverte, fiche établissement, panier, commande, suivi, avis, favoris, QR, médias."""
from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, send_file, session, url_for
from sqlalchemy import select

from ..db import Session
from ..models import DailyMenuEntry, Establishment, Item
from ..services import access, accounts, catalog, orders, payments, quality, referentials, storage, transit
from ..services.stats import bump
from ..utils import DomainError, NotFound, new_id
from .helpers import auth_limiter, base_url, client_ip, login_required

bp = Blueprint("public", __name__)
MAX_CART_LINES = 40


def _est(slug):
    est = accounts.by_slug(slug)
    viewer = g.get("user")
    if not est or ((est.status != "published" or est.hidden_by_capacity) and not (viewer and access.permissions(viewer, est))):
        abort(404)
    return est


# ------------------------------------------------------------------ découverte
@bp.route("/")
def home():
    q, activity = request.args.get("q", ""), request.args.get("activite", "")
    commune, mode = request.args.get("commune", ""), request.args.get("mode", "")
    results = accounts.search(q, activity, commune, mode)
    statuses = {e.id: accounts.public_status(e) for e in results}
    return render_template("public/home.html", results=results, statuses=statuses, q=q, activity=activity,
                           commune=commune, mode=mode, activities=referentials.activities(),
                           searching=bool(q or activity or commune or mode), modes=accounts.MODES,
                           body_class="landing")


@bp.route("/e/<slug>")
def establishment(slug):
    est = _est(slug)
    if request.args.get("src") == "qr":
        bump(est.id, "qr_scan")
    bump(est.id, "page_view")
    menus = []
    for m in catalog.current_menus(est):
        entries = [(e, Session.get(Item, e.item_id)) for e in Session.scalars(
            select(DailyMenuEntry).where(DailyMenuEntry.menu_id == m.id).order_by(DailyMenuEntry.position))]
        entries = [(e, it) for e, it in entries if it and catalog.is_public(it)]
        if entries:
            menus.append((m, entries))
    status = accounts.public_status(est)
    can_order, why = accounts.can_order(est)
    return render_template("public/establishment.html", est=est, status=status, can_order=can_order, why=why,
                           menus=menus, catalog_groups=catalog.public_catalog(est), rules=accounts.rules(est),
                           ratings=quality.ratings(est, limit=10), cart=_cart(est),
                           favorite=quality.is_favorite(g.get("user"), est), hours=accounts.format_hours,
                           days=accounts.DAYS, orderable=catalog.orderable, remaining=catalog.remaining,
                           unit_price=catalog.unit_price)


@bp.route("/e/<slug>/article/<item_id>")
def item(slug, item_id):
    est = _est(slug)
    it = Session.get(Item, item_id)
    if not it or it.establishment_id != est.id or not catalog.is_public(it):
        abort(404)
    entry = Session.get(DailyMenuEntry, request.args.get("menu") or "")
    if entry and entry.item_id != it.id:
        entry = None
    bump(est.id, "item_view")
    ok, why = catalog.orderable(it, entry)
    return render_template("public/item.html", est=est, item=it, entry=entry, options=catalog.public_options(it),
                           ok=ok, why=why, left=catalog.remaining(it, entry),
                           price=catalog.unit_price(it, entry), category=referentials.category(it.public.get("category_code")),
                           allergens=catalog.ALLERGENS, can_order=accounts.can_order(est)[0])


@bp.route("/e/<slug>/qr.svg")
def qr(slug):
    est = _est(slug)
    url = f"{base_url()}{url_for('public.establishment', slug=est.slug)}?src=qr"
    resp = Response(accounts.qr_svg(url), mimetype="image/svg+xml")
    if request.args.get("dl"):
        resp.headers["Content-Disposition"] = f'attachment; filename="qr-{est.slug}.svg"'
    return resp


# ------------------------------------------------------------------ panier (session signée, revalidé au chiffrage)
def _cart(est):
    return list((session.get("cart") or {}).get(est.id, []))


def _save_cart(est, lines):
    cart = dict(session.get("cart") or {})
    if lines:
        cart[est.id] = lines[:MAX_CART_LINES]
    else:
        cart.pop(est.id, None)
    session["cart"] = dict(list(cart.items())[-3:])  # trois paniers au plus (taille du cookie)


@bp.route("/e/<slug>/panier", methods=["GET", "POST"])
def cart(slug):
    est = _est(slug)
    lines = _cart(est)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            it = Session.get(Item, request.form.get("item_id") or "")
            if not it or it.establishment_id != est.id:
                abort(404)
            line = {"item_id": it.id, "entry_id": request.form.get("entry_id") or None,
                    "quantity": (request.form.get("quantity") or "1")[:10],
                    "options": [o for o in request.form.getlist("options") if o][:20],
                    "notes": (request.form.get("notes") or "")[:255]}
            orders.price_line(est, line)  # contrôle immédiat (disponibilité, options, quantité)
            if len(lines) >= MAX_CART_LINES:
                raise DomainError("Panier plein.")
            lines.append(line)
            flash("Ajouté au panier.", "success")
        elif action == "update":
            try:
                i = int(request.form.get("index", -1))
                lines[i]["quantity"] = (request.form.get("quantity") or "1")[:10]
                orders.price_line(est, lines[i])
            except (ValueError, IndexError):
                abort(400)
        elif action == "remove":
            try:
                lines.pop(int(request.form.get("index", -1)))
            except (ValueError, IndexError):
                abort(400)
        elif action == "clear":
            lines = []
        _save_cart(est, lines)
        return redirect(request.form.get("back") == "page" and url_for("public.establishment", slug=est.slug)
                        or url_for("public.cart", slug=est.slug))
    priced, problems = None, []
    if lines:
        valid = []
        for l in lines:
            try:
                orders.price_line(est, l)
                valid.append(l)
            except DomainError as exc:
                problems.append(str(exc))
        if len(valid) != len(lines):
            _save_cart(est, valid)
            lines = valid
        if lines:
            priced = orders.price_cart(est, lines)
    return render_template("public/cart.html", est=est, priced=priced, problems=problems,
                           can_order=accounts.can_order(est))


@bp.route("/e/<slug>/commander", methods=["GET", "POST"])
def checkout(slug):
    est = _est(slug)
    lines = _cart(est)
    if not lines:
        flash("Votre panier est vide.", "info")
        return redirect(url_for("public.establishment", slug=est.slug))
    rules = accounts.rules(est)
    form, quote = request.form, None
    if request.method == "POST":
        auth_limiter.check(f"order:{client_ip()}")
        mode = form.get("mode")
        delivery = None
        if mode == "delivery":
            delivery = {k: form.get(k) for k in ("address", "region", "department", "commune_code", "recipient_name",
                                                 "recipient_phone", "instructions", "lat", "lng", "landmark")}
        if form.get("step") == "estimate" and mode == "delivery":
            dest = transit.check_destination(est, delivery)
            priced = orders.price_cart(est, lines, mode, dest)
            return render_template("public/checkout.html", est=est, rules=rules, priced=priced, form=form,
                                   quote=priced["quote"], idem=form.get("idem") or new_id("ck_"),
                                   modes=accounts.MODES, transit_ok=transit.configured(),
                                   pay_for_mode=orders.PAYMENT_FOR_MODE)
        data = {"mode": mode, "payment_mode": form.get("payment_mode"), "method": form.get("method"),
                "customer_name": form.get("customer_name"), "customer_phone": form.get("customer_phone"),
                "customer_email": form.get("customer_email"), "table_label": form.get("table_label"),
                "notes": form.get("notes"), "delivery": delivery, "quoted_fee": form.get("quoted_fee"),
                "lines": lines}
        order, raw_token, created = orders.create(est, g.get("user"), data, (form.get("idem") or "")[:80])
        if created:
            _save_cart(est, [])
            tracked = dict(session.get("orders") or {})
            tracked[order.number] = raw_token
            session["orders"] = dict(list(tracked.items())[-10:])
        return redirect(url_for("public.track", number=order.number, t=raw_token or None))
    priced = orders.price_cart(est, lines)
    return render_template("public/checkout.html", est=est, rules=rules, priced=priced, form={}, quote=quote,
                           idem=new_id("ck_"), modes=accounts.MODES, transit_ok=transit.configured(),
                           pay_for_mode=orders.PAYMENT_FOR_MODE)


# ------------------------------------------------------------------ suivi de commande
def _tracked(number):
    raw = request.args.get("t") or request.form.get("t") or (session.get("orders") or {}).get(number)
    try:
        order = orders.by_tracking(number, raw, g.get("user"))
    except NotFound:
        abort(404)
    if raw and number not in (session.get("orders") or {}):
        tracked = dict(session.get("orders") or {})
        tracked[number] = raw
        session["orders"] = dict(list(tracked.items())[-10:])
    return order


@bp.route("/commande/<number>")
def track(number):
    order = _tracked(number)
    return render_template("public/track.html", order=order, est=order.establishment, labels=orders.LABELS,
                           events=orders.events(order), proposal=orders.pending_proposal(order),
                           mission=transit.mission_of(order), mission_labels=transit.STATUS_LABELS,
                           pending_payment=payments.pending_for_order(order), rating=quality.rating_of(order),
                           methods=payments.METHODS)


@bp.route("/commande/<number>/proposition", methods=["POST"])
def respond_proposal(number):
    order = _tracked(number)
    orders.respond(order, request.form.get("decision") == "accept", getattr(g.get("user"), "id", None))
    flash("Réponse enregistrée.", "success")
    return redirect(url_for("public.track", number=number))


@bp.route("/commande/<number>/annuler", methods=["POST"])
def cancel(number):
    order = _tracked(number)
    orders.cancel_by_customer(order, request.form.get("reason"), getattr(g.get("user"), "id", None))
    flash("Commande annulée.", "success")
    return redirect(url_for("public.track", number=number))


@bp.route("/commande/<number>/payer", methods=["POST"])
def pay(number):
    order = _tracked(number)
    if order.status in ("cancelled", "rejected") or order.payment_status == "paid":
        raise DomainError("Commande close ou déjà réglée.")
    payments.cancel_pending_for_order(order)
    payments.create_order_payment(order, request.form.get("method"))
    flash("Paiement initialisé : suivez les instructions ci-dessous.", "info")
    return redirect(url_for("public.track", number=number))


@bp.route("/commande/<number>/avis", methods=["POST"])
def rate(number):
    order = _tracked(number)
    quality.rate(order, request.form)
    flash("Merci pour votre avis !", "success")
    return redirect(url_for("public.track", number=number))


@bp.route("/mes-commandes")
@login_required
def my_orders():
    return render_template("public/my_orders.html", orders=orders.customer_orders(g.user), labels=orders.LABELS,
                           favorites=quality.favorites(g.user))


@bp.route("/e/<slug>/favori", methods=["POST"])
@login_required
def favorite(slug):
    est = _est(slug)
    added = quality.toggle_favorite(g.user, est)
    flash("Ajouté aux favoris." if added else "Retiré des favoris.", "success")
    return redirect(url_for("public.establishment", slug=est.slug))


# ------------------------------------------------------------------ médias
@bp.route("/media/<path:key>")
def media(key):
    """Images publiques validées ; factures et brouillons réservés aux personnes habilitées."""
    parts = key.split("/")
    if ".." in key or len(parts) != 3:
        abort(404)
    folder, est_id, _name = parts
    user = g.get("user")
    if folder in ("avatars", "structures"):
        from ..models import BusinessAccount, User
        owner = Session.get(User, est_id) if folder == "avatars" else Session.get(BusinessAccount, est_id)
        keys = (owner.avatar_key,) if folder == "avatars" and owner else (
            (owner.logo_key, owner.cover_key) if owner else ())
        if not owner or key not in keys:  # logo et couverture de la structure
            abort(404)
        return _send(key, "public, max-age=86400")
    est = Session.get(Establishment, est_id)
    if not est:
        abort(404)
    staff = bool(user and access.permissions(user, est))
    if folder == "establishments":
        allowed = key in (est.logo_key, est.cover_key) and (est.status == "published" or staff)
    elif folder == "items":
        allowed = staff or access.can_moderate(user) if user else False
        if not allowed:
            allowed = any(key in (it.public or {}).get("images", []) for it in
                          Session.scalars(select(Item).where(Item.establishment_id == est.id, Item.validated_version > 0)))
    elif folder == "invoices":
        allowed = bool(user and access.can(user, est, "purchases.manage"))
    else:
        allowed = False
    if not allowed:
        abort(404)
    return _send(key, "public, max-age=86400" if folder != "invoices" else "private, no-store")


def _send(key, cache):
    try:
        stream, mimetype = storage.open_stream(key)
    except (DomainError, FileNotFoundError):
        abort(404)
    if stream is None:
        abort(404)
    resp = send_file(stream, mimetype=mimetype)
    resp.headers["Cache-Control"] = cache
    return resp


@bp.route("/media/t/<path:key>")
def media_signed(key):
    """Accès temporaire et limité à UN fichier pour le serveur GPU (readme_cons §11.5) : lien signé, expirant."""
    from ..socle import medialink
    if ".." in key or not medialink.check(current_app.config["SECRET_KEY"], key, request.args.get("exp"),
                                          request.args.get("sig")):
        abort(404)
    try:
        stream, mimetype = storage.open_stream(key)
    except (DomainError, FileNotFoundError):
        abort(404)
    if stream is None:
        abort(404)
    resp = send_file(stream, mimetype=mimetype)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@bp.route("/sante")
def health():
    Session.execute(select(1))
    return {"status": "ok"}


__all__ = ["payments"]
