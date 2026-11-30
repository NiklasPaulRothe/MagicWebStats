-- =============================================================================
-- 010_deck_details.sql
--
-- Spec:   S6a deck-editing: deck status, format and notes.
-- Kind:   ADDITIVE + fill. Three new columns on decks. Existing values are not
--         changed. The fill is decided by the owner (Q1, Q3):
--           status: active deck -> 'building', archived deck -> 'retired'
--           format: every existing deck -> 'Commander'
--           notes:  NULL
--         cEDH is a tag on a Commander deck, not a format; decks.cedh is
--         untouched.
-- Re-run: Idempotent. The fill only touches rows added by this migration
--         (columns that did not exist before), so a second run changes nothing.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S6a code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/010_deck_details.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS format TEXT;
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS notes  TEXT;

-- Fill only rows that have no value yet (a second run finds none).
UPDATE magic_stats_owner.decks
   SET status = CASE WHEN active IS FALSE THEN 'retired' ELSE 'building' END
 WHERE status IS NULL;

UPDATE magic_stats_owner.decks SET format = 'Commander' WHERE format IS NULL;

ALTER TABLE magic_stats_owner.decks ALTER COLUMN status SET DEFAULT 'building';
ALTER TABLE magic_stats_owner.decks ALTER COLUMN status SET NOT NULL;
ALTER TABLE magic_stats_owner.decks ALTER COLUMN format SET DEFAULT 'Commander';
ALTER TABLE magic_stats_owner.decks ALTER COLUMN format SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_schema = 'magic_stats_owner' AND table_name = 'decks'
          AND constraint_name = 'ck_decks_status'
    ) THEN
        ALTER TABLE magic_stats_owner.decks
            ADD CONSTRAINT ck_decks_status
            CHECK (status IN ('building', 'finished', 'retired', 'on_shelf'));
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_schema = 'magic_stats_owner' AND table_name = 'decks'
          AND constraint_name = 'ck_decks_format'
    ) THEN
        ALTER TABLE magic_stats_owner.decks
            ADD CONSTRAINT ck_decks_format
            CHECK (format IN ('Commander', 'Brawl', 'Pauper', 'Modern', 'Standard', 'Other'));
    END IF;
END $$;

COMMIT;
