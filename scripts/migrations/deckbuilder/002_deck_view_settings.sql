-- =============================================================================
-- 002_deck_view_settings.sql
--
-- Spec:   S4a deck-views-and-folders, Requirement 7 (saved view settings)
-- Kind:   ADDITIVE ONLY. Adds one table and one index. No existing table,
--         column or value is changed.
-- Fill:   Empty until users change the view of a deck.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- One row per (user, deck). deck_id NULL is the user's default for decks
-- without saved settings. settings holds the validated view choices as JSON.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/002_deck_view_settings.sql
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_view_settings (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES magic_stats_owner.users(id) ON DELETE CASCADE,
    deck_id    INTEGER REFERENCES magic_stats_owner.decks(id) ON DELETE CASCADE,
    settings   JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per user and deck, and one default row (deck_id NULL) per user.
CREATE UNIQUE INDEX IF NOT EXISTS uq_deck_view_settings_user_deck
    ON magic_stats_owner.deck_view_settings (user_id, COALESCE(deck_id, 0));

COMMIT;
