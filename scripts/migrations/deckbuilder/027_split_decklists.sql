-- =============================================================================
-- 027_split_decklists.sql
--
-- Spec:   Decoupling the deckbuilder from the statistics, step 3a (docs/deckbuilder-stats-decoupling.md 11, 12).
--         decks stays the STATISTICS deck (games, Elo, played version, achievements, its tags and version history).
--         The deckbuilder's decklist moves to the new table decklists, with the SAME id for every existing deck that
--         gets one. A decklist is created for every deck with card lines, with an external link, or made on the
--         deckbuilder's new-deck page (a 'create' event): 143 decks on the local copy (12.6).
-- Kind:   NEW TABLES decklists, decklist_tags, decklist_versions, decklist_version_cards (copies, the originals stay).
--         FOREIGN KEYS of deck_component, deck_boards, deck_events, deck_snapshots, deck_comments,
--         deck_view_settings, search_presets, acquire_items and card_tags move from decks to decklists (values
--         unchanged).
--         NEW COLUMNS decks.decklist_id (unique, ON DELETE SET NULL), participants.decklist_id and
--         participants.decklist_version (filled from the current link and deck_version).
--         VIEWS v_player_printing_availability and v_deck_card_collection_status join decklists instead of decks.
-- LOSS:   Rows of the moved tables that belong to a deck WITHOUT a decklist are deleted before the foreign key moves:
--         on the local copy the 1,845 empty default boards of the statistics-only decks and their 4 change events
--         (owner: accepted, 12.6). Nothing else is deleted; decks keeps all its columns (the deckbuilder columns are
--         dropped by a later migration once nothing reads them).
-- Re-run: Idempotent (IF NOT EXISTS, ON CONFLICT DO NOTHING, constraints checked by name).
--
-- Apply (owner, production, in number order before go-live, together with the code of step 3a):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/027_split_decklists.sql
-- =============================================================================

BEGIN;

-- --- 1. decklists ------------------------------------------------------------------------------------------------
-- New decklists take their id from the decks sequence, so a decklist id never equals the id of an unrelated
-- statistics deck, and a statistics deck made from a decklist can take the decklist's id.
CREATE TABLE IF NOT EXISTS magic_stats_owner.decklists (
    id             INTEGER PRIMARY KEY DEFAULT nextval('magic_stats_owner.decks_id_seq'),
    name           TEXT NOT NULL,
    active         BOOLEAN NOT NULL DEFAULT true,
    commander      TEXT NOT NULL,
    partner        TEXT,
    player_id      INTEGER NOT NULL REFERENCES magic_stats_owner.players(id) ON DELETE RESTRICT,
    color_identity TEXT NOT NULL REFERENCES magic_stats_owner.color_identities(name) ON DELETE RESTRICT,
    folder_id      INTEGER REFERENCES magic_stats_owner.deck_folders(id) ON DELETE SET NULL,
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

INSERT INTO magic_stats_owner.decklists
    (id, name, active, commander, partner, player_id, color_identity, folder_id, decklist, decksite, archidekt_id,
     image_uri, last_rework, last_change, last_patch, version, patch, change, pinned, visibility, status, format,
     notes, primer, budget_eur, created_at, updated_at)
SELECT d.id, d.name, d.active, d.commander, d.partner, d.player_id, d.color_identity, d.folder_id, d.decklist,
       d.decksite, d.archidekt_id, d.image_uri, d.last_rework, d.last_change, d.last_patch, d.version, d.patch,
       d.change, d.pinned, d.visibility, d.status, d.format, d.notes, d.primer, d.budget_eur, d.created_at,
       d.updated_at
FROM magic_stats_owner.decks d
WHERE EXISTS (SELECT 1 FROM magic_stats_owner.deck_component c WHERE c.deck_id = d.id)
   OR COALESCE(d.decklist, '') <> '' OR COALESCE(d.archidekt_id, '') <> ''
   OR EXISTS (SELECT 1 FROM magic_stats_owner.deck_events e WHERE e.deck_id = d.id AND e.kind = 'create')
ON CONFLICT (id) DO NOTHING;

-- --- 2. the link -------------------------------------------------------------------------------------------------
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
UPDATE magic_stats_owner.decks d SET decklist_id = d.id
WHERE d.decklist_id IS NULL AND EXISTS (SELECT 1 FROM magic_stats_owner.decklists l WHERE l.id = d.id)
  AND NOT EXISTS (SELECT 1 FROM magic_stats_owner.decks o WHERE o.decklist_id = d.id);

-- --- 3. tags: the decklist owns them, the statistics deck keeps its copy in deck_tags (11.3) -----------------------
CREATE TABLE IF NOT EXISTS magic_stats_owner.decklist_tags (
    id         SERIAL PRIMARY KEY,
    deck_id    INTEGER NOT NULL REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE,
    tag        VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    source     TEXT NOT NULL DEFAULT 'import'
        CONSTRAINT ck_decklist_tags_source CHECK (source IN ('import', 'user')),
    CONSTRAINT uq_decklist_tags_deck_tag UNIQUE (deck_id, tag)
);
INSERT INTO magic_stats_owner.decklist_tags (deck_id, tag, created_at, source)
SELECT t.deck_id, t.tag, t.created_at, t.source
FROM magic_stats_owner.deck_tags t
JOIN magic_stats_owner.decklists l ON l.id = t.deck_id
ON CONFLICT (deck_id, tag) DO NOTHING;

-- --- 4. versions: both sides hold one; the decklist's history is a copy with the card lists (11.4, rule 5) --------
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

-- The copies keep the ids of the originals, so the card lines find their version and a re-run copies nothing twice.
INSERT INTO magic_stats_owner.decklist_versions
    (id, deck_id, change_type, previous_version, previous_patch, previous_change, new_version, new_patch, new_change,
     comment, timestamp, user_id)
SELECT h.id, h.deck_id, h.change_type, h.previous_version, h.previous_patch, h.previous_change, h.new_version,
       h.new_patch, h.new_change, h.comment, h.timestamp, h.user_id
FROM magic_stats_owner.deck_version_history h
JOIN magic_stats_owner.decklists l ON l.id = h.deck_id
ON CONFLICT (id) DO NOTHING;
INSERT INTO magic_stats_owner.decklist_version_cards
    (id, version_history_id, board_kind, board_name, card_id, name, count, finish, language)
SELECT c.id, c.version_history_id, c.board_kind, c.board_name, c.card_id, c.name, c.count, c.finish, c.language
FROM magic_stats_owner.deck_version_cards c
JOIN magic_stats_owner.decklist_versions v ON v.id = c.version_history_id
ON CONFLICT (id) DO NOTHING;
SELECT setval('magic_stats_owner.decklist_versions_id_seq',
              GREATEST((SELECT COALESCE(MAX(id), 0) FROM magic_stats_owner.decklist_versions), 1));
SELECT setval('magic_stats_owner.decklist_version_cards_id_seq',
              GREATEST((SELECT COALESCE(MAX(id), 0) FROM magic_stats_owner.decklist_version_cards), 1));

-- --- 5. move the deckbuilder foreign keys from decks to decklists ---------------------------------------------------
DO $$
DECLARE
    t   TEXT;
    con RECORD;
BEGIN
    FOREACH t IN ARRAY ARRAY['deck_component', 'deck_boards', 'deck_events', 'deck_snapshots', 'deck_comments',
                             'deck_view_settings', 'search_presets', 'acquire_items', 'card_tags'] LOOP
        -- Rows of decks without a decklist (the accepted LOSS: empty default boards and their events).
        EXECUTE format('DELETE FROM magic_stats_owner.%I x WHERE x.deck_id IS NOT NULL AND NOT EXISTS '
                       '(SELECT 1 FROM magic_stats_owner.decklists l WHERE l.id = x.deck_id)', t);
        FOR con IN
            SELECT c.conname FROM pg_constraint c
            JOIN pg_class r ON r.oid = c.conrelid JOIN pg_namespace n ON n.oid = r.relnamespace
            JOIN pg_class f ON f.oid = c.confrelid
            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
            WHERE c.contype = 'f' AND n.nspname = 'magic_stats_owner' AND r.relname = t
              AND f.relname = 'decks' AND a.attname = 'deck_id'
        LOOP
            EXECUTE format('ALTER TABLE magic_stats_owner.%I DROP CONSTRAINT %I', t, con.conname);
        END LOOP;
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_' || t || '_decklist') THEN
            EXECUTE format('ALTER TABLE magic_stats_owner.%I ADD CONSTRAINT %I FOREIGN KEY (deck_id) '
                           'REFERENCES magic_stats_owner.decklists(id) ON DELETE CASCADE', t, 'fk_' || t || '_decklist');
        END IF;
    END LOOP;
END $$;

-- --- 6. games remember the decklist and its version (11.2, 11.4 rule 4) ---------------------------------------------
ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS decklist_id INTEGER;
ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS decklist_version TEXT;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_participants_decklist_id') THEN
        ALTER TABLE magic_stats_owner.participants ADD CONSTRAINT fk_participants_decklist_id
            FOREIGN KEY (decklist_id) REFERENCES magic_stats_owner.decklists(id) ON DELETE SET NULL;
    END IF;
END $$;
UPDATE magic_stats_owner.participants p
SET decklist_id = d.decklist_id, decklist_version = p.deck_version
FROM magic_stats_owner.decks d
WHERE d.id = p.deck_id AND d.decklist_id IS NOT NULL AND p.decklist_id IS NULL;

-- --- 7. the collection views read the decklist's owner and archive flag ---------------------------------------------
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

COMMIT;
