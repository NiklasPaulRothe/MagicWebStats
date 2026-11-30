-- =============================================================================
-- 012_board_templates_card_tags.sql
--
-- Spec:   S6e deck-editing: account-wide board templates and tags per card line.
-- Kind:   ADDITIVE ONLY. Four new tables and two new nullable columns
--         (deck_boards.template_id, deck_snapshot_lines.tags). No existing row or
--         column is changed. Templates and card tags start empty.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- Card tags have a scope (owner answer Q2): a GLOBAL tag (deck_id NULL) belongs to
-- the user and is shared by all their decks, so renaming it renames it everywhere;
-- a DECK tag (deck_id set) exists in one deck only.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S6e code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/012_board_templates_card_tags.sql
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS magic_stats_owner.board_templates (
    id            SERIAL PRIMARY KEY,
    user_id       INTEGER NOT NULL
                  REFERENCES magic_stats_owner.users (id) ON DELETE CASCADE,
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
    REFERENCES magic_stats_owner.board_templates (id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS ix_deck_boards_template
    ON magic_stats_owner.deck_boards (template_id);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_tags (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL
                REFERENCES magic_stats_owner.users (id) ON DELETE CASCADE,
    deck_id     INTEGER
                REFERENCES magic_stats_owner.decks (id) ON DELETE CASCADE,
    name        VARCHAR(40) NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One global tag per user and name; one deck tag per deck and name.
CREATE UNIQUE INDEX IF NOT EXISTS uq_card_tags_global
    ON magic_stats_owner.card_tags (user_id, lower(name)) WHERE deck_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_card_tags_deck
    ON magic_stats_owner.card_tags (deck_id, lower(name)) WHERE deck_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_component_tags (
    deck_component_id  INTEGER NOT NULL
                       REFERENCES magic_stats_owner.deck_component (id) ON DELETE CASCADE,
    tag_id             INTEGER NOT NULL
                       REFERENCES magic_stats_owner.card_tags (id) ON DELETE CASCADE,
    PRIMARY KEY (deck_component_id, tag_id)
);

CREATE INDEX IF NOT EXISTS ix_deck_component_tags_tag
    ON magic_stats_owner.deck_component_tags (tag_id);

ALTER TABLE magic_stats_owner.deck_snapshot_lines
    ADD COLUMN IF NOT EXISTS tags JSONB;

COMMIT;
