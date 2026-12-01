-- =============================================================================
-- 020_fill_game_versions.sql
--
-- Spec:   S11b deck-versions, owner decision after Q8: old games of decks with recorded version changes get
--         the version that was in force on the game's date.
-- Kind:   DATA FILL ONLY. Sets participants.deck_version on rows where it is NULL. No other column, no other
--         row and no schema changes.
-- Re-run: Idempotent on the data it fills. Run it ONCE, right after 019 and before the S11b code is used:
--         a later re-run would also fill rows that a maintainer has set back to "not recorded" on purpose.
--
-- Rule (only what the history proves):
--   * A game gets version V when the deck's latest version change before the game's date is the change to V.
--   * Games before the deck's first recorded change stay NULL ("not recorded"): the version at that time is
--     not known (the first version might be wrong).
--   * Decks without any recorded change stay NULL: nothing is known.
--   * Games on a day with a version change of their deck stay NULL: the time of the game is not stored, so
--     it cannot be told whether the game was before or after the change.
--
-- ORDER MATTERS: apply 019 first.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/020_fill_game_versions.sql
-- =============================================================================

BEGIN;

UPDATE magic_stats_owner.participants p
SET deck_version = filled.label
FROM (
    SELECT p2.game_id, p2.player_id,
           (SELECT h.new_version || '.' || h.new_patch || '.' || h.new_change
              FROM magic_stats_owner.deck_version_history h
             WHERE h.deck_id = p2.deck_id
               AND h."timestamp"::date < g.date
             ORDER BY h."timestamp" DESC, h.id DESC
             LIMIT 1) AS label
      FROM magic_stats_owner.participants p2
      JOIN magic_stats_owner.games g ON g.id = p2.game_id
     WHERE p2.deck_version IS NULL
       AND NOT EXISTS (SELECT 1 FROM magic_stats_owner.deck_version_history h2
                        WHERE h2.deck_id = p2.deck_id AND h2."timestamp"::date = g.date)
) AS filled
WHERE p.game_id = filled.game_id
  AND p.player_id = filled.player_id
  AND p.deck_version IS NULL
  AND filled.label IS NOT NULL;

COMMIT;
