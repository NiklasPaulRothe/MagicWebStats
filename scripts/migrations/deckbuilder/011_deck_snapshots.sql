-- =============================================================================
-- 011_deck_snapshots.sql
--
-- Spec:   S6d deck-editing: named snapshots of a deck, and the undo/redo chain of events.
-- Kind:   ADDITIVE ONLY. Three new tables and one new nullable column
--         (deck_events.reverted_by). No existing row or column is changed.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S6d code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/011_deck_snapshots.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.deck_events
    ADD COLUMN IF NOT EXISTS reverted_by INTEGER
    REFERENCES magic_stats_owner.deck_events (id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_snapshots (
    id          SERIAL PRIMARY KEY,
    deck_id     INTEGER NOT NULL
                REFERENCES magic_stats_owner.decks (id) ON DELETE CASCADE,
    user_id     INTEGER
                REFERENCES magic_stats_owner.users (id) ON DELETE SET NULL,
    name        VARCHAR(100) NOT NULL,
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_deck_snapshots_deck
    ON magic_stats_owner.deck_snapshots (deck_id, created_at DESC);

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_snapshot_boards (
    id            SERIAL PRIMARY KEY,
    snapshot_id   INTEGER NOT NULL
                  REFERENCES magic_stats_owner.deck_snapshots (id) ON DELETE CASCADE,
    name          VARCHAR NOT NULL,
    kind          VARCHAR NOT NULL,
    position      INTEGER NOT NULL DEFAULT 0,
    hidden        BOOLEAN NOT NULL DEFAULT false,
    counts_deck   BOOLEAN NOT NULL DEFAULT false,
    counts_price  BOOLEAN NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS ix_deck_snapshot_boards_snapshot
    ON magic_stats_owner.deck_snapshot_boards (snapshot_id);

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_snapshot_lines (
    id            SERIAL PRIMARY KEY,
    snapshot_id   INTEGER NOT NULL
                  REFERENCES magic_stats_owner.deck_snapshots (id) ON DELETE CASCADE,
    board_name    VARCHAR NOT NULL,
    card_id       VARCHAR,
    name          VARCHAR NOT NULL,
    count         INTEGER NOT NULL DEFAULT 1,
    finish        VARCHAR,
    language      VARCHAR,
    categories    JSONB
);

CREATE INDEX IF NOT EXISTS ix_deck_snapshot_lines_snapshot
    ON magic_stats_owner.deck_snapshot_lines (snapshot_id);

COMMIT;
