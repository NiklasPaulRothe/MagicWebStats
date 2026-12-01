-- =============================================================================
-- 022_sharing.sql
--
-- Spec:   S12c sharing: shared deck folders (J3), collection visibility (H18) and card packages (B9).
-- Kind:   ADDITIVE ONLY. Two boolean columns with default false (nothing becomes visible) and two new
--         tables. No existing row changes.
-- Re-run: Idempotent. Running it twice changes nothing.
--
-- "Shared" and "public" mean visible to every logged-in user of the site, never to anonymous visitors.
-- A card package names cards (oracle id and name), not printings.
--
-- ORDER MATTERS: apply this file BEFORE deploying the S12c code.
--
-- Apply (owner, production, in number order before go-live):
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/022_sharing.sql
-- =============================================================================

BEGIN;

ALTER TABLE magic_stats_owner.deck_folders ADD COLUMN IF NOT EXISTS shared BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE magic_stats_owner.users ADD COLUMN IF NOT EXISTS collection_visible BOOLEAN NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_packages (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES magic_stats_owner.users (id) ON DELETE CASCADE,
    name        VARCHAR(100) NOT NULL,
    description TEXT,
    format      TEXT,
    public      BOOLEAN NOT NULL DEFAULT false,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_card_packages_user ON magic_stats_owner.card_packages (user_id);
CREATE INDEX IF NOT EXISTS ix_card_packages_public ON magic_stats_owner.card_packages (public);

CREATE TABLE IF NOT EXISTS magic_stats_owner.card_package_lines (
    id         SERIAL PRIMARY KEY,
    package_id INTEGER NOT NULL REFERENCES magic_stats_owner.card_packages (id) ON DELETE CASCADE,
    oracle_id  TEXT NOT NULL,
    name       TEXT NOT NULL,
    count      INTEGER NOT NULL DEFAULT 1 CHECK (count > 0 AND count <= 99),
    category   VARCHAR(60)
);
CREATE INDEX IF NOT EXISTS ix_card_package_lines_package ON magic_stats_owner.card_package_lines (package_id);

COMMIT;
