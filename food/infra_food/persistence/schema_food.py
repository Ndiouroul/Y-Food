"""Extensions sûres pour le schéma Y-Food existant (sans conflit)."""

SCHEMA_SQL = [
    # Ajouts compatibles avec le schéma existant
    """
    ALTER TABLE establishments ADD COLUMN IF NOT EXISTS slug VARCHAR(220);
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_establishments_slug_unique ON establishments(slug) WHERE slug IS NOT NULL;
    """,
    """
    ALTER TABLE establishments ADD COLUMN IF NOT EXISTS city VARCHAR(120);
    """,
    """
    ALTER TABLE establishments ADD COLUMN IF NOT EXISTS delivery_enabled BOOLEAN DEFAULT FALSE;
    """,
    """
    ALTER TABLE establishments ADD COLUMN IF NOT EXISTS pickup_enabled BOOLEAN DEFAULT TRUE;
    """,
    """
    ALTER TABLE establishments ADD COLUMN IF NOT EXISTS onsite_enabled BOOLEAN DEFAULT TRUE;
    """,
    # Table missions livraison Y-Transit (n'existe pas dans le schéma de base)
    """
    CREATE TABLE IF NOT EXISTS delivery_missions (
        id BIGSERIAL PRIMARY KEY,
        order_id UUID NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
        idempotency_key VARCHAR(120) UNIQUE NOT NULL,
        external_mission_id VARCHAR(120),
        status VARCHAR(60) NOT NULL DEFAULT 'requested',
        pickup_address TEXT,
        dropoff_address TEXT,
        payload JSONB DEFAULT '{}'::jsonb,
        last_event JSONB DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
]


def ensure_food_schema(conn, executor):
    for stmt in SCHEMA_SQL:
        try:
            executor.fetch(stmt, None, conn)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
