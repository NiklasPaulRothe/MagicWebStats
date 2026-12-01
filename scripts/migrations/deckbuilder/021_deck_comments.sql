-- =============================================================================
-- 021_deck_comments.sql
--
-- Spec:   S12b deck-comments: comments on decks with replies (J5), the owner's "seen up to" time for the
--         comments badge, and the deck primer (B5).
-- Kind:   ADDITIVE ONLY. One new table, two nullable columns. No existing row changes.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- deck_comments.user_id NULL   = the author's account was deleted ("deleted user").
-- deck_comments.parent_id      = the comment of the same deck this one answers (one thread level).
-- deck_comments.deleted_at set = the comment was deleted but keeps its replies ("deleted comment").
-- users.comments_seen_at       = comments on the user's decks up to this time count as read.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S12b code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/021_deck_comments.sql
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS magic_stats_owner.deck_comments (
    id         SERIAL PRIMARY KEY,
    deck_id    INTEGER NOT NULL
               REFERENCES magic_stats_owner.decks (id) ON DELETE CASCADE,
    user_id    INTEGER
               REFERENCES magic_stats_owner.users (id) ON DELETE SET NULL,
    parent_id  INTEGER
               REFERENCES magic_stats_owner.deck_comments (id) ON DELETE CASCADE,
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

COMMIT;
