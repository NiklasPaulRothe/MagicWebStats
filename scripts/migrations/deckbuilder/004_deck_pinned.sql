-- =============================================================================
-- 004_deck_pinned.sql
--
-- Spec:   S4b deck-views-and-folders, Requirement 17 (pinned decks), owner answer Q4
-- Kind:   ADDITIVE ONLY. Adds one column with default false to decks. No
--         existing value is changed.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S4b code (the Deck model
-- maps decks.pinned).
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/004_deck_pinned.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.decks
    ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT false;

COMMIT;
