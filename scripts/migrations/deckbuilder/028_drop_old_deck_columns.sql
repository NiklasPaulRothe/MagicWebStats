-- =============================================================================
-- 028_drop_old_deck_columns.sql
--
-- Spec:   Decoupling the deckbuilder from the statistics, cleanup (docs/deckbuilder-stats-decoupling.md 10.1, 12.10).
--         Since 027 the deckbuilder's columns live in decklists; decks (the statistics deck) no longer reads them.
-- Kind:   DROPS the columns decks.cedh (unused since 026, owner decision 10.1), decks.folder_id, pinned, visibility,
--         status, format, notes, primer, budget_eur, and the table deck_version_cards (every row was copied to
--         decklist_version_cards by 027). Their constraints and indexes go with them. The view v_color_usage_player
--         names its columns instead of "d.*", so it no longer depends on the dropped columns (same output).
-- LOSS:   Owner: approved ("go on with cleanup"). On the local copy nothing exists only here: the 143 decklists hold
--         the same folder, pinned, visibility, status, format, notes, primer and budget; the statistics-only decks
--         have no notes, primer, budget, folder, pin or private flag. "status" of a statistics-only deck was the
--         archive mark (active = false) except for one deck marked retired but active. decks.cedh is the dropped
--         flag of 10.1.
-- Re-run: Idempotent (DROP ... IF EXISTS, CREATE OR REPLACE VIEW with the same columns).
--
-- Apply (owner, production, in number order before go-live, AFTER 027 and with the code of the cleanup step):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/028_drop_old_deck_columns.sql
-- =============================================================================

BEGIN;

CREATE OR REPLACE VIEW magic_stats_owner.v_color_usage_player AS
WITH deck_mode AS (
    -- A deck is a cEDH deck when more than half of its games are cEDH games (no games: casual).
    SELECT p.deck_id,
           COUNT(*) FILTER (WHERE g.cedh) * 2 > COUNT(*) AS is_cedh
    FROM magic_stats_owner.participants p
    JOIN magic_stats_owner.games g ON g.id = p.game_id
    GROUP BY p.deck_id
),
casual_decks AS (
    SELECT d.id, d.player_id, d.color_identity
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

ALTER TABLE magic_stats_owner.decks
    DROP COLUMN IF EXISTS cedh,
    DROP COLUMN IF EXISTS folder_id,
    DROP COLUMN IF EXISTS pinned,
    DROP COLUMN IF EXISTS visibility,
    DROP COLUMN IF EXISTS status,
    DROP COLUMN IF EXISTS format,
    DROP COLUMN IF EXISTS notes,
    DROP COLUMN IF EXISTS primer,
    DROP COLUMN IF EXISTS budget_eur;

DROP TABLE IF EXISTS magic_stats_owner.deck_version_cards;

COMMIT;
