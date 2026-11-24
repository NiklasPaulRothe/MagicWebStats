# Deckbuilder migrations

All database changes made on the branch `feature/deckbuilder-research` (and the
feature branches that come out of it) are collected here as **numbered SQL
files**. Before the feature goes live, the owner applies them to the production
database **in number order**.

## Rules (this branch only)

1. **Every schema or data change gets its own numbered file**:
   `NNN_short_description.sql`, starting at `001`, three digits, no gaps, never
   renumbered once committed.
2. **Files are idempotent** (`IF NOT EXISTS`, guarded `ALTER`, `ON CONFLICT`), so a
   re-run does nothing harmful. Each file states at the top what it changes, which
   spec it belongs to, and whether it is additive or rewrites data.
3. **`scripts/schema.sql` is updated as well** (ADR-001: it stays the single source
   of truth for a fresh database). The numbered files are the path for an
   existing database.
4. **Every migration is checked for data loss** on the local database:
   ```
   python scripts/migrations/deckbuilder/check_data_loss.py snapshot --target local --out backups/snapshots/before_NNN.json
   psql "$LOCAL_DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/NNN_....sql
   python scripts/migrations/deckbuilder/check_data_loss.py snapshot --target local --out backups/snapshots/after_NNN.json
   python scripts/migrations/deckbuilder/check_data_loss.py compare backups/snapshots/before_NNN.json backups/snapshots/after_NNN.json
   ```
   The result is recorded in the log below. A `LOSS` line blocks the migration
   until it is explained and accepted by the owner.
5. **The agent never runs these files against production.** The owner does, using
   the steps in "Going live".
6. The local database was loaded from a fresh production backup before the first
   migration (see the log), so every check runs on real data.

## Going live (owner)

1. Take a production backup:
   `python scripts/backup_full_database.py`
2. Take a production snapshot (read-only):
   `python scripts/migrations/deckbuilder/check_data_loss.py snapshot --target prod --out backups/snapshots/prod_before_golive.json`
3. Apply every file in number order:
   `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f scripts/migrations/deckbuilder/001_....sql` (then 002, 003, ...)
4. Take a second snapshot and compare:
   `... snapshot --target prod --out backups/snapshots/prod_after_golive.json`
   `... compare backups/snapshots/prod_before_golive.json backups/snapshots/prod_after_golive.json`
   The LOSS and CHANGED lines should match the ones recorded below.

## Migrations

| No. | File | Spec | Kind | Data-loss check (local) |
|-----|------|------|------|-------------------------|
| none yet | | | | |

## Log

| Date | Step | Result |
|------|------|--------|
| 24.11.2026 | Production backup `backups/full_20261124_195053/database.dump` (105,2 MB, read-only pg_dump) | done |
| 24.11.2026 | Backup of the previous local database `backups/full_20261124_200336/database.dump` (99,5 MB) | done |
| 24.11.2026 | Restore of the production backup into the local database (`--clean`) | done, no errors |
| 24.11.2026 | `check_data_loss.py compare` production vs local after restore: 24 tables, 3.346.499 rows | LOSS 0, CHANGED 0, ADDED 0 |
