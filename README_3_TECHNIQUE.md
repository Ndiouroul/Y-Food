# Y-Food

## README 3 --- Architecture technique et infrastructure

**Version :** 2.0 --- API et front-end séparés, paiements centralisés\
**Projet :** Y-Food\
**API :** Python / Flask (`yfood-api`, /api/v1, jetons Bearer)\
**Front-end :** Vue 3 + Vite, PWA (`yfood-frontend`, nginx) ; application mobile : Y-Mobile (Capacitor)\
**Infrastructure :** Docker Compose\
**Bases :** PostgreSQL, ArangoDB\
**Stockage :** SeaweedFS\
**Événements :** Redpanda\
**Cache :** Redis\
**Traitements :** worker Y-Food (`yfood-worker`)\
**Validation et conversation :** Y-GPU (serveur GPU Cons) — aucun modèle dans Y-Food\
**Paiements :** PayDunya (centralisés), mode simulation pour les essais\
**Cartes :** OpenStreetMap (Leaflet) ; distances par OSRM côté Y-Transit\
**Notifications :** messagerie interne, email, WhatsApp (API Cloud de Meta)\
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

-   Front-end `yfood-frontend` (Vue, PWA) : affichage uniquement, aucune logique métier ; relaie `/api` et
    `/media` vers l'API. L'application mobile (Y-Mobile, Capacitor) embarque le même front-end et appelle
    l'API en HTTPS (origines autorisées : `CORS_ORIGINS`).
-   API Flask `yfood-api` : toute la logique.
-   PostgreSQL `yfood-postgres`.
-   ArangoDB `yfood-arangodb`.
-   SeaweedFS `yfood-seaweedfs`.
-   Redpanda `yfood-redpanda`.
-   Redis `yfood-redis`.
-   Worker `yfood-worker` (validation Y-GPU, missions Y-Transit, reversements, copies WhatsApp, menus,
    réservations, sauvegardes, graphe).
-   Service comptable séparé `yfood-accounting` (+ worker), avec sa propre base.
-   Y-GPU (projet GPUServeur, réseau `opencore-ygpu`) : validation des fiches et conversation.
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

Les traitements longs, tels que validation Y-GPU, rapports, notifications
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

# 9. Worker Y-Food

**Conteneur :** `yfood-worker` (`python -m yfood.worker`, cycle de `WORKER_INTERVAL_SECONDS`).

Chaque étape est indépendante (une erreur n'arrête pas les suivantes) : expiration des réservations et des
propositions, alertes de commandes non confirmées, publication des menus, **validation Y-GPU** des plats
(`services/validation.py`) et des autres éléments (`services/reviews.py` / `socle/autoreview.py`),
**transmission et réconciliation des missions Y-Transit** (`services/transit.py`), **reversements**
(`services/settlement.py`), **copies WhatsApp** des notifications, relais de l'outbox vers Redpanda,
sauvegardes, projection du graphe ArangoDB. Tâches quotidiennes : abonnements, nettoyage, contrôle des
sauvegardes comptables.

# 10. Validation par Y-GPU

Y-Food ne contient ni modèle, ni inférence, ni entraînement, ni prompt, ni moteur de repli. Il n'utilise Y-GPU
que pour deux choses : la **validation** des éléments créés ou modifiés et la **conversation** (page de discussion
relayée vers le modèle dédié à Y-Food dans Y-GPU).

Client : `socle/ygpu_client.py` (`POST /validation/requests`, `GET /validation/requests/<id>`), rappel signé
(`POST /api/v1/ygpu/callback`, en-têtes `X-YGPU-Timestamp` / `X-YGPU-Signature`). Les photos sont transmises
par liens signés expirants (`/media/t/<clé>?exp=…&sig=…`, `socle/medialink.py`).

Entrées : textes de la fiche, liens des images, catégorie, contexte du vendeur, description du site
(alimentation ; contenu interdit aux mineurs refusé). Sorties : `accepted` | `rejected` | `review_required`,
motifs, constats ; un constat CRITIQUE vaut refus.

Effets : accepté → activé / publié ; refusé → créateur avisé des corrections ; indécis → « dashwood » avisé
(`/admin/a-trancher`) ; indisponible → nouvel essai espacé, dashwood avisé au-delà de
`validation.escalate_after_attempts`. Une fiche sans photo est refusée sans appel (`validation.require_image`).
La validation n'est pas facturée par Y-Food (facturation et contribution GPU : GPUServeur).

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
et ancienneté des files. - Durée des validations Y-GPU. - Temps de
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

``` text
Y-Food/
├── docker-compose.yml        # yfood-api, yfood-frontend, yfood-worker, comptabilité, données
├── dockerfiles/Dockerfile.app
├── requirements/             # app.txt, dev.txt
├── app/                      # API (Python)
│   ├── yfood/
│   │   ├── web/v1.py         # API applicative /api/v1 (front-end, mobile)
│   │   ├── web/api.py        # webhooks, appareils locaux, santé, métriques, rappel Y-GPU
│   │   ├── web/{public,pro,admin,auth}.py  # anciennes pages serveur (retirées au fur et à mesure)
│   │   ├── services/         # logique métier (checkout, paygate, settlement, transit, validation…)
│   │   ├── accounting/       # service comptable indépendant
│   │   └── socle/            # code commun Cons (copié par socle/sync.sh, ne pas modifier ici)
│   └── tests/
├── frontend/                 # front-end Vue (Vite), PWA, nginx
│   ├── src/{views,components}/
│   ├── nginx.conf, Dockerfile
│   └── package.json, package-lock.json
└── monitoring/
```

# 16. Variables d'environnement

`.env.example` documente les variables nécessaires : Flask et sécurité, PostgreSQL, ArangoDB, SeaweedFS,
Redpanda, Redis, Y-GPU (`YGPU_*`), Y-Transit (`YTRANSIT_*`, dont `YTRANSIT_PAYOUT_ACCOUNT`), paiements
(`PAYMENT_PROVIDER`, `PAYDUNYA_MODE`, `PAYDUNYA_MASTER_KEY`, `PAYDUNYA_PRIVATE_KEY`, `PAYDUNYA_TOKEN`),
front-end (`FRONTEND_BASE_URL`, `CORS_ORIGINS`, `API_TOKEN_TTL_DAYS`), Google (`GOOGLE_CLIENT_IDS`), WhatsApp
(`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_NOTIFY_TEMPLATE`), email et SMS, Prometheus.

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
9.  Les verdicts de Y-GPU sont liés à une version précise de fiche.
10. Y-Transit reste propriétaire de la sélection et de l'exécution des
    livraisons.
11. Les données historiques ne sont pas supprimées par une simple
    expiration d'abonnement.

# 19. Conclusion

Y-Food reprend un socle technique modulaire proche de Y-Shops, tout en
introduisant les entités et flux propres aux activités alimentaires.
L'intégration Y-Transit est isolée dans un adaptateur afin de préserver
l'indépendance des deux projets et de permettre leur évolution séparée.

# Annexe — API /api/v1 et front-end séparé (refonte v2, 2026-12)

`yfood-api` porte toute la logique ; `yfood-frontend` n'affiche que ce que l'API renvoie. Authentification :
`POST /api/v1/auth/google` (jeton d'identité Google vérifié : audience `GOOGLE_CLIENT_IDS`, émetteur,
expiration, email vérifié) ou `POST /auth/login` (identifiant du personnel) → jeton `yfu_…` révocable (une
connexion = un appareil, `login_sessions`). Enveloppe : `{success, code, message, data, error, request_id}`.

| Domaine | Routes principales |
|---|---|
| Profil | `GET/PATCH /me`, `POST /me/avatar`, `GET /me/notifications`, `POST /me/notifications/read` |
| Catalogue | `GET /catalog` (plats du jour de tous les restaurants), `GET /establishments`, `GET /establishments/<slug>`, `GET /referentials` |
| Panier | `POST /checkout/quote`, `POST /checkout` (en-tête `Idempotency-Key`), `GET /checkouts/<n°>?t=…`, `GET /me/checkouts`, `POST /orders/<n°>/cancel` |
| Paiement | `POST /webhooks/paydunya` (IPN vérifiée puis relecture de la facture), `GET/POST /payments/simulate/<jeton>` (simulation uniquement) |
| Pro | `GET /pro`, `POST /pro/structures`, `PATCH /pro/structures/<id>`, `POST /pro/establishments`, `…/<id>/{location,hours,modes,publish}` |
| Plats et menus | `GET/POST /pro/establishments/<id>/items`, `…/menus`, `PUT …/menus/<m>/entries`, `POST …/menus/<m>/publish` |
| Personnel | `GET/POST /pro/team`, `POST /pro/team/<m>/approve`, `POST /pro/team/<m>/status` |
| Postes | `GET /pro/establishments/<id>/orders?board=caisse|cuisine|service|retrait|livraison`, `POST …/orders/<o>/<action>` |
| Comptabilité | `GET …/accounting`, `GET/POST …/purchases`, `POST …/purchases/<p>/<action>`, `POST …/expenses`, `POST …/suppliers` |
| Administrateur | `GET /admin/to-decide`, `POST /admin/decide` |

Médias : chemins relatifs `/media/…` (le front-end web les relaie ; l'application mobile les préfixe de
l'adresse de l'API) ; images non publiques montrées à leur propriétaire par lien signé d'une heure.

Paiements centralisés : `services/checkout.py` (devis signé 15 min, panier → une commande par restaurant, un
paiement), `services/paygate.py` (PayDunya / simulation), `services/settlement.py` (répartition à la remise,
reversements groupés, remboursements). Comptes ajoutés : 4675 (dû par la plateforme à l'établissement), 4676,
5217, 7063, 7064 (livres de la plateforme, `scope_id = "platform"`).

Livraison : la demande à Y-Transit est enregistrée quand le plat est prêt (« livraison en cours de
traitement ») et transmise par le worker ; un panier multi-restaurants donne **une** mission avec plusieurs
points de collecte (`pickups`, chacun avec ses plats, photos, descriptions, quantités) et la destination
(épingle, repère, destinataire).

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
