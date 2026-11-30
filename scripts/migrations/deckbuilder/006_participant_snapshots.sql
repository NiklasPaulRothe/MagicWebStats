-- =============================================================================
-- 006_participant_snapshots.sql
--
-- Spec:   S5a deck-model-v2, Requirement 2 (participant snapshots)
-- Kind:   ADDITIVE + FILL. Adds three columns to participants and fills them
--         once from the deck each participant played (the only values there
--         are; owner decision Q3). No existing value is changed or removed.
--         Replaces the view v_color_usage so it reads the snapshot.
-- Re-run: Idempotent. The fill only touches rows whose snapshot is still
--         empty, so a second run changes nothing.
--
-- commander / partner / color_identity hold the deck's values at game time.
-- Statistics about past games read these; the deck name stays live (Q4).
--
-- ORDER MATTERS: apply this file BEFORE deploying the S5a code (the model
-- maps the new columns and fills them on every new game).
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/006_participant_snapshots.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS commander      TEXT;
ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS partner        TEXT;
ALTER TABLE magic_stats_owner.participants ADD COLUMN IF NOT EXISTS color_identity TEXT;

-- Fill once from the deck. Only rows without a snapshot are touched.
UPDATE magic_stats_owner.participants p
SET commander      = d.commander,
    partner        = d.partner,
    color_identity = d.color_identity
FROM magic_stats_owner.decks d
WHERE d.id = p.deck_id
  AND p.commander IS NULL
  AND p.color_identity IS NULL;

-- participants has a DEFERRED constraint trigger (seat check). The UPDATE above
-- queues its events until commit, and Postgres refuses ALTER TABLE while
-- events are pending. Run the deferred checks now so the ALTERs below work.
SET CONSTRAINTS ALL IMMEDIATE;

-- Every participant has a deck (deck_id NOT NULL, FK), and decks.commander and
-- decks.color_identity are NOT NULL, so after the fill these can be NOT NULL.
ALTER TABLE magic_stats_owner.participants ALTER COLUMN commander      SET NOT NULL;
ALTER TABLE magic_stats_owner.participants ALTER COLUMN color_identity SET NOT NULL;

CREATE INDEX IF NOT EXISTS idx_participants_color_identity
    ON magic_stats_owner.participants (color_identity);

-- Color usage reads the color identity at game time (snapshot) instead of the
-- deck's current one. The deck join stays for the deck's cEDH flag and the
-- deck percentage.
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
JOIN magic_stats_owner.color_identities ci ON p.color_identity = ci.name
JOIN magic_stats_owner.color_components cic ON ci.name = cic.color_identity
JOIN magic_stats_owner.colors c ON cic.color = c.name
WHERE g.cedh = false AND d.cedh = false
GROUP BY c.name;

COMMIT;
