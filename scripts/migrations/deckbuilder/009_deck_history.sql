-- =============================================================================
-- 009_deck_history.sql
--
-- Spec:   S5c deck-model-v2: edit history (deck_events) and versions that keep
--         the card list (deck_version_cards), who made a version.
-- Kind:   ADDITIVE ONLY. Two new tables and one new nullable column. No
--         existing row or column is changed. Old versions keep an empty card
--         list ("no card list recorded").
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S5c code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/009_deck_history.sql
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_events (
    id          SERIAL PRIMARY KEY,
    deck_id     INTEGER NOT NULL
                REFERENCES magic_stats_owner.decks (id) ON DELETE CASCADE,
    user_id     INTEGER
                REFERENCES magic_stats_owner.users (id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind        VARCHAR(40) NOT NULL,
    data        JSONB
);

CREATE INDEX IF NOT EXISTS ix_deck_events_deck_created
    ON magic_stats_owner.deck_events (deck_id, created_at DESC);

ALTER TABLE magic_stats_owner.deck_version_history
    ADD COLUMN IF NOT EXISTS user_id INTEGER
    REFERENCES magic_stats_owner.users (id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_version_cards (
    id                      SERIAL PRIMARY KEY,
    version_history_id      INTEGER NOT NULL
                            REFERENCES magic_stats_owner.deck_version_history (id) ON DELETE CASCADE,
    board_kind              VARCHAR NOT NULL,
    board_name              VARCHAR NOT NULL,
    card_id                 VARCHAR,
    name                    VARCHAR NOT NULL,
    count                   INTEGER NOT NULL DEFAULT 1,
    finish                  VARCHAR,
    language                VARCHAR
);

CREATE INDEX IF NOT EXISTS ix_deck_version_cards_version
    ON magic_stats_owner.deck_version_cards (version_history_id);

COMMIT;
