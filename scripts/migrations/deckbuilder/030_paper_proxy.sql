-- =============================================================================
-- 030_paper_proxy.sql
--
-- Spec:   Collection markers (owner decision after 029): a deck card can be marked "Paper proxy" next to
--         "Proxy". Both are proxies: they never claim a copy of the collection and show purple.
-- Kind:   CONSTRAINT CHANGE + REPLACES ONE VIEW, no row change.
--         deck_component.physical_status also allows 'paper_proxy' (constraint ck_deck_component_physical_status;
--         a database built from schema.sql may carry the inline name deck_component_physical_status_check, both
--         are dropped first). Every value allowed before stays allowed.
--         v_deck_card_collection_status: a 'paper_proxy' line has the status 'paper_proxy'. Same columns.
-- Re-run: Idempotent (DROP CONSTRAINT IF EXISTS, ADD, CREATE OR REPLACE VIEW).
--
-- Apply (owner, production, in number order before go-live, AFTER 029, before deploying the code with Paper proxy):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/030_paper_proxy.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.deck_component DROP CONSTRAINT IF EXISTS ck_deck_component_physical_status;
ALTER TABLE magic_stats_owner.deck_component DROP CONSTRAINT IF EXISTS deck_component_physical_status_check;
ALTER TABLE magic_stats_owner.deck_component ADD CONSTRAINT ck_deck_component_physical_status
    CHECK (physical_status IN ('unset', 'in_deck', 'proxy', 'paper_proxy'));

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
        WHEN dc.physical_status = 'paper_proxy' THEN 'paper_proxy'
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
