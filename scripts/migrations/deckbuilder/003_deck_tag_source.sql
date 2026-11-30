-- =============================================================================
-- 003_deck_tag_source.sql
--
-- Spec:   S4b deck-views-and-folders, Requirement 15 (deck tags), owner answer Q2
-- Kind:   ADDITIVE ONLY. Adds one column with a default and one check
--         constraint to deck_tags. No row is deleted or rewritten; every
--         existing tag gets source = 'import' (they all came from an import).
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- source = 'import': written by the Archidekt/Moxfield import and the nightly
--                    decktags phase; replaced by every import.
-- source = 'user':   added by the owner on the site; never touched by imports.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S4b code. The new code
-- (importers and nightly script) filters on deck_tags.source.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/003_deck_tag_source.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.deck_tags
    ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'import';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_schema = 'magic_stats_owner'
          AND table_name = 'deck_tags'
          AND constraint_name = 'ck_deck_tags_source'
    ) THEN
        ALTER TABLE magic_stats_owner.deck_tags
            ADD CONSTRAINT ck_deck_tags_source CHECK (source IN ('import', 'user'));
    END IF;
END $$;

COMMIT;
