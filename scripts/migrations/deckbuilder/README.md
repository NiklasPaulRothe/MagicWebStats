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
   Apply them **before** deploying the branch's code: from S4b on, the code reads
   `deck_tags.source` (003) and `decks.pinned` (004), and fails without them.
4. Take a second snapshot and compare:
   `... snapshot --target prod --out backups/snapshots/prod_after_golive.json`
   `... compare backups/snapshots/prod_before_golive.json backups/snapshots/prod_after_golive.json`
   The LOSS and CHANGED lines should match the ones recorded below.
5. **Before any production command below, point `DATABASE_URL` back to the production
   database** (it currently points at the local database for testing). Check the
   host with `python scripts/verify_card_data.py --target prod` first; it is read-only.
6. **S1 only (migration 001):** after step 4, fill the new columns with the normal
   nightly import. It needs no new options and defaults to production:
   `python scripts/fetch_card_data.py`
   (expect about 90 s for the card phase, one-off download of the bulk file).
7. Check the result (read-only):
   `python scripts/verify_card_data.py --target prod`
   It must print `RESULT OK`. About 205 unresolved token links ("The Ring // The Ring Tempts You")
   are expected.

## S5b dry run and restore path (migration 008)

008 moves every existing card line onto a board, so it ran on a copy first
(`backups/s5b_dryrun.py`: pg_dump of the local database, restore into a
throwaway database, apply 008 twice, verify, drop the copy). Result on
30.11.2026: dry run OK — 2.440 boards (5 per deck), 0 lines without a board,
0 lines on another deck's board, `in_deck` equal to the board's `counts_deck`
on every line, line counts per deck unchanged, physical marks unchanged.
Lines: commander 125, mainboard 11.009, sideboard 40, maybeboard 2.511.

**Restore path.** The dump taken before 008, `backups/local_before_s5b.dump`,
restores the local database to the state before S5b:
```
"C:\Program Files\PostgreSQL\18\bin\pg_restore.exe" --clean --if-exists --no-owner -d "%LOCAL_DATABASE_URL%" backups\local_before_s5b.dump
```
For production, take a fresh backup first (`python scripts/backup_full_database.py`)
and check that no line is without a deck before applying 008
(`SELECT count(*) FROM magic_stats_owner.deck_component WHERE deck_id IS NULL`
must be 0; otherwise `board_id` cannot become NOT NULL and 008 stops without
changing anything).

## Migrations

| No. | File | Spec | Kind | Data-loss check (local) |
|-----|------|------|------|-------------------------|
| 030 | `030_paper_proxy.sql` | Collection markers (owner decision after 029) | Constraint change and one view, no row change: `deck_component.physical_status` also allows `paper_proxy` (constraint `ck_deck_component_physical_status`, re-added; the inline name of a schema.sql build is dropped too), and `v_deck_card_collection_status` gives such a line the status `paper_proxy`. A paper proxy claims no collection copy, like a proxy. Every value allowed before stays allowed. Apply after 029, before deploying the code with Paper proxy. | Applied 7.12.2026: LOSS 0, CHANGED 0, ADDED 0. Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 029 | `029_color_view_deck_modes.sql` | Deck modes (owner decision after 028) | Replaces one view, no table or row change: `v_color_usage_player` counts active decks in casual mode (no games, or at least one casual game; a deck may be in both modes) instead of "not more than half cEDH games". Apply after 028, before deploying the code with the casual/cEDH switch. | Applied 6.12.2026: LOSS 0, CHANGED 0, ADDED 0. Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 028 | `028_drop_old_deck_columns.sql` | Decoupling, cleanup (docs/deckbuilder-stats-decoupling.md 12.10) | Drops `decks.cedh` (unused since 026) and the old deckbuilder columns of `decks` (`folder_id`, `pinned`, `visibility`, `status`, `format`, `notes`, `primer`, `budget_eur`; the lists hold them in `decklists` since 027) and the table `deck_version_cards` (copied to `decklist_version_cards` by 027). `v_color_usage_player` names its columns instead of `d.*`. Owner: approved. Apply after 027, with the cleanup code. | Applied 06.12.2026: LOSS 10 (the 9 dropped columns and deck_version_cards, approved), CHANGED 0, ADDED 0. Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 027 | `027_split_decklists.sql` | Decoupling, step 3a (docs/deckbuilder-stats-decoupling.md 11, 12) | New table `decklists` (same ids, new ids from `decks_id_seq`) for every deck with card lines, an external link or a create event (143 on the local copy); copies `decklist_tags`, `decklist_versions`, `decklist_version_cards` (the originals stay with the statistics deck); moves the deck_id foreign keys of `deck_component`, `deck_boards`, `deck_events`, `deck_snapshots`, `deck_comments`, `deck_view_settings`, `search_presets`, `acquire_items`, `card_tags` to `decklists`; adds `decks.decklist_id` (unique), `participants.decklist_id` and `participants.decklist_version`; the two collection views read `decklists`. Deletes the empty default boards of the statistics-only decks (owner: accepted, 12.6). Apply together with the step 3a code. | Applied 06.12.2026: LOSS 10 (all deck_boards, accepted: deck_boards: rows 2467 -> 717), CHANGED 0, ADDED 7. Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 026 | `026_color_views_without_deck_cedh.sql` | Decoupling, step 1 (docs/deckbuilder-stats-decoupling.md 10.1) | Replaces two views, no table or row change: `v_color_usage` no longer reads `decks.cedh` (casual games by `games.cedh`), `v_color_usage_player` counts active decks that are not cEDH decks by their games (more than half of the games cEDH). `decks.cedh` stays in the table, unused, until a later migration drops it. Apply before deploying the code without `decks.cedh`. | Applied 06.12.2026: LOSS 0, CHANGED 0, ADDED 0. Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 025 | `025_custom_boards_like_maybe.sql` | Design pass, custom boards | Rewrites data, no schema change, deletes nothing: every custom board counts toward neither deck nor price (its lines get `in_deck = false`), no board stays hidden, the template link of custom boards is cleared (`board_templates` rows stay, for backups). Default boards keep their values. Apply before deploying the code without the Manage boards page. | Applied 6.12.2026: LOSS 0, CHANGED 0, ADDED 0 (locally the one custom board already counted toward nothing, nothing was hidden, no templates). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 024 | `024_deck_formats.sql` | S9 deck-formats | Widens the check `ck_decks_format` (010): it now also allows EDH Lingen, Value Vintage and Canadian Highlander, which the application offers but the database rejected. Every value allowed before stays allowed; no row changes. Apply before deploying the code that offers these formats. | Applied 3.12.2026: LOSS 0, CHANGED 0, ADDED 0. Second apply: LOSS 0, CHANGED 0, ADDED 38 (all of them one new deck with its 5 boards and one event, created through the site between the two snapshots; the migration itself adds nothing). |
| 023 | `023_trade_lists.sql` | S13 trade-lists | Additive only: `player_collection.for_trade_count` (default 0, checked >= 0 only; the app reads min(for_trade_count, count) because other code lowers counts), `acquire_items.offered` (default true), `users.trade_visible` (default false, so nothing becomes visible). No existing row changes. Apply before deploying the S13 code. | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 3 (the three columns). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 022 | `022_sharing.sql` | S12c sharing | Additive only: `deck_folders.shared` and `users.collection_visible` (both false by default, so nothing becomes visible), tables `card_packages` and `card_package_lines` (cards by oracle id, no printings). No existing row changes. Apply before deploying the S12c code. | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 4 (two columns, two tables with 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 021 | `021_deck_comments.sql` | S12b deck-comments | Additive only: table `deck_comments` (deck, author with SET NULL for a deleted user, parent comment for replies, text up to 2.000 characters, created, edited and deleted times), `users.comments_seen_at` (the comments badge marker) and `decks.primer` (Markdown subset). No existing row changes. Apply before deploying the S12b code, and install the new packages `Markdown` and `nh3` (requirements.txt). | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 3 (`deck_comments` 0 rows, `users.comments_seen_at`, `decks.primer`). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 020 | `020_fill_game_versions.sql` | S11b deck-versions (owner decision after Q8) | Data fill only, no schema change: `participants.deck_version` is set where it is NULL and the deck's version history proves the version: the latest change before the game's date. Stays NULL ("not recorded"): games before the deck's first recorded change, decks without changes, games on a day with a change of their deck (the time of a game is not stored). Run ONCE, right after 019 (a re-run would also fill rows a maintainer set back to "not recorded"). Preview read-only first: `python backups/preview_020.py`. | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 1 (`participants.deck_version` non-NULL 0 → 22). Second apply: LOSS 0, CHANGED 0, ADDED 0. Of 3.425 game rows: 22 filled; 3.201 on decks without recorded changes, 199 before a deck's first change and 3 on a change day stay "not recorded" (17 decks have changes, 27 history rows) |
| 019 | `019_game_deck_version.sql` | S11b deck-versions | Additive only: nullable `decks.played_version` (the version marked as "currently played", NULL = the current one) and nullable `participants.deck_version` (the version of the deck played in a game). Existing games keep NULL, shown as "not recorded"; nothing is guessed. Apply before deploying the S11b code. | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 2 (`decks.played_version`, `participants.deck_version`; participants still 3.425 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 018 | `018_deck_budget.sql` | S11a deck-analysis | Additive only: nullable `decks.budget_eur NUMERIC(10,2)` with a check (not negative). All decks start without a budget. Apply before deploying the S11a code. | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 1 (`decks.budget_eur`). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 017 | `017_acquire_list.sql` | S10c deck-availability | Additive only: table `acquire_items` (the acquire list per deck and the wishlist: printing, finish, language, copies, note; deleted with its deck). No existing row changes. Apply before deploying the S10c code. | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 1 (`acquire_items`, 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 016 | `016_collection_edit.sql` | S10b collection-edit | Columns `location` (default empty), `notes` and `purchase_price` on `player_collection`; the entry key `uq_player_collection_entry` gets `location` as an extra column (a looser key, so no existing row can be rejected); tables `collection_tags` and `collection_entry_tags`. Existing rows keep their data. Apply before deploying the S10b code. | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 5 (three columns, two tables with 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 015 | `015_collection_views.sql` | S10a collection-browse | Additive only: table `collection_views` (saved filters, sort and view of the collection page, per user, one default). No existing row changes. Apply before deploying the S10a code. | Applied 1.12.2026: LOSS 0, CHANGED 0, ADDED 1 (`collection_views`, 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 014 | `014_format_rules.sql` | S9 deck-formats | Additive only: tables `format_points` (Canadian Highlander points list, filled by the nightly phase) and `format_bans` (community bans, seeded with Nadu, Winged Wisdom for Value Vintage). No existing row changes. Apply before deploying the S9 code and the new nightly phase. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 2 (`format_bans` 1 row, `format_points` 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 013 | `013_search_presets.sql` | S7 card-search | Additive only: table `search_presets` (filters as JSON, for the user or one deck, one default per scope). No existing row changes. Apply before deploying the S7 code. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 1 (`search_presets`, 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 012 | `012_board_templates_card_tags.sql` | S6e deck-editing | Additive only: tables `board_templates`, `card_tags` (global when `deck_id` is NULL, else one deck), `deck_component_tags`; columns `deck_boards.template_id`, `deck_snapshot_lines.tags`. No existing row changes; templates and tags start empty. Apply before deploying the S6e code. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 5 (two columns, three new tables with 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 011 | `011_deck_snapshots.sql` | S6d deck-editing | Additive only: `deck_events.reverted_by` (undo/redo chain) and tables `deck_snapshots`, `deck_snapshot_boards`, `deck_snapshot_lines`. No existing row changes. Apply before deploying the S6d code. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 4 (`deck_events.reverted_by`, three new tables with 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 010 | `010_deck_details.sql` | S6a deck-editing | Additive + fill: `decks.status` (building, finished, retired, on_shelf; active deck → building, archived → retired), `decks.format` (every existing deck → Commander), `decks.notes`; checks `ck_decks_status`, `ck_decks_format`. cEDH stays a tag, `decks.cedh` untouched. Apply before deploying the S6a code. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 3 columns (488 decks filled). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 009 | `009_deck_history.sql` | S5c deck-model-v2 | Additive only: tables `deck_events` and `deck_version_cards`, nullable `deck_version_history.user_id`. No existing row changes; old versions keep an empty card list. Apply before deploying the S5c code. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 3 (`deck_version_history.user_id`, tables `deck_events`, `deck_version_cards`, both 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 008 | `008_deck_boards.sql` | S5b deck-model-v2 | Additive + fill: table `deck_boards` (5 default boards per deck), `deck_component.board_id` NOT NULL, every existing line assigned (commander/partner lines → Commander, other in-deck → Mainboard, not-in-deck with primary category Sideboard → Sideboard, rest → Maybeboard). `in_deck` unchanged. Apply before deploying the S5b code; dry run and restore path above. | Dry run on a copy 30.11.2026: OK (see above). Applied locally 30.11.2026: LOSS 0, CHANGED 0, ADDED `deck_boards` (2.440 rows) and `deck_component.board_id`; deck_component still 13.685 rows. Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 007 | `007_deck_visibility.sql` | S5a deck-model-v2 | Additive: `decks.visibility TEXT NOT NULL DEFAULT 'site'` + check (`private`/`site`). All existing decks become `site`. Apply before deploying the S5a code. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED `decks.visibility` (488 values). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 006 | `006_participant_snapshots.sql` | S5a deck-model-v2 | Additive + fill: `participants.commander`, `partner`, `color_identity` filled once from each game's deck, then commander and color identity `NOT NULL`; index on color identity; `v_color_usage` reads the snapshot. Apply before deploying the S5a code. | First attempt failed and rolled back (pending deferred seat-trigger events blocked `ALTER TABLE`); fixed with `SET CONSTRAINTS ALL IMMEDIATE` after the fill. Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 3 columns (commander 3.425, partner 185, color identity 3.425 values; participants still 3.425 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 005 | `005_deck_name_per_player.sql` | S5a deck-model-v2 | Constraint change only: drops the site-wide `UNIQUE (name)` (`decks_name_key`), adds `uq_decks_player_name UNIQUE (player_id, name)`. No row or value changes. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 0. Second apply: LOSS 0, CHANGED 0, ADDED 0 |
| 004 | `004_deck_pinned.sql` | S4b deck-views-and-folders | Additive: 1 column `decks.pinned BOOLEAN NOT NULL DEFAULT false`. Apply before deploying the S4b code. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 1 (new column). Second apply: LOSS 0, CHANGED 0, ADDED 0 (idempotent) |
| 003 | `003_deck_tag_source.sql` | S4b deck-views-and-folders | Additive: 1 column `deck_tags.source TEXT NOT NULL DEFAULT 'import'` + check (`import`/`user`); existing tags become `import`. Apply before deploying the S4b code (importers and the nightly `decktags` phase filter on it). | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 1 (new column, 155 tags kept). Second apply: LOSS 0, CHANGED 0, ADDED 0 (idempotent) |
| 002 | `002_deck_view_settings.sql` | S4a deck-views-and-folders | Additive: 1 table (`deck_view_settings`), 1 unique index. Empty until users change a deck view. | Applied 30.11.2026: LOSS 0, CHANGED 0, ADDED 1 (new table, 0 rows). Second apply: LOSS 0, CHANGED 0, ADDED 0 (idempotent) |
| 001 | `001_card_data_foundation.sql` | S1 deckbuilder-card-data | Additive: 27 columns (`cards` 25, `card_faces` 2), 5 tables (`card_promo_types`, `card_frame_effects`, `card_produced_mana`, `card_token_links`, `sets`), 7 indexes. Filled by the next card import. | Applied 27.11.2026: LOSS 0, CHANGED 0, ADDED 32. Second apply: LOSS 0, CHANGED 0, ADDED 0 (idempotent) |

Apply one migration locally with the check around it:
`python scripts/migrations/deckbuilder/apply_local.py 001_card_data_foundation.sql`
(snapshot, apply, snapshot, compare, apply again, compare; local database only).

## Log

| Date | Step | Result |
|------|------|--------|
| 24.11.2026 | Production backup `backups/full_20261124_195053/database.dump` (105,2 MB, read-only pg_dump) | done |
| 24.11.2026 | Backup of the previous local database `backups/full_20261124_200336/database.dump` (99,5 MB) | done |
| 24.11.2026 | Restore of the production backup into the local database (`--clean`) | done, no errors |
| 24.11.2026 | `check_data_loss.py compare` production vs local after restore: 24 tables, 3.346.499 rows | LOSS 0, CHANGED 0, ADDED 0 |
| 26.11.2026 | S1 task 1.3 baseline: unchanged card phase on local, `--target local --phases cards --bulk-file backups/bulk/all_cards_20261126.jsonl.gz` (bulk file 389,2 MB, downloaded in 40 s) | **63,8 s** for 105.004 cards. Performance target for S1: at most 1,8 × 63,8 s ≈ 115 s |
| 26.11.2026 | Data-loss check around the baseline run | LOSS 0, CHANGED 0, ADDED 4 (cards +1, card_faces +1, card_keywords +8, card_legalities +23) |

| 27.11.2026 | Migration 001 applied to the local database (`apply_local.py`) | LOSS 0, CHANGED 0, ADDED 32; re-run changed nothing |
| 27.11.2026 | `scripts/schema.sql` built into a throwaway local database twice (then dropped) | no errors; 5 new tables, 39 columns on `cards`, same as local after 001 |
| 27.11.2026 | ORM check on the local database (read-only): new models and columns load | OK; new columns NULL until the next import |
| 27.11.2026 | The owner pointed `DATABASE_URL` at the local database for testing. The local guards now refuse only non-local hosts, not equal URLs | — |

| 27.11.2026 | New two-pass card import on local (`--target local --phases sets,cards --bulk-file …20261126`) | **90,3 s** (pass 1 69,5 s, pass 2 16,3 s, post-steps 3,5 s), target ≤ 115 s met. LOSS 0; ADDED: sets 1.069, token links 14.111, promo types 50.961, frame effects 31.429, produced mana 36.258; CHANGED only `card_faces.id` (face rows are rewritten each import; nothing references that id) |
| 27.11.2026 | `scripts/verify_card_data.py` on local | RESULT OK: first_print on exactly one printing for each of 35.678 cards; 13.906 of 14.111 token links resolved (205 unresolved: "The Ring // The Ring Tempts You", typed "Emblem // Card", deliberately not imported); 2.654 older card rows are not in the current bulk file and keep NULL in the new columns (25 of them are used by decks or the collection, none lost) |
| 27.11.2026 | Independent bulk-file check: paper cards with no English paper printing | 0, so pass 2 correctly stores nothing today |

| 27.11.2026 | S2 english-and-translation (code only, no schema change): local snapshot `after_s2_20261128.json` compared with `after_s1import_20261127_200941.json` | LOSS 0, CHANGED 0, ADDED 0. This snapshot is also the "before" snapshot for S3 |
| 27.11.2026 | S3 deck-routes-by-id (code only, no schema change): `after_s3_20261128.json` compared with `after_s2_20261128.json` | LOSS 0, CHANGED 0, ADDED 0 |
| 30.11.2026 | S4a start: local snapshot `before_s4a_20261128.json` | baseline for S4a (29 tables) |
| 30.11.2026 | Migration 002 applied to the local database (`apply_local.py`) | LOSS 0, CHANGED 0, ADDED 1 (`deck_view_settings`, 0 rows); re-run changed nothing |
| 30.11.2026 | S4a done: local snapshot `after_s4a_20261128.json` compared with `before_s4a_20261128.json` | LOSS 0, CHANGED 0, ADDED 1 (`deck_view_settings`, now 1 row: a saved deck view from using the local site). Only schema change in S4a is migration 002 |
| 30.11.2026 | S4b start: local snapshot `before_s4b_20261130.json` | baseline for S4b (30 tables) |
| 30.11.2026 | Migrations 003 and 004 applied to the local database (`apply_local.py`) | 003: LOSS 0, CHANGED 0, ADDED 1 (`deck_tags.source`); 004: LOSS 0, CHANGED 0, ADDED 1 (`decks.pinned`); re-runs changed nothing |
| 30.11.2026 | S5a: local snapshot `before_s5a_20261130.json`; read-only precheck: old constraint `decks_name_key`, no duplicate (player, name), all 3.425 participants have a deck, no deck without commander or color identity | baseline for S5a |
| 30.11.2026 | Migrations 005, 006 (after the fix), 007 applied to the local database (`apply_local.py`, run by the owner) | 005: LOSS 0, ADDED 0; 006: LOSS 0, ADDED 3 columns; 007: LOSS 0, ADDED 1 column; re-runs changed nothing |
| 30.11.2026 | S4b done: local snapshot `after_s4b_20261130.json` compared with `before_s4b_20261130.json` | LOSS 0, CHANGED 0, ADDED: the two new columns, and `deck_view_settings` 2 → 4 rows (saved views from using the local site) |

Note on the check: CHANGED is only reported for columns of tables whose row count did not change. In the baseline run the `cards` table gained one row, so updated prices on existing cards were not listed as CHANGED. LOSS detection (fewer rows, fewer non-NULL values, missing tables or columns) is not affected.
