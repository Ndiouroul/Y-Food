# Y-Food

## README 3 --- Architecture technique et infrastructure

**Version :** 1.0 --- Architecture technique initiale\
**Projet :** Y-Food\
**Backend :** Python / Flask\
**Infrastructure :** Docker Compose\
**Bases :** PostgreSQL, ArangoDB\
**Stockage :** SeaweedFS\
**Événements :** Redpanda\
**Cache :** Redis\
**Traitements :** Processing Workers\
**IA :** service GPU indépendant / Workshop Cloud\
**Livraison :** intégration API avec Y-Transit

------------------------------------------------------------------------

# 1. Objectif architectural

Y-Food doit être construit comme une application modulaire et
conteneurisée. Le déploiement initial peut regrouper les composants sur
un seul serveur, tout en permettant de séparer ensuite le backend, les
bases, le stockage, les workers et l'infrastructure GPU.

L'architecture reprend les fondations techniques prévues pour Y-Shops,
en ajoutant les domaines alimentaires et les flux de commandes
spécialisés.

# 2. Vue d'ensemble des composants

Composants principaux :

-   Applications clientes web et mobiles.
-   Backend Flask `yfood-backend`.
-   PostgreSQL `yfood-postgres`.
-   ArangoDB `yfood-arangodb`.
-   SeaweedFS `yfood-seaweedfs`.
-   Redpanda `yfood-redpanda`.
-   Redis `yfood-redis`.
-   Processing Workers `yfood-processing`.
-   Service de validation alimentaire, raccordé au service GPU
    indépendant.
-   Prometheus `yfood-prometheus`.
-   Grafana, prévu pour la visualisation.
-   Adaptateur d'intégration Y-Transit dans le backend ou dans un module
    isolé.

Le backend est le point d'entrée métier. Les clients ne se connectent
jamais directement aux bases de données ou aux services internes.

# 3. Backend Flask

**Nom de conteneur proposé :** `yfood-backend`

Responsabilités : - API d'authentification et de comptes. - Gestion des
établissements et de leurs pages. - Gestion des catégories
alimentaires. - Gestion des menus du jour et catalogues permanents. -
Gestion des fiches alimentaires et variantes. - Gestion des
disponibilités. - Gestion des postes et permissions. - Réception et
validation métier des commandes. - Gestion des transitions d'état
autorisées. - Gestion des paiements et références comptables. - API
publique de consultation. - API interne pour les applications de caisse,
cuisine et service. - Publication des événements Redpanda. - Adaptateur
API Y-Transit. - Communication avec PostgreSQL, ArangoDB, Redis et
SeaweedFS.

Le backend valide toutes les actions sensibles. Une application cliente
ne peut pas décider seule qu'une commande est confirmée, préparée ou
livrée.

Les traitements longs, tels que validation IA, rapports, notifications
et réconciliation, sont délégués aux workers.

# 4. PostgreSQL --- source transactionnelle

**Nom proposé :** `yfood-postgres`

PostgreSQL constitue la source de vérité pour les données
transactionnelles et les états métier critiques.

Données principales : - Comptes, utilisateurs et sessions persistantes
nécessaires. - Établissements et paramètres. - Employés, postes, rôles
et permissions. - Menus, articles, prix et versions publiées. -
Disponibilités et réservations temporaires de quantité. - Commandes et
lignes de commande. - Historique des états et affectations internes. -
Paiements, remboursements et rapprochements. - Abonnements et
facturation. - Achats, ventes, stocks et écritures comptables. -
Références des fichiers SeaweedFS. - Identifiants de corrélation avec
Y-Transit. - Journal d'audit.

Les transactions doivent protéger les opérations critiques :
confirmation d'une commande, réservation de quantité, changement d'état,
encaissement et remboursement.

Les clés d'idempotence empêchent le traitement multiple d'une même
demande.

# 5. ArangoDB --- documents et relations

**Nom proposé :** `yfood-arangodb`

ArangoDB complète PostgreSQL pour les données documentaires et les
relations complexes.

Usages possibles : - Relations entre établissements. - Réseaux de
fournisseurs et grossistes alimentaires. - Relations
d'approvisionnement. - Recommandations entre produits et
établissements. - Relations de catégories et spécialités. - Graphes de
popularité et d'interactions. - Relations entre menus, ingrédients et
offres, lorsque le modèle documentaire ou graphe est pertinent.

ArangoDB ne doit pas devenir une seconde source transactionnelle pour
les commandes, les paiements ou la comptabilité. Les états critiques
restent dans PostgreSQL.

# 6. SeaweedFS --- fichiers et objets

**Nom proposé :** `yfood-seaweedfs`

Stockage : - Images d'établissements. - Photographies de plats et
produits. - Images de menus. - Documents commerciaux. - Factures et
justificatifs. - Documents de fournisseurs. - Fichiers transmis pour
validation. - Rapports et archives.

PostgreSQL conserve les métadonnées et références. Les fichiers sont
stockés dans SeaweedFS.

Les fichiers doivent être contrôlés avant leur mise à disposition
publique. Les URL et droits d'accès doivent empêcher l'exposition de
documents privés.

# 7. Redpanda --- bus d'événements

**Nom proposé :** `yfood-redpanda`

Redpanda découple le backend des traitements asynchrones.

Exemples d'événements : - `account.created` - `establishment.created` -
`establishment.published` - `menu.created` - `menu.published` -
`food_item.created` - `food_item.updated` -
`food_item.validation_requested` - `food_item.validation_completed` -
`availability.changed` - `order.created` -
`order.availability_check_started` - `order.confirmed` -
`order.rejected` - `order.preparation_started` -
`order.preparation_completed` - `order.serving_requested` -
`order.served` - `order.pickup_ready` - `delivery.requested` -
`delivery.accepted` - `delivery.status_updated` - `delivery.completed` -
`payment.confirmed` - `accounting.daily_closure`

Les noms définitifs seront versionnés. Les consommateurs doivent être
idempotents, tolérer les reprises et gérer les messages en échec avec
une stratégie de retry et de dead-letter.

Les événements ne remplacent pas les transactions PostgreSQL. Ils
signalent qu'une opération validée a eu lieu.

# 8. Redis --- cache et états temporaires

**Nom proposé :** `yfood-redis`

Usages : - Cache des pages publiques et menus. - Sessions temporaires. -
Limitation de débit. - Verrous temporaires. - Réservations temporaires
de quantités, avec confirmation durable dans PostgreSQL. - État
temporaire des files d'affichage. - Cache de configuration.

Redis n'est jamais la source de vérité. Une réservation ou un verrou
doit avoir une stratégie d'expiration et un mécanisme de réconciliation.

# 9. Processing Workers

**Nom proposé :** `yfood-processing`

Les workers consomment les événements Redpanda et exécutent les tâches
asynchrones.

Modules proposés :

``` text
processing/
├── workers/
│   ├── ai_food_validation/
│   ├── menu_publication/
│   ├── availability/
│   ├── order_notifications/
│   ├── order_reconciliation/
│   ├── transit_integration/
│   ├── payments/
│   ├── accounting/
│   ├── inventory/
│   ├── supplier_operations/
│   ├── analytics/
│   ├── archives/
│   └── reports/
└── tests/
```

Responsabilités : - Préparer et transmettre les demandes de validation
IA. - Traiter les résultats de validation. - Programmer la publication
et l'expiration des menus. - Envoyer les notifications. - Réconcilier
les commandes et les états externes. - Relancer de façon sûre les
transmissions Y-Transit. - Calculer les rapports et statistiques. -
Effectuer les clôtures et traitements comptables. - Gérer les archives.

Les modules pourront être séparés dans des conteneurs dédiés lorsque la
charge le justifiera.

# 10. Service de validation alimentaire et infrastructure GPU

La validation IA doit être indépendante du backend Y-Food et appeler un
service d'inférence spécialisé.

Entrées possibles : - Image ou références d'images. - Nom de
l'article. - Description. - Catégorie sélectionnée. - Type
d'établissement ou de fournisseur. - Variantes et informations de
contexte nécessaires.

Sorties structurées attendues : - Décision : acceptation, refus ou revue
humaine. - Score ou niveau de confiance. - Vérification de la nature
alimentaire. - Cohérence image/nom/description/catégorie. - Cohérence
avec le contexte du vendeur. - Motifs et éléments à corriger. - Version
du modèle et identifiant de traitement.

L'IA ne doit pas prétendre certifier l'hygiène, la fraîcheur, l'origine
ou la sécurité sanitaire sur la seule base d'une photographie et d'une
description.

Le service GPU reste externe et indépendant. Y-Food envoie des tâches,
reçoit des résultats et comptabilise la consommation selon le modèle de
facturation retenu.

# 11. Intégration technique Y-Transit

Y-Food doit intégrer Y-Transit comme service externe via une interface
API versionnée.

Un module `transit_adapter` doit gérer : - Authentification de service à
service. - Création d'une demande de livraison. - Clé d'idempotence. -
Identifiant de mission externe. - Gestion des délais et erreurs
réseau. - Réception des webhooks ou événements d'état. - Vérification de
signature ou mécanisme d'authenticité. - Déduplication des événements. -
Réconciliation périodique des missions. - Journalisation avec
identifiant de corrélation.

Y-Food transmet les informations nécessaires à la mission, mais ne
choisit pas le livreur. Y-Transit conserve son moteur de sélection du
meilleur livreur selon ses règles métier.

Les contrats API, champs exacts, mécanismes d'authentification et
webhooks doivent être définis conjointement avec le projet Y-Transit.
Aucun endpoint non confirmé ne doit être codé comme s'il existait déjà.

# 12. Sécurité et isolation

-   Réseaux Docker privés pour les composants internes.
-   PostgreSQL, ArangoDB, Redis et SeaweedFS non exposés directement à
    Internet.
-   Secrets par variables d'environnement ou gestionnaire de secrets.
-   Authentification des services internes.
-   Contrôle des rôles et permissions.
-   Validation des fichiers entrants.
-   Limitation de débit sur les API.
-   Vérification des webhooks Y-Transit.
-   Protection des données personnelles.
-   Journaux sans mots de passe, tokens ni clés privées.

# 13. Observabilité

Prometheus collecte : - CPU, mémoire et disque. - Santé des
conteneurs. - Requêtes HTTP et latences. - Erreurs backend. - Profondeur
et ancienneté des files. - Durée des validations IA. - Temps de
traitement des commandes. - Échecs et latence d'intégration Y-Transit. -
État des bases et du stockage.

Grafana pourra fournir des tableaux de bord.

Les logs doivent être structurés et comporter des identifiants de
requête, commande, traitement et mission externe.

# 14. Sauvegardes et restauration

Sauvegarder : - PostgreSQL. - ArangoDB. - SeaweedFS. - Configurations. -
Secrets selon une procédure protégée. - Éléments nécessaires à la
reconstruction des services.

Les sauvegardes doivent être stockées séparément. Des tests réguliers de
restauration sont obligatoires.

# 15. Organisation du dépôt

Arborescence indicative :

``` text
Y-Food/
├── README.md
├── docker-compose.yml
├── .env.example
├── .gitignore
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── models/
│   │   ├── repositories/
│   │   ├── services/
│   │   ├── security/
│   │   ├── integrations/
│   │   │   └── y_transit/
│   │   └── config/
│   └── tests/
├── processing/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── workers/
│   └── tests/
├── infrastructure/
│   ├── postgres/
│   ├── arangodb/
│   ├── seaweedfs/
│   ├── redpanda/
│   ├── redis/
│   └── prometheus/
├── scripts/
│   ├── backup/
│   ├── restore/
│   └── maintenance/
└── docs/
    ├── functional/
    ├── operational/
    ├── technical/
    └── integrations/
        └── y-transit/
```

# 16. Variables d'environnement

`.env.example` documente les variables nécessaires : - Flask et
sécurité. - PostgreSQL. - ArangoDB. - SeaweedFS. - Redpanda. - Redis. -
Service GPU / validation IA. - API Y-Transit. - Paiement. - Email et
SMS. - Prometheus.

Le vrai `.env` ne doit jamais être commité.

# 17. Déploiement et montée en charge

**Étape 1 --- Monolithe modulaire conteneurisé** - Backend Flask. -
Trois bases/services de données : PostgreSQL, ArangoDB et SeaweedFS. -
Redpanda et Redis. - Processing Workers. - Prometheus.

**Étape 2 --- Séparation des ressources** - Backend sur serveur
applicatif. - Bases et stockage sur ressources dédiées. - Workers
indépendants. - GPU externe. - Intégration Y-Transit sécurisée.

**Étape 3 --- Distribution** - Plusieurs instances backend. - Workers
spécialisés et scalables. - Stockage distribué. - Réplication et
supervision renforcées. - Plusieurs services GPU.

# 18. Principes techniques non négociables

1.  PostgreSQL est la source de vérité transactionnelle.
2.  ArangoDB complète PostgreSQL sans le remplacer.
3.  SeaweedFS stocke les fichiers.
4.  Redpanda transporte les événements.
5.  Redis reste auxiliaire.
6.  Les workers exécutent les traitements asynchrones.
7.  Le backend contrôle les transitions métier.
8.  Les opérations financières et les commandes sont idempotentes.
9.  Les résultats IA sont liés à une version précise de fiche.
10. Y-Transit reste propriétaire de la sélection et de l'exécution des
    livraisons.
11. Les données historiques ne sont pas supprimées par une simple
    expiration d'abonnement.

# 19. Conclusion

Y-Food reprend un socle technique modulaire proche de Y-Shops, tout en
introduisant les entités et flux propres aux activités alimentaires.
L'intégration Y-Transit est isolée dans un adaptateur afin de préserver
l'indépendance des deux projets et de permettre leur évolution séparée.

# Annexe — Pile de données et préparation de la version 2

*Ajoutée le 2026-12-06. Décision du propriétaire. Règles communes : `readme_cons.md` §35.*

## Trois systèmes de données, propres à Y-Food

La pile Docker de Y-Food a **ses propres** instances. Aucune base n'est partagée avec un autre projet.

- **PostgreSQL** : la source de vérité, avec une base séparée pour la comptabilité. Toute écriture métier commence ici.
- **SeaweedFS**, bucket `yfood-files` : tous les fichiers (photos des articles et des établissements, factures d'achat, documents des comptes professionnels). Ce stockage est toujours actif (`YF_STORAGE_BACKEND=s3` par défaut). Les fichiers sont servis par l'application après contrôle d'accès. Y-GPU les lit par un lien signé qui expire après 15 minutes (`/media/t`). À l'initialisation, les fichiers de l'ancien stockage local sont repris dans le bucket sans rien écraser.
- **ArangoDB**, base `yfood` : les **relations entre entités**. C'est une projection de PostgreSQL, réconciliée par le worker toutes les `GRAPH_SYNC_SECONDS` (300 s par défaut) et reconstructible à tout moment. Une panne d'ArangoDB ne bloque aucune opération.

Identifiants dans `.env` (générés par `socle/integrate_datastack.py`, mode 600) : `YF_SEAWEED_ACCESS_KEY`, `YF_SEAWEED_SECRET_KEY`, `YF_ARANGO_PASSWORD`. La configuration S3 de SeaweedFS (`seaweedfs-s3.local.json`) est générée et n'est pas versionnée. Les sauvegardes chiffrées comprennent PostgreSQL, le bucket et l'export JSONL du graphe.

## Graphe des relations (`services/graph.py`, graphe `yfood`)

Le graphe ne contient aucune donnée personnelle : ni e-mail, ni téléphone, ni nom de personne, ni adresse, ni coordonnées, ni montant de paiement. Le test `tests/test_graph.py` le vérifie.

Sommets :

| Collection | Table source | Attributs copiés |
|---|---|---|
| `users` | `User` | state |
| `accounts` | `BusinessAccount` | seller_class, qualification_status, plan_code |
| `establishments` | `Establishment` | slug, name, commune_code |
| `sections` | `MenuSection` | name, active |
| `items` | `Item` | name, category_code, kind, availability |
| `orders` | `Order` | number, mode, status, created_at |
| `subscriptions` | `Subscription` | plan_code, status, start_at, end_at |
| `suppliers` | `Supplier` | name, active |
| `ingredients` | `Ingredient` | name, unit, active |
| `supply_orders` | `SupplyOrder` | number, status, created_at |

Arêtes :

| Relation | Sens | Source (clé → clé) |
|---|---|---|
| `owned_by` | `accounts` → `users` | `BusinessAccount` (id → owner_user_id) |
| `operates` | `accounts` → `establishments` | `Establishment` (account_id → id) |
| `works_at` | `users` → `establishments` | `StaffMember` (user_id → establishment_id) |
| `section_of` | `sections` → `establishments` | `MenuSection` (id → establishment_id) |
| `sells` | `establishments` → `items` | `Item` (establishment_id → id) |
| `in_section` | `items` → `sections` | `Item` (id → section_id) |
| `ordered_from` | `orders` → `establishments` | `Order` (id → establishment_id) |
| `placed` | `users` → `orders` | `Order` (customer_user_id → id) |
| `contains` | `orders` → `items` | `OrderLine` (order_id → item_id) |
| `subscribed` | `accounts` → `subscriptions` | `Subscription` (account_id → id) |
| `supplies` | `suppliers` → `establishments` | `Supplier` (id → establishment_id) |
| `is_establishment` | `suppliers` → `establishments` | `Supplier` (id → linked_establishment_id) |
| `stocks` | `establishments` → `ingredients` | `Ingredient` (establishment_id → id) |
| `uses` | `items` → `ingredients` | `RecipeLine` (item_id → ingredient_id) |
| `rated` | `orders` → `establishments` | `Rating` (order_id → establishment_id) |
| `favorite` | `users` → `establishments` | `Favorite` (user_id → establishment_id) |
| `buys` | `establishments` → `supply_orders` | `SupplyOrder` (buyer_establishment_id → id) |
| `sells_supply` | `supply_orders` → `establishments` | `SupplyOrder` (id → supplier_establishment_id) |

Lecture des relations : `graph.neighbors("<collection>", "<id>", depth)`.

## Version 2 : architecture hexagonale

La version 2 réorganisera Y-Food en ports et adaptateurs, selon la cible commune de `readme_cons.md` §35.4 :
- `domain/` : règles métier en Python pur ;
- `application/` : cas d'usage ;
- `ports/` : interfaces ;
- `adapters/` : PostgreSQL, SeaweedFS, ArangoDB, Y-GPU, paiements, e-mail, comptabilité, web.

Pour la migration :
- le module de stockage actuel devient l'adaptateur SeaweedFS du port `FileStore` ;
- `services/graph.py` devient la déclaration du graphe côté domaine et l'adaptateur ArangoDB du port `RelationGraph` ;
- les modules `services/*.py` se répartissent entre `domain/` et `application/` ;
- les tests actuels restent le filet de sécurité de la migration.

La pile de données ne change pas.
