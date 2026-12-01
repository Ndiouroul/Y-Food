# y-food — démarrage local (reconstruction)

> ⚠️ **Configuration déduite de l'arborescence.** Les fichiers source étaient
> absents. Les noms de modules, collections ArangoDB, buckets SeaweedFS et
> topics Kafka restent à confirmer.

## Ce que le projet contient

- `bootstrap/` : bootstrap cœur (config, factory, init_bootstrap)
- `food/` : application Flask (domaine, application, infra, routes, templates)
- `food/bootstrap/` : second bootstrap, propre à l'interface web
- `processing/` : worker de traitement des commandes
- `dags/` + `storage/airflow/` : pipelines Airflow
- `solver/` : solveur d'optimisation (ortools probable)
- `delivery/` : traitement des livraisons

## Bases de données

| Service | Rôle | Port hôte |
|---|---|---|
| PostgreSQL | transactions et données relationnelles | `5433` |
| ArangoDB | graphe métier (collections + arêtes) | `8530` |
| SeaweedFS (S3) | images, documents, médias | `8334` |
| Application | API / interface web | `8001` |
| Redpanda | événements de domaine | `9093` |

## Fichiers ajoutés

```
Y-Food/
├── docker-compose.yml          # PostgreSQL + ArangoDB + SeaweedFS + Redpanda + application
├── dockerfiles/
│   └── Dockerfile              # image Python 3.12, requirements/prod.txt
├── requirements/
│   ├── base.txt                # socle commun (SQLAlchemy, Arango, boto3, Kafka, ...)
│   └── prod.txt                # -r base.txt
├── .env.example
├── .dockerignore
├── seaweedfs-s3.json           # identifiants S3 de développement
└── README.md
```

## Démarrage

```bash
cd Y-Food
cp .env.example .env
docker compose up -d --build
```

Vérifications :

```bash
docker compose ps
curl http://localhost:8001/health
docker compose logs -f food
```

Arrêt :

```bash
docker compose down          # conserve les volumes
docker compose down -v       # supprime les données locales
```

## Bootstrap

Le module `bootstrap/` initialise, dans cet ordre :

1. attente de PostgreSQL, ArangoDB et SeaweedFS ;
2. migrations PostgreSQL (Alembic si `alembic.ini`, sinon scripts SQL) ;
3. base, collections et graphe ArangoDB ;
4. buckets SeaweedFS ;
5. topics Kafka (si `TOPICS` est renseigné) ;
6. fabrique de sessions SQLAlchemy.

Le point d'entrée appelle `initialize()` au démarrage. En cas d'échec, le
démarrage reste tolérant sauf si `BOOTSTRAP_STRICT=true`.

## Hypothèses à confirmer

- Le graphe ArangoDB `food` et ses collections sont des hypothèses.
- Airflow et le solveur ne sont pas démarrés par le compose par défaut.
- Le second bootstrap `food/bootstrap/` reste à raccorder au vrai code.

## Identifiants de développement

- PostgreSQL : `cons` / `cons` ; SeaweedFS : `cons` / `cons-secret`.
- Ces valeurs sont dupliquées dans `docker-compose.yml`, `.env.example` et
  `seaweedfs-s3.json` : les modifier ensemble.
- Si `POSTGRES_PASSWORD` change, mettre aussi `POSTGRES_DSN` à jour.

## État attendu aujourd'hui

- PostgreSQL, ArangoDB, SeaweedFS et Redpanda démarrent.
- L'application et le worker démarrent avec un point d'entrée **placeholder**
  (`/health` seulement).
- Les collections, buckets et topics réels ne seront créés qu'après
  confirmation des noms et raccordement du vrai code métier.
