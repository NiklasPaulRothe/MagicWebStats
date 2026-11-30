-- =============================================================================
-- 015_collection_views.sql
--
-- Spec:   S10a collection-browse: saved views of the collection page (H3):
--         filters, sort and view as a named, per-user setting.
-- Kind:   ADDITIVE ONLY. One new table. No existing row or column is changed.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S10a code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/015_collection_views.sql
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS magic_stats_owner.collection_views (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL
                REFERENCES magic_stats_owner.users (id) ON DELETE CASCADE,
    name        VARCHAR(60) NOT NULL,
    settings    JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_default  BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_collection_views_user
    ON magic_stats_owner.collection_views (user_id);

COMMIT;
