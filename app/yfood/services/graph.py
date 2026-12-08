"""Relations Y-Food projetées dans ArangoDB (pile de données Cons : PostgreSQL + ArangoDB + SeaweedFS).

PostgreSQL reste la source de vérité ; ArangoDB reçoit une **projection des relations** entre entités, réconciliée
par le worker (socle.graph). Elle peut être reconstruite à tout moment (`rebuild`). Seuls des identifiants et des
attributs non sensibles sont copiés : jamais d'e-mail, de téléphone, de nom de personne, de secret ni de montant
de paiement.
"""
from ..db import Session
from ..models import (
    BusinessAccount, Establishment, Favorite, Ingredient, Item, MenuSection,
    Order, OrderLine, Rating, RecipeLine, StaffMember, Subscription,
    Supplier, SupplyOrder, User)
from ..socle import graph as g
from ..socle.graph import Edge as E, Vertex as V

GRAPH = "yfood"

VERTICES = [
    V("users", User, ('state',)),
    V("accounts", BusinessAccount, ('seller_class', 'qualification_status', 'plan_code')),
    V("establishments", Establishment, ('slug', 'name', 'commune_code')),
    V("sections", MenuSection, ('name', 'active')),
    V("items", Item, ('name', 'category_code', 'kind', 'availability')),
    V("orders", Order, ('number', 'mode', 'status', 'created_at')),
    V("subscriptions", Subscription, ('plan_code', 'status', 'start_at', 'end_at')),
    V("suppliers", Supplier, ('name', 'active')),
    V("ingredients", Ingredient, ('name', 'unit', 'active')),
    V("supply_orders", SupplyOrder, ('number', 'status', 'created_at')),
]

EDGES = [
    E("owned_by", BusinessAccount, "accounts", "id", "users", "owner_user_id", ()),
    E("operates", Establishment, "accounts", "account_id", "establishments", "id", ()),
    E("works_at", StaffMember, "users", "user_id", "establishments", "establishment_id", ('status',)),
    E("section_of", MenuSection, "sections", "id", "establishments", "establishment_id", ()),
    E("sells", Item, "establishments", "establishment_id", "items", "id", ()),
    E("in_section", Item, "items", "id", "sections", "section_id", ()),
    E("ordered_from", Order, "orders", "id", "establishments", "establishment_id", ()),
    E("placed", Order, "users", "customer_user_id", "orders", "id", ()),
    E("contains", OrderLine, "orders", "order_id", "items", "item_id", ('quantity',)),
    E("subscribed", Subscription, "accounts", "account_id", "subscriptions", "id", ()),
    E("package_of", Subscription, "establishments", "establishment_id", "subscriptions", "id", ()),
    E("supplies", Supplier, "suppliers", "id", "establishments", "establishment_id", ()),
    E("is_establishment", Supplier, "suppliers", "id", "establishments", "linked_establishment_id", ()),
    E("stocks", Ingredient, "establishments", "establishment_id", "ingredients", "id", ()),
    E("uses", RecipeLine, "items", "item_id", "ingredients", "ingredient_id", ('quantity', 'unit')),
    E("rated", Rating, "orders", "order_id", "establishments", "establishment_id", ('score', 'status')),
    E("favorite", Favorite, "users", "user_id", "establishments", "establishment_id", ()),
    E("buys", SupplyOrder, "establishments", "buyer_establishment_id", "supply_orders", "id", ()),
    E("sells_supply", SupplyOrder, "supply_orders", "id", "establishments", "supplier_establishment_id", ()),
]


def sync():
    return g.scheduled(Session, GRAPH, VERTICES, EDGES)


def rebuild():
    return g.rebuild(Session, GRAPH, VERTICES, EDGES)


def stats():
    return g.stats(VERTICES, EDGES)


def neighbors(collection, key, depth=1):
    return g.neighbors(GRAPH, f"{collection}/{g.key(key)}", depth)


def export(dest_dir):
    return g.export(dest_dir, VERTICES, EDGES)
