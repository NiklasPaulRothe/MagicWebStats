# Deckbuilder and game statistics: linked, not intertwined

Status: analysis and proposals, nothing built. Branch at the time of writing: `feature/deckbuilder-research`
(`0719e73`). Line numbers are approximate; they come from a read of the code on that commit.

## 1. The problem

A Commander deck with at least one recorded game cannot change its commander, and so not its colour identity
(the "commander lock", spec S9, Requirement 7.3, owner answers Q5 and Q14). The only way out is "Create a new deck
with another commander", which copies the deck and leaves its games behind. Other deckbuilders (Archidekt,
Moxfield) let the owner change the commander at any time. The lock exists to protect the game statistics, not
because the deckbuilder needs it.

The goal: the deckbuilder behaves like a normal deckbuilder, the statistics stay correct, and the database keeps
its integrity (no game row ever points at nothing, no recorded fact is rewritten).

## 2. Where the two touch today

### 2.1 Links in the data model

| Link | Where | What it does |
|------|-------|--------------|
| `participants.deck_id` → `decks.id`, `ON DELETE RESTRICT` | `scripts/schema.sql` ~220, `app/models.py` ~248 | Every game row points at a live deck. A deck with games can never be deleted. |
| Snapshot `participants.commander`, `partner`, `color_identity` | migration 006; `app/models.py` ~272-276 | The deck's values **when the game row was written** (not at the game date). Filled by SQLAlchemy hooks `_fill_participant_snapshot` (`app/models.py` ~291-310) on insert and when `deck_id` changes. `color_identity` here is plain text, no FK. |
| `participants.deck_version` (text `V.P.C`) | migration 019/020; `app/models.py` ~277 | The version played. No FK: it is matched by text against `deck_version_history.new_*`. |
| `decks.played_version` (text) | migration 019 | A deckbuilder field that tells new games which version they record (`game_service.played_version_of`). |
| `decks.elo_rating`, `elo_rd`, `elo_games` | `app/models.py` ~129-138 | Ratings live on the deck row, keyed by `deck_id`, recomputed from all games (`elo_service.recalculate_all_elo`, nightly in `scripts/fetch_card_data.py` ~168-211). |
| `decks.color_identity` → `color_identities.name` (FK) | `app/models.py` ~115 | The live identity of the deck. |
| `games.cedh` and `decks.cedh` | both tables | Two separate flags. Some stats filter on the game flag, some on the deck flag. |

Already decoupled: the deck **name** is read live by owner decision (Q4); commander, partner and colour identity of
past games are snapshotted; the version of a game is stored on the game row.

### 2.2 Recording a game reads the deckbuilder

| Place | Reads | Note |
|-------|-------|------|
| `stats_service.get_active_decks` (~36-52), `stats/routes.py` `game_add` (~460), `templates/stats/GameAdd.html`, `static/js/GameAdd.js` | live `name`, `commander`, owner, `active` | The deck picker shows "Name (Commander)". |
| `game_service.resolve_deck_id` (~81-120) | live `name`, `commander`, `player_id` | Finds the deck again from the text "Name (Commander)". A changed commander changes that text. |
| `game_service.create_game` / `update_game` (~170-280), `stats/routes.py` `game_edit` (~229-243) | `played_version_of`, `check_game_version`, `version_choices` (all in `deck_version_service`) | The stats side imports deckbuilder services directly. |
| Snapshot hooks in `app/models.py` | live `commander`, `partner`, `color_identity` | Correct, but they live in the model layer and are invisible to the services. |
| `api/routes.py` `quick_add_deck` (~107-182) | creates a `Deck` from the game form | The stats side writes deckbuilder rows. |

### 2.3 Statistics that read live deck fields

These read the deck as it is now, so a changed deck would change what old games show.

| Live field | Readers | Effect of a change today |
|------------|---------|--------------------------|
| `decks.cedh` | colour detail (`stats_service.get_color_identity_detail` ~1407-1437), colour ranking (`api/queries.py` ~499-517), view `v_color_usage` (`schema.sql` ~1086), playgroup dashboard KPI (`stats_service` ~1658), Elo exclusion (`elo_service`), `get_aggregate_elo`, `get_deck_highlights`, `pod_builder_service` | Turning a deck into a cEDH deck moves all its old casual games out of the casual statistics, and the reverse. |
| `decks.color_identity` | colour detail deck counts and deck list (~1390-1474), `v_color_usage_player`, `api/queries.get_deck_data` (~640-660), archived-decks list, `my_decks_service` | Lists of decks per colour follow the new colour. This is fine for "which decks are blue now", wrong for "how did blue decks do". |
| `decks.commander` / `partner` | `get_deck_highlights` (~801-882), colour detail deck list label (~1458), `get_deck_data`, `api/queries` deck lists (~281, ~898), `cards/routes.py` card usage (~26), `pod_builder_service` (~50), game forms | A deck's old games are shown under the new commander. |
| `decks.player_id` (owner) | win attribution for normal decks (`decks/routes.py` ~679-683, `api/routes.py` ~218, ~339, `deck_hub_service` ~28-33, `api/queries` correlated subqueries), Elo validity (`elo_service` `deck_owners`) | An ownership change re-attributes past games. Rare. |
| `decks.active` | `get_active_decks`, highlights, dashboard, `get_deck_data`, colour detail, `v_color_usage_player`, pod builder | A filter for "current decks", not a fact about games. Fine as it is. |
| `decks.name`, `image_uri` | game lists (`stats/routes.py` ~74-108), `get_recent_games` (~660-720), deck lists | Owner decision: names stay live. Fine. |

Snapshot readers (already correct): cEDH commander ranking (`stats_service` ~1565-1595), the cEDH colour branch
of the dashboard (~1740-1750), game counts per colour, `v_color_usage` colour part, `results_per_version`.

### 2.4 The deckbuilder restricted by games

| Restriction | Where | Why today |
|-------------|-------|-----------|
| Commander lock: `commander_locked` = Commander-rule format and `game_count > 0`; `@commander_guarded` refuses an edit that leaves another card on the commander board | `deck_edit_service.py` ~355-412; decorates `add_card`, `set_quantity`, `remove_lines`, `move_lines`, `drop_line`, undo/redo/restore, snapshot restore, import apply, sync apply | "Games and statistics belong to that commander." |
| No in-place edit of `decks.commander`, `partner`, `color_identity` at all | `update_details` (~191) accepts only name, status, format, notes, visibility | Same. Only `create_deck`, `clone_deck`, `new_deck_with_commander` and restore write them. |
| "Different commander" = a copy | `deck_commander_service.new_deck_with_commander`, `/decks/<id>/new-commander` | The way around the lock. |
| Delete refused with games | `deck_edit_service.delete_deck` (~270-282) and the `RESTRICT` FK | Keeps game rows valid. Archive instead. |
| Restore refuses a different commander/identity for a deck with games | `restore_service` `_same_deck` (~143-167, ~538) | Same as the lock. |
| Planned: lock of format and colour identity after the first game | `docs/deckbuilder-planned-later.md` (go-live row), S9 requirements 7.4 | Same idea, never built. |
| Gap: the nightly reload and `update_decklist` change the commander board of a deck with games **without** the guard | `third_party_data/deckbuilder.py` `write_source` (~446-495), `load_all_decks` | The lock is not complete anyway. |

### 2.5 Deck pages that read game data

| Page | Reads |
|------|-------|
| Deck Statistics tab (`decks/routes.py` `deck_show` ~659-860, `show.html`) | participants, games, `build_game_history`, `compute_deck_performance`, removal stats, private averages and comments, pilot summary, `results_per_version`, Elo |
| Deck hub header (`deck_hub_service._games_and_wins` ~24-33) | games and wins of the owner, Elo |
| My Decks (`my_decks_service.load_my_decks` ~108-135) | game count per deck, Elo; sort by games and Elo |
| Settings tab (`decks/edit.html`) | `has_games` for the commander and delete texts |
| Analysis, cards, history, compare, packages | nothing (independent) |

### 2.6 Not a problem

- Achievements (`achievements.deck_id`, CASCADE) are manual and do not read games.
- The backup holds decks only; games are not exported (`backup_service.py`). Restore matches decks by name and
  commander.
- Deck tags are never used as statistics filters.

## 3. What "linked, not intertwined" should mean

1. **A game row is self-contained.** Everything a statistic needs about the deck at game time is on the game row
   (participant) or reachable through an immutable record. No statistic reads a mutable deckbuilder field to
   decide what a past game was.
2. **The link is an identity, not a state.** `participants.deck_id` says "this deck", like a player id says "this
   player". The deck may change; the identity stays. Integrity stays: the FK stays, delete stays refused for a
   deck with games (archive instead).
3. **The deckbuilder never asks the stats for permission.** It may show game numbers, but no deck edit depends on
   whether games exist.
4. **Each side talks to the other through a small interface**, not through the other side's tables and services.
5. **Live is allowed for presentation only**: the deck's current name, picture, owner name, and the "active" filter
   for lists of current decks.

## 4. Options for the link

### Option A: keep `deck_id`, complete the snapshot, lift the lock

- Keep `participants.deck_id` (FK, RESTRICT).
- Add what is still read live as facts to the snapshot: the deck's cEDH flag at game time (or use only
  `games.cedh`, see 5.2), and optionally the owner at game time.
- Switch every statistic in 2.3 that reads `decks.cedh`, `commander`, `partner`, `color_identity` about games to the
  snapshot.
- Lift the commander lock; let the owner change commander, partner and colour identity on the Settings tab.

Pros: smallest change; the snapshot is already there and filled for every game. Cons: the snapshot columns stay
"copies" with no structure; the version link stays a text label.

### Option B: bind the game to a deck version (the owner's idea)

- A version becomes the record of the deck's state: `deck_version_history` gets `commander`, `partner`,
  `color_identity` (and the card list it already has).
- `participants` gets `deck_version_id` (FK to the version row) next to `deck_id`. Statistics about a game read the
  version row.
- A commander change always creates a new version (a rework), so "who was the commander in this game" is the
  version's commander.

Pros: one place for "the deck at game time"; the deckbuilder's version list explains the statistics ("2.0.0: new
commander"); results per version become a join, not a text match. Cons, which matter:

- **Most games have no version row.** The start version `0.0.0` has no row, and old games are "not recorded"
  (migration 020 filled only 22 of 3,425 game rows). Each deck would need a start row with today's snapshot values,
  and old games would point at it. That is a backfill of real data.
- **Versions are owner-driven and optional.** A game played between two bumps records the "played" version, which
  may not match what was on the table. A commander change without a bump would break the link, so the bump has to
  be forced.
- **Version rows are deckbuilder data** (`ON DELETE CASCADE` with the deck, part of the backup). Making game
  integrity depend on them pulls the stats back into the deckbuilder, the opposite of the goal. The FK would have to
  be `RESTRICT`, and the version history could no longer be edited or reset.
- It needs the participant snapshot anyway for rows without a version, so it adds a second source of truth.

### Option C: a separate "played deck" identity

- A small table `played_decks` (id, owner, name at creation) that games point at; a deckbuilder deck links to one.
  The deckbuilder could even replace or merge decks without touching games.

Pros: the strongest separation. Cons: a large migration of every game row and every statistics query, and a second
deck list to keep in sync. Not worth it for this site's size.

### Recommendation: A, with the good part of B

1. Keep `deck_id` as the identity (Option A).
2. Make the snapshot complete and the only source for statistics about games.
3. Keep the version as a label on the game row, and **record commander changes in the version history** (a
   version row stores commander, partner and colour identity; a commander change creates a version automatically).
   The deck's version list then shows when the commander changed, and "Games per version" shows the results per
   commander, without making game integrity depend on version rows.
4. Optionally later: turn `participants.deck_version` into a nullable FK `deck_version_id` with `ON DELETE SET NULL`,
   so a version can be removed without touching games. The text label stays as the readable fallback.

## 5. Field by field

| Field | Today | Proposal |
|-------|-------|----------|
| commander, partner | snapshot on the game row; some statistics read the deck | statistics read the snapshot only; the deck's fields become editable |
| colour identity | snapshot on the game row (text); deck FK to `color_identities` | same; per-colour **game** statistics read the snapshot; per-colour **deck lists** may stay live (they list current decks) but must say so |
| cEDH | `games.cedh` and `decks.cedh`, mixed | decide one rule (5.2) |
| name, picture | live | stays live (owner decision Q4) |
| owner | live, used for win attribution | keep live, or snapshot `deck_owner_id` on the game row if decks may change owner (5.3) |
| active | live filter | stays live: it means "show current decks" |
| version | text label on the game row; `played_version` on the deck | label stays; version rows also record commander changes (4, point 3) |
| rating (Elo) | on the deck row, recomputed over all games of the deck id | decide (5.4) |
| format | not used by statistics | the deckbuilder may change it freely; drop the planned "format lock" |

### 5.1 Commander change on a deck with games

- The Settings tab gets editable commander, partner and colour identity (colour identity proposed from the
  commander board, as on the new-deck page: `identity_of`).
- Saving writes a version (a rework, comment "Commander: A → B") and updates the commander board.
- Old games keep their snapshot; new games take the new values.
- `@commander_guarded` and `commander_locked` go away; `new_deck_with_commander` stays as an optional "Copy with
  another commander" for owners who want separate statistics.
- The importer gap (2.4) disappears because there is nothing left to guard.

### 5.2 cEDH

Today a statistic is "casual" if the game is casual (`games.cedh = false`) and, in some places, also the deck
(`decks.cedh = false`). Two ways:

- **Game flag only** (simplest, recommended): a casual game is casual. Drop the `decks.cedh` filters from game
  statistics (colour detail, colour ranking, `v_color_usage`). `decks.cedh` stays a deck property used for lists
  (dashboard "active cEDH decks", pod builder) and for the Elo exclusion if wanted.
- **Snapshot the deck flag**: add `participants.deck_cedh` and filter on it. Exact today's results, but one more
  copy.

### 5.3 Owner

Decks do not change owner today, so live is correct. If transfer between players ever comes, snapshot the owner
on the game row (the pilot is already there: `participants.player_id`), and borrowed decks are then explicit.

### 5.4 Rating

A deck rating over all games keeps meaning "how strong is this deck id". With a new commander the deck is a
different deck in practice. Choices: (a) keep one rating per deck (simplest; the rating adapts over the next
games), (b) reset the rating on a rework, (c) rate per version. (a) needs no change; (b) needs the rework date in
`elo_service`; (c) needs version ids on game rows.

## 6. A small interface between the two sides

Today the stats import deckbuilder services (`deck_version_service`) and the deck pages run stats queries
directly. A thin boundary keeps them apart:

- `app/services/deck_link.py` (deckbuilder → stats): `deck_for_game_form()` (id, label, owner, active),
  `played_version_of(deck_id)`, `version_choices(deck_id, current)`, `check_game_version(deck_id, text)`,
  `snapshot_of(deck_id)` (commander, partner, identity, cEDH at this moment). `game_service` and `stats/routes.py`
  use only these.
- `app/services/deck_game_stats.py` (stats → deckbuilder): `games_and_wins(deck_id)`, `game_counts(deck_ids)`,
  `deck_performance(deck_id)`, `results_per_version(deck_id)`, `rating(deck_id)`. The deck hub, My Decks and the
  deck Statistics tab use only these. `results_per_version` moves out of `deck_version_service`.
- The snapshot is written by `game_service` through `snapshot_of`, not by model hooks, so it is visible and tested
  where games are written. The hooks can stay as a safety net or go.
- The game form picks a deck by **id**, not by the text "Name (Commander)", so a renamed deck or a new commander
  cannot make `resolve_deck_id` pick the wrong deck.
- `quick_add_deck` calls the deckbuilder's `create_deck` instead of building a `Deck` itself.

## 7. Migrations and data

All changes follow the branch rule: numbered, idempotent files in `scripts/migrations/deckbuilder/` (next free
number 026), `scripts/schema.sql` updated, local data-loss check before and after, never applied to production by
the agent.

- Nothing has to be rewritten for Option A: the snapshot is filled for every game (migration 006).
- Optional `participants.deck_cedh`: add, fill once from `decks.cedh` (today's behaviour), `NOT NULL`.
- Version rows: add `commander`, `partner`, `color_identity` (nullable for old rows; fill from the deck for rows
  where the deck never changed commander, which today is every deck because of the lock).
- Optional `participants.deck_version_id` (nullable FK, `ON DELETE SET NULL`), filled from the text label where
  it matches.
- `v_color_usage`: drop `d.cedh` (if 5.2 "game flag only") so the view no longer joins `decks`.

## 8. Order of work (proposal)

1. Interface (section 6) without behaviour change, so the next steps touch one place each side.
2. Statistics read only snapshot and game fields (section 2.3), plus the cEDH rule (5.2). Check results before and
   after on the local copy of production data: every number should stay the same as long as no deck has changed.
3. Commander, partner and colour identity editable, lock removed, commander change writes a version (5.1).
4. Optional: `deck_version_id`, rating rule (5.4), owner snapshot (5.3).

## 9. Questions for the owner

1. cEDH: game flag only (5.2, recommended) or a deck flag snapshot?
2. Rating after a commander change: keep, reset on a rework, or per version (5.4)?
3. Should a commander change always create a version (recommended), and which type (rework)?
4. Colour identity: always derived from the commander board, or still a free choice?
5. Per-colour deck lists on the colour pages: show decks by their **current** colour (live) or by the colour they
   **played** (snapshot)?
6. Keep "Copy with another commander" as an option next to the in-place change?
7. Should deleting a deck with games stay impossible (recommended: yes, archive instead), or become "delete the
   deckbuilder part, keep a stats-only stub"?

## 10. Owner direction, round 2

### 10.1 `decks.cedh` is dropped

The cEDH state comes from the games only. `games.cedh` already decides every game statistic in most places; the
places that also filter on `decks.cedh` (section 2.3) switch to the game flag. What remains are the places that need
"is this a cEDH **deck**" without a game in hand:

| Use | Today | With the deck flag gone |
|-----|-------|-------------------------|
| Game statistics (colour detail, colour ranking, `v_color_usage`) | `games.cedh` and `decks.cedh` | `games.cedh` only |
| Dashboard KPI "active decks" (casual / cEDH) | `decks.cedh` | decks with at least one game in that mode (a deck can count in both) |
| Elo: cEDH decks excluded | `decks.cedh` and `games.cedh` | `games.cedh` only: cEDH games never count, so a deck with only cEDH games stays unrated |
| `get_aggregate_elo`, highest rated deck | `decks.cedh` | follows from the Elo rule |
| `v_color_usage_player` (decks per player and colour) | `decks.cedh` | casual decks = decks with a casual game, or all active decks |
| Pod builder (`pod_builder_service`) | `decks.cedh` | the mode of the pod and the deck's games in that mode |
| Quick add deck, backup, restore, `deck_analysis_service` (bracket facts) | read or write the flag | the field goes; the analysis takes "cEDH" from the games or drops that fact |

A migration (next free number) drops the column after the code no longer reads it; the data-loss check will report
the column as LOSS, which is intended and must be accepted by the owner.

Open: a deck that has played both casual and cEDH games. Proposal: it counts in each mode for that mode's games;
a label "cEDH deck" is shown when most of its games are cEDH games.

### 10.2 Two separate entities: a statistics deck and a decklist

The idea: the **statistics deck** is what games are recorded with. A **decklist** (this site's deckbuilder) is
what is built and edited. A statistics deck can link to a decklist, as it can already link to an Archidekt,
Moxfield or ManaBox list (`decks.decklist`). The decklist is information for the statistics, never a dependency.

This is Option C of section 4, and it is cleaner than the recommendation in section 4: no lock is needed anywhere,
because a decklist change never touches a statistics deck, and a statistics deck change never touches a decklist.

**What each entity holds**

| Statistics deck (`decks`, today's table) | Decklist (new table, e.g. `decklists`) |
|------------------------------------------|----------------------------------------|
| id, owner (`player_id`), name, commander, partner, colour identity, active, picture | id, owner, name, format, commander, partner, colour identity (its own) |
| Elo, version label of games (optional, see below), external link (Archidekt etc.) | boards, card lines, categories, tags, versions, snapshots, undo history, view settings, primer, notes, budget, visibility, status, folder, pinned, comments, acquire list, search presets |
| `decklist_id` (nullable FK to a decklist, `ON DELETE SET NULL`) | nothing about games |
| games (`participants.deck_id`, `RESTRICT`), snapshot per game | — |

Integrity stays: games point at a statistics deck that can never be deleted while it has games; a decklist can be
deleted freely, the link just becomes empty.

**Quality-of-life features (owner's examples)**

- "Create a statistics deck" on a decklist: a statistics deck with the decklist's name, commander, partner,
  colour identity and picture, linked to it.
- "Create a decklist" on a statistics deck: an empty decklist with the commander on the commander board, or a copy
  of the linked external list, linked to it.
- "Update from the decklist" on a statistics deck: take over name, commander, colour identity and picture from the
  linked decklist (an explicit action, never automatic). Past games keep their snapshot.
- The statistics deck page shows the linked decklist (cards, price, analysis) read-only, with a link to edit it.
- The decklist page shows the statistics of the linked statistics deck (games, win rate), read-only.

**Versions**

Today a game records the version of the deck (`participants.deck_version`, `decks.played_version`). With two
entities the version belongs to the decklist. Two choices:

- (a) The game records the linked decklist's played version as **text**, for information ("1.2.0 of list X"), as
  today. Integrity does not depend on it.
- (b) Versions stop being part of the statistics; the decklist's history stays on its own.

Proposal: (a), as it keeps "Games per version" working.

**How to get there with the data we have**

Today one row is both. The least risky split keeps game data untouched:

1. `decks` stays the statistics deck. Every game row, every statistics query and Elo keep working on it.
2. A new table `decklists` takes the deckbuilder fields. For every existing deck that has deckbuilder data (cards
   or boards), a decklist is created **with the same id**, and `decks.decklist_id` is set to it. With equal ids the
   foreign keys of the deckbuilder tables can be moved from `decks.id` to `decklists.id` without rewriting a single
   row value.
3. The deckbuilder tables (`deck_component`, `deck_boards`, `deck_events`, `deck_version_history`,
   `deck_version_cards`, `deck_snapshots`, `deck_tags` (which side?), `deck_comments`, `deck_view_settings`,
   `acquire_items`, `search_presets`, `deck_folders` membership) get their FK moved to `decklists`.
4. The deckbuilder fields move from `decks` to `decklists` (format, status, visibility, notes, primer, budget,
   played_version, pinned, folder, link to external source if it describes the list), then are dropped from `decks`
   in a later migration, once no code reads them.

Equal ids are only a starting point; new decklists and statistics decks get their own ids from then on.

**Cost and risk**

This is the largest change since the deckbuilder started: the `Deck` model is used by nearly every deckbuilder
service, route and test. It is worth it if the two should really live apart (other deckbuilders, a stats site that
also tracks decks built elsewhere). It should be done in steps, each with the full suite green and a data-loss
check:

1. Drop `decks.cedh` (10.1). Small, independent, can go first.
2. Introduce the `Decklist` model on the same table rows (a view or the same ids) and move the deckbuilder code to
   it, service by service, without changing the data.
3. Create the `decklists` table, copy the rows, move the foreign keys (one migration, checked locally).
4. Split the pages: statistics deck page (Statistics tab), decklist pages (cards, analysis, history, settings),
   with the link and the QOL actions.
5. Drop the moved columns from `decks`.

**Open questions**

1. Which side owns deck tags (`deck_tags`: imported Archidekt tags, owner tags)? They describe the list, but the
   deck list pages filter by them.
2. Is the external link (Archidekt, Moxfield, ManaBox) a property of the statistics deck (where it is today) or of
   the decklist (import source)? Proposal: both may have one; the decklist's is the import source, the statistics
   deck's is "the list I played".
3. One decklist per statistics deck, or may several statistics decks share one decklist (and one statistics deck
   switch to another decklist over time)? Proposal: a statistics deck links to at most one decklist at a time; a
   decklist may be linked from several statistics decks.
4. My Decks: one page with both (a statistics deck and its linked list shown as one card), or two lists?
5. Do decks without cards today (statistics only) get an empty decklist in step 3, or none? Proposal: none.

## 11. Decisions, round 3, and the resulting design

### 11.1 Owner answers

| Question (10.2) | Answer |
|-----------------|--------|
| 1. Deck tags | The decklist owns and changes them. The statistics deck keeps its own copy, never edits it, and the copy follows the linked decklist. See 11.3. |
| 2. External link | Both: the decklist's link is its import source; the statistics deck's link is the list that was played. |
| 3. Links | At any moment a decklist is linked from **at most one** statistics deck, and a statistics deck links to at most one decklist. Over time the link may move: after a commander change the decklist is linked to a new statistics deck. |
| 4. My Decks | One card per deck. The statistics pages list statistics decks; "Decks" in the deckbuilder lists decklists. Each card shows its linked counterpart. |
| 5. Decks without cards | No decklist is created for them. |
| 6. Version on game rows | Yes, kept as text. |
| cEDH | `decks.cedh` is dropped; the cEDH state comes from the games (10.1). |

### 11.2 Links

- `decks.decklist_id` (nullable FK to `decklists`, `ON DELETE SET NULL`) with a **unique** index: one statistics deck
  per decklist at a time.
- Moving the link (for example after a commander change) is an explicit action on either side: "link this list to
  another statistics deck" / "link another list".
- History of links: each game row stores the decklist that was linked when the game was recorded
  (`participants.decklist_id`, nullable, `ON DELETE SET NULL`). So a decklist can show every game it was played in,
  even after its link moved to a new statistics deck. Nothing depends on it for integrity.

### 11.3 Tags (corrected in round 5)

- The **decklist** owns its tags (`decklist_tags`): they are set on this site or imported from Archidekt, Moxfield
  or ManaBox, and only the decklist side changes them.
- The **statistics deck** keeps its own tag rows (`deck_tags`, as today), but it never changes them itself: there
  is no tag editing on the statistics side. Its tags are a copy that follows the linked decklist: whenever the
  decklist's tags change (an edit here, an import, the nightly reload), the linked statistics deck's tags are
  replaced with the decklist's.
- When the link moves or is removed, the statistics deck keeps the tags it had at that moment; a newly linked
  statistics deck takes the decklist's tags at once.
- The statistics pages read `deck_tags` as today, so nothing changes for them, and a statistics deck that has no
  decklist (or had one before) still shows its tags.
- At the split: the tags of every existing deck stay in `deck_tags` (statistics deck) and are copied to
  `decklist_tags` for decks that get a decklist. No tag is lost, also not for decks without cards.
- Consequence for lists on other sites: an imported list (Archidekt, Moxfield, ManaBox) is a decklist whose source
  is that site, which is what a "linked deck" already is today. The nightly reload writes cards and tags into that
  decklist, and the copy reaches the statistics deck through the link.
- The statistics deck's own external link (11.1, answer 2) stays as plain information ("the list that was played").

### 11.4 Versions on both sides

Both entities hold a version, because a statistics deck may be linked to a list on another site, where only the
statistics deck's version can be raised.

| | Statistics deck (`decks`) | Decklist (`decklists`) |
|---|---|---|
| Numbers | `version`, `patch`, `change` | own `version`, `patch`, `change` |
| Dates | `last_rework`, `last_patch`, `last_change` (the "since rework / patch / change" statistics keep working) | dates of its own versions |
| History | `deck_version_history` rows (type, numbers, comment, time, user), no card list required | `decklist_versions` with the card list of each version (today's `deck_version_cards`) |
| Played mark | `played_version` (games record it) | — |

Rules:

1. **A new decklist version with a linked statistics deck** raises the statistics deck's version by the same type
   (rework, patch, change), with the same comment. The box "Don't play the new version yet" applies to the
   statistics deck's played version, exactly as it works today. Both numbers may differ (for example the list was
   created later); that is fine.
2. **A new decklist version without a link** raises only the list's version; the box is not shown.
3. **A new statistics deck version** (for example a list on Archidekt changed) raises only the statistics deck's
   version, with the same box. A linked decklist is not touched.
4. A game row records the statistics deck's played version (`participants.deck_version`, as today) and, for
   information, the linked list's version at that moment (`participants.decklist_version`, text). "Games per version"
   on the statistics side uses the first, the decklist's "Games per version" uses the second.
5. At the split every existing history row stays with the statistics deck, and is copied with its card list to the
   new decklist (same numbers), so both histories start equal.

### 11.5 Updated order of work

1. Drop `decks.cedh` (10.1). Small and independent.
2. Introduce a `Decklist` model in the code over today's rows and move the deckbuilder code to it, service by
   service, without changing the data.
3. Migration: create `decklists`, `decklist_versions` and `decklist_tags`; copy the rows (same ids) for every deck
   with cards or boards; copy the tags of those decks to `decklist_tags` (`deck_tags` stays with the statistics
   deck); move the other deckbuilder foreign keys to `decklists`; add `decks.decklist_id` (unique),
   `participants.decklist_id` and `participants.decklist_version`.
4. Version rule 1 to 3 (11.4) and the played mark across the link.
5. Pages: statistics deck pages and decklist pages, the link actions and the QOL actions; My Decks as one card per deck
   on each side.
6. Drop the moved columns from `decks` once nothing reads them.

## 12. Implementation design for the split (steps 2 and 3)

### 12.1 Data on the local copy of production (6.12.2026)

| | Count |
|---|---|
| Decks | 509 (highest id 1664) |
| with card lines | 124 |
| with games | 503 |
| without card lines | 385 (381 of them with games) |
| deckbuilder data of the 385 | 1,845 empty default boards (5 per deck, made automatically), 4 change events, 4 folder memberships, 17 external links; no snapshots, comments, tags, versions, view settings, presets, acquire items or card tags |
| achievements | 47 |

So the decklists are the 124 decks with cards. The 385 others are statistics decks only (owner answer 5).

### 12.2 Tables

- `decks` stays the statistics deck (plan 11): games, Elo, name, commander, partner, colour identity, active,
  owner, picture, external link, version numbers and dates, played mark, version history rows, tags (the copy),
  achievements.
- New `decklists` for the 124 decks with cards, **same ids**. New decklists take their id from the same sequence as
  `decks` (`decks_id_seq`), so a decklist id never equals the id of an unrelated statistics deck. "Create a
  statistics deck" from a decklist (QOL) can then give the new statistics deck the decklist's own id.
- Moved to `decklists` (foreign key only, the values stay): `deck_component`, `deck_boards`, `deck_events`,
  `deck_snapshots`, `deck_comments`, `deck_view_settings`, `search_presets`, `acquire_items`, `card_tags`.
- Copied to the decklist side (plan 11.3 and 11.4): `deck_version_history` + `deck_version_cards` →
  `decklist_versions` + `decklist_version_cards`; `deck_tags` → `decklist_tags`. The originals stay with the
  statistics deck.
- Columns on `decklists`: owner, name, commander, partner, colour identity, format, status, visibility, notes, primer,
  budget, folder, pinned, picture, import source (external link), version numbers and dates, active (archived),
  created and updated.
- `decks.decklist_id` (unique, `ON DELETE SET NULL`), `participants.decklist_id` and `participants.decklist_version`
  (plan 11.2 and 11.4).

### 12.3 Code: who keeps the name `Deck`

Most code is deckbuilder code (about 95 routes, about 25 services, about 33 test files); the statistics code is
smaller (about 10 files, about 27 test files). To change as little as possible:

- The Python class **`Deck` becomes the decklist** (table `decklists`), so the deckbuilder code keeps using `Deck`,
  `DeckTag`, `DeckVersionHistory` unchanged (they map to the new decklist tables).
- The statistics deck gets a new class **`StatsDeck`** on the table `decks` (with `StatsDeckTag` on `deck_tags`,
  `StatsDeckVersion` on `deck_version_history`). The statistics code (stats service, API queries, Elo, pod builder,
  game forms, the deck Statistics page, achievements) switches from `Deck` to `StatsDeck`: a mechanical rename.
- The places where one side reads the other go through one small module (`deck_link_service`): the deck hub (games,
  wins, Elo of the linked statistics deck), My Decks (game counts, Elo), creating a version (raises the linked
  statistics deck's version, plan 11.4), the analysis (cEDH from the statistics deck's games), the tag copy (11.3),
  game recording (the linked list's version).
- The commander lock goes away by itself: a decklist has no games. `game_count` on the decklist side asks the
  linked statistics deck only where a text needs it.

### 12.4 Order

1. Models and `deck_link_service` with the new tables in the test database (SQLite builds from the models), all
   tests green. No production data touched.
2. Migration 027 on the local copy: create the tables, copy, move the foreign keys, data-loss check. LOSS is
   expected only for the 385 decks' empty boards and their 4 events and 4 folder memberships (12.5).
3. The pages: the Statistics tab reads the statistics deck; My Decks lists decklists; the statistics deck list keeps
   showing all decks.
4. The QOL actions and the link actions.

### 12.5 Decisions, round 6

- **Achievements** stay with the statistics deck (owner: agreed).
- **Code may change more; the UI may not.** The separation may touch as much code as needed, but the pages should
  look and work as they do now (owner). 12.3 is therefore a preference, not a limit: the code is split where that
  is clearer, as long as the pages do not change.
- **External links create a linked decklist, as today.** A statistics deck linked to Archidekt, Moxfield or ManaBox
  has a decklist on this site whose source is that link (cards and tags imported and kept in sync, as a "linked
  deck" is today). The decklist can be detached from its source. **When it is detached, the statistics deck's link
  changes to the decklist on this site, and the owner is told so** (a message on the page after the detach).

### 12.6 Which decks get a decklist

From the local data (12.1), a decklist is created for every deck that has:

- card lines (124 decks), or
- an external link (17 decks without card lines; they get an empty linked decklist that the next reload fills), or
- a "create" event, that is it was made with the deckbuilder's new-deck page (2 decks without card lines:
  1635 "Hugh Chaka" of Chakka, 1634 "Hope Estheim Dennis" of Dennis).

The 4 decks in a folder without card lines (Hendrik: 1607 "Raphael - The Burning Legion", 1327 "RogSi Hendrik",
1606 "Sauron - The Lich King", 1602 "Umbris - Twilight of the Old Gods") all have an Archidekt link, so they get a
decklist and keep their folder.

The other decks (366, statistics only) lose their empty default boards only. The data-loss check will report
those boards as LOSS; nothing was on them. **Owner: accepted** (also the decklists for the two new-deck-page decks).

### 12.7 Step 2 in the code (done before the split)

- **2a:** the statistics code uses the name `StatsDeck` (for now an alias of `Deck`).
- **2b:** `app/services/deck_link_service.py` holds every read or change across the link. Today a decklist's
  statistics deck is the same row; step 3 changes only this module's bodies. Routed through it:
  - the deck hub: games, wins, Elo and played version (`games_and_wins`, `elo_of`, `played_label_of`);
  - My Decks: game counts and Elo (`game_counts`, `elo_of`);
  - `deck_edit_service.game_count`, so the commander lock, the delete protection, `has_games` on the settings and
    new-commander pages, and the restore all ask the link;
  - the analysis bracket (`is_cedh`);
  - a new version from the settings page, with the "Don't play the new version yet" box (`new_version`);
  - the Elo shown on the Statistics page (`rated_elo`).

### 12.8 Decisions, round 7 (behaviour once the two are separate rows)

| Case | Decision |
|------|----------|
| A deck is created in the deckbuilder (new-deck page, clone, import, restore) | The page **asks** the user whether to create a linked statistics deck as well. |
| A decklist is renamed or gets a new picture | The linked statistics deck follows automatically. |
| A decklist changes its commander (or partner, so its colour identity) | The statistics deck is **never** changed to another commander. The change breaks the link and the user is told so. A decklist can only be linked to a statistics deck with the same commander. A new commander means a new statistics deck. |
| "Create a new deck with another commander" page | Removed, with its button (no longer needed: the decklist's commander can change). |
| A decklist is deleted | Allowed, also when its statistics deck has games. The page asks whether the statistics deck stays as it is or is archived. Games are never deleted. |
| A decklist is archived or restored | The page asks whether its linked statistics deck is archived (restored) too. Archiving a statistics deck alone leaves the list alone. |
| Format, status, visibility, notes, primer, budget, folder, pinned | Decklist only. The statistics deck page reads visibility from the linked list; a statistics deck without a list counts as visible to every logged-in user. |

Order inside step 3:

- **3a, the split without new behaviour.** Models, migration 027, the link module on real links, the tag copy and the
  rename/picture sync. Until 3b, creating a deck still creates its linked statistics deck (as today), archiving
  archives both, and the commander lock and the delete protection stay.
- **3b, the new behaviour above.** The questions on create, delete and archive; the commander change breaking the
  link (and "a new commander spawns a new statistics deck"); removing the new-commander page; the QOL actions.

### 12.9 Decisions, round 8 (owner: "yes to all")

- **The commander follows the commander board.** One card on the Commander board is the commander, a second card
  the partner, the colour identity is the sum of the two; an empty board leaves the commander as it is.
- **A changed commander spawns a new statistics deck automatically.** The link to the old statistics deck breaks;
  the old one keeps its games and is renamed "Name (Old Commander)" (names are unique per player, and Game Add finds
  decks by "Name (Commander)"); a new statistics deck with the list's name and new commander is linked. The page
  says so.
- **Statistics decks without a list get a small settings page:** name, picture, archive or reactivate, create a
  version (with the "Don't play the new version yet" box), and "Create a decklist for this deck".

### 12.10 Status (branch feature/deckbuilder-separation)

| Step | Commit | What |
|------|--------|------|
| 1 | `34f916a` | `decks.cedh` no longer used; migration 026 (views) |
| 2a, 2b | `ac48f22`, `2f59d4e` | `StatsDeck` name in the statistics code; `deck_link_service` |
| 3a | `5efe4b2` | separate rows, migration 027 (local: LOSS only the 1,750 empty default boards, accepted) |
| 3b | `5b8dd7a` | the behaviour of 12.8 and 12.9 |
| 3c | (this step) | moving the link by hand: "Link" and "Unlink" on the list's Settings and on the statistics deck's settings, only between decks with the same commander (11.2) |

Choices made in 3b without an explicit owner answer (open for a veto):

- A statistics deck **without games** takes the new commander in place instead of spawning a second, empty deck.
- Deleting a list offers a third choice, "delete it too", only when its statistics deck has no games.
- The bulk "Archive" on My Decks archives the lists only (there is no place to ask).

Done after 3c:

- **Cleanup, migration 028** (owner: "go on with cleanup"): drops the unused columns of `decks` (`cedh`,
  `folder_id`, `pinned`, `visibility`, `status`, `format`, `notes`, `primer`, `budget_eur`) and the table
  `deck_version_cards`. The local copy held nothing there that is not also elsewhere: the 143 decklists have the
  same values, the statistics-only decks had no notes, primer, budget, folder, pin or private flag, and their
  status was the archive mark (one deck marked retired but active loses that label). All 266 version card lines
  were copied by 027.
- **Games per version of a list** (11.4 rule 4) on the History tab: every game recorded while the list was linked
  (`participants.decklist_id`), by the list's version at the time (`participants.decklist_version`).

Still open:

- Production: the owner applies 026, 027 and 028 in number order before deploying this branch (README).

## 13. Owner decisions after the integrity review (6.12.2026)

| Topic | Decision | Built |
|-------|----------|-------|
| Deck mode | A deck is not "casual" or "cEDH" as a whole. Casual mode lists decks with no games or at least one casual game; cEDH mode lists decks with at least one cEDH game. A deck may be in both, and in a mode only that mode's games count. | `deck_mode_service.in_mode_clause`; dashboard deck counts, highlights, aggregate Elo, pod builder; migration 029 (`v_color_usage_player`). The rating counts casual games only and never excludes a deck as a whole. |
| Deck Stats switch | My Deck Stats gets a Casual / cEDH switch next to Active / Archived. | `decks.html`, `mydeckstats.js`, `/api/userdecks[/archive]/<id>?mode=cedh`. No Elo in cEDH mode. |
| Commander change | A new commander on a list with a played statistics deck only unlinks it. Nothing is renamed, archived or created automatically. On the list's Settings the owner links an unlinked statistics deck with the same commander (archived ones included, reactivated on link) or creates a new one; when an old one has the list's name, the owner chooses between "renamed" and "renamed and archived". | `deck_link_service.commander_changed`, `make_name_free`, `stats_name_clash`; `deck_create_stats_deck`; `edit.html` |
| Source reloads | A reload (the nightly one or "apply") that brings a new commander only unlinks, even for a statistics deck without games. | `follow_commander_board(automatic=True)` in `deck_service.update_decklist` and `scripts/fetch_card_data.py` |
| Image route | `/decks/<id>/image` looks up the statistics deck first (both pages that link here pass a statistics deck id). | `decks/routes.py` `_image_target` |
| Restore | Overriding a list with another commander is allowed with a warning and unlinks it. A restore never deletes from the statistics (replace mode keeps every statistics deck). | `restore_service` (`deck_plan` warning, `_restore_decks`, `_clear`), `backup/preview.html`, `backup/done.html` |
| Renames | Past games show the current name of the statistics deck. Correct as built. | — |
| Retired status | Dropped with 028; the one retired-but-active deck locally may lose the mark. Accepted. | — |
