-- =============================================================================
-- 008_deck_boards.sql
--
-- Spec:   S5b deck-model-v2, Requirement 4 (boards)
-- Kind:   ADDITIVE + FILL. Adds the table deck_boards, creates the default
--         boards for every deck, adds deck_component.board_id and assigns
--         every existing line to a board. No existing row or value is
--         changed or removed; deck_component.in_deck stays as it is (owner
--         decision Q7: it stays permanently, equal to the board's
--         counts_deck).
-- Re-run: Idempotent. Boards are only created where missing, lines only get
--         a board while board_id is still NULL.
--
-- Existing lines:
--   commander / partner lines (whole name or either face of "A // B";
--   empty parts never match)            -> commander zone
--   other in_deck lines                 -> mainboard
--   not in_deck, primary category 'Sideboard' -> sideboard
--   all other not in_deck lines         -> maybeboard
--
-- ORDER MATTERS: apply this file BEFORE deploying the S5b code.
-- RUN IT ON A COPY FIRST (see README, "S5b dry run").
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/008_deck_boards.sql
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_boards (
    id           SERIAL PRIMARY KEY,
    deck_id      INTEGER NOT NULL REFERENCES magic_stats_owner.decks(id) ON DELETE CASCADE,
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

-- One board of each built-in kind per deck; custom boards are told apart by name.
CREATE UNIQUE INDEX IF NOT EXISTS uq_deck_boards_kind
    ON magic_stats_owner.deck_boards (deck_id, kind) WHERE kind <> 'custom';

-- Default boards for every deck that does not have them yet.
INSERT INTO magic_stats_owner.deck_boards (deck_id, name, kind, position, counts_deck, counts_price)
SELECT d.id, b.name, b.kind, b.position, b.counts, b.counts
FROM magic_stats_owner.decks d
CROSS JOIN (VALUES
    ('Mainboard',      'main',      0, true),
    ('Commander',      'commander', 1, true),
    ('Companion',      'companion', 2, true),
    ('Sideboard',      'side',      3, false),
    ('Maybeboard',     'maybe',     4, false)
) AS b(name, kind, position, counts)
WHERE NOT EXISTS (
    SELECT 1 FROM magic_stats_owner.deck_boards x WHERE x.deck_id = d.id AND x.kind = b.kind
);

ALTER TABLE magic_stats_owner.deck_component
    ADD COLUMN IF NOT EXISTS board_id INTEGER REFERENCES magic_stats_owner.deck_boards(id);

-- 1. Commander and partner lines -> commander zone.
WITH k AS (
    SELECT d.id AS deck_id, lower(trim(x)) AS key
    FROM magic_stats_owner.decks d,
         LATERAL unnest(ARRAY[d.commander, d.partner,
                              split_part(d.commander, ' // ', 1), split_part(d.commander, ' // ', 2),
                              split_part(d.partner, ' // ', 1), split_part(d.partner, ' // ', 2)]) AS x
    WHERE coalesce(trim(x), '') <> ''
), line AS (
    SELECT dc.id, dc.deck_id, lower(trim(y)) AS key
    FROM magic_stats_owner.deck_component dc,
         LATERAL unnest(ARRAY[dc.name, split_part(dc.name, ' // ', 1), split_part(dc.name, ' // ', 2)]) AS y
    WHERE dc.in_deck AND dc.board_id IS NULL AND coalesce(trim(y), '') <> ''
), cmd AS (
    SELECT DISTINCT line.id, line.deck_id FROM line JOIN k ON k.deck_id = line.deck_id AND k.key = line.key
)
UPDATE magic_stats_owner.deck_component dc
SET board_id = b.id
FROM cmd
JOIN magic_stats_owner.deck_boards b ON b.deck_id = cmd.deck_id AND b.kind = 'commander'
WHERE dc.id = cmd.id;

-- 2. Other in-deck lines -> mainboard.
UPDATE magic_stats_owner.deck_component dc
SET board_id = b.id
FROM magic_stats_owner.deck_boards b
WHERE b.deck_id = dc.deck_id AND b.kind = 'main'
  AND dc.in_deck AND dc.board_id IS NULL;

-- 3. Not-in-deck lines whose primary category is the sideboard -> sideboard.
UPDATE magic_stats_owner.deck_component dc
SET board_id = b.id
FROM magic_stats_owner.deck_boards b,
     magic_stats_owner.deck_component_categories c
WHERE b.deck_id = dc.deck_id AND b.kind = 'side'
  AND c.deck_component_id = dc.id AND c.position = 0 AND lower(trim(c.category)) = 'sideboard'
  AND NOT dc.in_deck AND dc.board_id IS NULL;

-- 4. All other not-in-deck lines -> maybeboard.
UPDATE magic_stats_owner.deck_component dc
SET board_id = b.id
FROM magic_stats_owner.deck_boards b
WHERE b.deck_id = dc.deck_id AND b.kind = 'maybe'
  AND NOT dc.in_deck AND dc.board_id IS NULL;

-- Every line has a deck (checked before S5b), so every line now has a board.
ALTER TABLE magic_stats_owner.deck_component ALTER COLUMN board_id SET NOT NULL;

CREATE INDEX IF NOT EXISTS idx_deck_component_board_id
    ON magic_stats_owner.deck_component (board_id);
CREATE INDEX IF NOT EXISTS idx_deck_boards_deck_id
    ON magic_stats_owner.deck_boards (deck_id);

COMMIT;
