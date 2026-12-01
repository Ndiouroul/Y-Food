import os
import secrets
import time
import uuid

from factory.factory_postgres import PostgresFactory
from config.postgres import PostgresConfig
from werkzeug.security import generate_password_hash


class PostgresInitializer:

    # Tables temporelles -> (colonne_temps, chunk_time_interval)
    TIMESCALE_TABLES = {
        "order_status_history": ("changed_at", "1 month"),
        "delivery_status_history": ("changed_at", "1 month"),
        "delivery_positions": ("recorded_at", "1 day"),
        "order_events": ("occurred_at", "7 days"),
        "user_events": ("occurred_at", "7 days"),
        "product_view_events": ("occurred_at", "7 days"),
    }

    def __init__(self):
        self.config = PostgresConfig()
        self.conn = None
        self.cursor = None

    # ------------------------------------------------------------------
    # 1. CREATE DATABASE (ADMIN LEVEL)
    # ------------------------------------------------------------------
    def create_database_if_not_exists(self):
        print("🔐 Checking database existence...")

        admin_config = PostgresConfig()
        admin_config.database = self.config.admin_database

        admin_conn = PostgresFactory.create_connection(admin_config)
        admin_conn.autocommit = True
        admin_cursor = admin_conn.cursor()

        db_name = self.config.database

        admin_cursor.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)
        )
        exists = admin_cursor.fetchone()

        if not exists:
            print(f"🆕 Creating database: {db_name}")
            admin_cursor.execute("CREATE DATABASE " + db_name)
        else:
            print(f"✅ Database already exists: {db_name}")

        admin_cursor.close()
        admin_conn.close()

    # ------------------------------------------------------------------
    # 2. CONNECT TO APP DATABASE
    # ------------------------------------------------------------------
    def connect_app_db(self):
        print("🔗 Connecting to application database...")
        self.conn = PostgresFactory.create_connection(self.config)
        self.cursor = self.conn.cursor()

    # ------------------------------------------------------------------
    # Helpers d'idempotence pour ce que PostgreSQL ne gère pas nativement
    # avec IF NOT EXISTS (contraintes nommées).
    # ------------------------------------------------------------------
    def _constraint_exists(self, table_name, constraint_name):
        self.cursor.execute(
            """
            SELECT 1
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            WHERE t.relname = %s AND c.conname = %s
            """,
            (table_name, constraint_name),
        )
        return self.cursor.fetchone() is not None

    def _add_constraint_if_not_exists(self, table_name, constraint_name, constraint_sql):
        if not self._constraint_exists(table_name, constraint_name):
            self.cursor.execute(
                f"ALTER TABLE {table_name} ADD CONSTRAINT {constraint_name} {constraint_sql};"
            )

    def _column_exists(self, table_name, column_name):
        self.cursor.execute(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s AND column_name = %s
            """,
            (table_name, column_name),
        )
        return self.cursor.fetchone() is not None

    def _table_exists(self, table_name):
        self.cursor.execute(
            """
            SELECT EXISTS (
                SELECT FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = %s
            );
            """,
            (table_name,),
        )
        return self.cursor.fetchone()[0]

    # ------------------------------------------------------------------
    # 3. EXTENSIONS
    # ------------------------------------------------------------------
    def ensure_extensions(self):
        print("⚡ Ensuring required extensions...")
        # timescaledb : hypertables pour les données temporelles
        self.cursor.execute("CREATE EXTENSION IF NOT EXISTS timescaledb;")
        # pgcrypto : fournit gen_random_uuid() de façon portable (utile même sur PG < 13)
        self.cursor.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")

    # ------------------------------------------------------------------
    # 4. SCHEMA CREATION
    # ------------------------------------------------------------------
    def ensure_schema(self):
        self._ensure_users_table()
        self._ensure_reference_tables()
        self._ensure_establishment_tables()
        self._ensure_product_tables()
        self._ensure_order_tables()
        self._ensure_delivery_driver_tables()
        self._ensure_delivery_tables()
        self._ensure_timescale_tables()

    # -- 4.a users --------------------------------------------------------
    def _ensure_users_table(self):
        if not self._table_exists("users"):
            print("✨ Creating table: users")
            self.cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS users(
                    user_matricule VARCHAR(50) PRIMARY KEY,
                    email VARCHAR(255) UNIQUE NOT NULL,
                    pseudo VARCHAR(30) UNIQUE NOT NULL,
                    telephone VARCHAR(20),
                    user_role VARCHAR(10),
                    password TEXT NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
        else:
            print("✅ Table exists: users")

        # Extensions non destructives de la table existante (idempotent).
        self.cursor.execute("ALTER TABLE users ALTER COLUMN telephone TYPE VARCHAR(20);")
        self.cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS role_id INTEGER;")
        self.cursor.execute(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS status VARCHAR(15) DEFAULT 'active';"
        )
        self.cursor.execute(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS full_name VARCHAR(150);"
        )
        self.cursor.execute(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP;"
        )
        # FK vers roles ajoutée plus bas (après création de la table roles),
        # dans _ensure_reference_tables(), pour respecter l'ordre de dépendance.

    # -- 4.b Tables de référence (petits volumes, normalisées) ---------
    def _ensure_reference_tables(self):
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS roles(
                id SERIAL PRIMARY KEY,
                code VARCHAR(30) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                description TEXT
            );
            """
        )

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS establishment_types(
                id SERIAL PRIMARY KEY,
                code VARCHAR(40) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                description TEXT
            );
            """
        )

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS product_types(
                id SERIAL PRIMARY KEY,
                code VARCHAR(40) UNIQUE NOT NULL,
                label VARCHAR(100) NOT NULL,
                description TEXT
            );
            """
        )

        # Cuisines / nationalités, hiérarchie optionnelle
        # (ex: Afrique -> Sénégal -> cuisine sénégalaise)
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS cuisines(
                id SERIAL PRIMARY KEY,
                code VARCHAR(60) UNIQUE NOT NULL,
                name VARCHAR(100) NOT NULL,
                level VARCHAR(20) NOT NULL DEFAULT 'cuisine'
                    CHECK (level IN ('continent', 'country', 'cuisine')),
                parent_id INTEGER
            );
            """
        )
        self._add_constraint_if_not_exists(
            "cuisines",
            "fk_cuisines_parent",
            "FOREIGN KEY (parent_id) REFERENCES cuisines(id) ON DELETE SET NULL",
        )

        # Catégories produit, hiérarchie optionnelle (ex: Grillades -> Poulet grillé)
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS categories(
                id SERIAL PRIMARY KEY,
                code VARCHAR(60) UNIQUE NOT NULL,
                name VARCHAR(100) NOT NULL,
                parent_id INTEGER
            );
            """
        )
        self._add_constraint_if_not_exists(
            "categories",
            "fk_categories_parent",
            "FOREIGN KEY (parent_id) REFERENCES categories(id) ON DELETE SET NULL",
        )

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ingredients(
                id BIGSERIAL PRIMARY KEY,
                name VARCHAR(100) UNIQUE NOT NULL,
                is_common_allergen BOOLEAN NOT NULL DEFAULT FALSE,
                allergen_group VARCHAR(50)
            );
            """
        )

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS order_statuses(
                id SERIAL PRIMARY KEY,
                code VARCHAR(20) UNIQUE NOT NULL,
                label VARCHAR(50) NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_terminal BOOLEAN NOT NULL DEFAULT FALSE
            );
            """
        )

        # Maintenant que `roles` existe, on peut sécuriser la FK sur users.role_id
        self._add_constraint_if_not_exists(
            "users",
            "fk_users_role",
            "FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE SET NULL",
        )

    # -- 4.c Établissements ---------------------------------------------
    def _ensure_establishment_tables(self):
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS establishments(
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                name VARCHAR(150) NOT NULL,
                establishment_type_id INTEGER NOT NULL,
                description TEXT,
                phone VARCHAR(20),
                email VARCHAR(255),
                address TEXT,
                latitude NUMERIC(9, 6),
                longitude NUMERIC(9, 6),
                status VARCHAR(15) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'inactive', 'pending', 'suspended')),
                opening_hours JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
        self._add_constraint_if_not_exists(
            "establishments",
            "fk_establishments_type",
            "FOREIGN KEY (establishment_type_id) REFERENCES establishment_types(id) ON DELETE RESTRICT",
        )

        # Rattachement d'un utilisateur à un ou plusieurs établissements selon son rôle
        # (owner, manager, employee, delivery). Table de liaison plutôt qu'une colonne unique,
        # car un utilisateur peut être manager de plusieurs établissements et vice-versa.
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS establishment_staff(
                id BIGSERIAL PRIMARY KEY,
                establishment_id UUID NOT NULL,
                user_id VARCHAR(50) NOT NULL,
                role_id INTEGER NOT NULL,
                status VARCHAR(15) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'inactive')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                UNIQUE (establishment_id, user_id, role_id)
            );
            """
        )
        self._add_constraint_if_not_exists(
            "establishment_staff",
            "fk_staff_establishment",
            "FOREIGN KEY (establishment_id) REFERENCES establishments(id) ON DELETE CASCADE",
        )
        self._add_constraint_if_not_exists(
            "establishment_staff",
            "fk_staff_user",
            "FOREIGN KEY (user_id) REFERENCES users(user_matricule) ON DELETE CASCADE",
        )
        self._add_constraint_if_not_exists(
            "establishment_staff",
            "fk_staff_role",
            "FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE RESTRICT",
        )

    # -- 4.d Produits -----------------------------------------------------
    def _ensure_product_tables(self):
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS products(
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                establishment_id UUID NOT NULL,
                product_type_id INTEGER NOT NULL,
                cuisine_id INTEGER,
                name VARCHAR(150) NOT NULL,
                description TEXT,
                base_price NUMERIC(12, 2) NOT NULL CHECK (base_price >= 0),
                currency VARCHAR(3) NOT NULL DEFAULT 'XOF',
                is_available BOOLEAN NOT NULL DEFAULT TRUE,
                status VARCHAR(15) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'inactive', 'draft', 'archived')),
                image_url TEXT,
                nutritional_info JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
        self._add_constraint_if_not_exists(
            "products",
            "fk_products_establishment",
            "FOREIGN KEY (establishment_id) REFERENCES establishments(id) ON DELETE CASCADE",
        )
        self._add_constraint_if_not_exists(
            "products",
            "fk_products_type",
            "FOREIGN KEY (product_type_id) REFERENCES product_types(id) ON DELETE RESTRICT",
        )
        self._add_constraint_if_not_exists(
            "products",
            "fk_products_cuisine",
            "FOREIGN KEY (cuisine_id) REFERENCES cuisines(id) ON DELETE SET NULL",
        )

        # Produit <-> catégories (many-to-many : un plat peut être "grillade" ET "fast-food")
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS product_categories(
                product_id UUID NOT NULL,
                category_id INTEGER NOT NULL,
                PRIMARY KEY (product_id, category_id)
            );
            """
        )
        self._add_constraint_if_not_exists(
            "product_categories",
            "fk_pc_product",
            "FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE",
        )
        self._add_constraint_if_not_exists(
            "product_categories",
            "fk_pc_category",
            "FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE",
        )

        # Produit <-> ingrédients (base pour recherche par ingrédient / allergies / exclusions)
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS product_ingredients(
                product_id UUID NOT NULL,
                ingredient_id BIGINT NOT NULL,
                note VARCHAR(100),
                PRIMARY KEY (product_id, ingredient_id)
            );
            """
        )
        self._add_constraint_if_not_exists(
            "product_ingredients",
            "fk_pi_product",
            "FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE",
        )
        self._add_constraint_if_not_exists(
            "product_ingredients",
            "fk_pi_ingredient",
            "FOREIGN KEY (ingredient_id) REFERENCES ingredients(id) ON DELETE CASCADE",
        )

        # Variantes (ex: taille, portion) avec leur propre prix
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS product_variants(
                id BIGSERIAL PRIMARY KEY,
                product_id UUID NOT NULL,
                name VARCHAR(100) NOT NULL,
                price NUMERIC(12, 2) NOT NULL CHECK (price >= 0),
                is_default BOOLEAN NOT NULL DEFAULT FALSE,
                status VARCHAR(15) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'inactive')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
        self._add_constraint_if_not_exists(
            "product_variants",
            "fk_variants_product",
            "FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE",
        )

    # -- 4.e Commandes ------------------------------------------------
    def _ensure_order_tables(self):
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS orders(
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                order_number VARCHAR(30) UNIQUE NOT NULL,
                user_id VARCHAR(50) NOT NULL,
                establishment_id UUID NOT NULL,
                status_id INTEGER NOT NULL,
                subtotal NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (subtotal >= 0),
                delivery_fee NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (delivery_fee >= 0),
                total NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (total >= 0),
                currency VARCHAR(3) NOT NULL DEFAULT 'XOF',
                delivery_address TEXT,
                delivery_latitude NUMERIC(9, 6),
                delivery_longitude NUMERIC(9, 6),
                notes TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
        # RESTRICT (et non CASCADE) : on ne doit jamais pouvoir supprimer un utilisateur ou un
        # établissement s'il reste des commandes historiques qui y font référence.
        self._add_constraint_if_not_exists(
            "orders",
            "fk_orders_user",
            "FOREIGN KEY (user_id) REFERENCES users(user_matricule) ON DELETE RESTRICT",
        )
        self._add_constraint_if_not_exists(
            "orders",
            "fk_orders_establishment",
            "FOREIGN KEY (establishment_id) REFERENCES establishments(id) ON DELETE RESTRICT",
        )
        self._add_constraint_if_not_exists(
            "orders",
            "fk_orders_status",
            "FOREIGN KEY (status_id) REFERENCES order_statuses(id) ON DELETE RESTRICT",
        )

        # order_items fige le prix au moment de la commande (product_name_snapshot /
        # unit_price_snapshot) : même si products.base_price change ensuite, ou si le produit
        # est supprimé, la commande garde son affichage historique correct.
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS order_items(
                id BIGSERIAL PRIMARY KEY,
                order_id UUID NOT NULL,
                product_id UUID,
                variant_id BIGINT,
                product_name_snapshot VARCHAR(150) NOT NULL,
                unit_price_snapshot NUMERIC(12, 2) NOT NULL CHECK (unit_price_snapshot >= 0),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                subtotal NUMERIC(12, 2) NOT NULL CHECK (subtotal >= 0),
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
        self._add_constraint_if_not_exists(
            "order_items",
            "fk_items_order",
            "FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE",
        )
        # SET NULL : la suppression d'un produit du catalogue ne doit jamais faire disparaître
        # une ligne de commande historique (le snapshot nom/prix suffit à l'affichage).
        self._add_constraint_if_not_exists(
            "order_items",
            "fk_items_product",
            "FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL",
        )
        self._add_constraint_if_not_exists(
            "order_items",
            "fk_items_variant",
            "FOREIGN KEY (variant_id) REFERENCES product_variants(id) ON DELETE SET NULL",
        )

    # -- 4.f Véhicules de livraison ---------------------------------------
    # Table séparée de delivery_drivers : un livreur peut changer de véhicule
    # (delivery_drivers.current_vehicle_id pointe vers le véhicule actif).
    def _ensure_delivery_vehicle_tables(self):
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS delivery_vehicles(
                id BIGSERIAL PRIMARY KEY,
                type VARCHAR(20) NOT NULL
                    CHECK (type IN ('moto', 'voiture', 'velo', 'scooter', 'autre')),
                brand VARCHAR(60),
                model VARCHAR(60),
                plate_number VARCHAR(30) UNIQUE,
                color VARCHAR(30),
                status VARCHAR(15) NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'inactive', 'maintenance')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )

    # -- 4.g Livreurs -------------------------------------------------------
    # Le livreur reste un `users` (role 'delivery') mais avec des informations
    # supplémentaires propres à son activité : véhicule, vérification, dates.
    def _ensure_delivery_driver_tables(self):
        self._ensure_delivery_vehicle_tables()

        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS delivery_drivers(
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id VARCHAR(50) UNIQUE NOT NULL,
                phone VARCHAR(20),
                status VARCHAR(15) NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'active', 'inactive', 'suspended')),
                verification_status VARCHAR(15) NOT NULL DEFAULT 'pending'
                    CHECK (verification_status IN ('pending', 'verified', 'rejected')),
                current_vehicle_id BIGINT,
                registered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                activated_at TIMESTAMPTZ,
                deactivated_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
        # RESTRICT : un utilisateur ayant un profil livreur (et donc potentiellement des
        # livraisons historiques rattachées) ne doit pas pouvoir être supprimé silencieusement.
        self._add_constraint_if_not_exists(
            "delivery_drivers",
            "fk_drivers_user",
            "FOREIGN KEY (user_id) REFERENCES users(user_matricule) ON DELETE RESTRICT",
        )
        self._add_constraint_if_not_exists(
            "delivery_drivers",
            "fk_drivers_vehicle",
            "FOREIGN KEY (current_vehicle_id) REFERENCES delivery_vehicles(id) ON DELETE SET NULL",
        )

    # -- 4.h Livraisons -------------------------------------------------
    def _ensure_delivery_tables(self):
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS deliveries(
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                order_id UUID UNIQUE NOT NULL,
                driver_id UUID,
                delivery_address TEXT,
                commune VARCHAR(100),
                distance_km NUMERIC(6, 2),
                delivery_fee NUMERIC(12, 2),
                status VARCHAR(15) NOT NULL DEFAULT 'pending'
                    CONSTRAINT chk_deliveries_status CHECK (status IN (
                        'pending', 'assigned', 'picked_up', 'in_transit',
                        'delivered', 'cancelled', 'failed'
                    )),
                picked_up_at TIMESTAMPTZ,
                delivered_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
        self._add_constraint_if_not_exists(
            "deliveries",
            "fk_deliveries_order",
            "FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE",
        )
        # SET NULL (et non RESTRICT) : si un profil livreur est un jour supprimé, on garde la
        # livraison historique (visible dans delivery_status_history) sans livreur rattaché.
        self._add_constraint_if_not_exists(
            "deliveries",
            "fk_deliveries_driver",
            "FOREIGN KEY (driver_id) REFERENCES delivery_drivers(id) ON DELETE SET NULL",
        )

        # --- Migration idempotente pour les bases où `deliveries` existait déjà avec
        # l'ancien schéma (colonne delivery_person_id -> users, statut 'delivering'). ---
        if self._column_exists("deliveries", "delivery_person_id"):
            print("🔧 Migrating deliveries.delivery_person_id -> deliveries.driver_id ...")
            self.cursor.execute("ALTER TABLE deliveries DROP COLUMN delivery_person_id;")

        self.cursor.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS driver_id UUID;")
        self.cursor.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS commune VARCHAR(100);")
        self.cursor.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS distance_km NUMERIC(6, 2);")
        self.cursor.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS delivery_fee NUMERIC(12, 2);")

        # L'ancien CHECK inline (nom auto-généré par Postgres) utilisait 'delivering' ;
        # on le remplace par le CHECK nommé chk_deliveries_status avec 'in_transit'.
        self.cursor.execute("UPDATE deliveries SET status = 'in_transit' WHERE status = 'delivering';")
        self.cursor.execute("ALTER TABLE deliveries DROP CONSTRAINT IF EXISTS deliveries_status_check;")
        self._add_constraint_if_not_exists(
            "deliveries",
            "chk_deliveries_status",
            "CHECK (status IN ('pending', 'assigned', 'picked_up', 'in_transit', "
            "'delivered', 'cancelled', 'failed'))",
        )

    # -- 4.i Tables temporelles (candidates Timescale) ------------------
    def _ensure_timescale_tables(self):
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS order_status_history(
                id BIGSERIAL,
                order_id UUID NOT NULL,
                status_id INTEGER NOT NULL,
                changed_by VARCHAR(50),
                note TEXT,
                changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (id, changed_at)
            );
            """
        )
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS delivery_status_history(
                id BIGSERIAL,
                delivery_id UUID NOT NULL,
                status VARCHAR(15) NOT NULL,
                note TEXT,
                changed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (id, changed_at)
            );
            """
        )
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS delivery_positions(
                id BIGSERIAL,
                delivery_id UUID NOT NULL,
                latitude NUMERIC(9, 6) NOT NULL,
                longitude NUMERIC(9, 6) NOT NULL,
                recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (id, recorded_at)
            );
            """
        )
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS order_events(
                id BIGSERIAL,
                order_id UUID NOT NULL,
                event_type VARCHAR(50) NOT NULL,
                payload JSONB,
                occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (id, occurred_at)
            );
            """
        )
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS user_events(
                id BIGSERIAL,
                user_id VARCHAR(50),
                event_type VARCHAR(50) NOT NULL,
                payload JSONB,
                occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (id, occurred_at)
            );
            """
        )
        self.cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS product_view_events(
                id BIGSERIAL,
                product_id UUID,
                establishment_id UUID,
                user_id VARCHAR(50),
                occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (id, occurred_at)
            );
            """
        )
        # Remarque : pas de FK classiques ici. Sur une hypertable Timescale, une FK entrante
        # depuis une table classique vers (id) seul reste possible, mais une FK *sortante* vers
        # une autre table doit rester légère (pas de vérif coûteuse à haut débit d'insertion).
        # On garde ces tables sans FK pour préserver le débit d'écriture ; l'intégrité est
        # assurée côté application au moment de l'insertion.

    # ------------------------------------------------------------------
    # 5. INDEXES
    # ------------------------------------------------------------------
    def ensure_indexes(self):
        print("📇 Ensuring indexes...")

        # Nettoyage d'un index issu de l'ancien schéma (colonne delivery_person_id supprimée).
        self.cursor.execute("DROP INDEX IF EXISTS idx_deliveries_person;")

        statements = [
            # Établissements
            "CREATE INDEX IF NOT EXISTS idx_establishments_type ON establishments(establishment_type_id);",
            "CREATE INDEX IF NOT EXISTS idx_establishments_geo ON establishments(latitude, longitude);",
            "CREATE INDEX IF NOT EXISTS idx_staff_establishment ON establishment_staff(establishment_id);",
            "CREATE INDEX IF NOT EXISTS idx_staff_user ON establishment_staff(user_id);",

            # Produits : couvre "produits d'un établissement", "par type", "par cuisine",
            # "disponibles", "établissement + cuisine"
            "CREATE INDEX IF NOT EXISTS idx_products_establishment ON products(establishment_id);",
            "CREATE INDEX IF NOT EXISTS idx_products_type ON products(product_type_id);",
            "CREATE INDEX IF NOT EXISTS idx_products_cuisine ON products(cuisine_id);",
            "CREATE INDEX IF NOT EXISTS idx_products_establishment_cuisine ON products(establishment_id, cuisine_id);",
            """CREATE INDEX IF NOT EXISTS idx_products_available
                 ON products(establishment_id)
                 WHERE is_available = TRUE AND status = 'active';""",

            # Catégories produit (many-to-many) : "produits par catégorie",
            # "établissement + catégorie" (jointure avec idx_products_establishment ci-dessus)
            "CREATE INDEX IF NOT EXISTS idx_product_categories_category ON product_categories(category_id);",

            # Ingrédients : recherche par ingrédient / allergies
            "CREATE INDEX IF NOT EXISTS idx_product_ingredients_ingredient ON product_ingredients(ingredient_id);",

            # Commandes : "d'un utilisateur", "d'un établissement", "par statut"
            "CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);",
            "CREATE INDEX IF NOT EXISTS idx_orders_establishment ON orders(establishment_id);",
            "CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status_id);",
            "CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items(order_id);",
            "CREATE INDEX IF NOT EXISTS idx_order_items_product ON order_items(product_id);",

            # Livreurs
            "CREATE INDEX IF NOT EXISTS idx_drivers_user ON delivery_drivers(user_id);",
            "CREATE INDEX IF NOT EXISTS idx_drivers_status ON delivery_drivers(status);",

            # Livraisons : "par statut", "par livreur", recherche par commune (recoupement
            # simple ; les vraies requêtes géo/zones passent par ArangoDB, pas par cet index)
            "CREATE INDEX IF NOT EXISTS idx_deliveries_status ON deliveries(status);",
            "CREATE INDEX IF NOT EXISTS idx_deliveries_driver ON deliveries(driver_id);",
            "CREATE INDEX IF NOT EXISTS idx_deliveries_commune ON deliveries(commune);",

            # Tables temporelles : recherche par entité (en plus du tri temporel géré par Timescale)
            "CREATE INDEX IF NOT EXISTS idx_order_status_history_order ON order_status_history(order_id, changed_at DESC);",
            "CREATE INDEX IF NOT EXISTS idx_delivery_status_history_delivery ON delivery_status_history(delivery_id, changed_at DESC);",
            "CREATE INDEX IF NOT EXISTS idx_delivery_positions_delivery ON delivery_positions(delivery_id, recorded_at DESC);",
            "CREATE INDEX IF NOT EXISTS idx_order_events_order ON order_events(order_id, occurred_at DESC);",
            "CREATE INDEX IF NOT EXISTS idx_user_events_user ON user_events(user_id, occurred_at DESC);",
            "CREATE INDEX IF NOT EXISTS idx_product_view_events_product ON product_view_events(product_id, occurred_at DESC);",
        ]
        for stmt in statements:
            self.cursor.execute(stmt)

    # ------------------------------------------------------------------
    # 6. TIMESCALE HYPERTABLES
    # ------------------------------------------------------------------
    def ensure_timescale(self):
        print("⏱️  Ensuring TimescaleDB hypertables...")

        for table, (time_column, chunk_interval) in self.TIMESCALE_TABLES.items():
            self.cursor.execute(
                f"""
                SELECT create_hypertable(
                    '{table}',
                    '{time_column}',
                    chunk_time_interval => INTERVAL '{chunk_interval}',
                    if_not_exists => TRUE
                );
                """
            )

    # ------------------------------------------------------------------
    # 7. SEED — données de référence (rôles, types, cuisines, catégories, statuts)
    # ------------------------------------------------------------------
    def seed_reference_data(self):
        print("🌱 Seeding reference data...")

        roles = [
            ("admin", "Administrateur", "Accès complet à la plateforme"),
            ("owner", "Propriétaire", "Propriétaire d'un ou plusieurs établissements"),
            ("manager", "Manager", "Gère un établissement spécifique"),
            ("employee", "Employé", "Membre du personnel d'un établissement"),
            ("delivery", "Livreur", "Effectue les livraisons"),
            ("customer", "Client", "Utilisateur final passant des commandes"),
        ]
        self.cursor.executemany(
            """
            INSERT INTO roles (code, label, description)
            VALUES (%s, %s, %s)
            ON CONFLICT (code) DO NOTHING;
            """,
            roles,
        )

        establishment_types = [
            ("restaurant", "Restaurant", None),
            ("bar", "Bar", None),
            ("fast_food", "Fast-food", None),
            ("patisserie", "Pâtisserie", None),
            ("boulangerie", "Boulangerie", None),
            ("cafe", "Café", None),
            ("traiteur", "Traiteur", None),
            ("commerce_alimentaire", "Commerce alimentaire", None),
            ("autre", "Autre", None),
        ]
        self.cursor.executemany(
            """
            INSERT INTO establishment_types (code, label, description)
            VALUES (%s, %s, %s)
            ON CONFLICT (code) DO NOTHING;
            """,
            establishment_types,
        )

        product_types = [
            ("plat", "Plat", None),
            ("entree", "Entrée", None),
            ("accompagnement", "Accompagnement", None),
            ("dessert", "Dessert", None),
            ("patisserie", "Pâtisserie", None),
            ("jus", "Jus", None),
            ("boisson", "Boisson", None),
            ("cocktail", "Cocktail", None),
            ("menu", "Menu (combo)", None),
        ]
        self.cursor.executemany(
            """
            INSERT INTO product_types (code, label, description)
            VALUES (%s, %s, %s)
            ON CONFLICT (code) DO NOTHING;
            """,
            product_types,
        )

        order_statuses = [
            ("pending", "En attente", 10, False),
            ("confirmed", "Confirmée", 20, False),
            ("preparing", "En préparation", 30, False),
            ("ready", "Prête", 40, False),
            ("assigned", "Livreur assigné", 50, False),
            ("delivering", "En livraison", 60, False),
            ("delivered", "Livrée", 70, True),
            ("cancelled", "Annulée", 80, True),
            ("refunded", "Remboursée", 90, True),
        ]
        self.cursor.executemany(
            """
            INSERT INTO order_statuses (code, label, sort_order, is_terminal)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (code) DO NOTHING;
            """,
            order_statuses,
        )

        self._seed_cuisines()
        self._seed_categories()

        # Une fois `roles` peuplé, on peut faire correspondre l'ancienne colonne texte
        # users.user_role (ex: 'admin') à la nouvelle colonne normalisée users.role_id.
        self.cursor.execute(
            """
            UPDATE users u
            SET role_id = r.id
            FROM roles r
            WHERE u.role_id IS NULL AND u.user_role = r.code;
            """
        )

    def _seed_cuisines(self):
        # Hiérarchie : continent -> pays -> cuisine
        continents = [
            ("africa", "Afrique", "continent", None),
            ("europe", "Europe", "continent", None),
            ("asia", "Asie", "continent", None),
            ("americas", "Amériques", "continent", None),
        ]
        self.cursor.executemany(
            "INSERT INTO cuisines (code, name, level, parent_id) VALUES (%s, %s, %s, %s) ON CONFLICT (code) DO NOTHING;",
            continents,
        )

        countries = [
            ("senegal", "Sénégal", "country", "africa"),
            ("cote_ivoire", "Côte d'Ivoire", "country", "africa"),
            ("nigeria", "Nigéria", "country", "africa"),
            ("cameroun", "Cameroun", "country", "africa"),
            ("maroc", "Maroc", "country", "africa"),
            ("france", "France", "country", "europe"),
            ("italie", "Italie", "country", "europe"),
            ("chine", "Chine", "country", "asia"),
            ("japon", "Japon", "country", "asia"),
            ("coree", "Corée", "country", "asia"),
            ("mexique", "Mexique", "country", "americas"),
        ]
        for code, name, level, parent_code in countries:
            self.cursor.execute(
                """
                INSERT INTO cuisines (code, name, level, parent_id)
                VALUES (%s, %s, %s, (SELECT id FROM cuisines WHERE code = %s))
                ON CONFLICT (code) DO NOTHING;
                """,
                (code, name, level, parent_code),
            )

        cuisines = [
            ("senegalaise", "Cuisine sénégalaise", "cuisine", "senegal"),
            ("ivoirienne", "Cuisine ivoirienne", "cuisine", "cote_ivoire"),
            ("nigeriane", "Cuisine nigériane", "cuisine", "nigeria"),
            ("camerounaise", "Cuisine camerounaise", "cuisine", "cameroun"),
            ("marocaine", "Cuisine marocaine", "cuisine", "maroc"),
            ("francaise", "Cuisine française", "cuisine", "france"),
            ("italienne", "Cuisine italienne", "cuisine", "italie"),
            ("chinoise", "Cuisine chinoise", "cuisine", "chine"),
            ("japonaise", "Cuisine japonaise", "cuisine", "japon"),
            ("coreenne", "Cuisine coréenne", "cuisine", "coree"),
            ("mexicaine", "Cuisine mexicaine", "cuisine", "mexique"),
        ]
        for code, name, level, parent_code in cuisines:
            self.cursor.execute(
                """
                INSERT INTO cuisines (code, name, level, parent_id)
                VALUES (%s, %s, %s, (SELECT id FROM cuisines WHERE code = %s))
                ON CONFLICT (code) DO NOTHING;
                """,
                (code, name, level, parent_code),
            )

    def _seed_categories(self):
        categories = [
            ("poulet", "Poulet", None),
            ("poisson", "Poisson", None),
            ("viande", "Viande", None),
            ("vegetarien", "Végétarien", None),
            ("grillade", "Grillade", None),
            ("fast_food", "Fast-food", None),
            ("patisserie", "Pâtisserie", None),
            ("cocktail", "Cocktail", None),
        ]
        self.cursor.executemany(
            """
            INSERT INTO categories (code, name, parent_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (code) DO NOTHING;
            """,
            categories,
        )

    # ------------------------------------------------------------------
    # 8. SEED — administrateur
    # ------------------------------------------------------------------
    def seed_admin(self):
        print("👤 Ensuring admin user...")

        admin_email = os.environ.get("ADMIN_EMAIL")
        admin_pseudo = os.environ.get("ADMIN_PSEUDO")
        admin_phone = os.environ.get("ADMIN_PHONE", "")
        admin_password = os.environ.get("ADMIN_PASSWORD")

        if not admin_email or not admin_pseudo:
            print(
                "⚠️  ADMIN_EMAIL / ADMIN_PSEUDO non définies : création de l'admin ignorée. "
                "Définissez ces variables d'environnement pour créer le compte administrateur."
            )
            return

        generated_password = False
        if not admin_password:
            admin_password = secrets.token_urlsafe(16)
            generated_password = True

        self.cursor.execute("SELECT 1 FROM users WHERE pseudo = %s", (admin_pseudo,))
        if self.cursor.fetchone() is not None:
            print(f"✅ Admin user already exists: {admin_pseudo}")
            return

        self.cursor.execute(
            """
            INSERT INTO users (user_matricule, email, pseudo, telephone, user_role, password, role_id)
            VALUES (
                %s, %s, %s, %s, 'admin', %s,
                (SELECT id FROM roles WHERE code = 'admin')
            )
            """,
            (
                f"{uuid.uuid4().hex[:9]}-{int(time.time())}",
                admin_email,
                admin_pseudo,
                admin_phone,
                generate_password_hash(admin_password),
            ),
        )

        if generated_password:
            print(
                f"🔑 Admin '{admin_pseudo}' créé avec un mot de passe généré : {admin_password}\n"
                "   -> À changer immédiatement, ce mot de passe ne sera plus jamais affiché."
            )
        else:
            print(f"✅ Admin user created: {admin_pseudo}")

    # ------------------------------------------------------------------
    # 9. RUN ENTRYPOINT
    # ------------------------------------------------------------------
    def run(self):
        print("🚀 Starting PostgreSQL initialization...")

        self.create_database_if_not_exists()
        self.connect_app_db()

        self.ensure_extensions()
        self.ensure_schema()
        self.ensure_indexes()
        self.ensure_timescale()
        self.seed_reference_data()
        self.seed_admin()

        self.conn.commit()
        print("✅ PostgreSQL initialized successfully")