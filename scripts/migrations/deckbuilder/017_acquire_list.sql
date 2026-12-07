-- =============================================================================
-- 017_acquire_list.sql
--
-- Spec:   S10c deck-availability: the acquire list per deck and the general wishlist (H10).
-- Kind:   ADDITIVE ONLY. One new table. No existing row or column is changed.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- deck_id NULL = the owner's wishlist; set = the acquire list of that deck (deleted with the deck).
--
-- ORDER MATTERS: apply this file BEFORE deploying the S10c code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/017_acquire_list.sql
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS magic_stats_owner.acquire_items (
    id         SERIAL PRIMARY KEY,
    player_id  INTEGER NOT NULL
               REFERENCES magic_stats_owner.players (id) ON DELETE CASCADE,
    deck_id    INTEGER
               REFERENCES magic_stats_owner.decks (id) ON DELETE CASCADE,
    card_id    TEXT NOT NULL
               REFERENCES magic_stats_owner.cards (id) ON DELETE CASCADE,
    finish     TEXT NOT NULL DEFAULT 'Normal',
    language   TEXT NOT NULL DEFAULT 'EN',
    count      INTEGER NOT NULL DEFAULT 1 CHECK (count > 0 AND count <= 99),
    note       VARCHAR(200),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_acquire_items
    ON magic_stats_owner.acquire_items (player_id, COALESCE(deck_id, 0), card_id, finish, language);
CREATE INDEX IF NOT EXISTS ix_acquire_items_deck
    ON magic_stats_owner.acquire_items (deck_id);

COMMIT;
