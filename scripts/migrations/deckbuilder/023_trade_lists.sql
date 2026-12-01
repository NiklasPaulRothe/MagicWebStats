-- =============================================================================
-- 023_trade_lists.sql
--
-- Spec:   S13 trade lists (plan H17).
-- Kind:   ADDITIVE ONLY. Three columns with defaults that change nothing: no copy is for trade, every wishlist
--         item may be offered (but nothing is visible until the owner switches the trade lists on), and the trade
--         lists are hidden. No existing row changes.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- player_collection.for_trade_count is only checked for >= 0. It is NOT checked against count: existing code
-- lowers or moves copies in several places, and the application reads min(for_trade_count, count).
--
-- ORDER MATTERS: apply this file BEFORE deploying the S13 code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/023_trade_lists.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.player_collection
    ADD COLUMN IF NOT EXISTS for_trade_count INTEGER NOT NULL DEFAULT 0;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_player_collection_for_trade') THEN
        ALTER TABLE magic_stats_owner.player_collection
            ADD CONSTRAINT ck_player_collection_for_trade CHECK (for_trade_count >= 0);
    END IF;
END $$;

ALTER TABLE magic_stats_owner.acquire_items ADD COLUMN IF NOT EXISTS offered BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE magic_stats_owner.users ADD COLUMN IF NOT EXISTS trade_visible BOOLEAN NOT NULL DEFAULT false;

COMMIT;
