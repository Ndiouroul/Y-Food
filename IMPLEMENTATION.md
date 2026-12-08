# Y-Food — état de l'implémentation

Implémentation des cahiers des charges `README_1_FONCTIONNEL.md`, `README_2_OPERATIONNEL.md`,
`README_3_TECHNIQUE.md` et `README_4_LIVRAISON_Y_TRANSIT.md` sur l'architecture commune Cons
(Flask 3, SQLAlchemy 2, PostgreSQL, service comptable indépendant).

- `app/` : **yfood-api** — toute la logique (API `/api/v1`, webhooks, médias, worker, comptabilité).
- `frontend/` : **yfood-frontend** — affichage uniquement (Vue 3 + Vite, PWA, nginx). L'application mobile
  sera produite par le projet **Y-Mobile** (Capacitor) à partir de ce front-end.

L'ancien prototype (`food/`, `processing/`, `bootstrap/`, ancien compose et anciens Dockerfiles) a été retiré
du dépôt (refonte v2). Restent sur le disque, hors suivi git, des fichiers `__pycache__` de ces dossiers et des
journaux Airflow (`storage/airflow`) : à supprimer à la main si plus utiles.

## Démarrage

Ports : 5000 à 5007 sont réservés aux portes d'entrée (front-end) des projets Cons ; Y-Food = 5004.
L'API écoute sur 50084. Y-GPU joint l'API par le réseau Docker (`y-food:8000`), sans passer par ces ports.

```bash
cp .env.example .env                        # remplir les secrets (openssl rand -hex 32)
docker compose up -d --build                # projet compose « y-food »
# Front-end (porte d'entrée) : http://127.0.0.1:${FRONT_PORT:-5004}  (relaie /api et /media vers l'API)
# API (logique métier)        : http://127.0.0.1:${APP_PORT:-50084}  (anciennes pages serveur, webhooks)
docker compose --profile events up -d       # facultatif : Redpanda (+ YF_KAFKA_BROKERS=yfood-redpanda:9092)
docker compose --profile monitoring up -d   # facultatif : Prometheus (fichier monitoring/token)
```

Le conteneur `yfood-web` des versions précédentes s'appelle désormais `yfood-api` :
`docker compose up -d --remove-orphans` retire l'ancien nom.

Services : `yfood-bootstrap` (schémas et migrations, paramètres versionnés, référentiels, compte « dashwood »,
rôle `yfood_outbox_reader`), `yfood-api`, `yfood-frontend`, `yfood-worker`, `yfood-accounting`
(+ `yfood-accounting-worker`), PostgreSQL ×2, Redis, ArangoDB, SeaweedFS.
Conteneurs en lecture seule, `no-new-privileges`, bases sur réseaux internes sans port publié.

## Refonte v2 (décembre 2026)

| Sujet | Implémentation |
|---|---|
| Aucun modèle dans Y-Food : validation par Y-GPU seulement (activé au verdict, créateur avisé, « dashwood » tranche les cas indécis) | `services/validation.py` (plats), `services/reviews.py` + `socle/autoreview.py` (structure, établissement, menus…), `/api/v1/ygpu/callback` |
| Connexion Google (jeton d'identité vérifié), jetons d'accès `yfu_…` révocables | `services/identity.google_sign_in`, `issue_api_token`, `web/v1.py` |
| Profil, « devenir revendeur », structure (coordonnées propres, RC facultatif), établissements | `identity.update_profile`, `accounts.become_seller`, `accounts.update_structure` |
| Personnel : ajout par le propriétaire (actif) ou par un gérant (en attente d'approbation), plusieurs restaurants | `services/staff.py` (`invite`, `approve`, `team`) |
| Panier multi-restaurants : devis signé, une commande par restaurant, un seul paiement | `services/checkout.py` |
| Paiements centralisés : PayDunya (IPN vérifiée + relecture), simulation pour les essais | `services/paygate.py`, `/api/v1/webhooks/paydunya`, `/api/v1/payments/simulate/<jeton>` |
| Commission plateforme (plats, livraison), répartition à la remise, reversements groupés, remboursements automatiques | `services/settlement.py`, paramètres `payments.*` |
| Livraison asynchrone, une mission multi-collecte par panier, destination avec épingle et repère | `services/transit.py` (`request_for`, `group_ready`, `regroup`, `cancel_group`) |
| Annulation libre tant que la caisse n'a pas validé | `orders.cancel_by_customer` |
| WhatsApp : copies des notifications importantes (worker) | `common.notify(..., whatsapp=True)`, `common.send_whatsapp_pending`, `socle/whatsapp.send_template` |
| API applicative complète pour le front-end et le mobile, CORS sur liste blanche | `web/v1.py`, `yfood/__init__.py` |
| Front-end Vue : accueil (1re visite) → catalogue, panier avec carte, paiement (simulation), suivi, pro, postes, « À trancher » | `frontend/src/` |
| Plats génériques (nom, catégorie, nature, prix, unité de vente, photos, ingrédients, description, halal) — plus de rubriques ni d'heures au niveau du plat | `catalog.save_item` |
| Menus (petit-déjeuner, déjeuner, dîner, menu du jour…) : sélection de plats, import depuis un autre menu, plage horaire quotidienne (peut passer minuit), dates facultatives ; hors horaire le menu est retiré de la vente | `catalog.save_menu`, `menu_open`, `current_menus`, onglet « Menus » du front-end |
| Un plat de restaurant ne se vend qu'à travers un menu ouvert (rattachement automatique si le client n'indique pas le menu) ; le catalogue B2B des fournisseurs reste permanent | `orders.price_line`, `catalog.open_entry` |
| Menus réservés aux restaurants ; bars, glaciers, pâtisseries, cafés, commerces et fournisseurs publient leurs produits directement | `referentials.MENU_ACTIVITIES`, `uses_menus`, `catalog.save_item` |
| Packages de visibilité : Classique (gratuit, 1 menu en ligne à la fois, 3 menus, 8 plats/menu), Extra 5 000, Supérieur 10 000, Élite 15 000 F/mois (3 menus en ligne à la fois) ; payés en ligne ; à l'expiration, retour au Classique et menus en trop repassés en brouillon. **Le package est contracté par établissement** (pas par structure) : onglet « Package » de l'établissement ; son prix est imputé à la comptabilité de l'établissement (6228, `subscription.charged`). Migration 0017 : les abonnements existants passent au plus ancien établissement | `referentials.DEFAULT_PLANS`, `accounts.request_subscription`, `enforce_capacity`, `/pro/establishments/<id>/plan` |
| Package caché **Privilège** (au-dessus de tous en tout point, jamais proposé) : accordé ou retiré uniquement par le compte administrateur système (dashwood), page « 💎 Packages » | `referentials.HIDDEN_PLAN`, `accounts.grant_plan`, `revoke_grant`, `/admin/establishments` |
| Comptabilité séparée par établissement : ventes, achats, dépenses et package imputés à un établissement précis (`scope_id`) ; onglet « Comptabilité » de l'établissement | `accounting/chart.py`, `Accounting.vue` |
| Votes : un vote par compte (retirable, pas pour son propre établissement) ; échelle relative de 0 à 9 étoiles par demi-étoile (le plus voté = 9, 0 vote = 0) ; le classement suit le package puis les votes | `services/votes.py`, `POST /establishments/<slug>/vote`, `Stars.vue` |
| Recherche et accueil : plats des packages Élite d'abord, puis Supérieur, Extra, Classique ; recherche par plat, ingrédient ou établissement | `accounts.search`, `/api/v1/catalog` |
| Espace de l'établissement : couverture, logo, code QR, tous ses menus (servis ou non à cette heure) et produits, abonnement, avis, horaires | `/api/v1/establishments/<slug>` (+ `/qr.svg`, `/follow`), `frontend/src/views/Restaurant.vue` |
| Cuisine d'origine du plat (24 cuisines : sénégalaise, malienne, chinoise, française, américaine…) : filtre et recherche | `referentials.CUISINES`, `/api/v1/catalog?cuisine=` |
| Image refusée par Y-GPU (indécente, sans rapport avec la description) : supprimée de la fiche et du stockage dès le verdict (rang lu dans le constat : « deuxième image »…), la prochaine envoyée la remplace ; logo et couverture de la structure ou de l'établissement de même, sans relancer de revue | `validation.drop_rejected_images`, `reviews.drop_rejected_media`, `storage.delete` |
| Verdict affiché sans recharger : la page pro se rafraîchit toutes les 5 s tant qu'un élément attend Y-GPU, puis montre le nouvel état ou les motifs du refus | `validation.last_verdict`, `reviews.verdict`, `composables/poll.js`, `EstablishmentEdit.vue`, `Structure.vue` |
| Frais de livraison calculés localement : vol d'oiseau × 1,5 (haversine), position du navigateur sans carte, lieux de livraison enregistrés (« Chez moi », « Travail »…) | `transit.distance_km`, `estimate_route`, `services/places.py`, `/api/v1/me/places` |
| Fiche détaillée d'un plat, catalogue de tous les plats des menus publiés | `/api/v1/dishes/<id>`, `/api/v1/catalog`, `DishCard.vue`, `DishDetail.vue` |
| Établissements suivis par le client affichés avant tout le reste ; abonnés limités par package (Classique 100, Extra 5 000, Supérieur 50 000, Élite illimité) | `quality.followed_ids`, `quality.toggle_favorite` |
| Adresses e-mail contrôlées (format, faute de frappe, domaine jetable ou réservé, déjà utilisée) avec la cause affichée ; invitation non partie → avertissement et notification à la personne qui invite ; lien d'activation vers la page `/activation/<code>` du front-end ; liens des e-mails de notification vers le front-end | `services/emails.py`, `mailer.deliver`, `staff.invite`, `/api/v1/auth/activation/<code>` |
| Comptabilité : comptes 4675/4676/5217/7063/7064, livres de la plateforme (`scope_id = platform`) | `accounting/chart.py` |

| Commande sans compte : nom, téléphone et position (le client accepte d'être localisé pour la livraison) ; numéro de commande, plats, nom, téléphone et position enregistrés | `checkout.place`, `transit.destination`, page « Panier » |
| Frais de livraison calculés par Y-Food : vol d'oiseau × 1,5 (restaurants du plus éloigné au plus proche, puis client) ; 500 F + 150 F/km + 200 F par restaurant en plus, arrondi aux 50 F, 30 km au plus (paramètres `transit.*`) | `transit.estimate_route`, `settings.DEFAULTS` |
| Structure = identité seulement (nom, logo, couverture, adresse, position, téléphone, email, NINEA, registre de commerce) ; le type (restaurant, fast-food, pizzeria, dibiterie, bar, glacier…) se choisit par établissement | `accounts.become_seller`, `create_establishment`, pages « Devenir revendeur », « Structure », « Établissements » |
| Barre de navigation sur toutes les pages (Accueil, Tableau de bord, Catalogue, Connexion / Créer un compte / Déconnexion) ; connexion par pseudo + mot de passe, e-mail réservé à l'inscription et au mot de passe oublié | `frontend/src/App.vue`, `views/Dashboard.vue`, `/api/v1/auth/password/*` |

Migrations : `0006` à `0016` (`services/platform.py`).

## Couverture fonctionnelle (existant conservé)

| Domaine | Implémentation |
|---|---|
| Établissements : fiche, horaires (plages passant minuit), ouverture forcée, publication automatique, QR code | `accounts.py` |
| Équipe : postes standards et personnalisés, permissions par poste, historique d'affectations | `staff.py`, `access.py` |
| Catalogue, menus (quantité et prix propres au menu restent possibles par l'API), disponibilité commerciale | `catalog.py` |
| Commande : sur place / à emporter / livraison, réservation temporaire des quantités, idempotence | `orders.py`, `checkout.py` |
| Caisse → cuisine → service / retrait / remise Y-Transit, journal d'événements | `orders.py`, postes du front-end |
| Propositions de modification au client, annulations, refus, incidents, remise en stock | `orders.py` |
| Stocks : ingrédients, lots et péremptions, recettes, inventaires ; achats, fournisseurs, dépenses | `inventory.py` |
| Approvisionnement entre professionnels | `supply.py` (pages serveur `/pro/<id>/approvisionnement`) |
| Avis, favoris, statistiques, abonnements | `quality.py`, `stats.py`, `accounts.py` |
| Gestion locale hors ligne (appareils, instantané, synchronisation idempotente) | `local.py`, `/api/v1/local/*` |
| Comptabilité indépendante (partie double, journal chaîné, clôtures signées, anomalies) | `yfood/accounting/` |

Les anciennes pages serveur (`/pro`, `/admin`, pages publiques) restent servies par l'API le temps que le
front-end couvre aussi les stocks, l'approvisionnement B2B et l'administration (paramètres, référentiels,
observabilité) ; elles seront retirées ensuite.

## Vérifications

- 84 tests verts (SQLite) : dont panier multi-restaurants de bout en bout (devis, paiement simulé, attente du
  dernier restaurant, mission unique à deux collectes, répartition, reversements, livres de la plateforme
  équilibrés), annulation avant caisse avec remboursement et départ de la livraison, échec de paiement,
  connexion Google, profil requis pour devenir revendeur, approbation du personnel, copies WhatsApp, parcours
  complet par l'API `/api/v1` (jeton Bearer, révocation), validation Y-GPU (acceptée, refusée, indécise →
  dashwood, indisponible, rappel, photo refusée supprimée, logo/couverture refusés supprimés).
- Front-end : construction Docker (`node:22-alpine` → `nginx:1.27-alpine`) réussie ; SPA, manifeste et relais
  `/api` vérifiés ; en-têtes de sécurité (CSP) présents.

## Reste à faire / limites

- **PayDunya** : l'adaptateur suit l'API publique connue ; à vérifier avec la documentation et les clés fournies
  par PayDunya (adresses, champs, modes de retrait) avant de passer `PAYMENT_PROVIDER=paydunya`.
- **Y-Transit** : accepter `pickups` (multi-collecte) et le supplément par arrêt, OSRM, acceptation « tout ou
  rien », WhatsApp des livreurs, prime automatique — phase Y-Transit. Raccordement : créer l'application
  partenaire dans la console Y-Transit puis renseigner `YTRANSIT_URL`, `YTRANSIT_API_KEY`,
  `YTRANSIT_WEBHOOK_SECRET`, `YTRANSIT_PAYOUT_ACCOUNT`.
- **Google** : créer l'identifiant client OAuth (application Web, origine = `FRONTEND_BASE_URL`) →
  `GOOGLE_CLIENT_IDS`.
- **WhatsApp** : faire valider par Meta le modèle utilitaire « notification » (3 paramètres).
- **Conversation** (page de discussion relayée vers le modèle Y-Food de Y-GPU) : à brancher quand l'API de
  conversation de GPUServeur sera prête.
- Le panier d'une commande « paiement à la livraison » n'existe que dans l'ancien parcours serveur.
