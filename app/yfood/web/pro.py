"""Espace professionnel /pro : comptes, établissements, postes de travail (caisse, cuisine, service, retrait,
livraisons), catalogue, menus, équipe, stocks, achats, approvisionnement, comptabilité, statistiques, appareils.

Chaque route charge l'établissement via ``access.establishment_for`` (404 sans accès) et chaque action est
re-vérifiée par la permission du poste dans le service métier.
"""
from datetime import timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import Session
from ..models import DailyMenuEntry, Item, Order, Payment
from ..services import settings as app_settings
from ..services import (access, accounting_client, accounts, catalog, inventory, local, orders, payments,
                        quality, referentials, staff, stats, supply, transit, validation)
from ..utils import DomainError, NotFound, new_id
from .helpers import base_url, login_required, operational_required

bp = Blueprint("pro", __name__, url_prefix="/pro")


@bp.before_request
def _auth():
    if not g.get("user"):
        flash("Connectez-vous pour accéder à l'espace professionnel.", "info")
        return redirect(url_for("auth.login", next=request.full_path))
    if g.user.state != "active":
        return redirect(url_for("auth.profile"))
    return None


def _est(est_id, *perms):
    est = access.establishment_for(g.user, est_id, *perms)
    g.est = est
    g.perms = access.permissions(g.user, est)
    return est


def _back(endpoint, est, **kw):
    return redirect(url_for(endpoint, est_id=est.id, **kw))


def render(template, est=None, **ctx):
    return render_template(template, est=est, perms=getattr(g, "perms", set()), labels=orders.LABELS, **ctx)


# ============================================================ comptes et établissements
@bp.route("/", methods=["GET", "POST"])
@login_required
def home():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "account":
            acc = accounts.add_account(g.user, request.form)
            flash(f"Compte « {acc.name} » créé : qualification alimentaire en cours.", "success")
        elif action == "establishment":
            acc = accounts.get_account(g.user, request.form.get("account_id"))
            est = accounts.create_establishment(g.user, acc, request.form)
            flash("Établissement créé. Complétez les informations puis publiez-le.", "success")
            return redirect(url_for("pro.settings", est_id=est.id))
        return redirect(url_for("pro.home"))
    ests = access.my_establishments(g.user)
    return render("pro/home.html", accounts_list=accounts.accounts_of(g.user), establishments=ests,
                  statuses={e.id: accounts.public_status(e) for e in ests},
                  counts={e.id: orders.counts(e) for e in ests if access.can(g.user, e, "orders.view")},
                  seller_classes=referentials.SELLER_CLASSES, activities=referentials.activities(),
                  activity_map=referentials.activity_map(), owner=lambda e: access.is_owner(g.user, e))


@bp.route("/compte/<account_id>", methods=["GET", "POST"])
def account(account_id):
    acc = accounts.get_account(g.user, account_id)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "subscribe":
            sub, pay = accounts.request_subscription(g.user, acc, request.form.get("plan_code"),
                                                     request.form.get("method"), request.form.get("reference"))
            flash("Package activé (rémunération GPU)." if pay.status == "confirmed" else
                  f"Demande enregistrée : réglez {pay.amount} FCFA en indiquant la référence {pay.reference}.",
                  "success")
        elif action == "pay_statement":
            pay = payments.pay_ai_statement(g.user, acc, request.form.get("period"), request.form.get("method"))
            flash("Relevé réglé." if pay.status == "confirmed" else
                  f"Réglez {pay.amount} FCFA avec la référence {pay.reference}.", "success")
        return redirect(url_for("pro.account", account_id=acc.id))
    period = request.args.get("periode")
    return render("pro/account.html", acc=acc, plan=accounts.effective_plan(acc), usage=accounts.usage(acc),
                  subscription=accounts.active_subscription(acc), subscriptions=accounts.subscriptions(acc),
                  plans=referentials.plans(), statement=validation.statement(acc, period),
                  periods=validation.periods(acc), ai_usage=validation.usage_history(acc, 50),
                  pending=[p for p in payments.platform_pending()
                                                          if p.account_id == acc.id])


@bp.route("/consolide")
def consolidated():
    """Vue consolidée du propriétaire de plusieurs établissements (comptabilité séparée par établissement)."""
    filters = accounting_client.owner_filters(g.user, {"scope_id": request.args.get("scope_id")})
    params = {"start": request.args.get("start"), "end": request.args.get("end"), **filters}
    data = accounting_client.call("dashboard", params, g.user)
    report = accounting_client.call("report", {**params, "group_by": "scope_id"}, g.user)
    names = {e.id: e.name for e in access.my_establishments(g.user)}
    return render("pro/consolidated.html", data=data, report=report, names=names, params=params)


# ============================================================ tableau de bord de l'établissement
@bp.route("/<est_id>/")
def dashboard(est_id):
    est = _est(est_id)
    perms = g.perms
    return render("pro/dashboard.html", est, status=accounts.public_status(est),
                  issues=accounts.publication_issues(est) if "establishment.manage" in perms else [],
                  counts=orders.counts(est) if "orders.view" in perms else {},
                  low=inventory.low_stock(est) if "stock.manage" in perms else [],
                  expiring=inventory.expiring_lots(est) if "stock.manage" in perms else [],
                  stats=stats.overview(est, 7) if "reports.view" in perms else None,
                  posts=[w for w in staff.workstations(est, True)])


# ============================================================ caisse
@bp.route("/<est_id>/caisse")
def cashier(est_id):
    est = _est(est_id, "orders.check")
    queue = orders.queue(est, ("received", "availability_check", "awaiting_customer_confirmation"))
    to_collect = [o for o in orders.queue(est, ("confirmed", "in_preparation", "preparation_completed",
                                                "awaiting_service", "ready_for_pickup"))
                  if o.payment_status in ("unpaid", "pending")]
    pending = {o.id: payments.pending_for_order(o) for o in queue + to_collect}
    replacements = [i for i in catalog.items(est) if catalog.orderable(i)[0]]
    return render("pro/cashier.html", est, queue=queue, to_collect=to_collect, pending=pending,
                  replacements=replacements, proposals={o.id: orders.pending_proposal(o) for o in queue})


@bp.route("/<est_id>/commandes/<order_id>/action", methods=["POST"])
def order_action(est_id, order_id):
    est = _est(est_id)
    f, u = request.form, g.user
    action = f.get("action")
    back = f.get("back") or "detail"
    result = None
    if action == "start_check":
        orders.start_check(u, est, order_id)
    elif action == "confirm":
        orders.confirm(u, est, order_id)
        flash("Disponibilités confirmées.", "success")
    elif action == "reject":
        orders.reject(u, est, order_id, f.get("reason"))
    elif action == "propose":
        orders.propose(u, est, order_id, f)
        flash("Proposition envoyée au client.", "success")
    elif action == "start_preparation":
        orders.start_preparation(u, est, order_id)
    elif action == "toggle_line":
        orders.toggle_line(u, est, order_id, f.get("line_id"))
    elif action == "complete_preparation":
        orders.complete_preparation(u, est, order_id)
        flash("Préparation terminée.", "success")
    elif action == "serve":
        orders.serve(u, est, order_id)
    elif action == "hand_pickup":
        orders.hand_pickup(u, est, order_id)
        flash("Commande remise.", "success")
    elif action == "transit_handoff":
        orders.record_transit_handoff(u, est, order_id, f.get("note"))
        flash("Remise au livreur enregistrée.", "success")
    elif action == "cancel":
        orders.cancel_by_staff(u, est, order_id, f.get("reason"))
        flash("Commande annulée.", "success")
    elif action == "incident":
        orders.declare_incident(u, est, order_id, f.get("reason"))
    elif action == "resolve":
        orders.resolve_incident(u, est, order_id, f.get("resolution"), f.get("note"))
    elif action == "collect":
        order = Session.get(Order, order_id)
        if not order or order.establishment_id != est.id:
            abort(404)
        _, change = payments.record_counter_payment(u, est, order, f.get("method"), f.get("amount"),
                                                    f.get("provider_reference"))
        flash(f"Encaissé. Monnaie à rendre : {change} FCFA." if change else "Encaissé.", "success")
    elif action == "confirm_mobile":
        payments.confirm_mobile_by_staff(u, est, f.get("payment_id"), f.get("provider_reference"))
        flash("Paiement mobile confirmé.", "success")
    elif action == "refund":
        payments.refund(u, est, f.get("payment_id"), f.get("amount"), f.get("reason"), f.get("idem"))
        flash("Remboursement enregistré.", "success")
    elif action == "cod_remitted":
        order = Session.get(Order, order_id)
        if not order or order.establishment_id != est.id:
            abort(404)
        payments.cod_remitted(u, est, order, f.get("method"), f.get("reference"))
        flash("Reversement Y-Transit rapproché.", "success")
    elif action == "reconcile":
        order = Session.get(Order, order_id)
        if not order or order.establishment_id != est.id:
            abort(404)
        transit.manual_reconcile(u, est, order)
        flash("Mission Y-Transit resynchronisée.", "success")
    else:
        abort(400)
    _ = result
    targets = {"caisse": "pro.cashier", "cuisine": "pro.kitchen", "service": "pro.service", "retrait": "pro.pickup",
               "livraisons": "pro.deliveries"}
    if back in targets:
        return _back(targets[back], est)
    return redirect(url_for("pro.order_detail", est_id=est.id, order_id=order_id))


# ============================================================ cuisine, service, retrait, livraisons
@bp.route("/<est_id>/cuisine")
def kitchen(est_id):
    est = _est(est_id, "kitchen.prepare")
    return render("pro/kitchen.html", est, todo=orders.queue(est, ("confirmed",)),
                  doing=orders.queue(est, ("in_preparation",)))


@bp.route("/<est_id>/service")
def service(est_id):
    est = _est(est_id, "service.serve")
    return render("pro/service.html", est, todo=orders.queue(est, ("awaiting_service",)))


@bp.route("/<est_id>/retrait")
def pickup(est_id):
    est = _est(est_id, "pickup.handoff")
    return render("pro/pickup.html", est, todo=orders.queue(est, ("ready_for_pickup",)))


@bp.route("/<est_id>/livraisons")
def deliveries(est_id):
    est = _est(est_id, "transit.supervise")
    rows = transit.missions(est, request.args.get("statut") or None)
    by_order = {m.order_id: Session.get(Order, m.order_id) for m in rows}
    return render("pro/deliveries.html", est, missions=rows, by_order=by_order, mission_labels=transit.STATUS_LABELS,
                  configured=transit.configured(), status=request.args.get("statut", ""))


@bp.route("/<est_id>/commandes")
def orders_list(est_id):
    est = _est(est_id, "orders.view")
    return render("pro/orders.html", est, rows=orders.search(est, request.args.get("statut") or None,
                                                             request.args.get("q", "")),
                  status=request.args.get("statut", ""), q=request.args.get("q", ""))


@bp.route("/<est_id>/commandes/<order_id>")
def order_detail(est_id, order_id):
    est = _est(est_id, "orders.view")
    order = Session.get(Order, order_id)
    if not order or order.establishment_id != est.id:
        abort(404)
    return render("pro/order.html", est, order=order, events=orders.events(order), handoffs=orders.handoffs(order),
                  pays=orders.payments_of(order), mission=transit.mission_of(order),
                  mission_labels=transit.STATUS_LABELS, transit_events=transit.events_of(transit.mission_of(order))
                  if transit.mission_of(order) else [], proposal=orders.pending_proposal(order),
                  methods=payments.METHODS, idem=new_id("rk_"), rating=quality.rating_of(order))


# ============================================================ catalogue
@bp.route("/<est_id>/catalogue", methods=["GET", "POST"])
def catalog_page(est_id):
    est = _est(est_id)
    if request.method == "POST":
        f = request.form
        if f.get("action") == "section":
            catalog.save_section(g.user, est, f.get("name"), int(f.get("position") or 0), f.get("section_id") or None,
                                 f.get("active", "1") == "1")
            flash("Rubrique enregistrée.", "success")
        elif f.get("action") == "availability":
            item = catalog.get_item(est, f.get("item_id"))
            catalog.set_availability(g.user, est, item, f.get("availability"), f.get("quantity"))
            flash("Disponibilité mise à jour.", "success")
        return _back("pro.catalog_page", est)
    if not ({"catalog.manage", "availability.update"} & g.perms):
        abort(403)
    return render("pro/catalog.html", est, sections=catalog.sections(est), items=catalog.items(est),
                  availability=catalog.AVAILABILITY, kinds=referentials.KINDS,
                  plan=accounts.effective_plan(est.account), usage=accounts.usage(est.account))


@bp.route("/<est_id>/catalogue/nouveau", methods=["GET", "POST"])
@bp.route("/<est_id>/catalogue/<item_id>", methods=["GET", "POST"])
def item_edit(est_id, item_id=None):
    est = _est(est_id, "catalog.manage")
    item = catalog.get_item(est, item_id) if item_id else None
    if request.method == "POST":
        f = request.form
        action = f.get("action") or "save"
        if action == "save":
            item = catalog.save_item(g.user, est, f, request.files, item.id if item else None)
            flash("Fiche enregistrée : validation alimentaire en cours.", "success")
        elif action == "options":
            catalog.save_options(g.user, est, item, f)
            flash("Options enregistrées.", "success")
        elif action == "resubmit":
            validation.resubmit(g.user, est, item)
            flash("Fiche renvoyée en validation.", "success")
        elif action == "recipe":
            inventory.save_recipe(g.user, est, item, f)
            flash("Recette enregistrée.", "success")
        elif action == "describe":
            text, _words, _cost = validation.generate_description(g.user, est, f, f.get("idem"))
            flash("Description proposée (facturée au mot) : vérifiez-la puis enregistrez la fiche.", "success")
            return render("pro/item.html", est, item=item, **_item_ctx(est, item), suggestion=text)
        return redirect(url_for("pro.item_edit", est_id=est.id, item_id=item.id))
    return render("pro/item.html", est, item=item, **_item_ctx(est, item), suggestion=None)


def _item_ctx(est, item):
    return {"sections": catalog.sections(est), "categories": referentials.categories(), "kinds": referentials.KINDS,
            "units": catalog.SALE_UNITS, "allergens": catalog.ALLERGENS, "availability": catalog.AVAILABILITY,
            "history": validation.history(item) if item else [], "changes": catalog.item_changes(item) if item else [],
            "recipe": {r.ingredient_id: r for r in inventory.recipe(item)} if item else {},
            "ingredients": inventory.ingredients(est), "ing_units": inventory.UNIT_LABELS,
            "cost": inventory.theoretical_cost(item) if item else None, "idem": new_id("greq_"),
            "price_per_word": app_settings.current()["ai_generation_price_per_word"]}


# ============================================================ menus du jour
@bp.route("/<est_id>/menus", methods=["GET", "POST"])
def menus(est_id):
    est = _est(est_id, "catalog.manage")
    if request.method == "POST":
        menu = catalog.save_menu(g.user, est, request.form)
        return redirect(url_for("pro.menu_edit", est_id=est.id, menu_id=menu.id))
    return render("pro/menus.html", est, menus=catalog.menus(est, include_archived=True),
                  plan=accounts.effective_plan(est.account))


@bp.route("/<est_id>/menus/<menu_id>", methods=["GET", "POST"])
def menu_edit(est_id, menu_id):
    est = _est(est_id)
    menu = catalog.get_menu(est, menu_id)
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "save":
            catalog.save_menu(g.user, est, f, menu.id)
        elif action == "entries":
            catalog.save_entries(g.user, est, menu, f)
        elif action in ("publish", "unpublish", "archive"):
            catalog.publish_menu(g.user, est, menu, action)
        elif action == "sold_out":
            catalog.set_entry_sold_out(g.user, est, f.get("entry_id"), f.get("value") == "1")
        else:
            abort(400)
        flash("Menu mis à jour.", "success")
        return redirect(url_for("pro.menu_edit", est_id=est.id, menu_id=menu.id))
    if not ({"catalog.manage", "availability.update"} & g.perms):
        abort(403)
    entries = {e.item_id: e for e in menu.entries}
    return render("pro/menu.html", est, menu=menu, entries=entries, items=catalog.items(est),
                  remaining=lambda e: catalog.remaining(Session.get(Item, e.item_id), e))


# ============================================================ paramètres de l'établissement
@bp.route("/<est_id>/parametres", methods=["GET", "POST"])
def settings(est_id):
    est = _est(est_id, "establishment.manage")
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "info":
            accounts.update_establishment(g.user, est, f, request.files)
        elif action == "hours":
            accounts.update_hours(g.user, est, f)
        elif action == "modes":
            accounts.update_modes(g.user, est, f)
        elif action == "override":
            accounts.set_override(g.user, est, f.get("override"), f.get("note"))
        elif action in ("publish", "unpublish"):
            accounts.publish(g.user, est, action == "publish")
        elif action == "settlement":
            payments.record_settlement(g.user, est, f.get("kind"), f.get("amount"), f.get("method"), f.get("reference"))
        else:
            abort(400)
        flash("Paramètres enregistrés.", "success")
        return _back("pro.settings", est)
    return render("pro/settings.html", est, rules=accounts.rules(est), days=accounts.DAYS,
                  fmt_hours=accounts.format_hours, overrides=accounts.OVERRIDES, issues=accounts.publication_issues(est),
                  payment_modes=accounts.PAYMENT_MODES, activities=referentials.activity_map(),
                  transit_ok=transit.configured(), public_url=f"{base_url()}{url_for('public.establishment', slug=est.slug)}")


# ============================================================ équipe
@bp.route("/<est_id>/equipe", methods=["GET", "POST"])
def team(est_id):
    est = _est(est_id, "staff.manage")
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "workstation":
            staff.save_workstation(g.user, est, f, f.get("ws_id") or None)
        elif action == "invite":
            staff.invite(g.user, est, f.get("email"), f.getlist("ws_ids"), base_url())
            flash("Invitation envoyée.", "success")
        elif action == "posts":
            staff.set_posts(g.user, est, f.get("member_id"), f.getlist("ws_ids"))
        elif action == "status":
            staff.set_member_status(g.user, est, f.get("member_id"), f.get("status"))
        else:
            abort(400)
        return _back("pro.team", est)
    return render("pro/team.html", est, workstations=staff.workstations(est), members=staff.members(est),
                  history=staff.post_history(est), permissions=access.PERMISSIONS)


# ============================================================ stocks, achats, dépenses
@bp.route("/<est_id>/stocks", methods=["GET", "POST"])
def stock(est_id):
    est = _est(est_id, "stock.manage")
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "ingredient":
            inventory.save_ingredient(g.user, est, f, f.get("ingredient_id") or None)
        elif action == "movement":
            inventory.movement(g.user, est, f.get("ingredient_id"), f.get("kind"), f.get("quantity"), f.get("reason"),
                               f.get("unit"), f"web:{f.get('idem')}" if f.get("idem") else None,
                               f.get("lot_id") or None, f.get("unit_cost"))
        elif action == "count":
            inv = inventory.start_count(g.user, est, f.get("note"))
            return redirect(url_for("pro.inventory_count", est_id=est.id, count_id=inv.id))
        else:
            abort(400)
        flash("Stock mis à jour.", "success")
        return _back("pro.stock", est)
    ings = inventory.ingredients(est, include_inactive=True)
    return render("pro/stock.html", est, ingredients=ings, low=inventory.low_stock(est),
                  expiring=inventory.expiring_lots(est), history=inventory.history(est, request.args.get("ing"), 100),
                  units=inventory.UNIT_LABELS, kinds=inventory.MOVEMENT_KINDS, manual=inventory.MANUAL_KINDS,
                  counts=inventory.counts(est), lots={i.id: inventory.lots(i) for i in ings if i.track_lots},
                  names={i.id: i for i in ings}, idem=new_id("mv_"))


@bp.route("/<est_id>/stocks/inventaire/<count_id>", methods=["GET", "POST"])
def inventory_count(est_id, count_id):
    est = _est(est_id, "stock.manage")
    if request.method == "POST":
        inventory.save_count(g.user, est, count_id, request.form, request.form.get("action") == "validate")
        flash("Inventaire enregistré.", "success")
        return redirect(url_for("pro.inventory_count", est_id=est.id, count_id=count_id))
    return render("pro/inventory.html", est, inv=inventory.get_count(est, count_id), units=inventory.UNIT_LABELS)


@bp.route("/<est_id>/achats", methods=["GET", "POST"])
def purchases(est_id):
    est = _est(est_id)
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "supplier":
            inventory.save_supplier(g.user, est, f, f.get("supplier_id") or None)
        elif action == "new":
            p = inventory.new_invoice(g.user, est)
            return redirect(url_for("pro.purchase_detail", est_id=est.id, purchase_id=p.id))
        elif action == "purchase":
            inventory.create_purchase(g.user, est, f)
        elif action == "receive":
            inventory.receive_purchase(g.user, est, f.get("purchase_id"), f.get("paid") == "1", f.get("method"))
        elif action == "pay":
            inventory.pay_purchase(g.user, est, f.get("purchase_id"), f.get("method"))
        elif action == "cancel":
            inventory.cancel_purchase(g.user, est, f.get("purchase_id"))
        elif action == "invoice":
            inventory.attach_invoice(g.user, est, f.get("purchase_id"), request.files.get("invoice"))
        elif action == "expense":
            inventory.record_expense(g.user, est, f)
        else:
            abort(400)
        flash("Enregistré.", "success")
        return _back("pro.purchases", est)
    if not ({"purchases.manage", "establishment.manage"} & g.perms):
        abort(403)
    return render("pro/purchases.html", est, suppliers=inventory.suppliers(est, True),
                  purchases=inventory.purchases(est), expenses=inventory.expenses(est),
                  ingredients=inventory.ingredients(est), units=inventory.UNIT_LABELS,
                  categories=inventory.EXPENSE_CATEGORIES, methods=payments.METHODS, pay_methods=inventory.PAY_METHODS)


@bp.route("/<est_id>/achats/<purchase_id>", methods=["GET", "POST"])
def purchase_detail(est_id, purchase_id):
    """Facture d'achat structurée : vide au départ, remplie par boutons et fenêtres modales, puis réceptionnée."""
    est = _est(est_id, "purchases.manage")
    p = inventory._purchase(est, purchase_id)
    if request.method == "POST":
        f, action = request.form, request.form.get("action")
        if action == "supplier":
            inventory.invoice_supplier(g.user, est, p.id, f)
        elif action == "details":
            inventory.invoice_details(g.user, est, p.id, f)
        elif action == "line":
            inventory.invoice_add_line(g.user, est, p.id, f)
        elif action == "remove_line":
            inventory.invoice_remove_line(g.user, est, p.id, f.get("index", -1))
        elif action == "invoice":
            inventory.attach_invoice(g.user, est, p.id, request.files.get("invoice"))
        elif action == "receive":
            inventory.receive_purchase(g.user, est, p.id, f.get("paid") == "1", f.get("method"))
            flash("Facture enregistrée : stock chargé et comptabilité mise à jour.", "success")
        elif action == "pay":
            inventory.pay_purchase(g.user, est, p.id, f.get("method"))
        elif action == "cancel":
            inventory.cancel_purchase(g.user, est, p.id)
        else:
            abort(400)
        return redirect(url_for("pro.purchase_detail", est_id=est.id, purchase_id=p.id))
    return render("pro/purchase.html", est, p=p, suppliers=inventory.suppliers(est, True),
                  ingredients=inventory.ingredients(est), units=inventory.UNIT_LABELS, methods=payments.METHODS,
                  pay_methods=inventory.PAY_METHODS, purchase_units=inventory.PURCHASE_UNITS)


# ============================================================ approvisionnement entre professionnels
@bp.route("/<est_id>/approvisionnement")
def supply_list(est_id):
    est = _est(est_id, "purchases.manage")
    return render("pro/supply_list.html", est, rows=supply.orders_of(est),
                  suppliers=supply.suppliers_available(est, request.args.get("q", "")), status_labels=supply.STATUS,
                  q=request.args.get("q", ""))


@bp.route("/<est_id>/approvisionnement/fournisseur/<supplier_id>", methods=["GET", "POST"])
def supply_new(est_id, supplier_id):
    est = _est(est_id, "purchases.manage")
    sup = Session.get(type(est), supplier_id)
    if not sup or sup not in supply.suppliers_available(est):
        abort(404)
    if request.method == "POST":
        so = supply.request(g.user, est, sup.id, request.form)
        flash("Demande envoyée au fournisseur.", "success")
        return redirect(url_for("pro.supply_detail", est_id=est.id, so_id=so.id))
    return render("pro/supply_new.html", est, sup=sup, offer=supply.supplier_offer(sup), rules=accounts.rules(sup),
                  unit_price=catalog.unit_price)


@bp.route("/<est_id>/approvisionnement/<so_id>", methods=["GET", "POST"])
def supply_detail(est_id, so_id):
    est = _est(est_id)
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "message":
            supply.post_message(g.user, est, so_id, f.get("body"))
        elif action == "accept":
            supply.accept(g.user, est, so_id)
        elif action == "reject":
            supply.reject(g.user, est, so_id, f.get("reason"))
        elif action == "cancel":
            supply.cancel(g.user, est, so_id, f.get("reason"))
        elif action == "ship":
            supply.ship(g.user, est, so_id)
        elif action == "receive":
            mapping = {k[4:]: v for k, v in f.items() if k.startswith("map_") and v}
            mapping.update({f"unit_{k[5:]}": v for k, v in f.items() if k.startswith("unit_") and v})
            supply.receive(g.user, est, so_id, mapping)
        elif action == "declare_payment":
            supply.declare_payment(g.user, est, so_id, f.get("method"), f.get("reference"))
        elif action == "confirm_payment":
            supply.confirm_payment(g.user, est, so_id)
        else:
            abort(400)
        return redirect(url_for("pro.supply_detail", est_id=est.id, so_id=so_id))
    so, side = supply.get(g.user, est, so_id)
    from ..models import Establishment
    return render("pro/supply_detail.html", est, so=so, side=side, messages=supply.messages(so),
                  other=Session.get(Establishment, so.supplier_establishment_id if side == "buyer"
                                    else so.buyer_establishment_id),
                  status_labels=supply.STATUS, ingredients=inventory.ingredients(est) if side == "buyer" else [],
                  units=inventory.UNIT_LABELS)


# ============================================================ comptabilité et statistiques
@bp.route("/<est_id>/comptabilite")
def accounting(est_id):
    est = _est(est_id, "reports.view")
    params = {"start": request.args.get("start"), "end": request.args.get("end"),
              **accounting_client.establishment_filters(g.user, est)}
    data = accounting_client.call("dashboard", params, g.user)
    journal = accounting_client.call("journal", {"limit": 100, **accounting_client.establishment_filters(g.user, est)},
                                     g.user)
    chart = accounting_client.call("chart", {}, g.user)
    return render("pro/accounting.html", est, data=data, journal=journal, chart=chart, params=params,
                  payments_list=payments.for_establishment(est, 50))


@bp.route("/<est_id>/statistiques")
def statistics(est_id):
    est = _est(est_id, "reports.view")
    try:
        days = int(request.args.get("jours", 30))
    except ValueError:
        days = 30
    return render("pro/stats.html", est, s=stats.overview(est, days), metrics=stats.METRICS,
                  ratings=quality.ratings(est, limit=30), modes=accounts.MODES)


# ============================================================ appareils locaux (hors connexion)
@bp.route("/<est_id>/appareils", methods=["GET", "POST"])
def devices(est_id):
    est = _est(est_id)
    token = None
    if request.method == "POST":
        if request.form.get("action") == "register":
            dev, token = local.register_device(g.user, est, request.form.get("name"))
            flash("Appareil enregistré : copiez le jeton maintenant, il ne sera plus affiché.", "success")
        elif request.form.get("action") == "revoke":
            local.revoke_device(g.user, est, request.form.get("device_id"))
            flash("Appareil révoqué.", "success")
            return _back("pro.devices", est)
    rows = local.devices(est)
    if "devices.manage" not in g.perms:
        rows = [d for d in rows if d.user_id == g.user.id]
    return render("pro/devices.html", est, devices=rows, token=token, api_base=base_url(),
                  operations=local.OPERATIONS)


__all__ = ["DailyMenuEntry", "Payment", "timedelta", "DomainError", "NotFound", "operational_required"]
