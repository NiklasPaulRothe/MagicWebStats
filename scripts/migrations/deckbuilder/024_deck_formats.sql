-- =============================================================================
-- 024_deck_formats.sql
--
-- Spec:   S9 deck-formats (EDH Lingen; Value Vintage and Canadian Highlander).
-- Kind:   WIDENS A CHECK. The check ck_decks_format (migration 010) allowed only Commander, Brawl, Pauper, Modern,
--         Standard and Other. The application also offers EDH Lingen, Value Vintage and Canadian Highlander, and the
--         database rejected a deck in any of them (CheckViolation). The check is replaced by one that lists every
--         format of the application. Every value that was allowed before is still allowed, so no row can be
--         rejected and no row changes.
-- Re-run: Idempotent. The check is dropped if it exists and added again with the same list.
--
-- ORDER MATTERS: apply this file BEFORE deploying the code that offers the three formats.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/024_deck_formats.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.decks DROP CONSTRAINT IF EXISTS ck_decks_format;
ALTER TABLE magic_stats_owner.decks
    ADD CONSTRAINT ck_decks_format
    CHECK (format IN ('Commander', 'EDH Lingen', 'Brawl', 'Pauper', 'Modern', 'Standard',
                      'Value Vintage', 'Canadian Highlander', 'Other'));

COMMIT;
