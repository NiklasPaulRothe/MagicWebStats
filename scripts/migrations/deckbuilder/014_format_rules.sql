-- =============================================================================
-- 014_format_rules.sql
--
-- Spec:   S9 deck-formats: data the format rules need that changes over time.
--         format_points = the Canadian Highlander points list (fetched nightly).
--         format_bans   = community bans that Scryfall does not know (Value Vintage).
-- Kind:   ADDITIVE ONLY. Two new tables. No existing row or column is changed.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S9 code and the new
-- nightly phase.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/014_format_rules.sql
-- =============================================================================

BEGIN;

-- One row per pointed card of a list. Replaced as a whole by the nightly phase
-- only when the new list looks plausible; otherwise the old rows stay.
CREATE TABLE IF NOT EXISTS magic_stats_owner.format_points (
    format      VARCHAR(50)  NOT NULL,
    card_name   VARCHAR(200) NOT NULL,
    points      INTEGER      NOT NULL CHECK (points >= 0),
    fetched_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (format, card_name)
);

-- Cards banned by a format's community and not by Scryfall legality.
CREATE TABLE IF NOT EXISTS magic_stats_owner.format_bans (
    format      VARCHAR(50)  NOT NULL,
    card_name   VARCHAR(200) NOT NULL,
    note        VARCHAR(200),
    PRIMARY KEY (format, card_name)
);

INSERT INTO magic_stats_owner.format_bans (format, card_name, note)
VALUES ('Value Vintage', 'Nadu, Winged Wisdom', 'Community ban (valuevintagemtg.com)')
ON CONFLICT (format, card_name) DO NOTHING;

COMMIT;
