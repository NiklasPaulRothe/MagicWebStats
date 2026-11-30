-- =============================================================================
-- 013_search_presets.sql
--
-- Spec:   S7 card-search: saved filter presets (F7), for the user or for one deck.
-- Kind:   ADDITIVE ONLY. One new table. No existing row or column is changed.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- deck_id NULL = a preset for all the user's decks; set = a preset for one deck.
-- At most one default per user and scope (kept by the app); the deck's default
-- wins over the user's default (owner answer F4).
--
-- ORDER MATTERS: apply this file BEFORE deploying the S7 code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/013_search_presets.sql
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS magic_stats_owner.search_presets (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL
                REFERENCES magic_stats_owner.users (id) ON DELETE CASCADE,
    deck_id     INTEGER
                REFERENCES magic_stats_owner.decks (id) ON DELETE CASCADE,
    name        VARCHAR(60) NOT NULL,
    filters     JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_default  BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_search_presets_user
    ON magic_stats_owner.search_presets (user_id, deck_id);

COMMIT;
