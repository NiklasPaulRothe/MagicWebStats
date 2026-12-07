-- =============================================================================
-- 029_color_view_deck_modes.sql
--
-- Spec:   Deck modes (owner decision after 028): a deck is not "casual" or "cEDH" as a whole. Casual mode lists the
--         decks with no games at all or with at least one casual game; cEDH mode lists the decks with at least one
--         cEDH game. A deck may be in both (app/services/deck_mode_service.py).
-- Kind:   REPLACES ONE VIEW, no table change, no row change.
--         v_color_usage_player: casual_decks = active decks with no games or at least one casual game (was: not a
--         deck with more than half cEDH games). Same columns.
-- Re-run: Idempotent (CREATE OR REPLACE VIEW with the same columns).
--
-- Apply (owner, production, in number order before go-live, AFTER 028):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/029_color_view_deck_modes.sql
-- =============================================================================

BEGIN;

CREATE OR REPLACE VIEW magic_stats_owner.v_color_usage_player AS
WITH casual_decks AS (
    -- Casual mode: no games at all, or at least one casual game (games.cedh NULL counts as casual).
    SELECT d.id, d.player_id, d.color_identity
    FROM magic_stats_owner.decks d
    WHERE d.active = true
      AND (
          EXISTS (SELECT 1 FROM magic_stats_owner.participants p
                  JOIN magic_stats_owner.games g ON g.id = p.game_id
                  WHERE p.deck_id = d.id AND g.cedh IS NOT TRUE)
          OR NOT EXISTS (SELECT 1 FROM magic_stats_owner.participants p WHERE p.deck_id = d.id)
      )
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

COMMIT;
