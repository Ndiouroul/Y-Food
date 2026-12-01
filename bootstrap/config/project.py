"""Schéma de bootstrap propre à y-food (reconstruction).

⚠️  Hypothèse : noms de collections, arêtes et topics déduits du domaine.
À confirmer avec les sources réelles.
"""
from __future__ import annotations

from .schema import ArangoSchema, EdgeDefinition, GraphDefinition

# Laisser None tant qu'un alembic.ini réel n'est pas présent.
ALEMBIC_INI: str | None = None

ARANGO_SCHEMA = ArangoSchema(
    collections=('restaurants', 'plats', 'clients', 'livreurs', 'commandes',),
    edge_collections=('propose', 'commande', 'livre',),
    graphs=(
        GraphDefinition(
            name='food',
            edges=(
                EdgeDefinition('propose', ('restaurants',), ('plats',)),
                EdgeDefinition('commande', ('clients',), ('commandes',)),
                EdgeDefinition('livre', ('livreurs',), ('commandes',))
            ),
        ),
    ),
)

BUCKETS = ('y-food-media', 'y-food-menus',)
TOPICS = ('order.created', 'order.updated', 'delivery.assigned',)
