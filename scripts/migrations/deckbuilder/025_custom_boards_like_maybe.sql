-- =============================================================================
-- 025_custom_boards_like_maybe.sql
--
-- Spec:   Design pass "custom boards" (owner decision): the Manage boards page, board templates and hiding are
--         gone. A custom board works like the maybeboard: it is not part of the deck and not in the price.
-- Kind:   REWRITES DATA, no schema change. Nothing is deleted.
--         1. Every custom board counts toward neither the deck nor the price (counts_deck, counts_price false).
--         2. The cards on those boards follow their board: deck_component.in_deck = false (the rule "in_deck
--            always equals the board's counts_deck").
--         3. No board is hidden any more (hidden false), so a board hidden before shows again.
--         4. The template link of custom boards is cleared (template_id NULL); the board_templates table and
--            its rows stay untouched (they are kept for backups).
--         Default boards keep their counts_deck and counts_price values.
-- Re-run: Idempotent. Every statement only touches rows that still differ.
--
-- Apply (owner, production, in number order before go-live, BEFORE deploying the code of this design pass):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/025_custom_boards_like_maybe.sql
-- =============================================================================

BEGIN;

UPDATE magic_stats_owner.deck_component c
   SET in_deck = false
  FROM magic_stats_owner.deck_boards b
 WHERE b.id = c.board_id AND b.kind = 'custom' AND c.in_deck IS DISTINCT FROM false;

UPDATE magic_stats_owner.deck_boards
   SET counts_deck = false, counts_price = false
 WHERE kind = 'custom' AND (counts_deck OR counts_price);

UPDATE magic_stats_owner.deck_boards
   SET template_id = NULL
 WHERE kind = 'custom' AND template_id IS NOT NULL;

UPDATE magic_stats_owner.deck_boards
   SET hidden = false
 WHERE hidden;

COMMIT;
