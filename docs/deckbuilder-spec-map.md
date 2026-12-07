# Deckbuilder: Spec Map

Date: 2026-11-23
Branch: `feature/deckbuilder-research`
Source: [deckbuilder-product-plan.md](deckbuilder-product-plan.md) (decisions A to K,
scope, roadmap P0 to P7).

The product plan is too large for one spec. The repository's existing specs
(`.kiro/specs/<name>/` with `requirements.md`, `design.md`, `tasks.md`) each cover
one feature of about 16 KB of requirements. This map splits the plan into specs of
that size, in build order. Each spec is written, reviewed and built before the
next one starts, so later specs can use what earlier ones learned.

Workflow per spec: requirements, review, design, review, tasks, review, then
build. Work happens on its own feature branch per the git workflow rule. Anything
that writes to the production database is prepared as a script or SQL file and
handed to the owner. Tests are wanted (K7).

## Order and dependencies

```
S1 card-data-foundation
 â”œâ”€ S2 english-and-translation        (independent, can run in parallel with S3)
 â”œâ”€ S3 deck-routes-by-id
 â”‚    â””â”€ S4 deck-views-and-folders
 â””â”€ S5 deck-model-v2                  (needs S3)
      â”œâ”€ S6 deck-editing              (needs S1, S5)
      â”‚    â”œâ”€ S7 card-search          (needs S1)
      â”‚    â”œâ”€ S8 import-export-sync   (needs S5, S6)
      â”‚    â””â”€ S9 formats              (needs S1, S6)
      â””â”€ S10 collection-2             (parts can start after S1; deck links need S6)
           â””â”€ S11 analysis-and-versions (needs S5, S6)
S12 sharing-comments-backup           (needs S6)
S13 later                             (playtester, collaborators, trade lists)
```

## The specs

| Spec | Phase | Plan IDs | Summary | Size |
|------|-------|----------|---------|------|
| S1 `deckbuilder-card-data` | P1 | A1, A2, A3, A5, A6, A7, A4 (USD, etched) | Printing attributes, token links with images, produced mana and flags, sets, double-faced handling, English-with-exception rule, price columns, update safety checks | M |
| S2 `english-and-translation` | P2 | K6 | Translation mechanism, translate existing German texts, keep German date format | M |
| S3 `deck-routes-by-id` | P2 | (prerequisite) | Deck pages and APIs by id, redirects for old name URLs | S |
| S4 `deck-views-and-folders` | P2 | A8, D1 to D5, D7 to D11, E1, G2 to G9, K4, K5 | Group and sort (two keys), stacks default, table, hover and long press, tokens, folder rename and delete, folder summary, mobile | L |
| S5 `deck-model-v2` | P3 | prerequisites | Per-player names, participant snapshots, boards replacing `in_deck`, edit history, versions, visibility field | L |
| S6 `deck-editing` | P3 | B1 to B4, B6 to B8, B11 to B13, B15, C1 to C13, C15, C17, C18, C20, J1, K1 to K3, K9 | Create, edit, delete, clone, boards, printings, categories and tags, bulk actions, history and undo, locks, privacy | XL |
| S7 `card-search` | P3 | F1 to F7, F9, F10 | Search form, require/ignore/exclude, presets, add to boards | L |
| S8 `import-export-sync` | P3 | I1 to I3, I6, I7, B14, B15 | Text and link import, export with marks, diff sync, nightly reload removed | L |
| S9 `deck-formats` | P3 | B2, A4 | Commander rules and warnings, then Pauper, Value Vintage, Canadian Highlander | M |
| S10 `collection-2` | P4 | H1 to H7, H9 to H16, G10 | Server-side filters at 25,000 entries, locations, saved views, availability hint, acquire list | L |
| S11 `analysis-and-versions` | P5 | E2 to E7, E11, E13, F8, D6 | Curve, mana, legality, bracket estimate, version compare, games linked to versions | L |
| S12 `sharing-comments-backup` | P6 | B5, B9, D12, I4, I5, J3, J5, H18 | Comments with badge, shared folders, card packages, backup and restore, collection visibility | L |
| S13 `trade-lists` | P7 | H17, C13 | Trade list, want list sharing, trade matches. **Parked** (built, switched off with `ENABLE_TRADING`, see `deckbuilder-planned-later.md`). Playtester, collaborators and the rest: `deckbuilder-planned-later.md` | M |

## Status

| Spec | Requirements | Design | Tasks | Built |
|------|--------------|--------|-------|-------|
| S1 `deckbuilder-card-data` | done | done | done | done on the local database (migration 001 and the new import applied, LOSS 0); production steps are in `scripts/migrations/deckbuilder/README.md` |
| S2 `english-and-translation` | done | done | done | done: English UI, Flask-Babel with English ids, D.M.YYYY dates, guard tests; no database change. Wording review list: `docs/translation-inventory.md` |
| S3 `deck-routes-by-id` | done | done | done | done: deck pages and APIs by id (`/decks/<id>`, `/decks/<id>/edit`, `/decks/<id>/image`, `/decks/<id>/versions`, `/api/decks/<id>/...`), old name URLs redirect (302/307, 404 when the name is unknown or ambiguous), all links by id; owner checks added to achievement add and image routes; no database change |
| S4a `deck-views-and-folders` (Part A, deck view) | done | done | done | done: page rendered in the browser from embedded JSON (stacks, table, compact list), group and two-key sort, in-deck filter, highlight by category, saved view settings per user and deck plus a personal default (migration 002, LOSS 0), hover preview and long press, Cardmarket prices by finish in header, groups, table, list and popup, tokens and emblems section, rulings and oracle tags in the popup, 40 px touch targets. Visual styling toward the mockups is deferred (owner, 30.11.2026) |
| S4b `deck-views-and-folders` (Part B, My Decks) | done | done | done | done: folder rename and delete (content moves up, nothing deleted), deck list sort (name, last update, color identity, price, games, Elo) and filter (name, color identity, tag, pinned) with "search all folders", saved per user; pinned decks (first in their folder, strip at the root); select mode with bulk move, archive, add/remove tag, pin/unpin (all-or-nothing owner check); user tags that survive imports, imported tags of linked decks protected (migration 003); folder drag and drop and breadcrumb drops; keyboard navigation; folder summary with price and tokens. Migrations 003 and 004 applied locally, LOSS 0 |
| S5a `deck-model-v2` (names, snapshots, visibility) | done | done | done | done: deck names unique per player (005), commander, partner and color identity stored per game row and used by game statistics (006; deck name stays live), deck visibility field `site`/`private`, owner-editable (007; enforcement in S6). Migrations applied locally, LOSS 0 |
| S5b `deck-model-v2` (boards) | done | done | done | done: `deck_boards` (Mainboard, Commander, Companion, Sideboard, Maybeboard per deck, plus custom boards), every card line on a board, `in_deck` kept and always equal to the board's "counts toward deck"; importers now import the sideboard and Moxfield attractions, stickers and tokens. Migration 008 dry-run on a copy, then applied locally (see README) |
| S5c `deck-model-v2` (history, versions) | done | done | done | done: `deck_events` log (imports with their card diff, printing changes, collection marks, and every audited deck action), versions store the card list and the author, the versions page shows the card changes against the previous version and a "Recent changes" list; old versions show "No card list recorded". "Currently played" version stays in S11. Migration 009 applied locally, LOSS 0 |
| S6a `deck-editing` (deck lifecycle, privacy) | done | done | done | done: create a deck on the site, edit status/format/notes/visibility, delete only without games (never with games), clone (marks not copied), detach from source, owner-only writes, privacy rule (private deck hides card list; admins see it with a badge; card usage counts skip other users' private decks). Cover image (task 7) still open. Migration 010 applied locally, LOSS 0 |
| S6b `deck-editing` (boards) | done | done | done | done: board tabs on the deck overview (Counted plus every visible board), "Manage boards" page for the owner (create, rename, hide, switches "counts toward deck" and "counts toward price", delete with cards moved first, move cards between boards, commander zone up to two cards in Commander and Brawl), all readers follow the board flags (`counts_deck`, `counts_price`); header price tooltip lists the price boards. No migration. Local check: card counts and prices of all 121 decks with cards identical before and after. `in_deck` stays (owner answer Q7 of S5): it is not dropped |
| S6c deck-editing (card edits) | done | done | done | done: add a card by name (owned-first printing, newest non-promo fallback), quantity, remove, printing per line (same card on several lines), categories (set, rename, remove), bulk edits (all or nothing), colour warning for cards outside the commander's colors, linked decks locked for card edits (collection status, finish and language stay editable). No migration |
| S6d `deck-editing` (history and safety) | done | done | done | done: undo and redo (overview and history page), restore to a state (stops at an import), named snapshots (save, rename, delete, compare, restore keeping collection marks, undoable), stale-edit warning with "Save anyway", history page for owner and admins. Every edit stores the full before-state of the touched lines (at most 500 per request), so every change can be undone. Migration 011 applied locally, LOSS 0 |
| S6e `deck-editing` (board templates, card tags) | done | done | done | done: board templates on a profile page, added to every deck of the user (archived ones too, new and cloned decks get them), a template board changed inside one deck becomes deck-specific, deleting a template never deletes a board with cards; card tags per line, global (renamed in all decks) or for one deck, undoable, kept by snapshots and clones, group and filter by tag in the deck view. Migration 012 applied locally, LOSS 0 |
| S7 `card-search` | done | done | done | done: search page (menu, Tools) and a panel on the card edit page; name, type, text, oracle tag, color and identity (including, exactly, at most), mana value, power, toughness, price, rarity, set, legality; tri-state printing filters (first printing, Universes Beyond from the stored flag, promo, Un-sets, oversized, full art, reprint, frame, border, finish); collection filters; deck filters off by default with warnings for cards outside the colors or not legal; one per card or every printing (owned first); 60 per page; presets for the user or one deck (deck default wins); add with the board choice remembered per session. Migration 013 applied locally, LOSS 0 |
| S8 `import-export-sync` | done | done | done | done: the nightly reload of linked decks stays (owner answer Q6) and now keeps the collection marks; text import from paste or file (plain, Arena, MTGO, Moxfield, Archidekt forms, section headers) with a preview, add or replace, conflict choice per card, optional snapshot; seven exports (text, Arena, MTGO, Moxfield, Archidekt, CSV, Cardmarket) with set and number, marks and tags for the owner only; linked decks stay first class (owner answer Q1): "Check for changes" shows the difference before anything is saved, applying keeps collection marks; new decks from a link (linked or copied once) or a pasted list; the loaders are split into fetch (no database) and write. No migration |
| S9 `deck-formats` | draft, Q1 to Q14 answered (`.kiro/specs/deck-formats/requirements.md`) | open | open | open |
| S9 `deck-formats` (built) | done | done | done | done: format rules as warnings for Commander, Pauper, Modern, Standard, Value Vintage (USD budget, community bans) and Canadian Highlander (points list fetched nightly); partner, background and companion rules; commander lock after the first game with "new deck with another commander" and a warning; migration 014 applied locally, LOSS 0. Commit `a7df51c`. Later: lock of format and colour identity after the first game; one-click fix for a commander board that differs from the deck's names |
| S10a `collection-browse` | done (Q1 to Q8 answered) | done | done | done: the collection page runs on the server: filters (name, type, set, rarity, colours, finish, condition, language, count, price, status), two sort keys, paging 50/100/150, picture grid and table view, one row per card, saved views with a default, value by finish (Etched has its own price; missing prices counted separately), set completion page; the popup is unchanged. Migration 015 applied locally, LOSS 0 |
| S10b `collection-edit` | done (Q1 to Q9 answered) | done | done | built, waiting for the owner's test run: edit an entry (also only some copies, merging when two entries become equal, weighted purchase price), one free-text location, notes, purchase price, own tags, bulk edit (selection or everything matching, all or nothing, removal after a confirmation with a backup link), locations and tags pages, import in two steps with a preview (Archidekt, ManaBox, Moxfield, Deckbox, any CSV with column mapping; default mode add; no guessing between printings), CSV export with chosen columns (re-importable site and ManaBox files), extras view. Migration 016 applied locally, LOSS 0 |
| S10c `deck-availability` | done (Q1 to Q7 answered) | done | done | built, waiting for the owner's test run: "Missing cards" page per deck (covered by an "in deck" or "proxy" mark or by a free copy of the exact printing, finish and language; price and total; note when owned in another printing), summary link in the deck header for the owner, acquire list per deck and wishlist (add all missing, add by name, from card search, change, remove, Cardmarket wants list and CSV), "bought" moves items into the collection (S10b merge rules, never marks a deck line). Migration 017 applied locally, LOSS 0 |
| S11a `deck-analysis` | done (Q1 to Q10 answered) | done | done | done, committed `ffe89a6`: `/decks/<id>/analysis` (legality of the own format, estimated Commander bracket with game changers, mass land destruction, extra turns and tutors as facts, mana curve, colour symbols, card types, mana production, role counts from approved oracle tags, prices per board and top 10) with a link next to the board tabs; optional deck budget in EUR for every format with a warning on the deck header and the analysis page. Migration 018 applied locally, LOSS 0. Owner test run still to do |
| S11b `deck-versions` (compare, currently played version, games linked to a version) | done (Q1 to Q9 answered) | done | done | built, waiting for the owner's test run: `/decks/compare` (two versions of a deck, a version against the deck now, or two decks; by board and card name as in the version history; price today and the difference), "Mark as played" and "Clear the mark" on the versions page (owner), every new game row records the marked version or else the current one (also for opponents' decks), the game edit page lets a maintainer change a row's version (a changed deck takes the new deck's version), "Games per version" table and a version column on the deck page. Old games stay "not recorded". Migration 019 applied locally, LOSS 0 |
| S11c `syntax-box` (later) | not started | open | open | open |
| S12a `backup-restore` (I5 JSON backup and restore, readable zip, covers I4) | done (Q1 to Q9 answered) | done | done | built, waiting for the owner's test run: "Backup" page in the menu; JSON backup of the user's own decks (boards, lines with marks, categories and card tags, deck tags, achievements, versions with card lists, snapshots, source link), folders, collection, acquire lists and wishlist, settings; a zip with the JSON, one file per deck (plain text, Moxfield or Archidekt; archived decks in "Archived") and the collection CSV; admins can download any user's backup. Restore with a preview: merge by default (existing deck names: skip or override per deck; override saves a snapshot first and needs the same commander, partner and colour identity when the deck has games), replace after typing REPLACE (decks with games stay). No migration |
| S12b `deck-comments` (J5 comments with badge, B5 primer) | done (Q1 to Q10 answered) | done | done | built, waiting for the owner's test run: comments with replies on the deck page for everyone who may see the card list (author edits and deletes; deck owner and admins delete; a deleted comment with replies stays as "deleted comment"; deleted users shown as "deleted user"), "Comments" in the menu with a badge for the deck owner only, opening the comments page marks them as read; primer in a Markdown subset with `[[Card name]]` links that open the card popup, written on the edit page, in the backup. New packages `Markdown` and `nh3`. Migration 021 applied locally, LOSS 0 |
| S12c `sharing` (J3 shared folders, H18 collection visibility, B9 card packages); D12 print view later | done (Q1 to Q9 answered) | done | done | built, waiting for the owner's test run: "Share with everyone" per folder on My Decks (each folder separately), read-only folder page `/decks/folders/<id>` with site-wide decks (archived ones marked, private ones hidden) and shared sub-folders, linked from the player page; collection setting "only me" or "every logged-in user", read-only `/collection/of/<player id>` with value and set completion but without locations, notes and prices paid (admins see every collection with a badge); card packages (cards by name, no printings, colour identity, description, format, public or private), built by name or pasted list, copied by others, added to a deck on the card edit page or the package page (owned printing first, one undoable event, never the commander zone), in the backup. Migration 022 applied locally, LOSS 0 |
| S13 `trade-lists` (H17) | done (Q1 to Q12 answered) | done | done | built, waiting for the owner's test run: "Trading" in the menu. Copies of a collection entry are offered for trade (edit page of the entry, or the extras preview `/trade/extras` with a checkbox per card); a copy a deck uses gets a "used in deck" warning; "Traded away" removes copies from the collection. The want list is the general wishlist with a "shown to others" tick per item. One switch makes both lists visible to every logged-in user (default private; admins see private ones with a badge); others see printing, finish, condition, language, count and price, never location, notes or the price paid. "Trade matches" compares by card (finish and language only when the want asks for more than Normal and EN), with values and no fairness verdict. At most 2000 trade lines. In the backup (marks and offered flags; the visibility switch is not restored). Migration 023 applied locally, LOSS 0. Playtester, collaborators and the rest are in `deckbuilder-planned-later.md` |

Next: S10b (collection edit), waiting for the answers to Q1 to Q9. Before going live, the owner applies migrations 001 to 015 in order (see `scripts/migrations/deckbuilder/README.md`).

## Work not tied to one spec

- **Done on `main`:** login required on every route (commit `ab82765`). Cherry-picked onto
  `feature/deckbuilder-research` during S2 (the branch still had the three open routes).
- **Handed to the owner (production):** schema changes, the nightly script
  changes in `scripts/fetch_card_data.py`, and any data migration.
- **Migrations (branch rule):** every database change is a numbered, idempotent
  file in `scripts/migrations/deckbuilder/`, checked for data loss on the local
  database with `check_data_loss.py` and logged in that folder's README. The owner
  applies them to production in number order before going live.
- **Local database:** loaded from a production backup on 24.11.2026 and verified
  identical (24 tables, 3.346.499 rows, all checksums equal).
- **Tests:** each spec lists the tests for its data-safety rules (see the K7 list
  in the plan).
- **UI:** the mockups in `docs/mockups/` are the vibe check. Stacks are the default
  view, the side navigation stays. The S4a deck page has the planned functions
  but still the old look; styling toward the mockups comes in a later pass.

