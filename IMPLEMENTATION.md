# Y-Food — état de l'implémentation

Réécriture complète des cahiers des charges `README_1_FONCTIONNEL.md`, `README_2_OPERATIONNEL.md`,
`README_3_TECHNIQUE.md` et `README_4_LIVRAISON_Y_TRANSIT.md` sur l'architecture commune Cons
(Flask 3, SQLAlchemy 2, PostgreSQL, service comptable indépendant). Code dans `app/`.
L'ancien prototype (`food/`, `processing/`, `bootstrap/`, `teste/`, `dockerfiles/Dockerfile.*`,
`requirements/*.txt` hors `app.txt`/`dev.txt`) n'est plus utilisé ; il est conservé, avec son compose dans
`docker-compose.legacy.yml`, tant qu'il n'a pas été archivé.

## Démarrage

```bash
cp .env.example .env                       # remplir les secrets (déjà générés dans le .env existant)
docker stop yfood-api                      # l'ancienne interface occupe le port 5004
docker compose up -d --build               # projet compose « y-food », distinct de l'ancien « yfood »
# application : http://127.0.0.1:${APP_PORT:-5004}  (à placer derrière un reverse proxy HTTPS)
docker compose --profile events up -d      # facultatif : Redpanda (+ YF_KAFKA_BROKERS=redpanda:9092)
docker compose --profile monitoring up -d  # facultatif : Prometheus (fichier monitoring/token)
```

Services : `bootstrap` (schémas, paramètres versionnés, référentiels, compte d'administration, rôle
`yfood_outbox_reader`), `web`, `worker` (tâches planifiées + relais Kafka), `accounting` (API interne),
`accounting-worker` (consommation de l'outbox), `postgres`, `accounting-db`, `redis`.
Conteneurs en lecture seule, `cap_drop: ALL`, `no-new-privileges`, bases sur réseaux internes sans port publié.

## Couverture fonctionnelle

| Domaine | Implémentation |
|---|---|
| Comptes professionnels, qualification alimentaire, packages | `services/accounts.py`, `referentials.py`, `/admin/qualification`, `/admin/referentiels` |
| Établissements : fiche, horaires (plages passant minuit), ouverture forcée, publication, QR code | `accounts.py`, `/pro/<id>/parametres`, `/e/<slug>/qr.svg` |
| Équipe : postes standards et personnalisés, permissions par poste, historique d'affectations | `staff.py`, `access.py`, `/pro/<id>/equipe` |
| Catalogue, options, allergènes, menus du jour à quantités limitées, disponibilité commerciale | `catalog.py`, `/pro/<id>/catalogue`, `/pro/<id>/menus` |
| Validation IA des fiches (Workshop Cloud, repli moteur local), revue humaine motivée | `validation.py`, `/admin/validations` |
| Commande : sur place / à emporter / livraison, réservation temporaire des quantités, idempotence | `orders.py`, `/e/<slug>/panier`, `/e/<slug>/commander` |
| Caisse → cuisine → service / retrait / remise Y-Transit, 17 états, journal d'événements | `orders.py`, `/pro/<id>/caisse`, `cuisine`, `service`, `retrait`, `livraisons` |
| Propositions de modification au client (quantité, retrait, remplacement), expiration | `orders.propose/respond`, `/commande/<n>/proposition` |
| Annulations, refus, incidents, remise en stock, remboursements | `orders.py`, `payments.refund` |
| Paiements : caisse (rendu monnaie), Wave / Orange Money (webhook HMAC), paiement à la livraison, portefeuille GPU | `payments.py`, `/api/v1/webhooks/payments/<op>` |
| Livraison Y-Transit (README 4) : devis, mission idempotente `yfood-<commande>`, webhooks signés, réessais, rapprochement, note du livreur | `transit.py`, `/api/v1/webhooks/ytransit`, `/admin/transit` |
| Stocks : ingrédients, unités convertibles, lots FEFO et péremptions, recettes, décrémentation auto, inventaires | `inventory.py`, `/pro/<id>/stocks` |
| Achats, fournisseurs, factures jointes, dépenses | `inventory.py`, `/pro/<id>/achats` |
| Approvisionnement entre professionnels (tarifs par volume, conditions figées, messagerie, réception en stock, règlement) | `supply.py`, `/pro/<id>/approvisionnement` |
| Avis (une fois par commande), favoris, modération | `quality.py`, `/admin/avis` |
| Statistiques (visites, conversion, délais, produits) | `stats.py`, `/pro/<id>/statistiques` |
| Abonnements, relevés IA, paiements plateforme vérifiés par une autre personne | `accounts.py`, `payments.py`, `/admin/paiements` |

## Exigences communes Cons

- **Comptabilité type Y-Shops** : service indépendant (`yfood/accounting/`), partie double, journal chaîné
  SHA-256, contre-passations, idempotence par événement, clôtures quotidiennes signées HMAC, anomalies.
  Vues : établissement (`/pro/<id>/comptabilite`), consolidé propriétaire (`/pro/consolide`),
  plateforme (`/admin/comptabilite`). Frais de livraison = dette envers Y-Transit, jamais un revenu de
  l'établissement ; frais de service = dette envers Y-Food.
- **Allocation GPU** : inscription, pause / reprise / révocation (`/compte/gpu`), contributions payées
  poussées par Workshop Cloud (`POST /api/v1/gpu/contributions`, jeton de service, idempotent), portefeuille
  séparé utilisable pour payer une commande, retraits validés par la finance.
- **Gestion locale hors ligne** : appareils enregistrés (`/pro/<id>/appareils`, jeton affiché une fois,
  stocké haché), `GET /api/v1/local/snapshot`, `POST /api/v1/local/sync` (lot idempotent, clé unique par
  opération, conflits renvoyés sans effet, permissions du poste réévaluées à chaque synchronisation).
- **Bus d'événements** : outbox transactionnelle relayée vers Redpanda (`KAFKA_TOPIC`) quand configuré.

## Vérifications

- 19 tests verts sur SQLite et sur PostgreSQL 16 : rendu de toutes les pages (public, pro, admin,
  comptable restreint), parcours retrait complet avec écritures comptables, permissions par poste,
  propositions acceptées / refusées, quantités limitées et réservations, menus du jour, webhook de paiement
  signé et rejoué, remboursement, livraison Y-Transit (webhooks signés, doublons, mission unique, réessai
  après panne), synchronisation locale idempotente et révocation, contributions GPU et paiement par
  portefeuille, achats / pertes / inventaire, approvisionnement B2B, pipeline de validation, isolation.
- Pile complète lancée dans un projet compose isolé (`yfood-verify`, port 5904, supprimé ensuite) :
  commande → confirmation → préparation → encaissement → retrait ; vente reçue par le service comptable via le
  rôle de lecture de l'outbox ; intégrité du journal sans problème ; toutes les pages pro en 200.
- Revue de sécurité : CSP sans script inline, CSRF, en-têtes de sécurité, redirections internes uniquement,
  prix et frais recalculés côté serveur, suivi de commande par jeton (comparaison à temps constant), clés
  d'idempotence sans fuite de jeton, fichiers privés (factures) réservés au poste achats, signatures HMAC
  à temps constant, montant du webhook de paiement contrôlé, rôle PostgreSQL créé sans concaténation,
  clé de limitation des appareils dérivée du jeton (jamais stocké en clair dans Redis), téléphones du livreur
  non conservés, limites de débit (connexion, inscription, commande, API).

## Reste à faire / limites

- Remplacement des anciens conteneurs `yfood-*` : à faire par l'utilisateur (voir Démarrage).
- Raccordement Y-Transit réel : créer une application partenaire dans la console Y-Transit, puis renseigner
  `YTRANSIT_URL`, `YTRANSIT_API_KEY`, `YTRANSIT_WEBHOOK_SECRET`.
- Validation IA spécialisée : moteur local tant que GPUServeur n'est pas terminé (aucun montant facturé sur
  un échec).
