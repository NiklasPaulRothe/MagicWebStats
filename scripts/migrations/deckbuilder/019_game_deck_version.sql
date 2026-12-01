-- =============================================================================
-- 019_game_deck_version.sql
--
-- Spec:   S11b deck-versions: the "currently played" version of a deck (E13) and the version of
--         a deck that was played in a game.
-- Kind:   ADDITIVE ONLY. Two nullable text columns. No existing row changes: existing games keep
--         NULL, which the site shows as "not recorded" (owner answer Q8: nothing is guessed).
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- A version is named by its text V.P.C (for example 2.1.0). decks.played_version NULL means "the
-- current version of the deck".
--
-- ORDER MATTERS: apply this file BEFORE deploying the S11b code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/019_game_deck_version.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS played_version TEXT;
ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS deck_version TEXT;

COMMIT;
