-- =============================================================================
-- 018_deck_budget.sql
--
-- Spec:   S11a deck-analysis: an optional budget per deck in EUR (Requirement 7).
-- Kind:   ADDITIVE ONLY. One nullable column. No existing row changes (all decks start without a budget).
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S11a code (the deck model reads the column).
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/018_deck_budget.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS budget_eur NUMERIC(10, 2);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_decks_budget_eur') THEN
        ALTER TABLE magic_stats_owner.decks
            ADD CONSTRAINT ck_decks_budget_eur CHECK (budget_eur IS NULL OR budget_eur >= 0);
    END IF;
END $$;

COMMIT;
