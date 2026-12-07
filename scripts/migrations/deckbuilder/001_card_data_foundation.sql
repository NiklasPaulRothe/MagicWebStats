-- =============================================================================
-- 001_card_data_foundation.sql
--
-- Spec:   S1 deckbuilder-card-data (.kiro/specs/deckbuilder-card-data)
-- Kind:   ADDITIVE ONLY. Adds columns, tables and indexes. No column is dropped,
--         renamed or retyped, and no existing value is changed.
-- Fill:   The new columns stay NULL (or their default) until the next run of
--         scripts/fetch_card_data.py fills them.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/001_card_data_foundation.sql
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- cards: printing attributes, flags, extra prices, token identity
-- -----------------------------------------------------------------------------
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS collector_number    TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS lang                TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS set_type            TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS border_color        TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS frame               TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS security_stamp      TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS promo               BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS full_art            BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS oversized           BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS reprint             BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS booster             BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS has_nonfoil         BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS has_foil            BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS has_etched          BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS is_universes_beyond BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS first_print         BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS game_changer        BOOLEAN;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS edhrec_rank         INTEGER;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS power               TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS toughness           TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS token_identity      TEXT;
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS price_eur_etched    NUMERIC(10, 2);
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS price_usd           NUMERIC(10, 2);
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS price_usd_foil      NUMERIC(10, 2);
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS price_usd_etched    NUMERIC(10, 2);

-- -----------------------------------------------------------------------------
-- card_faces: power / toughness per face (double-faced tokens, face display)
-- -----------------------------------------------------------------------------
ALTER TABLE magic_stats_owner.card_faces ADD COLUMN IF NOT EXISTS power     TEXT;
ALTER TABLE magic_stats_owner.card_faces ADD COLUMN IF NOT EXISTS toughness TEXT;

-- -----------------------------------------------------------------------------
-- New child tables (same pattern as card_keywords)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.card_promo_types (
    card_id    TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    promo_type TEXT NOT NULL,
    PRIMARY KEY (card_id, promo_type)
);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_frame_effects (
    card_id      TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    frame_effect TEXT NOT NULL,
    PRIMARY KEY (card_id, frame_effect)
);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_produced_mana (
    card_id TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    color   VARCHAR(1) NOT NULL CHECK (color IN ('W', 'U', 'B', 'R', 'G', 'C')),
    PRIMARY KEY (card_id, color)
);

-- Link from a card to the tokens (and emblems) it creates, from Scryfall
-- all_parts. token_card_id is the id Scryfall gives (no FK: that exact token
-- printing may not be stored). resolved_token_card_id points at a stored token.
CREATE TABLE IF NOT EXISTS magic_stats_owner.card_token_links (
    source_card_id         TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    token_card_id          TEXT NOT NULL,
    token_name             TEXT NOT NULL,
    token_type_line        TEXT,
    resolved_token_card_id TEXT REFERENCES magic_stats_owner.cards(id) ON DELETE SET NULL,
    PRIMARY KEY (source_card_id, token_card_id)
);

-- Scryfall set list. No FK from cards.set_code, so a missing set never blocks
-- the card import (missing sets are listed in the run report instead).
CREATE TABLE IF NOT EXISTS magic_stats_owner.sets (
    code            TEXT PRIMARY KEY,
    scryfall_id     TEXT,
    name            TEXT NOT NULL,
    set_type        TEXT,
    released_at     DATE,
    parent_set_code TEXT,
    card_count      INTEGER,
    digital         BOOLEAN,
    icon_svg_uri    TEXT,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- -----------------------------------------------------------------------------
-- Indexes for search filters, token lists and face-name lookup
-- -----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_cards_first_print
    ON magic_stats_owner.cards (oracle_id) WHERE first_print;
CREATE INDEX IF NOT EXISTS idx_cards_ub
    ON magic_stats_owner.cards (is_universes_beyond);
CREATE INDEX IF NOT EXISTS idx_cards_set_type
    ON magic_stats_owner.cards (set_type);
CREATE INDEX IF NOT EXISTS idx_cards_set_collector
    ON magic_stats_owner.cards (set_code, collector_number);
CREATE INDEX IF NOT EXISTS idx_cards_token_identity
    ON magic_stats_owner.cards (token_identity) WHERE token_identity IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_card_token_links_resolved
    ON magic_stats_owner.card_token_links (resolved_token_card_id);
CREATE INDEX IF NOT EXISTS idx_card_faces_name_lower
    ON magic_stats_owner.card_faces (lower(name));

COMMIT;
