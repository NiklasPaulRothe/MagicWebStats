-- =============================================================================
-- 016_collection_edit.sql
--
-- Spec:   S10b collection-edit: location, notes and purchase price on a collection entry, entry tags,
--         and the entry key now includes the location (the same card can sit in two places).
-- Kind:   ADDITIVE, plus ONE loosened key. New columns and tables only. The unique key
--         uq_player_collection_entry gets one more column (location). A key with an extra column can
--         never be violated by rows that satisfied the old key, so no row can be rejected or lost.
-- Re-run: Idempotent. The key is rebuilt only when it does not contain `location` yet.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S10b code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/016_collection_edit.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.player_collection
    ADD COLUMN IF NOT EXISTS location       VARCHAR(60) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS notes          TEXT,
    ADD COLUMN IF NOT EXISTS purchase_price NUMERIC(10, 2);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_player_collection_purchase_price'
          AND conrelid = 'magic_stats_owner.player_collection'::regclass
    ) THEN
        ALTER TABLE magic_stats_owner.player_collection
            ADD CONSTRAINT ck_player_collection_purchase_price
            CHECK (purchase_price IS NULL OR purchase_price >= 0);
    END IF;

    -- Rebuild the entry key with the location, only when the current key lacks it.
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_player_collection_entry'
          AND conrelid = 'magic_stats_owner.player_collection'::regclass
          AND pg_get_constraintdef(oid) NOT LIKE '%location%'
    ) THEN
        ALTER TABLE magic_stats_owner.player_collection DROP CONSTRAINT uq_player_collection_entry;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_player_collection_entry'
          AND conrelid = 'magic_stats_owner.player_collection'::regclass
    ) THEN
        ALTER TABLE magic_stats_owner.player_collection
            ADD CONSTRAINT uq_player_collection_entry
            UNIQUE (player_id, scryfall_id, finish, condition, language, location);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_player_collection_location
    ON magic_stats_owner.player_collection (player_id, location);

-- The owner's own tags for collection entries.
CREATE TABLE IF NOT EXISTS magic_stats_owner.collection_tags (
    id         SERIAL PRIMARY KEY,
    player_id  INTEGER NOT NULL
               REFERENCES magic_stats_owner.players (id) ON DELETE CASCADE,
    name       VARCHAR(40) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_collection_tags_name
    ON magic_stats_owner.collection_tags (player_id, lower(name));

CREATE TABLE IF NOT EXISTS magic_stats_owner.collection_entry_tags (
    entry_id INTEGER NOT NULL
             REFERENCES magic_stats_owner.player_collection (id) ON DELETE CASCADE,
    tag_id   INTEGER NOT NULL
             REFERENCES magic_stats_owner.collection_tags (id) ON DELETE CASCADE,
    PRIMARY KEY (entry_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_collection_entry_tags_tag
    ON magic_stats_owner.collection_entry_tags (tag_id);

COMMIT;
