-- =============================================================================
-- MagicWebStats — Full Database Build Script
-- =============================================================================
-- Target schema/role: magic_stats_owner
--
-- THIS IS THE SINGLE SOURCE OF TRUTH FOR THE DATABASE SCHEMA.
--
-- Rules for maintaining this file:
--   1. This script always represents a COMPLETE, FRESH build of the database.
--      Running it against an empty Postgres instance creates every role,
--      schema, table, constraint, index, and trigger the application needs.
--   2. There are no incremental ALTER-based migration files. When the schema
--      changes, this file is edited in place so it keeps describing the
--      current desired end state — not the history of how it got there.
--   3. This script must remain idempotent (IF NOT EXISTS / OR REPLACE guards)
--      so re-running it against an already-built database is always safe.
--   4. One-time, non-repeatable operations (copying data from the legacy
--      `data_owner` schema, dropping `data_owner` once verified) are NOT part
--      of this file — those are one-off operational scripts run by hand
--      during the cutover, since they are not "build from scratch" steps.
--      See scripts/migrate_data_owner_to_magic_stats_owner.sql.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 0. Role and schema
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    -- Schema only — no separate role needed.
    -- The schema is owned by the current database user.
    NULL;
END
$$;

CREATE SCHEMA IF NOT EXISTS magic_stats_owner;

SET search_path TO magic_stats_owner;

-- ---------------------------------------------------------------------------
-- 1. players (in-game participants — distinct from `users`)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.players (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 2. users (application login accounts — distinct from `players`)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.users (
    id            SERIAL PRIMARY KEY,
    username      VARCHAR(64)  NOT NULL UNIQUE,
    email         VARCHAR(120) NOT NULL UNIQUE,
    password_hash VARCHAR(256),
    player_id     INTEGER REFERENCES magic_stats_owner.players(id) ON DELETE SET NULL,
    active        BOOLEAN NOT NULL DEFAULT true,
    -- Role tier (hierarchical): 'user' < 'maintainer' < 'admin'. See app/auth.
    role          VARCHAR(64) NOT NULL DEFAULT 'user'
                  CONSTRAINT ck_users_role CHECK (role IN ('user', 'maintainer', 'admin')),
    bio           VARCHAR(1000),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- For an already-built database, add the bio column idempotently (no Alembic — ADR-001):
ALTER TABLE magic_stats_owner.users ADD COLUMN IF NOT EXISTS bio VARCHAR(1000);

-- For an already-built database, ensure the role CHECK constraint exists
-- (guarded drop+add keeps a re-run safe). Mirrors
-- scripts/migrate_ui_redesign_branch.sql.
ALTER TABLE magic_stats_owner.users DROP CONSTRAINT IF EXISTS ck_users_role;
ALTER TABLE magic_stats_owner.users
    ADD CONSTRAINT ck_users_role CHECK (role IN ('user', 'maintainer', 'admin'));

-- Index the player link used on every profile/user page (User.player_id lookup).
CREATE INDEX IF NOT EXISTS idx_users_player_id ON magic_stats_owner.users (player_id);

-- ---------------------------------------------------------------------------
-- 3. colors / color identities (WUBRG reference data)
-- ---------------------------------------------------------------------------
-- (numbering below is sequential and does not correspond to FK dependency
-- order beyond what's already satisfied by table creation order above)
CREATE TABLE IF NOT EXISTS magic_stats_owner.colors (
    name         TEXT PRIMARY KEY,
    abbreviation TEXT NOT NULL,
    img          TEXT
);

CREATE TABLE IF NOT EXISTS magic_stats_owner.color_identities (
    name   TEXT PRIMARY KEY,
    amount INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS magic_stats_owner.color_components (
    color_identity TEXT NOT NULL REFERENCES magic_stats_owner.color_identities(name) ON DELETE CASCADE,
    color          TEXT NOT NULL REFERENCES magic_stats_owner.colors(name) ON DELETE CASCADE,
    PRIMARY KEY (color_identity, color)
);

-- ---------------------------------------------------------------------------
-- 4. decks
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.decks (
    id             SERIAL PRIMARY KEY,
    -- Unique per player, not site-wide (S5a; migration deckbuilder/005):
    -- see uq_decks_player_name below.
    name           TEXT NOT NULL,
    active         BOOLEAN NOT NULL DEFAULT true,
    commander      TEXT NOT NULL,
    partner        TEXT,
    player_id      INTEGER NOT NULL REFERENCES magic_stats_owner.players(id) ON DELETE RESTRICT,
    color_identity TEXT NOT NULL REFERENCES magic_stats_owner.color_identities(name) ON DELETE RESTRICT,
    -- Organizational folder (see deck_folders, section 11b). NULL = root. The
    -- FK is added after deck_folders is created (ALTER below) to avoid a
    -- forward reference in this top-down build script.
    folder_id      INTEGER,
    -- Deck strength rating on a fixed 0-1000 scale (centre 500). NULL = unrated
    -- (fewer than 5 counted games; see elo_games). On this scale 0 is a legal
    -- rating, so NULL — not 0 — is the unrated sentinel. elo_rd is the rating
    -- deviation (confidence / internal range); elo_games is the count of valid
    -- games. Computed by app/services/elo_service.py (and the nightly job).
    elo_rating     FLOAT CHECK (elo_rating >= 0 AND elo_rating <= 1000),
    elo_rd         FLOAT CHECK (elo_rd >= 0),
    elo_games      INTEGER NOT NULL DEFAULT 0 CHECK (elo_games >= 0),
    decklist       TEXT,
    decksite       TEXT,
    archidekt_id   TEXT,
    image_uri      TEXT,
    last_rework    DATE NOT NULL DEFAULT current_date,
    last_change    DATE NOT NULL DEFAULT current_date,
    last_patch     DATE NOT NULL DEFAULT current_date,
    -- Not used any more (decoupling plan 10.1, migration deckbuilder/026): a deck is cEDH by its games. Kept
    -- until a later migration drops it.
    cedh           BOOLEAN NOT NULL DEFAULT false,
    version        INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    patch          INTEGER NOT NULL DEFAULT 0 CHECK (patch >= 0),
    change         INTEGER NOT NULL DEFAULT 0 CHECK (change >= 0),
    -- Pinned decks are listed first on My Decks (S4b; migration deckbuilder/004).
    pinned         BOOLEAN NOT NULL DEFAULT false,
    -- 'site' = every logged-in user, 'private' = owner and admins
    -- (S5a; migration deckbuilder/007).
    visibility     TEXT NOT NULL DEFAULT 'site'
        CONSTRAINT ck_decks_visibility CHECK (visibility IN ('private', 'site')),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_decks_player_name UNIQUE (player_id, name)
);

-- Deckbuilder (migration deckbuilder/004) for an already-built database.
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT false;

-- The version of the deck marked as "currently played" (S11b; migration deckbuilder/019); NULL = the current one.
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS played_version TEXT;

-- Optional deck budget in EUR (S11a; migration deckbuilder/018).
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS budget_eur NUMERIC(10, 2);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_decks_budget_eur') THEN
        ALTER TABLE magic_stats_owner.decks
            ADD CONSTRAINT ck_decks_budget_eur CHECK (budget_eur IS NULL OR budget_eur >= 0);
    END IF;
END $$;
-- Deckbuilder (migration deckbuilder/007) for an already-built database.
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS visibility TEXT NOT NULL DEFAULT 'site';
-- Deck details (S6a; migration deckbuilder/010). For an already-built database
-- the migration adds the columns, fills them and adds the checks.
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'building';
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS format TEXT NOT NULL DEFAULT 'Commander';
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS notes  TEXT;
-- Every format of the application (migration deckbuilder/024 widened the check of migration 010).
ALTER TABLE magic_stats_owner.decks DROP CONSTRAINT IF EXISTS ck_decks_format;
ALTER TABLE magic_stats_owner.decks
    ADD CONSTRAINT ck_decks_format
    CHECK (format IN ('Commander', 'EDH Lingen', 'Brawl', 'Pauper', 'Modern', 'Standard',
                      'Value Vintage', 'Canadian Highlander', 'Other'));
-- For an already-built database, migration deckbuilder/005 replaces the old
-- site-wide UNIQUE (name) with uq_decks_player_name.

-- Indexes for the owner/active filters used on every deck listing (my_decks,
-- user decks, highlights, elo) and the color-usage views.
CREATE INDEX IF NOT EXISTS idx_decks_player_id ON magic_stats_owner.decks (player_id);
CREATE INDEX IF NOT EXISTS idx_decks_active    ON magic_stats_owner.decks (active);
CREATE INDEX IF NOT EXISTS idx_decks_folder_id ON magic_stats_owner.decks (folder_id);

-- ---------------------------------------------------------------------------
-- 4b. decklists (decoupling plan, docs/deckbuilder-stats-decoupling.md 11-12; migration deckbuilder/027)
-- ---------------------------------------------------------------------------
-- decks is the STATISTICS deck (games, Elo, played version, achievements, its tag copy and version history).
-- decklists is the deckbuilder's list. New decklists take their id from the decks sequence, so a decklist id is
-- never the id of an unrelated statistics deck. The FK of folder_id is added after deck_folders (ALTER below).
-- The deckbuilder columns of decks (folder_id, pinned, visibility, status, format, notes, primer, budget_eur) are
-- no longer read; a later migration drops them.
CREATE TABLE IF NOT EXISTS magic_stats_owner.decklists (
    id             INTEGER PRIMARY KEY DEFAULT nextval('magic_stats_owner.decks_id_seq'),
    name           TEXT NOT NULL,
    active         BOOLEAN NOT NULL DEFAULT true,
    commander      TEXT NOT NULL,
    partner        TEXT,
    player_id      INTEGER NOT NULL REFERENCES magic_stats_owner.players(id) ON DELETE RESTRICT,
    color_identity TEXT NOT NULL REFERENCES magic_stats_owner.color_identities(name) ON DELETE RESTRICT,
    folder_id      INTEGER,
    decklist       TEXT,
    decksite       TEXT,
    archidekt_id   TEXT,
    image_uri      TEXT,
    last_rework    DATE NOT NULL DEFAULT current_date,
    last_change    DATE NOT NULL DEFAULT current_date,
    last_patch     DATE NOT NULL DEFAULT current_date,
    version        INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    patch          INTEGER NOT NULL DEFAULT 0 CHECK (patch >= 0),
    change         INTEGER NOT NULL DEFAULT 0 CHECK (change >= 0),
    pinned         BOOLEAN NOT NULL DEFAULT false,
    visibility     TEXT NOT NULL DEFAULT 'site'
        CONSTRAINT ck_decklists_visibility CHECK (visibility IN ('private', 'site')),
    status         TEXT NOT NULL DEFAULT 'building',
    format         TEXT NOT NULL DEFAULT 'Commander'
        CONSTRAINT ck_decklists_format
        CHECK (format IN ('Commander', 'EDH Lingen', 'Brawl', 'Pauper', 'Modern', 'Standard',
                          'Value Vintage', 'Canadian Highlander', 'Other')),
    notes          TEXT,
    primer         TEXT,
    budget_eur     NUMERIC(10, 2) CONSTRAINT ck_decklists_budget_eur CHECK (budget_eur IS NULL OR budget_eur >= 0),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_decklists_player_name UNIQUE (player_id, name)
);
CREATE INDEX IF NOT EXISTS idx_decklists_player_id ON magic_stats_owner.decklists (player_id);
CREATE INDEX IF NOT EXISTS idx_decklists_folder_id ON magic_stats_owner.decklists (folder_id);

-- The linked decklist: at most one statistics deck per decklist at a time.
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS decklist_id INTEGER;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_decks_decklist_id') THEN
        ALTER TABLE magic_stats_owner.decks ADD CONSTRAINT fk_decks_decklist_id
            FOREIGN KEY (decklist_id) REFERENCES magic_stats_owner.decklists(id) ON DELETE SET NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_decks_decklist_id') THEN
        ALTER TABLE magic_stats_owner.decks ADD CONSTRAINT uq_decks_decklist_id UNIQUE (decklist_id);
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 5. games
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.games (
    id              SERIAL PRIMARY KEY,
    date            DATE NOT NULL,
    first_player_id INTEGER REFERENCES magic_stats_owner.players(id) ON DELETE RESTRICT,
    winner_id       INTEGER REFERENCES magic_stats_owner.players(id) ON DELETE RESTRICT,
    planechase      BOOLEAN NOT NULL DEFAULT false,
    turns           INTEGER CHECK (turns >= 0),
    final_blow      TEXT,
    first_ko_turn   INTEGER,
    first_ko_by     TEXT,
    cedh            BOOLEAN NOT NULL DEFAULT false,
    added_by_user_id INTEGER REFERENCES magic_stats_owner.users(id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Indexes for the columns filtered/joined/sorted on the hot stats and profile
-- reads: wins (winner_id), first-player counts (first_player_id), date range
-- and chronological ordering (date), and a partial index matching the
-- pervasive non-cEDH, date-ordered query shape.
CREATE INDEX IF NOT EXISTS idx_games_winner_id       ON magic_stats_owner.games (winner_id);
CREATE INDEX IF NOT EXISTS idx_games_first_player_id ON magic_stats_owner.games (first_player_id);
CREATE INDEX IF NOT EXISTS idx_games_date            ON magic_stats_owner.games (date);
CREATE INDEX IF NOT EXISTS idx_games_noncedh_date    ON magic_stats_owner.games (date) WHERE cedh = false;

-- ---------------------------------------------------------------------------
-- 6. participants
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.participants (
    game_id             INTEGER NOT NULL REFERENCES magic_stats_owner.games(id) ON DELETE RESTRICT,
    player_id           INTEGER NOT NULL REFERENCES magic_stats_owner.players(id) ON DELETE RESTRICT,
    deck_id             INTEGER NOT NULL REFERENCES magic_stats_owner.decks(id) ON DELETE RESTRICT,
    seat                INTEGER,
    early_sol_ring      BOOLEAN NOT NULL DEFAULT false,
    mulligans           INTEGER CHECK (mulligans >= 0),
    comments            TEXT,
    landdrops           INTEGER,
    lands               INTEGER,
    enough_mana         BOOLEAN,
    enough_gas          BOOLEAN,
    deckplan            BOOLEAN,
    unanswered_threats  BOOLEAN,
    loss_without_answer BOOLEAN,
    selfmade_win        BOOLEAN,
    fun_moments         BOOLEAN,
    removal_played      INTEGER,
    targeted_by_removal INTEGER,
    protection_played   INTEGER,
    -- The deck's commander, partner and color identity at game time
    -- (S5a; migration deckbuilder/006). Statistics about past games read
    -- these; the app fills them on insert and when the deck changes.
    commander           TEXT NOT NULL,
    partner             TEXT,
    color_identity      TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (game_id, player_id),
    CONSTRAINT chk_participant_seat_min CHECK (seat IS NULL OR seat >= 1)
);

-- For information (decoupling plan 11.2, 11.4 rule 4; migration deckbuilder/027): the decklist linked to the deck
-- when the row was written, and that list's version then.
ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS decklist_id INTEGER
    REFERENCES magic_stats_owner.decklists(id) ON DELETE SET NULL;
ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS decklist_version TEXT;

CREATE INDEX IF NOT EXISTS idx_participants_player_id ON magic_stats_owner.participants (player_id);
CREATE INDEX IF NOT EXISTS idx_participants_deck_id ON magic_stats_owner.participants (deck_id);
CREATE INDEX IF NOT EXISTS idx_participants_color_identity ON magic_stats_owner.participants (color_identity);
-- For an already-built database the columns are added and filled by
-- scripts/migrations/deckbuilder/006_participant_snapshots.sql.

-- The version (V.P.C) of the deck that was played; NULL = not recorded
-- (S11b; migration deckbuilder/019).
ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS deck_version TEXT;

-- Deferred constraint trigger: a participant's seat can never exceed the
-- number of players already recorded for that game. Must be deferred to
-- COMMIT because game_add inserts participants one row at a time within a
-- single transaction — checking immediately after the first row would
-- reject even a valid 4-player game.
CREATE OR REPLACE FUNCTION magic_stats_owner.check_participant_seat()
RETURNS TRIGGER AS $$
DECLARE
    player_count INTEGER;
BEGIN
    IF NEW.seat IS NOT NULL THEN
        SELECT count(*) INTO player_count
        FROM magic_stats_owner.participants
        WHERE game_id = NEW.game_id;

        IF NEW.seat > player_count THEN
            RAISE EXCEPTION 'seat % exceeds number of players (%) in game %',
                NEW.seat, player_count, NEW.game_id;
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_check_participant_seat ON magic_stats_owner.participants;
CREATE CONSTRAINT TRIGGER trg_check_participant_seat
    AFTER INSERT OR UPDATE ON magic_stats_owner.participants
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION magic_stats_owner.check_participant_seat();

-- ---------------------------------------------------------------------------
-- 7. cards and normalized card metadata (Scryfall-sourced)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.cards (
    id             TEXT PRIMARY KEY,
    oracle_id      TEXT NOT NULL,
    name           TEXT NOT NULL,
    mana_cost      TEXT,
    cmc            FLOAT NOT NULL DEFAULT 0,
    type_line      TEXT NOT NULL,
    oracle_text    TEXT,
    layout         TEXT NOT NULL,
    set_code       TEXT NOT NULL,
    set_name       TEXT NOT NULL,
    rarity         TEXT NOT NULL,
    released_at    DATE,
    -- Daily Cardmarket (EUR) prices from Scryfall's `prices` object
    -- (price_eur = non-foil, price_eur_foil = foil). Either may be NULL.
    price_eur      NUMERIC(10, 2),
    price_eur_foil NUMERIC(10, 2),
    -- Deckbuilder card data (spec S1, migration deckbuilder/001). Filled by the
    -- nightly import; NULL until then.
    collector_number    TEXT,
    lang                TEXT,
    set_type            TEXT,
    border_color        TEXT,
    frame               TEXT,
    security_stamp      TEXT,
    promo               BOOLEAN,
    full_art            BOOLEAN,
    oversized           BOOLEAN,
    reprint             BOOLEAN,
    booster             BOOLEAN,
    has_nonfoil         BOOLEAN,
    has_foil            BOOLEAN,
    has_etched          BOOLEAN,
    is_universes_beyond BOOLEAN,
    first_print         BOOLEAN,
    game_changer        BOOLEAN,
    edhrec_rank         INTEGER,
    power               TEXT,
    toughness           TEXT,
    token_identity      TEXT,
    price_eur_etched    NUMERIC(10, 2),
    price_usd           NUMERIC(10, 2),
    price_usd_foil      NUMERIC(10, 2),
    price_usd_etched    NUMERIC(10, 2)
);

-- For an already-built database, add the price columns idempotently (no Alembic — ADR-001):
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS price_eur      NUMERIC(10, 2);
ALTER TABLE magic_stats_owner.cards ADD COLUMN IF NOT EXISTS price_eur_foil NUMERIC(10, 2);

-- Deckbuilder card data columns for an already-built database
-- (same as scripts/migrations/deckbuilder/001_card_data_foundation.sql):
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

CREATE INDEX IF NOT EXISTS idx_cards_first_print     ON magic_stats_owner.cards (oracle_id) WHERE first_print;
CREATE INDEX IF NOT EXISTS idx_cards_ub              ON magic_stats_owner.cards (is_universes_beyond);
CREATE INDEX IF NOT EXISTS idx_cards_set_type        ON magic_stats_owner.cards (set_type);
CREATE INDEX IF NOT EXISTS idx_cards_set_collector   ON magic_stats_owner.cards (set_code, collector_number);
CREATE INDEX IF NOT EXISTS idx_cards_token_identity  ON magic_stats_owner.cards (token_identity) WHERE token_identity IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_cards_oracle_id ON magic_stats_owner.cards (oracle_id);
CREATE INDEX IF NOT EXISTS idx_cards_name ON magic_stats_owner.cards (name);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_faces (
    id          SERIAL PRIMARY KEY,
    card_id     TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    face_index  INTEGER NOT NULL,
    name        TEXT NOT NULL,
    mana_cost   TEXT,
    type_line   TEXT,
    oracle_text TEXT,
    image_uri   TEXT,
    power       TEXT,
    toughness   TEXT,
    UNIQUE (card_id, face_index)
);

-- Front-face image lookups (collection gallery + deck overview) filter by
-- card_id; card_faces grows with the (large) cards table.
CREATE INDEX IF NOT EXISTS idx_card_faces_card_id ON magic_stats_owner.card_faces (card_id);

-- Deckbuilder (migration deckbuilder/001): per-face power/toughness and lookup by
-- any face name.
ALTER TABLE magic_stats_owner.card_faces ADD COLUMN IF NOT EXISTS power     TEXT;
ALTER TABLE magic_stats_owner.card_faces ADD COLUMN IF NOT EXISTS toughness TEXT;
CREATE INDEX IF NOT EXISTS idx_card_faces_name_lower ON magic_stats_owner.card_faces (lower(name));

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_colors (
    card_id TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    color   VARCHAR(1) NOT NULL CHECK (color IN ('W', 'U', 'B', 'R', 'G')),
    PRIMARY KEY (card_id, color)
);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_color_identity (
    card_id TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    color   VARCHAR(1) NOT NULL CHECK (color IN ('W', 'U', 'B', 'R', 'G')),
    PRIMARY KEY (card_id, color)
);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_keywords (
    card_id TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL,
    PRIMARY KEY (card_id, keyword)
);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_legalities (
    card_id TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    format  TEXT NOT NULL,
    status  TEXT NOT NULL CHECK (status IN ('legal', 'not_legal', 'banned', 'restricted')),
    PRIMARY KEY (card_id, format)
);

-- Deckbuilder card data child tables (spec S1, migration deckbuilder/001).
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

-- Link from a card to the tokens/emblems it creates (Scryfall all_parts).
-- token_card_id is the id Scryfall gives (no FK); resolved_token_card_id points
-- at a stored token row, resolved after each import.
CREATE TABLE IF NOT EXISTS magic_stats_owner.card_token_links (
    source_card_id         TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    token_card_id          TEXT NOT NULL,
    token_name             TEXT NOT NULL,
    token_type_line        TEXT,
    resolved_token_card_id TEXT REFERENCES magic_stats_owner.cards(id) ON DELETE SET NULL,
    PRIMARY KEY (source_card_id, token_card_id)
);
CREATE INDEX IF NOT EXISTS idx_card_token_links_resolved ON magic_stats_owner.card_token_links (resolved_token_card_id);

-- Scryfall set list (no FK from cards.set_code; missing sets are reported).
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

CREATE TABLE IF NOT EXISTS magic_stats_owner.oracle_tags (
    id        SERIAL PRIMARY KEY,
    oracle_id TEXT NOT NULL,
    tag       TEXT NOT NULL,
    UNIQUE (oracle_id, tag)
);

CREATE INDEX IF NOT EXISTS idx_oracle_tags_oracle_id ON magic_stats_owner.oracle_tags (oracle_id);

-- Gatherer/Scryfall rulings. Rulings are shared across all printings of a
-- card, so they key on oracle_id (like oracle_tags) rather than a printing id.
-- Populated from Scryfall's separate "rulings" bulk file by fetch_card_data.py.
CREATE TABLE IF NOT EXISTS magic_stats_owner.card_rulings (
    id           SERIAL PRIMARY KEY,
    oracle_id    TEXT NOT NULL,
    source       TEXT,
    published_at DATE,
    comment      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_card_rulings_oracle_id ON magic_stats_owner.card_rulings (oracle_id);

-- ---------------------------------------------------------------------------
-- 8. deck_component (cards belonging to a deck's decklist)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_component (
    id      SERIAL PRIMARY KEY,
    deck_id INTEGER REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    card_id TEXT REFERENCES magic_stats_owner.cards(id) ON DELETE SET NULL,
    count   INTEGER,
    name    TEXT,
    -- Whether this card counts as part of the actual deck. Driven by the
    -- card's PRIMARY category on import (Archidekt) or its board (Moxfield).
    -- Cards that are imported but excluded (Maybeboard / "Considered" /
    -- sideboard, etc.) are stored with in_deck = FALSE for later features.
    in_deck BOOLEAN NOT NULL DEFAULT TRUE,
    -- The board this line sits on (S5b; migration deckbuilder/008). in_deck
    -- always equals the board's counts_deck. The FK is added after
    -- deck_boards is created (section 11d).
    board_id INTEGER NOT NULL,
    -- Owner-managed collection tracking. physical_status marks whether a real
    -- copy of this card is in the deck ('in_deck'), it's a proxy ('proxy'), or
    -- unmarked ('unset', default). An 'in_deck' card claims one collection copy
    -- matching this card's printing (card_id) + physical_finish +
    -- physical_language (condition ignored). Marking never edits the card's
    -- printing/finish/language — those are set independently.
    physical_status   TEXT NOT NULL DEFAULT 'unset'
        CHECK (physical_status IN ('unset', 'in_deck', 'proxy')),
    -- Finish/language of the physical copy matched against the collection.
    -- Default to the most common identity ('Normal' / 'EN', matching the
    -- collection's tokens); set from the deck source (Archidekt modifier /
    -- Moxfield finish flags) on import.
    physical_finish   TEXT NOT NULL DEFAULT 'Normal',
    physical_language TEXT NOT NULL DEFAULT 'EN'
);

-- deck_overview, the printing swap, and card-usage all filter by deck_id;
-- this is a large per-deck table (~full decklist per deck).
CREATE INDEX IF NOT EXISTS idx_deck_component_deck_id ON magic_stats_owner.deck_component (deck_id);

-- Categories a deck component belongs to (Archidekt categories). Normalized:
-- one row per (component, category). `position` is the ordinal from the source
-- (0 = primary/main category); secondary categories are position >= 1 and are
-- stored now for later features. Moxfield has no categories, so Moxfield
-- components simply have no rows here.
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_component_categories (
    deck_component_id INTEGER NOT NULL
        REFERENCES magic_stats_owner.deck_component(id) ON DELETE CASCADE,
    category          TEXT NOT NULL,
    position          INTEGER NOT NULL,
    PRIMARY KEY (deck_component_id, category)
);

CREATE INDEX IF NOT EXISTS idx_deck_component_categories_component
    ON magic_stats_owner.deck_component_categories (deck_component_id);

-- ---------------------------------------------------------------------------
-- 9. achievements
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.achievements (
    id          SERIAL PRIMARY KEY,
    title       TEXT,
    description TEXT,
    amount      INTEGER,
    deck_id     INTEGER REFERENCES magic_stats_owner.decks(id) ON DELETE CASCADE,
    achieved    INTEGER
);

-- Achievements are loaded per deck on the deck show page.
CREATE INDEX IF NOT EXISTS idx_achievements_deck_id ON magic_stats_owner.achievements (deck_id);

-- ---------------------------------------------------------------------------
-- 10. deck_version_history
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_version_history (
    id               SERIAL PRIMARY KEY,
    deck_id          INTEGER NOT NULL REFERENCES magic_stats_owner.decks(id) ON DELETE CASCADE,
    change_type      VARCHAR(20) NOT NULL CHECK (change_type IN ('change', 'patch', 'rework')),
    previous_version INTEGER NOT NULL,
    previous_patch   INTEGER NOT NULL,
    previous_change  INTEGER NOT NULL,
    new_version      INTEGER NOT NULL,
    new_patch        INTEGER NOT NULL,
    new_change       INTEGER NOT NULL,
    comment          TEXT,
    timestamp        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Version history is read per deck (ordered by timestamp).
CREATE INDEX IF NOT EXISTS idx_deck_version_history_deck_id
    ON magic_stats_owner.deck_version_history (deck_id);

-- ---------------------------------------------------------------------------
-- 11. deck_tags
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_tags (
    id         SERIAL PRIMARY KEY,
    deck_id    INTEGER NOT NULL REFERENCES magic_stats_owner.decks(id) ON DELETE CASCADE,
    tag        VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- 'import': written by imports, replaced by every import.
    -- 'user': added by the owner, never touched by imports (S4b; migration deckbuilder/003).
    source     TEXT NOT NULL DEFAULT 'import'
        CONSTRAINT ck_deck_tags_source CHECK (source IN ('import', 'user')),
    UNIQUE (deck_id, tag)
);

-- For databases created before deckbuilder/003 (CREATE TABLE IF NOT EXISTS above
-- does not add columns to an existing table).
ALTER TABLE magic_stats_owner.deck_tags
    ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'import';

-- ---------------------------------------------------------------------------
-- 11b. deck_folders (owner-defined folders for organizing decks; nestable)
-- ---------------------------------------------------------------------------
-- Belongs to a player. parent_id nests folders (NULL = top-level); deleting a
-- folder cascades to its subfolders. decks.folder_id references this table and
-- is SET NULL on folder deletion, so decks are never removed with a folder.
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_folders (
    id         SERIAL PRIMARY KEY,
    player_id  INTEGER NOT NULL REFERENCES magic_stats_owner.players(id) ON DELETE CASCADE,
    name       VARCHAR(255) NOT NULL,
    parent_id  INTEGER REFERENCES magic_stats_owner.deck_folders(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_deck_folders_player_id ON magic_stats_owner.deck_folders (player_id);
CREATE INDEX IF NOT EXISTS idx_deck_folders_parent_id ON magic_stats_owner.deck_folders (parent_id);

-- Deferred FK for decks.folder_id (decks is created before deck_folders above).
-- Guarded so re-running the script doesn't error on an existing constraint.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_schema = 'magic_stats_owner'
          AND table_name = 'decks'
          AND constraint_name = 'fk_decks_folder_id'
    ) THEN
        ALTER TABLE magic_stats_owner.decks
            ADD CONSTRAINT fk_decks_folder_id
            FOREIGN KEY (folder_id)
            REFERENCES magic_stats_owner.deck_folders(id) ON DELETE SET NULL;
    END IF;
END $$;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_decklists_folder_id') THEN
        ALTER TABLE magic_stats_owner.decklists
            ADD CONSTRAINT fk_decklists_folder_id
            FOREIGN KEY (folder_id) REFERENCES magic_stats_owner.deck_folders(id) ON DELETE SET NULL;
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- 11c. deck_view_settings (spec S4a; migration deckbuilder/002)
-- ---------------------------------------------------------------------------
-- Saved deck overview settings per user and deck. deck_id NULL = the user's
-- default for decks without saved settings.
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_view_settings (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES magic_stats_owner.users(id) ON DELETE CASCADE,
    deck_id    INTEGER REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    settings   JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_deck_view_settings_user_deck
    ON magic_stats_owner.deck_view_settings (user_id, COALESCE(deck_id, 0));

-- ---------------------------------------------------------------------------
-- 11d. deck_boards (spec S5b; migration deckbuilder/008)
-- ---------------------------------------------------------------------------
-- Boards of a deck. Every deck gets Mainboard, Commander, Companion (count
-- toward deck and price) and Sideboard, Maybeboard (count toward nothing);
-- custom boards work like the maybeboard and always count toward nothing
-- (design pass, migration deckbuilder/025). hidden is no longer used (always
-- false). The app creates the default boards when a deck is inserted.
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_boards (
    id           SERIAL PRIMARY KEY,
    deck_id      INTEGER NOT NULL REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    kind         TEXT NOT NULL
        CONSTRAINT ck_deck_boards_kind
        CHECK (kind IN ('main', 'commander', 'companion', 'side', 'maybe', 'custom')),
    position     INTEGER NOT NULL DEFAULT 0,
    hidden       BOOLEAN NOT NULL DEFAULT false,
    counts_deck  BOOLEAN NOT NULL DEFAULT false,
    counts_price BOOLEAN NOT NULL DEFAULT false,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_deck_boards_name UNIQUE (deck_id, name)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_deck_boards_kind
    ON magic_stats_owner.deck_boards (deck_id, kind) WHERE kind <> 'custom';
CREATE INDEX IF NOT EXISTS idx_deck_boards_deck_id ON magic_stats_owner.deck_boards (deck_id);
CREATE INDEX IF NOT EXISTS idx_deck_component_board_id ON magic_stats_owner.deck_component (board_id);

-- Deferred FK for deck_component.board_id (deck_component is created first).
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.table_constraints
        WHERE constraint_schema = 'magic_stats_owner'
          AND table_name = 'deck_component'
          AND constraint_name = 'fk_deck_component_board_id'
    ) AND NOT EXISTS (
        SELECT 1 FROM information_schema.key_column_usage
        WHERE table_schema = 'magic_stats_owner' AND table_name = 'deck_component'
          AND column_name = 'board_id' AND position_in_unique_constraint IS NOT NULL
    ) THEN
        ALTER TABLE magic_stats_owner.deck_component
            ADD CONSTRAINT fk_deck_component_board_id
            FOREIGN KEY (board_id) REFERENCES magic_stats_owner.deck_boards(id);
    END IF;
END $$;
-- For an already-built database, boards and board_id are added and filled by
-- scripts/migrations/deckbuilder/008_deck_boards.sql.

-- ---------------------------------------------------------------------------
-- 11e. deck history (spec S5c; migration deckbuilder/009)
-- ---------------------------------------------------------------------------
-- deck_events: one row per change to a deck (who, when, what kind, details).
-- deck_version_cards: the card list stored with each version bump.
-- deck_version_history.user_id: who made the version.
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_events (
    id          SERIAL PRIMARY KEY,
    deck_id     INTEGER NOT NULL REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    user_id     INTEGER REFERENCES magic_stats_owner.users(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind        VARCHAR(40) NOT NULL,
    data        JSONB
);
CREATE INDEX IF NOT EXISTS ix_deck_events_deck_created
    ON magic_stats_owner.deck_events (deck_id, created_at DESC);

ALTER TABLE magic_stats_owner.deck_version_history
    ADD COLUMN IF NOT EXISTS user_id INTEGER
    REFERENCES magic_stats_owner.users(id) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_version_cards (
    id                 SERIAL PRIMARY KEY,
    version_history_id INTEGER NOT NULL
                       REFERENCES magic_stats_owner.deck_version_history(id) ON DELETE CASCADE,
    board_kind         VARCHAR NOT NULL,
    board_name         VARCHAR NOT NULL,
    card_id            VARCHAR,
    name               VARCHAR NOT NULL,
    count              INTEGER NOT NULL DEFAULT 1,
    finish             VARCHAR,
    language           VARCHAR
);
CREATE INDEX IF NOT EXISTS ix_deck_version_cards_version
    ON magic_stats_owner.deck_version_cards (version_history_id);

-- The decklist's own tags and versions (migration deckbuilder/027). The statistics deck keeps deck_tags (a copy that
-- follows the linked list) and deck_version_history (no card lists; deck_version_cards is no longer read).
CREATE TABLE IF NOT EXISTS magic_stats_owner.decklist_tags (
    id         SERIAL PRIMARY KEY,
    deck_id    INTEGER NOT NULL REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    tag        VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    source     TEXT NOT NULL DEFAULT 'import'
        CONSTRAINT ck_decklist_tags_source CHECK (source IN ('import', 'user')),
    CONSTRAINT uq_decklist_tags_deck_tag UNIQUE (deck_id, tag)
);
CREATE TABLE IF NOT EXISTS magic_stats_owner.decklist_versions (
    id               SERIAL PRIMARY KEY,
    deck_id          INTEGER NOT NULL REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    change_type      VARCHAR(20) NOT NULL CHECK (change_type IN ('change', 'patch', 'rework')),
    previous_version INTEGER NOT NULL,
    previous_patch   INTEGER NOT NULL,
    previous_change  INTEGER NOT NULL,
    new_version      INTEGER NOT NULL,
    new_patch        INTEGER NOT NULL,
    new_change       INTEGER NOT NULL,
    comment          TEXT,
    timestamp        TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id          INTEGER REFERENCES magic_stats_owner.users(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_decklist_versions_deck_id ON magic_stats_owner.decklist_versions (deck_id);
CREATE TABLE IF NOT EXISTS magic_stats_owner.decklist_version_cards (
    id                 SERIAL PRIMARY KEY,
    version_history_id INTEGER NOT NULL
                       REFERENCES magic_stats_owner.decklist_versions(id) ON DELETE CASCADE,
    board_kind         VARCHAR NOT NULL,
    board_name         VARCHAR NOT NULL,
    card_id            VARCHAR,
    name               VARCHAR NOT NULL,
    count              INTEGER NOT NULL DEFAULT 1,
    finish             VARCHAR,
    language           VARCHAR
);
CREATE INDEX IF NOT EXISTS ix_decklist_version_cards_version
    ON magic_stats_owner.decklist_version_cards (version_history_id);

-- ---------------------------------------------------------------------------
-- 11f. deck snapshots and the undo chain (spec S6d; migration deckbuilder/011)
-- ---------------------------------------------------------------------------
-- deck_events.reverted_by points to the 'undo' event that reverted the event.
-- A snapshot keeps the boards and card lines of a deck at the time the owner named it.
-- (For an already-built database, 011 adds deck_events.reverted_by and the three tables.)
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_snapshots (
    id          SERIAL PRIMARY KEY,
    deck_id     INTEGER NOT NULL REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    user_id     INTEGER REFERENCES magic_stats_owner.users(id) ON DELETE SET NULL,
    name        VARCHAR(100) NOT NULL,
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_deck_snapshots_deck
    ON magic_stats_owner.deck_snapshots (deck_id, created_at DESC);

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_snapshot_boards (
    id            SERIAL PRIMARY KEY,
    snapshot_id   INTEGER NOT NULL REFERENCES magic_stats_owner.deck_snapshots(id) ON DELETE CASCADE,
    name          VARCHAR NOT NULL,
    kind          VARCHAR NOT NULL,
    position      INTEGER NOT NULL DEFAULT 0,
    hidden        BOOLEAN NOT NULL DEFAULT false,
    counts_deck   BOOLEAN NOT NULL DEFAULT false,
    counts_price  BOOLEAN NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS ix_deck_snapshot_boards_snapshot
    ON magic_stats_owner.deck_snapshot_boards (snapshot_id);

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_snapshot_lines (
    id            SERIAL PRIMARY KEY,
    snapshot_id   INTEGER NOT NULL REFERENCES magic_stats_owner.deck_snapshots(id) ON DELETE CASCADE,
    board_name    VARCHAR NOT NULL,
    card_id       VARCHAR,
    name          VARCHAR NOT NULL,
    count         INTEGER NOT NULL DEFAULT 1,
    finish        VARCHAR,
    language      VARCHAR,
    categories    JSONB
);
CREATE INDEX IF NOT EXISTS ix_deck_snapshot_lines_snapshot
    ON magic_stats_owner.deck_snapshot_lines (snapshot_id);

ALTER TABLE magic_stats_owner.deck_events
    ADD COLUMN IF NOT EXISTS reverted_by INTEGER REFERENCES magic_stats_owner.deck_events(id) ON DELETE SET NULL;

-- ---------------------------------------------------------------------------
-- 11g. board templates and card tags (spec S6e; migration deckbuilder/012)
-- ---------------------------------------------------------------------------
-- Board templates are no longer used (design pass, migration deckbuilder/025):
-- the table stays for backups, and deck_boards.template_id stays NULL. Card tags are GLOBAL (deck_id
-- NULL, shared by all the user's decks) or belong to ONE deck.
CREATE TABLE IF NOT EXISTS magic_stats_owner.board_templates (
    id            SERIAL PRIMARY KEY,
    user_id       INTEGER NOT NULL REFERENCES magic_stats_owner.users(id) ON DELETE CASCADE,
    name          VARCHAR(100) NOT NULL,
    position      INTEGER NOT NULL DEFAULT 0,
    hidden        BOOLEAN NOT NULL DEFAULT false,
    counts_deck   BOOLEAN NOT NULL DEFAULT false,
    counts_price  BOOLEAN NOT NULL DEFAULT false,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_board_templates_user_name
    ON magic_stats_owner.board_templates (user_id, lower(name));

ALTER TABLE magic_stats_owner.deck_boards
    ADD COLUMN IF NOT EXISTS template_id INTEGER
    REFERENCES magic_stats_owner.board_templates(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_deck_boards_template ON magic_stats_owner.deck_boards (template_id);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_tags (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES magic_stats_owner.users(id) ON DELETE CASCADE,
    deck_id     INTEGER REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    name        VARCHAR(40) NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_card_tags_global
    ON magic_stats_owner.card_tags (user_id, lower(name)) WHERE deck_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_card_tags_deck
    ON magic_stats_owner.card_tags (deck_id, lower(name)) WHERE deck_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_component_tags (
    deck_component_id  INTEGER NOT NULL REFERENCES magic_stats_owner.deck_component(id) ON DELETE CASCADE,
    tag_id             INTEGER NOT NULL REFERENCES magic_stats_owner.card_tags(id) ON DELETE CASCADE,
    PRIMARY KEY (deck_component_id, tag_id)
);
CREATE INDEX IF NOT EXISTS ix_deck_component_tags_tag ON magic_stats_owner.deck_component_tags (tag_id);

ALTER TABLE magic_stats_owner.deck_snapshot_lines ADD COLUMN IF NOT EXISTS tags JSONB;

-- ---------------------------------------------------------------------------
-- 11h. card search presets (spec S7; migration deckbuilder/013)
-- ---------------------------------------------------------------------------
-- deck_id NULL = a preset for all the user's decks; set = for one deck.
CREATE TABLE IF NOT EXISTS magic_stats_owner.search_presets (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES magic_stats_owner.users(id) ON DELETE CASCADE,
    deck_id     INTEGER REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    name        VARCHAR(60) NOT NULL,
    filters     JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_default  BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_search_presets_user ON magic_stats_owner.search_presets (user_id, deck_id);

-- ---------------------------------------------------------------------------
-- 11i. format rule data (spec S9; migration deckbuilder/014)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.format_points (
    format      VARCHAR(50)  NOT NULL,
    card_name   VARCHAR(200) NOT NULL,
    points      INTEGER      NOT NULL CHECK (points >= 0),
    fetched_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (format, card_name)
);
CREATE TABLE IF NOT EXISTS magic_stats_owner.format_bans (
    format      VARCHAR(50)  NOT NULL,
    card_name   VARCHAR(200) NOT NULL,
    note        VARCHAR(200),
    PRIMARY KEY (format, card_name)
);
INSERT INTO magic_stats_owner.format_bans (format, card_name, note)
VALUES ('Value Vintage', 'Nadu, Winged Wisdom', 'Community ban (valuevintagemtg.com)')
ON CONFLICT (format, card_name) DO NOTHING;

-- ---------------------------------------------------------------------------
-- 11j. saved views of the collection page (spec S10a; migration deckbuilder/015)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.collection_views (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES magic_stats_owner.users(id) ON DELETE CASCADE,
    name        VARCHAR(60) NOT NULL,
    settings    JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_default  BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_collection_views_user ON magic_stats_owner.collection_views (user_id);

-- ---------------------------------------------------------------------------
-- 11k. acquire list and wishlist (spec S10c; migration deckbuilder/017). deck_id NULL = the wishlist.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.acquire_items (
    id         SERIAL PRIMARY KEY,
    player_id  INTEGER NOT NULL REFERENCES magic_stats_owner.players(id) ON DELETE CASCADE,
    deck_id    INTEGER REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    card_id    TEXT NOT NULL REFERENCES magic_stats_owner.cards(id) ON DELETE CASCADE,
    finish     TEXT NOT NULL DEFAULT 'Normal',
    language   TEXT NOT NULL DEFAULT 'EN',
    count      INTEGER NOT NULL DEFAULT 1 CHECK (count > 0 AND count <= 99),
    note       VARCHAR(200),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_acquire_items
    ON magic_stats_owner.acquire_items (player_id, COALESCE(deck_id, 0), card_id, finish, language);
CREATE INDEX IF NOT EXISTS ix_acquire_items_deck ON magic_stats_owner.acquire_items (deck_id);

-- ---------------------------------------------------------------------------
-- 11l. deck comments, the comments badge and the deck primer (spec S12b; migration deckbuilder/021)
-- ---------------------------------------------------------------------------
-- user_id NULL = deleted user; parent_id = the comment answered; deleted_at = deleted but kept for its replies.
CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_comments (
    id         SERIAL PRIMARY KEY,
    deck_id    INTEGER NOT NULL REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    user_id    INTEGER REFERENCES magic_stats_owner.users(id) ON DELETE SET NULL,
    parent_id  INTEGER REFERENCES magic_stats_owner.deck_comments(id) ON DELETE CASCADE,
    body       TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    edited_at  TIMESTAMPTZ,
    deleted_at TIMESTAMPTZ,
    CONSTRAINT ck_deck_comments_body CHECK (char_length(body) <= 2000)
);
CREATE INDEX IF NOT EXISTS ix_deck_comments_deck ON magic_stats_owner.deck_comments (deck_id, created_at);
CREATE INDEX IF NOT EXISTS ix_deck_comments_parent ON magic_stats_owner.deck_comments (parent_id);
ALTER TABLE magic_stats_owner.users ADD COLUMN IF NOT EXISTS comments_seen_at TIMESTAMPTZ;
ALTER TABLE magic_stats_owner.decks ADD COLUMN IF NOT EXISTS primer TEXT;

-- ---------------------------------------------------------------------------
-- 11m. sharing: shared folders, collection visibility, card packages (spec S12c; migration deckbuilder/022)
-- ---------------------------------------------------------------------------
-- Shared and public mean visible to every logged-in user. A package names cards, not printings.
ALTER TABLE magic_stats_owner.deck_folders ADD COLUMN IF NOT EXISTS shared BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE magic_stats_owner.users ADD COLUMN IF NOT EXISTS collection_visible BOOLEAN NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS magic_stats_owner.card_packages (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES magic_stats_owner.users(id) ON DELETE CASCADE,
    name        VARCHAR(100) NOT NULL,
    description TEXT,
    format      TEXT,
    public      BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_card_packages_user ON magic_stats_owner.card_packages (user_id);
CREATE INDEX IF NOT EXISTS ix_card_packages_public ON magic_stats_owner.card_packages (public);
CREATE TABLE IF NOT EXISTS magic_stats_owner.card_package_lines (
    id         SERIAL PRIMARY KEY,
    package_id INTEGER NOT NULL REFERENCES magic_stats_owner.card_packages(id) ON DELETE CASCADE,
    oracle_id  TEXT NOT NULL,
    name       TEXT NOT NULL,
    count      INTEGER NOT NULL DEFAULT 1 CHECK (count > 0 AND count <= 99),
    category   VARCHAR(60)
);
CREATE INDEX IF NOT EXISTS ix_card_package_lines_package ON magic_stats_owner.card_package_lines (package_id);

-- ---------------------------------------------------------------------------
-- 11n. trade lists (spec S13; migration deckbuilder/023)
-- ---------------------------------------------------------------------------
-- for_trade_count is only checked for >= 0; the application reads min(for_trade_count, count).
ALTER TABLE magic_stats_owner.player_collection ADD COLUMN IF NOT EXISTS for_trade_count INTEGER NOT NULL DEFAULT 0;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_player_collection_for_trade') THEN
        ALTER TABLE magic_stats_owner.player_collection
            ADD CONSTRAINT ck_player_collection_for_trade CHECK (for_trade_count >= 0);
    END IF;
END $$;
ALTER TABLE magic_stats_owner.acquire_items ADD COLUMN IF NOT EXISTS offered BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE magic_stats_owner.users ADD COLUMN IF NOT EXISTS trade_visible BOOLEAN NOT NULL DEFAULT false;

-- ---------------------------------------------------------------------------
-- 12. audit_log
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.audit_log (
    id          SERIAL PRIMARY KEY,
    timestamp   TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id     INTEGER NOT NULL REFERENCES magic_stats_owner.users(id) ON DELETE RESTRICT,
    username    TEXT NOT NULL,
    action      TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id   TEXT,
    details     TEXT
);

-- ---------------------------------------------------------------------------
-- 13. player_collection (a player's owned cards, collapsed to a count)
-- ---------------------------------------------------------------------------
-- One row per distinct physical card a player owns. Two source rows collapse
-- into one (quantities summed) only when printing, finish, condition and
-- language are all identical, so the dedup key is
-- (player_id, scryfall_id, finish, condition, language).
--
-- card_id links to our cards (printing) table when the printing can be
-- resolved (by Scryfall id, else by name — see resolve_card_id), and is NULL
-- when no matching card is stored. The scryfall_id / name / set / collector
-- columns are retained from the import so the entry stays meaningful even when
-- card_id is NULL.
CREATE TABLE IF NOT EXISTS magic_stats_owner.player_collection (
    id               SERIAL PRIMARY KEY,
    player_id        INTEGER NOT NULL
        REFERENCES magic_stats_owner.players(id) ON DELETE CASCADE,
    card_id          TEXT
        REFERENCES magic_stats_owner.cards(id) ON DELETE SET NULL,
    scryfall_id      TEXT NOT NULL,
    finish           TEXT NOT NULL,
    condition        TEXT NOT NULL,
    language         TEXT NOT NULL,
    name             TEXT NOT NULL,
    set_code         TEXT,
    set_name         TEXT,
    collector_number TEXT,
    count            INTEGER NOT NULL DEFAULT 1 CHECK (count > 0),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- S10b (migration deckbuilder/016): where the copies are, a note and what was paid per copy.
    location         VARCHAR(60) NOT NULL DEFAULT '',
    notes            TEXT,
    purchase_price   NUMERIC(10, 2) CONSTRAINT ck_player_collection_purchase_price
        CHECK (purchase_price IS NULL OR purchase_price >= 0),
    -- The location is part of the key: the same card can sit in two places.
    CONSTRAINT uq_player_collection_entry
        UNIQUE (player_id, scryfall_id, finish, condition, language, location)
);

CREATE INDEX IF NOT EXISTS idx_player_collection_player
    ON magic_stats_owner.player_collection (player_id);

CREATE INDEX IF NOT EXISTS idx_player_collection_card
    ON magic_stats_owner.player_collection (card_id);

-- S10b (migration deckbuilder/016). A database built before S10b gets these from the migration.
ALTER TABLE magic_stats_owner.player_collection
    ADD COLUMN IF NOT EXISTS location       VARCHAR(60) NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS notes          TEXT,
    ADD COLUMN IF NOT EXISTS purchase_price NUMERIC(10, 2);
CREATE INDEX IF NOT EXISTS idx_player_collection_location
    ON magic_stats_owner.player_collection (player_id, location);

-- The owner's own tags for collection entries (S10b).
CREATE TABLE IF NOT EXISTS magic_stats_owner.collection_tags (
    id         SERIAL PRIMARY KEY,
    player_id  INTEGER NOT NULL REFERENCES magic_stats_owner.players(id) ON DELETE CASCADE,
    name       VARCHAR(40) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_collection_tags_name
    ON magic_stats_owner.collection_tags (player_id, lower(name));
CREATE TABLE IF NOT EXISTS magic_stats_owner.collection_entry_tags (
    entry_id INTEGER NOT NULL REFERENCES magic_stats_owner.player_collection(id) ON DELETE CASCADE,
    tag_id   INTEGER NOT NULL REFERENCES magic_stats_owner.collection_tags(id) ON DELETE CASCADE,
    PRIMARY KEY (entry_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_collection_entry_tags_tag ON magic_stats_owner.collection_entry_tags (tag_id);

-- ---------------------------------------------------------------------------
-- 14. Views
-- ---------------------------------------------------------------------------

CREATE OR REPLACE VIEW magic_stats_owner.v_color_usage AS
SELECT
    c.name AS color,
    ROUND(
        COUNT(DISTINCT g.id)::numeric * 100.0
        / NULLIF((SELECT COUNT(*) FROM magic_stats_owner.games), 0)::numeric,
        2
    ) AS likelihood,
    ROUND((
        SELECT AVG(temp.color_count)
        FROM (
            SELECT g_1.id AS game_id,
                   c_1.name AS color_name,
                   COUNT(c_1.name) AS color_count
            FROM magic_stats_owner.games g_1
            JOIN magic_stats_owner.participants p_1 ON g_1.id = p_1.game_id
            JOIN magic_stats_owner.color_identities ci_1 ON p_1.color_identity = ci_1.name
            JOIN magic_stats_owner.color_components cic_1 ON ci_1.name = cic_1.color_identity
            JOIN magic_stats_owner.colors c_1 ON cic_1.color = c_1.name
            WHERE c_1.name = c.name AND g_1.cedh = false
            GROUP BY g_1.id, c_1.name
        ) temp
    ), 2) AS average,
    ROUND(
        COUNT(DISTINCT CASE WHEN cic.color = c.name THEN d.id ELSE NULL END)::numeric * 100.0
        / NULLIF((SELECT COUNT(DISTINCT decks.id) FROM magic_stats_owner.decks), 0)::numeric,
        2
    ) AS deck_percentage
FROM magic_stats_owner.games g
JOIN magic_stats_owner.participants p ON g.id = p.game_id
JOIN magic_stats_owner.decks d ON p.deck_id = d.id
-- Color identity at game time (participant snapshot, S5a; migration deckbuilder/006).
JOIN magic_stats_owner.color_identities ci ON p.color_identity = ci.name
JOIN magic_stats_owner.color_components cic ON ci.name = cic.color_identity
JOIN magic_stats_owner.colors c ON cic.color = c.name
-- Casual games by the game's own flag; decks.cedh is no longer used (migration deckbuilder/026).
WHERE g.cedh = false
GROUP BY c.name;

-- Decks per player and colour: active decks that are not cEDH decks by their games (more than half of the games
-- cEDH; no games = casual). decks.cedh is no longer used (migration deckbuilder/026).
CREATE OR REPLACE VIEW magic_stats_owner.v_color_usage_player AS
WITH deck_mode AS (
    SELECT p.deck_id,
           COUNT(*) FILTER (WHERE g.cedh) * 2 > COUNT(*) AS is_cedh
    FROM magic_stats_owner.participants p
    JOIN magic_stats_owner.games g ON g.id = p.game_id
    GROUP BY p.deck_id
),
casual_decks AS (
    SELECT d.*
    FROM magic_stats_owner.decks d
    LEFT JOIN deck_mode m ON m.deck_id = d.id
    WHERE d.active = true AND COALESCE(m.is_cedh, false) = false
)
SELECT
    p.name AS "Player",
    COUNT(DISTINCT d.id) AS "Decks",
    ROUND(SUM(CASE WHEN cc.color = 'White' THEN 1 ELSE 0 END)::numeric * 100.0 / NULLIF(COUNT(DISTINCT d.id), 0)::numeric, 2) AS white,
    ROUND(SUM(CASE WHEN cc.color = 'Blue' THEN 1 ELSE 0 END)::numeric * 100.0 / NULLIF(COUNT(DISTINCT d.id), 0)::numeric, 2) AS blue,
    ROUND(SUM(CASE WHEN cc.color = 'Black' THEN 1 ELSE 0 END)::numeric * 100.0 / NULLIF(COUNT(DISTINCT d.id), 0)::numeric, 2) AS black,
    ROUND(SUM(CASE WHEN cc.color = 'Red' THEN 1 ELSE 0 END)::numeric * 100.0 / NULLIF(COUNT(DISTINCT d.id), 0)::numeric, 2) AS red,
    ROUND(SUM(CASE WHEN cc.color = 'Green' THEN 1 ELSE 0 END)::numeric * 100.0 / NULLIF(COUNT(DISTINCT d.id), 0)::numeric, 2) AS green,
    (SELECT ROUND(AVG(ci_1.amount), 2)
     FROM magic_stats_owner.players p_1
     JOIN casual_decks d_1 ON p_1.id = d_1.player_id
     JOIN magic_stats_owner.color_identities ci_1 ON d_1.color_identity = ci_1.name
     WHERE p_1.name = p.name
     GROUP BY p_1.id) AS avg_number_of_colors
FROM magic_stats_owner.players p
JOIN casual_decks d ON d.player_id = p.id
JOIN magic_stats_owner.color_identities ci ON ci.name = d.color_identity
LEFT JOIN magic_stats_owner.color_components cc ON cc.color_identity = d.color_identity
LEFT JOIN magic_stats_owner.colors c ON cc.color = c.name
GROUP BY p.name
ORDER BY COUNT(DISTINCT d.id) DESC;

-- Collection availability: per (player, printing, finish, language) pool, how
-- many copies the player owns vs. how many are claimed by deck cards marked
-- 'in_deck', with an over_claimed flag. Finish/language are lower-cased so
-- case variants collapse. See scripts/add_deck_component_collection_tracking.sql.
CREATE OR REPLACE VIEW magic_stats_owner.v_player_printing_availability AS
WITH owned AS (
    SELECT
        pc.player_id,
        pc.card_id,
        LOWER(COALESCE(pc.finish, ''))   AS finish_key,
        LOWER(COALESCE(pc.language, '')) AS language_key,
        SUM(pc.count)                    AS owned_count
    FROM magic_stats_owner.player_collection pc
    WHERE pc.card_id IS NOT NULL
    GROUP BY pc.player_id, pc.card_id,
             LOWER(COALESCE(pc.finish, '')), LOWER(COALESCE(pc.language, ''))
),
claimed AS (
    SELECT
        d.player_id,
        dc.card_id,
        LOWER(COALESCE(dc.physical_finish, ''))   AS finish_key,
        LOWER(COALESCE(dc.physical_language, '')) AS language_key,
        SUM(COALESCE(dc.count, 1))                AS claimed_count
    FROM magic_stats_owner.deck_component dc
    JOIN magic_stats_owner.decklists d ON d.id = dc.deck_id
    WHERE dc.physical_status = 'in_deck'
      AND dc.card_id IS NOT NULL
      -- Only active decks allocate physical copies; a shelved/inactive deck no
      -- longer holds a card against the collection.
      AND d.active IS TRUE
    GROUP BY d.player_id, dc.card_id,
             LOWER(COALESCE(dc.physical_finish, '')), LOWER(COALESCE(dc.physical_language, ''))
)
SELECT
    COALESCE(o.player_id, c.player_id)       AS player_id,
    COALESCE(o.card_id, c.card_id)           AS card_id,
    COALESCE(o.finish_key, c.finish_key)     AS finish_key,
    COALESCE(o.language_key, c.language_key) AS language_key,
    COALESCE(o.owned_count, 0)               AS owned_count,
    COALESCE(c.claimed_count, 0)             AS claimed_count,
    (COALESCE(c.claimed_count, 0) > COALESCE(o.owned_count, 0)) AS over_claimed
FROM owned o
FULL OUTER JOIN claimed c
    ON o.player_id = c.player_id
   AND o.card_id = c.card_id
   AND o.finish_key = c.finish_key
   AND o.language_key = c.language_key;

-- Resolved collection status per deck_component (consumed by the deck overview
-- and collection pages). 'available'/'owned_no_copy' for the exact printing use
-- the exact printing+finish+language pool; when the exact printing isn't owned
-- the 'owned_other'/'owned_no_copy' fallback uses ORACLE-level totals (summed
-- across all printings) because availability of a physical copy doesn't depend
-- on printing. See the migration script for the full status list.
CREATE OR REPLACE VIEW magic_stats_owner.v_deck_card_collection_status AS
WITH oracle_availability AS (
    SELECT
        av.player_id,
        c.oracle_id,
        SUM(av.owned_count)   AS owned_count,
        SUM(av.claimed_count) AS claimed_count
    FROM magic_stats_owner.v_player_printing_availability av
    JOIN magic_stats_owner.cards c ON c.id = av.card_id
    GROUP BY av.player_id, c.oracle_id
)
SELECT
    dc.id            AS deck_component_id,
    dc.deck_id       AS deck_id,
    d.player_id      AS player_id,
    dc.card_id       AS card_id,
    dc.physical_status,
    dc.physical_finish,
    dc.physical_language,
    COALESCE(av.owned_count, 0)   AS owned_count,
    COALESCE(av.claimed_count, 0) AS claimed_count,
    CASE
        WHEN dc.physical_status = 'in_deck' AND COALESCE(av.over_claimed, TRUE) THEN 'in_deck_faulty'
        WHEN dc.physical_status = 'in_deck' THEN 'in_deck_ok'
        WHEN dc.physical_status = 'proxy' THEN 'proxy'
        WHEN COALESCE(av.owned_count, 0) > COALESCE(av.claimed_count, 0) THEN 'available'
        WHEN COALESCE(av.owned_count, 0) > 0 THEN 'owned_no_copy'
        WHEN COALESCE(oa.owned_count, 0) > COALESCE(oa.claimed_count, 0) THEN 'owned_other'
        WHEN COALESCE(oa.owned_count, 0) > 0 THEN 'owned_no_copy'
        ELSE 'not_owned'
    END AS status
FROM magic_stats_owner.deck_component dc
JOIN magic_stats_owner.decklists d ON d.id = dc.deck_id
LEFT JOIN magic_stats_owner.cards dcard ON dcard.id = dc.card_id
LEFT JOIN magic_stats_owner.v_player_printing_availability av
       ON av.player_id = d.player_id
      AND av.card_id = dc.card_id
      AND av.finish_key = LOWER(dc.physical_finish)
      AND av.language_key = LOWER(dc.physical_language)
LEFT JOIN oracle_availability oa
       ON oa.player_id = d.player_id
      AND oa.oracle_id = dcard.oracle_id;

-- =============================================================================
-- End of full build script.
-- =============================================================================
