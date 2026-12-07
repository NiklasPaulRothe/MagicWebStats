-- =============================================================================
-- 007_deck_visibility.sql
--
-- Spec:   S5a deck-model-v2, Requirement 3 (visibility field), owner answer Q5
-- Kind:   ADDITIVE ONLY. Adds one column with default 'site' and a check. Every
--         existing deck becomes 'site' (visible to every logged-in user, as
--         today). No existing value is changed.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- 'site' = every logged-in user (never anonymous visitors); 'private' = owner
-- and admins. Hiding private card lists from others is enforced in S6.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S5a code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/007_deck_visibility.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.decks
    ADD COLUMN IF NOT EXISTS visibility TEXT NOT NULL DEFAULT 'site';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_schema = 'magic_stats_owner'
          AND table_name = 'decks'
          AND constraint_name = 'ck_decks_visibility'
    ) THEN
        ALTER TABLE magic_stats_owner.decks
            ADD CONSTRAINT ck_decks_visibility CHECK (visibility IN ('private', 'site'));
    END IF;
END $$;

COMMIT;
