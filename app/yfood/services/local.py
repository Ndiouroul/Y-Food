"""Gestion locale hors connexion (readme_cons §5.1).

Une caisse, une cuisine ou un poste de retrait peut continuer à travailler sur un appareil local (application
desktop / mobile avec base SQLite) lorsque la connexion tombe :
- l'appareil est enregistré par une personne habilitée et reçoit un jeton propre (affiché une seule fois,
  stocké haché, révocable) ; il est rattaché à un établissement et à la personne qui l'utilise ;
- il télécharge un instantané (carte publiée, prix, disponibilités, commandes en cours, stocks) ;
- il rejoue ses opérations par lots ; chaque opération porte une clé unique (un lot rejoué n'est jamais
  appliqué deux fois) et repasse par les MÊMES services et contrôles que l'interface web (transitions,
  permissions du poste, quantités, encaissements). Les droits sont réévalués à chaque appel.
"""
from sqlalchemy import select

from ..db import Session
from sqlalchemy.exc import IntegrityError

from ..models import LocalDevice, LocalOperation, Order, SyncBatch, User
from ..utils import Conflict, DomainError, Forbidden, NotFound, sha256, token, utcnow
from . import access, accounts, catalog, inventory, orders, payments
from .common import audit

MAX_OPS = 200
OPERATIONS = ("order.start_check", "order.confirm", "order.reject", "order.start_preparation",
              "order.complete_preparation", "order.serve", "order.hand_pickup", "order.payment",
              "item.availability", "stock.movement")


def register_device(user, est, name):
    access.require_perm(user, est, "devices.manage")
    name = (name or "").strip()[:80]
    if len(name) < 2:
        raise DomainError("Nommez l'appareil.")
    accounts.check_capacity(est.account, "devices")
    raw = "yfd_" + token(32)
    dev = LocalDevice(establishment_id=est.id, user_id=user.id, name=name, token_hash=sha256(raw))
    Session.add(dev)
    Session.flush()
    audit(user, "device.registered", "local_device", dev.id, after={"name": name})
    return dev, raw  # jeton affiché une seule fois


def revoke_device(user, est, device_id):
    dev = Session.get(LocalDevice, device_id or "")
    if not dev or dev.establishment_id != est.id:
        raise NotFound("Appareil introuvable.")
    if dev.user_id != user.id:
        access.require_perm(user, est, "devices.manage")
    dev.status = "revoked"
    audit(user, "device.revoked", "local_device", dev.id)
    return dev


def devices(est):
    return Session.scalars(select(LocalDevice).where(LocalDevice.establishment_id == est.id)
                           .order_by(LocalDevice.created_at.desc())).all()


def authenticate(raw):
    dev = Session.scalar(select(LocalDevice).where(LocalDevice.token_hash == sha256(raw or "")))
    if not dev or dev.status != "active":
        raise Forbidden("Appareil non autorisé.")
    user = Session.get(User, dev.user_id)
    if not user or user.state != "active":
        raise Forbidden("Compte non opérationnel.")
    est = dev_establishment(dev)
    if not access.permissions(user, est):
        raise Forbidden("Ce compte n'a plus accès à l'établissement.")
    return dev, user, est


def dev_establishment(dev):
    from ..models import Establishment
    return Session.get(Establishment, dev.establishment_id)


def snapshot(dev, user, est):
    perms = sorted(access.permissions(user, est))
    items = []
    for it in catalog.items(est):
        if not catalog.is_public(it):
            continue
        items.append({"id": it.id, "name": it.public.get("name"), "price": str(it.price),
                      "availability": it.availability,
                      "quantity_available": str(it.quantity_available) if it.quantity_available is not None else None,
                      "options": [{"group": g.name, "min": g.min_choices, "max": g.max_choices,
                                   "options": [{"id": o.id, "name": o.name, "price_delta": str(o.price_delta)}
                                               for o in opts]} for g, opts in catalog.public_options(it)]})
    open_orders = []
    if "orders.view" in perms:
        for o in Session.scalars(select(Order).where(Order.establishment_id == est.id,
                                                     Order.status.notin_(orders.FINAL)).limit(500)):
            open_orders.append({"id": o.id, "number": o.number, "status": o.status, "mode": o.mode,
                                "table": o.table_label, "total": str(o.total), "payment_status": o.payment_status,
                                "lines": [{"id": l.id, "name": l.name, "quantity": str(l.quantity),
                                           "options": [x["option"] for x in l.options], "notes": l.notes,
                                           "status": l.status} for l in o.lines]})
    stock = []
    if "stock.manage" in perms:
        stock = [{"id": i.id, "name": i.name, "unit": i.unit, "stock": str(i.stock)}
                 for i in inventory.ingredients(est)]
    return {"generated_at": utcnow().isoformat(timespec="seconds") + "Z",
            "establishment": {"id": est.id, "name": est.name, "status": accounts.public_status(est)[0]},
            "user": user.display_name, "permissions": perms, "items": items, "orders": open_orders,
            "stock": stock, "operations": list(OPERATIONS)}


def sync(dev, user, est, batch_key, operations):
    if not batch_key or len(str(batch_key)) > 60:
        raise DomainError("Clé de lot invalide.")
    key = f"{dev.id}:{batch_key}"
    prev = Session.scalar(select(SyncBatch).where(SyncBatch.batch_key == key))
    if prev:
        return prev
    if not isinstance(operations, list) or len(operations) > MAX_OPS:
        raise DomainError(f"Un lot contient au plus {MAX_OPS} opérations.")
    applied, rejected = 0, []
    for i, op in enumerate(operations):
        op = op if isinstance(op, dict) else {}
        op_key = str(op.get("key") or "")[:40]
        if not op_key:
            rejected.append({"index": i, "error": "Clé d'opération manquante."})
            continue
        try:
            with Session.begin_nested():
                done = _apply(dev, user, est, op, f"{dev.id}:{op_key}")
            applied += int(done)
        except DomainError as exc:
            rejected.append({"index": i, "key": op_key, "error": str(exc)})
    batch = SyncBatch(device_id=dev.id, batch_key=key, received=len(operations), applied=applied, rejected=rejected)
    Session.add(batch)
    dev.last_sync_at = utcnow()
    return batch


def _order(est, order_id):
    o = Session.get(Order, order_id or "")
    if not o or o.establishment_id != est.id:
        raise NotFound("Commande inconnue.")
    return o


def _apply(dev, user, est, op, idem):
    """Rejoue une opération locale via les services métier. Une opération déjà appliquée est ignorée."""
    kind = op.get("op")
    if kind not in OPERATIONS:
        raise DomainError("Opération inconnue.")
    try:
        with Session.begin_nested():
            Session.add(LocalOperation(key=idem[:100], device_id=dev.id, operation=kind))
            Session.flush()
    except IntegrityError:
        return False
    if kind == "item.availability":
        item = catalog.get_item(est, op.get("item_id"))
        catalog.set_availability(user, est, item, op.get("availability"), op.get("quantity"))
        return True
    if kind == "stock.movement":
        inventory.movement(user, est, op.get("ingredient_id"), op.get("kind"), op.get("quantity"),
                           op.get("reason", ""), reference=f"local:{idem}"[:80])
        return True
    order = _order(est, op.get("order_id"))
    expected = op.get("expected_status")
    if expected and order.status != expected:
        raise Conflict(f"La commande est déjà « {orders.LABELS.get(order.status)} » sur le serveur.")
    actions = {
        "order.start_check": lambda: orders.start_check(user, est, order.id),
        "order.confirm": lambda: orders.confirm(user, est, order.id),
        "order.reject": lambda: orders.reject(user, est, order.id, op.get("reason")),
        "order.start_preparation": lambda: orders.start_preparation(user, est, order.id),
        "order.complete_preparation": lambda: orders.complete_preparation(user, est, order.id),
        "order.serve": lambda: orders.serve(user, est, order.id),
        "order.hand_pickup": lambda: orders.hand_pickup(user, est, order.id),
        "order.payment": lambda: payments.record_counter_payment(user, est, order, op.get("method"), op.get("amount"),
                                                                  op.get("provider_reference", "")),
    }
    actions[kind]()
    from ..models import OrderEvent
    last = Session.scalar(select(OrderEvent).where(OrderEvent.order_id == order.id)
                          .order_by(OrderEvent.created_at.desc(), OrderEvent.id.desc()))
    if last is not None and kind != "order.payment":
        last.actor_type = "device"  # origine : appareil local (synchronisation)
    return True
