# Deck and Collection Management: Product Plan

Status: planning only. Nothing here is built or scheduled.
Branch: `feature/deckbuilder-research`
Date: 2026-11-23
Companion document: [deckbuilder-feature-research.md](deckbuilder-feature-research.md)
(requirement mapping R1 to R8 and the first feature catalogue).

## 1. Goal

Users manage their decks and their collection **entirely on this site**.
Archidekt and Moxfield become optional import sources, not the place where
decks live. The site also keeps what no other deck site has: game results,
Elo ratings and per-deck play statistics.

Direction decided in the last review: build real deck and collection
management, not a mirror of external links.

### Design principles

1. **The site owns the data.** A deck is edited here. A linked source (Archidekt
   or Moxfield) is an optional one-time import or an opt-in sync, never a
   silent overwrite.
2. **Nothing changes unless the user changed it.** Printings, finishes,
   quantities, categories and folder placement only change by explicit user
   action. Defaults apply to newly added cards only.
3. **Everything exports.** Users can leave at any time (text, CSV, Archidekt and
   Moxfield compatible formats). This also protects against our own bugs.
4. **Deck and collection are connected.** A physical copy belongs to a
   collection entry and may be assigned to one deck. The site always answers
   "do I own this, where is it, is it free".
5. **Per-user view settings.** Sorting, grouping and filters are view state,
   saved per user and per context, and never change the data.
6. **Reversible edits.** Deck changes are logged so that they can be undone and
   restored.

## 2. Sites reviewed

Sources read for this document are marked **read**. Everything else is from
general knowledge and **not re-checked online**. Verify a feature on the
site itself before copying its behaviour.

| Site | Strength to borrow | Basis |
|------|--------------------|-------|
| Archidekt | Visual stacks, categories, flexible group/sort (about 17 sort options), per-user view settings, deck history, collaborators, pinned cards, card packages, Scryfall-syntax filter inside a deck, EDHREC and Spellbook integration, playtester, collection with import/export and "add deck to collection" | **read** (EDHREC guide); features page not readable |
| Moxfield | Fast text-plus-visual builder, bulk edit with set/foil/tags, global and local tags, collection tracker with full/partial match markers, Commander bracket and game-changer tooling, Scryfall syntax search, primer writing in Markdown, bookmarks | **read** (community primer, feedback board, brackets page snippet) |
| ManaBox | Collection split into binders and lists; **decks registered in the collection** (cards are physically located in a binder or deck); "build from collection" finds exact then alternative printings and moves cards; update and disassemble a deck; deck stats (curve, mana production, cost distribution, types, **tokens produced**); deck value with filters (ignore boards, basic lands, tags); basic-land autofill; goldfish simulator; collection filter in card search | **read** (deck and collection guides) |
| TappedOut | Deck folders (also for other users' decks), **maybeboard**, **acquire board** (what is still needed, synced with a want list), binders, inventory and wishlist pages, cubes, deck charts, flexible column import for collections | **read** (help pages) |
| AetherHub | Visual builder with click-to-add, legality checks that read the commander zone, URL import, "what can I build from my collection" helper, compare collection to a deck | **read** (builder docs and snippets) |
| Deckbox | Inventory, tradelist, wishlist, shareable links, collection export with selectable columns, flexible import, standardised sort (type, then mana value, then name) | snippets only |
| Deckstats | Drag and drop card adding, keyboard adding (arrows and enter), analysis charts, collection tracking, tags, card-list format for non-deck lists | snippets only |
| Scryfall | Search syntax as the model for filters (printing and card attributes), `unique=prints`, tagger tags | knowledge |
| EDHREC and Commander Spellbook | Recommendations per commander, combo detection | **read** (via Archidekt guide) |
| MTGGoldfish | Price per deck, budget tools, price history | knowledge |
| Cube Cobra | Cube lists, tagging, analysis | knowledge |
| ManaArchive and similar | Binder, page and slot location for each card | snippet only |

## 3. Full feature breakdown

How to read the tables:

- **Phase** refers to the roadmap in section 5 (P1 to P7).
- **Pri**: **M** = must (stated requirement or needed for the goal), **H** = high
  (common on every comparable site), **N** = nice to have, **L** = later or
  optional.
- **App**: **Have**, **Partial**, **Missing**, verified from code on `main`
  where stated in the companion document.
- **Size** is a rough effort guess: S (days), M (about one to two weeks),
  L (several weeks), XL (more than a month). These are guesses to help
  ordering, not estimates.

### A. Card data foundation

Most requirements depend on data the app does not store today.

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| A1 | Printing attributes: collector number, promo flag and types, border color, frame, full art, security stamp, set type, finishes, games, language, Universes Beyond flag, first-printing flag, reprint flag | M | P1 | Missing | M |
| A2 | Link each card to the tokens it creates (Scryfall `all_parts`), and use token cards with images | M | P1 | Partial: token cards are already stored as card rows (layout `token`; 2,911 in the local database, plus 140 emblems). The card to token link is missing | S to M |
| A3 | `produced_mana`, game-changer flag, EDHREC rank, color identity of tokens | H | P1 | Missing | S |
| A4 | **Revised:** US dollar prices (Scryfall `usd`, `usd_foil`, `usd_etched`, TCGplayer market) next to Cardmarket EUR, needed for the Value Vintage budget. Still no price history and no further sources | M (for Value Vintage) | P3 (with formats) | Partial (CM EUR only) | S |
| A5 | Card-data update that **never deletes a printing in use** and keeps printing ids stable | M | P1 | To verify | S |
| A6 | Set list, set icons, set type, release order | H | P1 | Partial (set code and name on the card) | S |
| A7 | Reversible-card and double-faced handling (front/back image, both faces searchable) | H | P1 | Partial (faces stored) | S |
| A8 | Rulings and oracle tags available in search and card popup | H (raised from N) | P2 | Partial (data stored, little UI) | S |

**Decisions for section A (2026-11-23)**

| ID | Decision |
|----|----------|
| A1 | Keep. Needed. |
| A2 | Keep. Needed. |
| A3 | Keep. Add together with A1. |
| A4 | **Dropped first, then narrowed back in.** Cardmarket EUR stays the price shown everywhere. **US dollar prices (TCGplayer market via Scryfall) are added only for the Value Vintage budget rule.** No price history, no other sources. |
| A5 | Keep. Needed. First step: check how the nightly update treats printings in use. |
| A6 | Keep. |
| A7 | Keep. Needed for hover previews. |
| A8 | **Keep, in P2** (raised in priority). Rulings and oracle tags shown in the card popup. |

**Delivered by S1 (`deckbuilder-card-data`, built and tested locally, not yet on production):**
A1, A2, A3, A5, A6, A7 and the price columns of A4 (USD, USD foil, USD etched, EUR etched).
Correction to A2: token cards are linked to the cards that create them in
`card_token_links` (14.111 links, 205 unresolved "The Ring" emblem entries).

Answers to the open questions for A:
1. **Tokens have their own images and hover previews.** A2 must therefore
   store a token image per token (front and back face for double-faced tokens).
2. **Language rule:** the English printing is used whenever one exists. A
   printing that exists only in another language is included. Consequence: the
   importer keeps its English filter but adds an exception for cards with no
   English printing. Foreign printings of cards that do have an English one
   stay out of the card table. Collection entries keep their own language field.
   To check in P1: how a collection entry in a foreign language (for example a
   German Sol Ring) maps to the English printing it is stored under.
3. **Digital-only printings are excluded entirely.** Printings not available in
   paper (Arena-only, MTGO-only, including Alchemy and similar rebalanced cards)
   are dropped at import. The `games` field is not needed for filtering. Check
   in P1 that the current importer already does this, and that decks which
   reference a digital-only card (for example imported from Archidekt) fall
   back to a paper printing or are flagged.

**Findings from reading `scripts/fetch_card_data.py` and the local database
(2026-11-23)**
- **Digital-only printings are already excluded.** `should_skip_card` drops
  everything without `paper` in `games`, art series, and non-English printings.
  The open check is only what a deck line does when its source references a
  digital-only card.
- **The importer is English only.** The exception for cards with no English
  printing (answer 2 above) is new work.
- **Printings are upserted by id and never deleted** by the nightly update
  (`INSERT ... ON CONFLICT (id) DO UPDATE`). The child rows (faces, colors,
  color identity, keywords, legalities) are deleted and re-inserted per batch.
  So A5 is mostly met already. What remains is the case where Scryfall changes
  or retires an id, which the update would not notice (the old row stays,
  unchanged).
- **Tokens and emblems are already stored** as card rows (`token` 2,911,
  `emblem` 140 in the local database). The `all_parts` link is what is missing.
- **Local database size:** 106,808 card rows, 35,379 distinct oracle ids, 16,316
  collection entries (the owner's own database may differ).

### B. Deck lifecycle

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| B1 | Create a deck inside the site: name, format, commander(s), partner/background/companion | M | P3 | Missing (decks are created from a link) | M |
| B2 | Formats and their rules (Commander, Brawl, cEDH, Modern, Standard, Pauper, Limited, custom) incl. deck size, copy limits, banned lists | H | P3 | Partial (legalities stored per card) | M |
| B3 | Delete, archive and reactivate a deck | H | P3 | Partial (archive and reactivate exist; no delete by owner) | S |
| B4 | Clone a deck | H | P3 | Missing | S |
| B5 | Deck description and primer (Markdown) | N | P6 | Missing | M |
| B6 | Deck versions as today (rework, patch, change) **tied to real card diffs** | H | P3 | Partial (version numbers exist, no card diff) | M |
| B7 | Automatic edit history with undo and "restore to this state" | H | P3 | Missing | L |
| B8 | Named snapshots (for example "before the rework") | N | P3 | Missing | S |
| B9 | **Card packages** (starter packages, for example a mana base) that can be shared | L | P6 | Missing | M |
| B10 | Precon library and "copy precon" | N | P7 | Partial (precon decks exist as shared decks) | M |
| B11 | Deck cover image (commander art or any printing) | H | P3 | Partial (commander image choice exists) | S |
| B12 | Deck notes and per-card notes | N | P3 | Missing | S |
| B13 | Deck status: building, finished, retired, "on the shelf" | N | P3 | Partial (active and archived) | S |
| B14 | Link a deck to an external source (opt-in, one-way sync, with diff preview before applying) | H | P6 | Partial (reload replaces components) | M |
| B15 | Detach a linked deck so it becomes local | H | P3 | Missing | S |

**Decisions for section B (2026-11-23)**

| ID | Decision |
|----|----------|
| B1 | Keep. Needed. |
| B2 | Keep. **Commander first.** Other formats are included at lower priority. |
| B3 | Keep, with a **history protection rule** (see below). |
| B4 | Keep, low priority. |
| B5 | Keep, low priority. |
| B6 | Keep. Version changes are **always chosen by the user**, never automatic. The system may show the card diff since the last version, but does not bump a version. |
| B7 | Keep. Needed. |
| B8 | Keep. Needed. |
| B9 | Keep, and **templates can be shared between users**. Needs a sharing model (see questions). |
| B10 | Keep, **very low priority**. |
| B11 | Keep, low priority but good to have. |
| B12 | Keep. Needed. |
| B13 | Keep. |
| B14 | Keep (P6). |
| B15 | Keep. Needed. |

**History protection rule (B3).** Recorded games must never lose or change
data because a deck was deleted or edited.

What the code does today (checked in `app/models.py`):
- `participants.deck_id` references `decks.id` with `ondelete='RESTRICT'`, so
  the database already refuses to delete a deck that appears in a game.
- A game links to its deck only by `deck_id`. The deck's **commander, partner
  and color identity live on the `decks` row**. Changing them on the deck
  therefore silently changes how every past game of that deck is displayed and
  counted (color statistics, commander statistics). This is the gap to close.

Proposed rule, to be confirmed:
1. A deck with at least one recorded game can be **archived but not deleted**.
   A deck with no games can be deleted for real.
2. Each participant row stores a **snapshot** of what was true at game time:
   commander, partner, color identity and deck name. Statistics for past games
   read the snapshot, not the live deck.
3. Editing a deck's cards, categories or tags never touches game data.
4. Existing games get their snapshot filled from the current deck data once, in
   a migration run on the local database first.
5. Game data is also linked to the deck **version** that was played (E13).

**Answers to the questions for B (2026-11-23)**

| # | Topic | Answer |
|---|-------|--------|
| 1 | Snapshot scope | A snapshot per participant row (commander, partner, color identity, deck name) is enough. Card-level history is a separate feature (E13). |
| 2 | Old games | Filling snapshots from the current deck is acceptable. Commander and color identity have not been changed on existing decks so far. |
| 3 | Delete without games | **Hard delete.** Needs a clear warning that names the deck and what is lost, and protection against misclicks (for example typing the deck name to confirm). No soft delete. |
| 4 | Template sharing (B9) | The owner can mark a template **public**. A public template is visible to all users of the site. Extra metadata (tags, description, format, power level) may follow later. Others copy it, they do not edit the original. |
| 5 | Version flow (B6) | The site shows an **overview of which cards changed** since the last version. The user decides whether to create a version, picks rework, patch or change, and may add a comment, which is optional. **No version number changes unless the user chooses it.** An edit is not automatically a version. |
| 6 | Changing the commander | A new commander is normally a **new deck**, so statistics stay separate. Edge cases (for example fixing a wrong commander picked at creation) are to be thought through later. |
| 7 | Changing the format | Treated like creating a new deck with the new format. The new deck **does not point at the games of the old deck**. |

**Consequences for the design**
- Commander, partner, color identity and format are **fixed once a deck has a
  recorded game**. Before the first game they stay editable, which covers
  fixing a typo at creation. After that, "change commander" and "change format"
  offer "create a new deck from this one" (clone with the change applied,
  cards and categories copied, games and statistics not).
- With this lock the snapshot (decision 1) is a safety net, not the main
  protection. It stays because it also protects against future bugs and
  against deck renames.
- The clone flow (B4) therefore becomes part of the core flow and should be
  built together with it, even though B4 itself is low priority.
- **Decided: a deck can be renamed at any time**, also after games exist.
  Deck names are unique today (`decks.name`), so a rename must be checked
  against that. Open question: should game history show the name at game time
  (from the snapshot) or the current name? Showing the current name keeps lists
  consistent, and the snapshot name stays available for audit.
- **Decided: game history shows the current deck name.**
- **Decided: deck names are unique per player, not globally.** Two players
  may each have a deck with the same name.

**Consequences of per-player deck names (found in the code, to plan in P3)**
- `scripts/schema.sql` has `name TEXT NOT NULL UNIQUE` on `decks`. This must
  become `UNIQUE (player_id, name)`. It is a schema migration, run on the local
  database first and handed to you for production.
- Deck pages and APIs identify a deck **by name alone**:
  `/decks/show/<deckname>`, `/decks/edit/<deckname>`, `/decks/choose_image/`,
  `/decks/set_commander_image/`, `/decks/version-history/`,
  `/api/deck-performance/<deckname>`, `/api/deck-participant-averages/<deckname>`,
  the achievement endpoints, and several name lookups in forms and quick-add.
  With duplicate names across players these lookups return the wrong deck or
  fail. They must switch to the deck id (the newer overview, folder and card
  routes already use `deck_id`). Old name-based URLs need a redirect or a
  fallback that works while the name is still unique.
- The game-entry form builds options as "DeckName (Commander)". With duplicate
  names across players, the option label must also show the owner.
- The name check in the create, edit and quick-add forms must become
  "unique among this player's decks".
- Public templates and clone flow (B4, B9): a copy takes the copier's player
  and may keep the same name without conflict, unless the copier already has a
  deck with that name.
- Open for later: edge cases for the commander lock (wrong commander entered,
  a card is errata'd or banned as commander, a partner is added later). A
  maintainer override is one option.
- Public templates need a visibility field and a simple "copy to my decks"
  action. They need no moderation tools at first. A report or hide option for
  maintainers is worth considering before launch.

### C. Deck editing

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| C1 | Add cards by name with autocomplete, and by advanced search | M | P3 | Partial (autocomplete only) | M |
| C2 | Change quantity (plus and minus), remove card | M | P3 | Missing | S |
| C3 | Boards: mainboard, sideboard, maybeboard, commander zone, companion, **acquire board** | M | P3 | Partial (`in_deck` flag only) | M |
| C4 | Pick a printing per card and keep it; same card in two printings in one deck | M | P3 | Partial (picker exists, one printing per card) | M |
| C5 | Default printing preference used when adding (newest, oldest, cheapest, owned first, specific set), **never applied to existing cards** | H | P3 | Missing | S |
| C6 | Categories per card, create/rename/reorder categories, drag a card between categories | M | P3 | Partial (stored, read-only) | M |
| C7 | Tags per card (global and per deck), several tags per card | H | P3 | Missing | M |
| C8 | Multi-select, then bulk move, tag, remove, change printing | H | P3 | Missing | M |
| C9 | Drag and drop of cards between categories and boards | H | P3 | Missing | M |
| C10 | Basic-land autofill based on mana needed | H | P3 | Missing | S |
| C11 | Text editor mode (bulk edit): `1 Sol Ring (CMM) 400 *F* #tag` | H | P3 | Missing | M |
| C12 | Replace card with another card in the same slot (keeps category/tags) | N | P3 | Missing | S |
| C13 | Pin cards / scratchpad of candidates across decks | N | P3 | Missing | S |
| C14 | Custom lists inside a deck (for example "chopping block") | N | P3 | Missing | S |
| C15 | Proxy marker per card and per deck | H | P4 | Have (status `proxy`) | n/a |
| C16 | Keyboard shortcuts | N | P3 | Missing | S |
| C17 | Undo and redo within a session | H | P3 | Missing | M |
| C18 | Cards of a deck that are **not legal** are flagged inline | H | P3 | Missing | S |
| C19 | Custom cards (name, text, image) | L | P7 | Missing | L |
| C20 | Commander-specific: color identity enforcement, partner/background pairing, "cards outside identity" warning | H | P3 | Partial (color identity stored) | M |

**Decisions for section C, first group (C1 to C5) (2026-11-23)**

| ID | Decision |
|----|----------|
| C1 | Keep. Needed. |
| C2 | Keep. Needed. |
| C3 | Keep. Needed, **with user-defined boards** (see below). |
| C4 | Keep. Needed. |
| C5 | Keep. |

**Board model (C3)**
- **Default boards:** mainboard, sideboard, maybeboard.
- **Special zones:** a companion zone for every deck, and a commander zone for
  Commander-type formats.
- **Custom boards:** the user can create their own boards, with their own names
  (for example "Upgrades", "Chopping block", "Tokens to bring"). Custom boards
  are **outside the counted deck**: they do not count toward deck size, legality,
  price total or statistics unless the user turns that on per board.
- This replaces the `in_deck` flag on `deck_component`. Today it is a single
  true/false value, which cannot express several boards.
- Which boards count toward the deck (mainboard, commander zone, and companion
  only when stated by the format rules) is a property of the board, not of the
  card.

**Answers to the questions for C1 to C5 (2026-11-23)**

| # | Topic | Answer |
|---|-------|--------|
| 1 | Counting custom boards | Each custom board has **separate switches**: count toward price, and (separately) count toward deck. A "to buy" board can count toward price only. Default for a new custom board: counts toward nothing. |
| 2 | One place or several | Cards can be shown under **several places**, with a **view option**: show a card only under its main category, or under every category it belongs to. Interpretation to confirm: this describes categories and tags. A card physically sits on one board. |
| 3 | Board names | Board templates: **account-wide templates** (apply to all your decks) and **deck-specific boards**. |
| 4 | Default boards | Can be **hidden**. They are not deleted, so a hidden board keeps its cards and can be shown again. |
| 5 | Same card twice | **Yes.** The same card may appear several times in one deck with different printings. |
| 6 | Default printing (C5) | **Owned first** as the default rule. The user can override it, per user and per deck. |

Points that follow from these answers and still need a decision:
- **Hidden board with cards:** do hidden boards still count toward price,
  legality and statistics? Proposed: yes, hiding is only about display. Counting
  is controlled by the board's switches.
- **Owned-first details:** if several owned printings exist, which one wins
  (newest, oldest, or the one not yet assigned to another deck)? If none is
  owned, which fallback rule applies (for example newest non-promo)? Proposed:
  prefer a copy not assigned to another deck, then the oldest owned printing,
  and fall back to the user's chosen fallback rule when nothing is owned.
- **Several copies of one card with different printings** interact with the
  collection (a deck needs two specific copies). The board model, collection
  matching (H8) and the "same card twice" rule must be designed together.
- **Several categories per card:** the deck-card table currently stores one
  primary and several secondary categories, so the data already supports it.

**Decided on these points (2026-11-23)**
1. **Hidden boards:** hiding only affects display. A hidden board still counts
   toward price, legality and statistics **if the board is set to count**.
2. **Owned-first rule:** as proposed. Prefer an owned copy that is not assigned
   to another deck, then the oldest owned printing, then the user's chosen
   fallback rule when nothing is owned.
3. **Printings you do not own:** a user may always choose a printing they do not
   own. The card then shows as not owned in the collection status and appears in
   the missing-cards list (H11) and the acquire board. Owning a printing is never
   a requirement for choosing it.

Still to confirm: whether a card sits on exactly one board at a time (my
reading of the answer on "one place or several").

**Decisions for section C, second group (C6 to C14) (2026-11-23)**

The user replied only on tags versus categories. The rest follows the
recommendation made in the review and counts as agreed unless vetoed.

| ID | Decision |
|----|----------|
| C6 | Keep. Need. |
| C7 | Keep. Need. **Tags and categories both stay for now.** They overlap. Revisit after real use whether to merge them (for example, a category as a tag with a display position). The data model should not make a later merge hard. |
| C8 | Keep. Need. |
| C9 | Keep. Need. |
| C10 | Keep. |
| C11 | Keep. |
| C12 | Keep. |
| C13 | Optional, lowest priority (C3 custom boards cover most of it). **Confirmed.** |
| C14 | **Dropped** as a separate feature, because a custom board (C3) does the same. **Confirmed.** |

**Decisions for section C, third group (C15 to C20) (2026-11-23)**

| ID | Decision |
|----|----------|
| C15 | Keep. Proxy status exists today and carries over into the new board model. |
| C16 | Keep, later. |
| C17 | Keep. Need. Builds on the edit history (B7). |
| C18 | Keep. Need. Depends on the format rules (B2). |
| C19 | **Dropped entirely.** No custom cards. |
| C20 | Keep. Need. Cards outside the commander's color identity are **flagged with a warning, not blocked** (my recommendation, agreed with the rest). |

Section C is complete.

### D. Deck views: sort, group, filter, display

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| D1 | Group by: type, category, tag, color, color identity, mana value, rarity, set, owned or not owned, price band, board | M | P2 | Partial (type, category, collection) | M |
| D2 | Sort within group by multiple keys (for example type, then mana value, then name), ascending/descending | M | P2 | Missing | M |
| D3 | View modes: stacks, grid, table, text | H | P2 | Partial (stacks) | M |
| D4 | Table with sortable columns and column picker | H | P2 | Missing | M |
| D5 | In-deck filter: name, type, color, text, mana value, price range, collection status, tag | H | P2 | Missing | M |
| D6 | Scryfall-style syntax in the in-deck filter | N | P5 | Missing | M |
| D7 | **Hover preview showing the selected printing** (and token image where relevant) | M | P2 | Missing | S |
| D8 | Price source switch, deck total, per-card price, total by group | H | P2 | Partial | S |
| D9 | Saved view settings per user (and per deck) | H | P2 | Missing | S |
| D10 | Compact list for phones and low bandwidth | H | P2 | Missing | S |
| D11 | Highlight cards on a click of a tag or category | N | P2 | Missing | S |
| D12 | Print view and proxy sheet export | N | P6 | Missing | M |

**Decisions for section D (2026-11-23)**

| ID | Decision |
|----|----------|
| D1 | Keep. Need. This covers the requirement to sort and group by type, category, price, color and so on. |
| D2 | Keep. Need. **At most two sort keys**, applied in **both** stacks and table. |
| D3 | Keep. Stacks and table first. Grid and text view follow once those exist. |
| D4 | Keep. Need. |
| D5 | Keep. Need. |
| D6 | Later (P5). |
| D7 | Keep. Need. On touch devices a **long press** opens the preview. |
| D8 | Keep. Need. No price source switch: Cardmarket EUR is the displayed price, USD is used only for the Value Vintage budget (see A4). Foil or non-foil price follows the **finish chosen for that card**. |
| D9 | Keep. Need. View settings are remembered **per deck**. This includes the choice between showing a card under its main category only or under all its categories. |
| D10 | Keep. |
| D11 | Keep. |
| D12 | Later (P6). |

Details:
- **Price bands (D1):** configurable by the user, with a sensible default
  (proposal: under 1 EUR, 1 to 5, 5 to 20, over 20).
- **Price per card:** uses `price_eur` for Normal, `price_eur_foil` for Foil and
  **`price_eur_etched` for Etched**. The etched column is new (Scryfall provides
  `eur_etched`) and is added with the card data work (A1). Cards without a price
  for the chosen finish are shown as "no price" and are left out of totals, with
  a visible note, instead of counting as 0.
- **Defaults for new decks:** a user can set a default view that new decks start
  with. Only the per-deck setting is saved after that.

### E. Deck analysis

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| E1 | **Tokens produced by the deck**, each token once, with the cards that make it | M | P2 | Missing | M |
| E2 | Mana curve, cost distribution, color pips, type distribution | H | P5 | Missing | M |
| E3 | Mana production by color, color-source counts | H | P5 | Missing | M |
| E4 | Format legality check with an explanation list | H | P5 | Missing | M |
| E5 | Commander bracket estimate, game-changer list, tutor and extra-turn counts | H | P5 | Missing | M |
| E6 | Land count and ramp/draw/removal counts using oracle tags | N | P5 | Missing (tags are stored) | M |
| E7 | Deck price, price by board, budget limit warning | H | P5 | Partial | S |
| E8 | Goldfish and opening-hand simulator, draw probabilities | N | P7 | Missing | L |
| E9 | Combo detection (Commander Spellbook) | L | P7 | Missing | M |
| E10 | Recommendations (EDHREC) | L | P7 | Missing | M |
| E11 | Compare two decks (cards in common, differences, price delta) | N | P5 | Missing | M |
| E12 | **Play statistics per card** from this site's own games (which cards sit in winning decks, cards never played) | N | P5 | Missing; a differentiator | L |
| E13 | Game result linked to the deck **version** that was played | H | P5 | Partial (version numbers exist, no card state per game) | M |

**Decisions for section E (2026-11-23)**

| ID | Decision |
|----|----------|
| E1 | Keep. Need (P2). The token list sits **below the cards in a collapsible section**, not on top. |
| E2 | Keep. Need. |
| E3 | Keep. |
| E4 | Keep. Need. |
| E5 | Keep. Shows an **estimated bracket** together with the facts behind it (game-changer count, tutors, extra turns). May be removed later. |
| E6 | Keep. |
| E7 | Keep. Price per board is needed. The budget warning is a small extra. |
| E8 | **Later (P7), but wanted.** The playtester is something the deckbuilder should get eventually. Not dropped. |
| E9 | **Dropped for now.** Parked as an idea (see "Parked ideas"). |
| E10 | **Dropped for now.** Parked as an idea (see "Parked ideas"). |
| E11 | Keep, and **extend to comparing two versions of the same deck**, not only two different decks. Needs card-level version history (B7, B8). |
| E12 | **Dropped.** Sample sizes per deck are too small in Commander to make per-card statistics meaningful. Parked: revisit only if other formats with more games are tracked, which is not planned. |
| E13 | Keep. Need. The user can **mark one version as the "currently played" version**. A game uses that mark. If none is marked, the current version is used. |

**Clarification on E12.** The site does not record which cards were played in
a game, and nothing in the plan adds that (it would mean entering cards during
or after each game). "Cards never played" cannot be answered. What is possible
without new data entry is based on **deck contents**: for a card, the games in
which the played deck version contained it, and the win rate of those games
compared with the deck's overall rate. That is a weak signal (a card in the
deck is not a card that was drawn) and needs E13 to be accurate. Options:
1. Drop E12.
2. Keep the presence-based version described above, with a clear note about
   its limits.
3. Add optional per-game card input later (for example "key cards drawn or
   played") and build E12 on that.

**Parked ideas (not planned, possible later)**
- Combo detection with Commander Spellbook (E9).
- Recommendations per commander from EDHREC (E10).
- Per-card play statistics (E12). Only worthwhile with larger sample sizes,
  for example if other formats are tracked.

### F. Card search

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| F1 | Search form: name, type, subtype, text, color, color identity, mana value, power/toughness, rarity, set, format legality, price range | M | P3 | Missing | L |
| F2 | **Tri-state filters** (require / ignore / exclude) for printing attributes: first print only, no Universes Beyond, no promo, no Un-sets, no digital-only, no oversized, frame, border, finish, language | M | P3 | Missing | M |
| F3 | Result view: one card per name or **every printing** (`unique=cards/prints`) | M | P3 | Missing | M |
| F4 | Sort results: name, price, mana value, release date, popularity | H | P3 | Missing | S |
| F5 | "Only in my collection", "not in my collection", "free copies only" | H | P3 | Missing | M |
| F6 | "In color identity of this deck" and "legal in this format" toggles | H | P3 | Missing | S |
| F7 | Saved filter presets (for example "No UB, first prints only") that apply as defaults | M | P3 | Missing | S |
| F8 | Syntax box (Scryfall style) | N | P5 | Missing | L |
| F9 | Search by oracle tag (ramp, removal, draw) | N | P5 | Missing | S |
| F10 | Show which of my decks already contain the card | H | P3 | Partial (in the card popup) | S |

**Decisions for section F (2026-11-23)**

All recommendations from the review are accepted.

| ID | Decision |
|----|----------|
| F1 | Keep. Need. |
| F2 | Keep. Need. "No digital-only" is not a filter, because digital-only printings are excluded at import (A, question 3). |
| F3 | Keep. Need. In the "every printing" view, **owned printings are listed first**. |
| F4 | Keep. Need. Sort by name, price, mana value and release date. **No "popularity" sort**, because there is no popularity data. |
| F5 | Keep. Need. |
| F6 | Keep. Need. |
| F7 | Keep. Need. Presets can belong to the **user (all decks)** or to a **single deck**. |
| F8 | Later (P5). |
| F9 | Keep. |
| F10 | Keep. Need. |

Answers to the questions for F:
1. **Where search lives:** both. A search **panel inside the deck editor**
   while building, and a **full search page** reachable from the menu.
2. **Adding from results:** the user chooses the **target board per card with a
   checkbox-style control** (modelled on Archidekt), not only a fixed
   "add to mainboard" click. The control should remember the last choice during
   a session. Whether it also offers the printing at that point is left to the
   UI design (the printing can be changed afterwards, C4).
3. **Default filters:** a new user starts with **no filters**.
4. **Preset scope:** user-wide presets and per-deck presets, as above. When both
   exist for a deck, the deck's preset wins.
5. **Printings view:** owned printings first.

### G. Organisation: folders, tags, lists

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| G1 | Folders and sub-folders for decks | M | P2 | Have (create, nest, move) | n/a |
| G2 | Rename folder, delete folder (with choice: move content up, or delete content), restructure without data loss | M | P2 | Missing | S |
| G3 | Drag and drop for deck → folder, folder → folder, reorder | M | P2 | Partial (deck → folder) | S |
| G4 | Sort and filter the deck list (name, updated, colors, format, tag, price, games played) | M | P2 | Missing | M |
| G5 | Bulk select on the deck list: move, archive, tag | H | P2 | Missing | S |
| G6 | Tag decks, filter by tag | H | P2 | Partial (tags exist, no filter) | S |
| G7 | Folder-level summary: deck count, total price, **tokens needed across all decks (each once)** | M | P2 | Missing | M |
| G8 | Favorites and pinned decks | N | P2 | Missing | S |
| G9 | Breadcrumb path and keyboard navigation | N | P2 | Partial ("up" card) | S |
| G10 | Folders also for binders and lists in the collection | N | P4 | Missing | S |

**Decisions for section G (2026-11-23)**

The recommendations from the review are accepted; no objections were raised.

| ID | Decision |
|----|----------|
| G1 | Have. |
| G2 | Keep. Need. See the delete rule below. |
| G3 | Keep. Need. Deck to folder and folder to folder by drag and drop. **No manual reordering** (see below). |
| G4 | Keep. Need. |
| G5 | Keep. Need. |
| G6 | Keep. Need. |
| G7 | Keep. Need. See the summary rules below. |
| G8 | Keep. |
| G9 | Keep. |
| G10 | Later, decided together with section H. |

**Folder delete rule (G2).** Deleting a folder **moves its decks and
sub-folders up one level** by default. Deleting the decks inside is a separate
choice with an extra confirmation that names the folder and the number of decks
(decks with recorded games cannot be deleted, only archived, see B3). This
replaces the current behaviour, where sub-folders are removed by cascade.

**Folder summary rules (G7).**
- Includes decks in **sub-folders**, with a toggle to show only the folder
  itself.
- **Archived decks are excluded** by default, with a toggle to include them.
- Tokens are listed **once each** (token identity is still to be defined, see
  decision 3 in section 7).

**Ordering.** Folders and decks are not manually reorderable. Order comes only
from the list sort (G4), so G3 does not include a reorder function.

**Folder sharing** is decided in section J.

### H. Collection management

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| H1 | Filters on rarity, color, type, set, price range, finish, language, condition, tag, location, owned count | M | P4 | Missing (name search only) | M |
| H2 | Combine filters and sort by several keys (example: uncommon, white, sorcery, price descending) | M | P4 | Missing (one sort key) | M |
| H3 | Saved views and presets | H | P4 | Missing | S |
| H4 | Server-side paging, sorting and filtering | H | P4 | Missing (client-side) | M |
| H5 | Edit an entry in place: count, printing, finish, language, condition, tags, notes | H | P4 | Partial (add, remove) | M |
| H6 | Bulk edit on entries (multi-select) | H | P4 | Missing | M |
| H7 | **Locations**: binders, lists, boxes, and decks (a copy is either in a binder or assigned to a deck) | H | P4 | Missing | L |
| H8 | Allocation: assign a copy to a deck, move on disassembly, "build deck from collection" with exact printing first, then other printings | H | P4 | Partial (status per deck card matched to the pool; no explicit assignment) | L |
| H9 | Collection value (current only; history and top movers dropped with A4) | N | P4 | Partial (current total) | M |
| H10 | Wishlist and **acquire list per deck**; mark as bought; move into collection | H | P4 | Missing | M |
| H11 | Missing cards per deck with price, and total to complete | H | P4 | Partial | S |
| H12 | Set completion (own x of y in a set, by rarity) | N | P4 | Missing | M |
| H13 | Condition, language, foil/etched, signed, altered, purchase price | H | P4 | Partial (condition, language, finish) | M |
| H14 | Import: own CSV, ManaBox, Archidekt, Moxfield, Deckbox, flexible column mapping; dry run with errors | H | P4 | Partial (standard, ManaBox) | M |
| H15 | Export with chosen columns | H | P4 | Missing | S |
| H16 | Duplicate and "trade bait" view (copies beyond what decks need) | N | P4 | Missing | S |
| H17 | Trade list and want list sharing | L | P7 | Missing | M |
| H18 | Public read-only collection link | L | P6 | Missing | S |
| H19 | Scanner | L | out of scope | Missing | n/a |
| H20 | Proxy inventory (cards printed as proxies, not part of the collection value) | N | P4 | Partial (proxy status per deck card) | S |

**Decisions for section H (2026-11-23)**

Recommendations are accepted except where noted.

| ID | Decision |
|----|----------|
| H1 | Keep. Need. |
| H2 | Keep. Need. |
| H3 | Keep. Need. |
| H4 | Keep. Need. **Collection size to support: about 25,000 entries and growing** (the owner's own collection). |
| H5 | Keep. Need. |
| H6 | Keep. Need. |
| H7 | Keep, **simplified**: one free-text location per entry (see below). Decks are not a location. |
| H8 | **Changed.** No explicit assignment of copies to decks and no automatic matching. The user's own "in deck" mark is the claim (see below). "Build from collection" becomes the missing-cards view (H11). |
| H9 | Keep (current value only). |
| H10 | Keep. Need. |
| H11 | Keep. Need. |
| H12 | Keep. |
| H13 | Keep condition, language, finish and purchase price. **Signed and altered are left out.** |
| H14 | Keep. Need. Default import mode is **add**, unless the user chooses replace. |
| H15 | Keep. Need. |
| H16 | Keep. |
| H17 | Later (P7). |
| H18 | Later, decided in section J. |
| H19 | Out of scope. Users scan with ManaBox and import the CSV. |
| H20 | **Dropped.** No proxy inventory for now. |

**Principle: the collection is managed in the collection, not in decks.**
- Decks are for deckbuilding. The collection page is the one place to add,
  edit, move and remove owned copies.
- A card that is in a deck **also shows up in the collection**, together with
  which deck(s) use it. The collection answers "where is this card used".
- A deck shows ownership from the user's own marks. Whether it also shows a
  read-only hint for unmarked cards is an open point below.

**Claims by user action, no automatic matching.**
- The user marks a deck card **"in deck"** when the physical card is in the
  paper deck. That mark is a user decision and is never set automatically. It
  claims one collection copy that matches the card's printing, finish and
  language, as today (`physical_status`).
- No copy is otherwise tied to a deck, and no move warning between decks is
  needed.
- **The site does not require a collection.** A user without a collection can
  build and manage decks fully. Collection features are optional.
- Known limit: one owned copy can be claimed by two decks. The collection view
  shows "owned N, used by M decks" and marks over-committed copies, as the
  current availability status does.

**Locations (H7).** Each collection entry has exactly **one location**, a free
text name chosen by the user (for example "Binder 3", "Red box", "Deck box
Atraxa"). The user decides how to organise the collection. Locations are
filterable and sortable. Renaming a location renames it for all entries that use
it. Unset means "no location".

**Performance (H4).** 25,000 entries is the design size. Filtering, sorting
and paging must run on the server with indexes, not in the browser as today. The
current page loads the full list into the page, which will not scale to this
size.

**Answers on the deck-side controls (2026-11-23)**
1. **The "in deck" / "proxy" / "unset" mark stays on the deck card** and stays a
   user decision. It is not replaced by automatic matching. The user sets "in
   deck" once the physical card is in the paper deck. The site must not force a
   collection and must not match a card without a user action.
2. **Language is part of the card's metadata** and stays on the deck card
   (`physical_language`), as does finish.
3. **Existing marks need no migration.** The existing mark model is unchanged.

This corrects the earlier proposal in this section, which wanted to replace the
"in deck" mark with automatic matching. That is not wanted.

**Decided on the open points (2026-11-23)**
1. **Availability hint stays.** An unmarked deck card shows a read-only hint
   whether a collection copy of it is available, meaning owned and not
   currently marked "in deck" in another deck. This is a central feature: the
   user wants to see whether a copy is free for a card that is not in the
   physical deck right now. The hint is **not** a mark and never changes the
   card's status. Only the user's "in deck" mark claims a copy.
2. **Several lines of one card in different printings** (C4): **each deck line
   is its own claim** and uses the copy that matches that line's printing,
   finish and language. Lines are never pooled, so the site never swaps a copy
   for another printing.
3. **Collection view:** confirmed. The collection shows "used by deck X" for
   copies marked "in deck", and shows which copies are free.

Consequence: the hint is derived data, not a stored mark. It has to be
computed efficiently for whole decks and for collections of about 25,000
entries (H4).

### I. Import, export and interop

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| I1 | Paste or upload a decklist (plain text, MTGO, Arena, Archidekt, Moxfield text formats) with preview and error report | M | P3 | Missing | M |
| I2 | Import a deck from an Archidekt or Moxfield link **once**, as a local copy | M | P3 | Have (but as a linked mirror) | S |
| I3 | Export a deck: text, Arena, MTGO, CSV, Archidekt, Moxfield, Cardmarket wants list | H | P3 | Missing | M |
| I4 | Export a whole folder as a zip | N | P6 | Missing | S |
| I5 | Backup and restore of all of a user's data (JSON) | H | P6 | Missing | M |
| I6 | Scryfall ids in all exports so printings survive the round trip | M | P3 | n/a | S |
| I7 | Optional sync from a linked source with diff preview (see B14) | H | P6 | Partial | M |

**Decisions for section I (2026-11-23)**

Recommendations and the proposed rules are accepted.

| ID | Decision |
|----|----------|
| I1 | Keep. Need. |
| I2 | Keep. Need. |
| I3 | Keep. Need. Exports **carry the user's marks** (in deck, proxy, finish, language) in every format that can hold them. Formats that cannot hold them export the card list only. |
| I4 | Later (P6). |
| I5 | Keep. Need. |
| I6 | Keep. Need. |
| I7 | Keep. **Becomes more important** (see the consequence below). |

**Rules (accepted)**
- Imports never overwrite a chosen printing. A source line without a printing
  uses the default rule (owned first). A line with a printing uses it as given.
- Every import shows a preview first. Nothing is saved until the user confirms.
  The preview lists recognised lines, unrecognised lines, additions and
  conflicts.
- Imports and reloads never touch games or history, and never change a version.
- Size and rate limits apply to pasted lists and uploads.

**Answers to the questions for I**

| # | Topic | Answer |
|---|-------|--------|
| 1 | Nightly reload | **Option A: stop the nightly reload for all decks.** Linked decks update only by a manual sync with a diff preview (I7). |
| 2 | Existing linked decks | They **stay linked** until the user detaches them (B15). |
| 3 | Import conflicts | A card already in the deck: ask once in the preview, with "add to the count" as the default. |
| 4 | Unknown cards | Import the rest, and list the errors in the preview so lines can be fixed before confirming. |
| 5 | Backup format | JSON per user, plus an optional zip with one text file per deck and a collection CSV, readable without the site. |
| 6 | Restore | **Merge by default**, with a warning. Replace is a separate, explicit choice. |
| 7 | Marks in exports | Export the marks where the format allows. |

**Consequences**
- Removing the nightly reload means linked decks no longer update on their
  own. `reload_all_decks` in `scripts/fetch_card_data.py` and its call in the
  nightly flow go away, or become a no-op. That script runs against the
  production database, so the change is handed to the user to apply.
- **The single-deck "reload from link" button replaces the cards** of a deck.
  Once a linked deck has local edits, that would destroy them. Until I7 (diff
  sync) exists, this button must be disabled for edited decks, or I7 must be
  built with P3. Proposal: **move I7 and B14 into P3**, since linked decks stay
  linked and need a safe update path as soon as editing exists. To be confirmed.
- The nightly step that re-applies marks by `card_id` (see `reload_deck` in
  `app/decks/routes.py`) is reused by the diff sync, so marks survive an
  applied sync.

### J. Sharing and social

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| J1 | Deck visibility: private, link only, public | H | P6 | Partial (the overview is link-reachable; no setting) | S |
| J2 | Public deck page without login | H | P6 | Partial | S |
| J3 | Share a read-only folder | N | P6 | Missing | S |
| J4 | Collaborators on a deck | L | P7 | Missing | L |
| J5 | Comments, likes, follows | L | P7 | Missing | L |
| J6 | Bookmarks of other users' decks | N | P6 | Missing | S |
| J7 | Clone another user's public deck | N | P6 | Missing | S |

**Decisions for section J (2026-11-23)**

**Hard rule: nothing on the site is accessible without login.** The site is
private. Nothing becomes public (reachable without an account) until the owner
states explicitly that this changes. "Public" in this plan therefore means
**visible to every logged-in user of the site**, never to anonymous visitors.

| ID | Decision |
|----|----------|
| J1 | Keep. Visibility levels for a deck: **private** (owner only) and **site-wide** (all logged-in users). There is no "link only" level, because a link grants nothing without a login. |
| J2 | **Dropped.** There is no page without login. |
| J3 | Keep. A shared folder shows **only the decks that are visible site-wide**. |
| J4 | **Later (P7), keep in mind.** The data model should not make collaborators hard to add. |
| J5 | **Comments only.** No likes and no follows. |
| J6 | **Dropped.** Not needed. |
| J7 | **Dropped.** Cloning another user's whole deck is not needed. Card packages and templates (B9) are a different feature and stay separate. |

**Answers to the questions for J**

| # | Topic | Answer |
|---|-------|--------|
| 1 | Default visibility of a new deck | **Site-wide** (visible to logged-in users), since the site is private. |
| 2 | Existing decks | **Site-wide.** |
| 3 | Logged-out viewers | Not applicable. Nothing is shown without login. |
| 4 | Private notes and stats | Carry over unchanged. Data hidden from non-owners today (private averages, private comments) stays hidden. |
| 5 | Folder sharing | Shows only decks that are visible site-wide. |
| 6 | Moderation | **None.** No hiding and no report button. |

**Finding: existing routes that contradict the hard rule.** In
`app/decks/routes.py` these deck routes have no `@login_required`:
- `/decks/overview/<deck_id>`: the code comment says it is "intentionally NOT
  @login_required" and "reachable by anyone who holds the deck link".
- `/decks/card/<card_id>`: card detail JSON for the popup.
- `/decks/<deck_id>/card/<card_id>/printings`: printing list JSON.

**Fixed on `main` (commit `ab82765`).** All three routes now carry
`@login_required`. An AST scan of every route in `app/` found no other route
without an auth decorator apart from the allowed ones (`auth.login`,
`auth.register`, `auth.logout`, `main.healthz`). The rule is written down in
`docs/architecture.md` and in the workspace rule `.kiro/steering/authentication.md`
(that folder is git-ignored, so only the `docs/architecture.md` copy is tracked).
This research branch does not contain the fix until it is merged or rebased
on `main`.

**Agreed (2026-11-23):** I7 (diff sync from a linked source) and B14 (link a
deck to an external source) move from P6 into **P3**, because linked decks stay
linked and need a safe update path as soon as editing exists.

**Comments (J5), decided (2026-11-23)**
1. **Where:** comments from other users go **on the deck only**, not on single
   cards and not on templates. The owner's own per-card notes (B12) are a
   separate private feature.
2. **Who may write:** any logged-in user on any deck visible to them.
3. **Edit and delete:** authors edit and delete their own comments, and deck
   owners can delete any comment on their deck.
4. **Notifications:** the deck owner is notified of new comments. The channel is
   not decided yet (see the open point below). Nothing like it exists on the
   site today.
5. **Format:** plain text for now. Markdown may follow later.

Open points for comments:
Decided on the open points:
- **Notification channel:** a **badge inside the site** (with a list behind
  it). No Discord message for now.
- **Deleted decks and users:** comments go with a deleted deck. A deleted
  user's comments stay, labelled "deleted user". (The answer was a plain "yes"
  to the question "stay with a label, or be removed"; this is the reading used.
  Correct it if removal was meant.)
- **Private decks:** a private deck has no comments from others, since only the
  owner can see it.
- **Rate limit:** yes, a limit per user and minute, as for other write
  endpoints.

**Registration (checked in the code on `main`, 2026-11-23).** Registration may
stay open. A new account is created with `active = False` (`app/auth/routes.py`
`register`) and the login route refuses inactive accounts ("Account ist nicht
aktiviert"), so a new user cannot enter until someone sets `active = true` in
the database. There is no activation screen in the site, so activation stays a
manual database step. New accounts get role `user` from the column default, and
the `ck_users_role` constraint limits roles to user, maintainer and admin.
Findings next to this rule, none changed yet:
1. **`active` is only checked at login.** The user loader
   (`load_user` in `app/models.py`) does not check it, and Flask-Login's
   `is_active` is always true for this model. Setting `active = false` in the
   database does not log out a session that is already open, including a
   "remember me" cookie, until it expires. Deactivating an account therefore
   does not take effect at once.
2. **The register route has no rate limit** (login has 10 per minute). Anyone can
   create many inactive account rows.
3. Duplicate username or email errors on the form reveal which usernames and
   emails exist. Low risk on a private site.

**Decision on these findings (2026-11-23):** findings 1 and 2 are **not
critical and are not being fixed**. Activation exists only to control who may
register, not to cut off access later. Nothing changes in the login or
registration code.

### K. Platform and quality

| ID | Feature | Pri | Phase | App | Size |
|----|---------|-----|-------|-----|------|
| K1 | Permissions: the owner edits, others view; maintainers as today | M | P3 | Partial | S |
| K2 | Audit trail for deck and collection writes | H | P3 | Partial (audit service exists) | S |
| K3 | Concurrency: two tabs editing the same deck do not lose changes | H | P3 | Missing | M |
| K4 | Performance: decks with 100+ cards and collections with 10,000+ entries stay fast | H | P2 to P4 | To verify | M |
| K5 | Mobile layout and touch alternatives for hover and drag and drop | H | P2 to P3 | Partial (to verify) | M |
| K6 | One UI language per screen (German or English, not mixed) | H | P2 | Mixed today | S |
| K7 | Tests for data-safety rules (printing never changes by itself, import never destroys local edits) | M | P1 and P3 | n/a | M |
| K8 | Migration path: existing linked decks become local decks without losing marks, categories or statuses | M | P3 | n/a | M |
| K9 | Rate limits and size limits on imports and bulk edits | H | P3 | Partial (CSV size limit) | S |
| K10 | Accessibility basics (keyboard, contrast, labels) | N | all | To verify | S |

**Decisions for section K (2026-11-23)**

Recommendations are accepted except where noted.

| ID | Decision |
|----|----------|
| K1 | Keep, with the **privacy rule** below. |
| K2 | Keep. Need. |
| K3 | Keep. Need. A **warning** ("this deck changed elsewhere, reload") when saving a stale view. Automatic merging comes later, together with collaborators (J4). |
| K4 | Keep. Need. A deck loads **all cards at once**. Collections page on the server (H4). |
| K5 | Keep. Need. |
| K6 | Keep. **The UI language is English.** German may be added later, so texts must be kept in a form that can be translated (see open points). **Delivered by S2:** every screen is English, all texts go through Flask-Babel (`docs/translation.md`), dates show as D.M.YYYY. |
| K7 | Keep. **Tests are wanted**, for the data-safety rules and for the new features. This replaces the usual "no tests unless asked" default for this work. |
| K8 | Keep. Need. |
| K9 | Keep. Need. |
| K10 | Keep. |

**Privacy rule (K1).** A **private** deck hides only its **card list** (cards,
boards, categories, tags, notes, prices of cards). Its **statistics stay
visible to everyone** (games, win rate, rating, color and commander data), as
for every deck today. This applies to **maintainers too**: a maintainer cannot
see the card list of a private deck. **Admins know everything** and can see
private card lists.

**Maintainer rights (K1).** Maintainers add statistics: games, players and
decks as today, and reactivating archived decks. They have **no other
moderation rights** and cannot change another user's deck or collection. Nothing
in the deck and collection work gives maintainers new rights.

**Other answers**

| # | Topic | Answer |
|---|-------|--------|
| 1 | Concurrent edits | Warning for now, merge later with collaboration. |
| 2 | Language | English now, German possibly later. |
| 3 | Maintainer rights | As above: statistics only, no moderation. |
| 4 | Admin rights | Admins see everything. |
| 5 | Loading decks | Load all cards at once. |
| 6 | Restore points | **The user decides where and when** a snapshot of a deck is made (B8). No automatic snapshot before imports or bulk edits is added. The edit history (B7) still records every change. |

**Consequences and open points**
1. **Private decks and comments.** The statistics page of a private deck stays
   visible to everyone. Should other users be able to comment on a private deck's
   page, or are comments allowed only when the deck is site-wide? Earlier text
   assumed a private deck has no comments, because only the owner could see it.
   That no longer holds.
2. **Private decks elsewhere.** Anywhere a deck's cards appear for other users
   must respect the privacy rule: the "which of my decks contain this card"
   list, the folder token summary (G7), a shared folder (J3), and the card
   popup. Only the owner (and admins) may see card-derived data of a private
   deck. Needs a decision on whether the **token summary of a folder** counts
   private decks of other users (it does not, since folders are personal).
3. **Existing English and German text.** Many current messages and labels are
   German ("Es gibt schon ein Deck mit diesem Namen.", "Archivieren",
   "Fehler beim Aktualisieren des Bildes") and the API formats dates as
   "D.M.YYYY". Should the **existing** screens be translated to English as well,
   or only new screens? And should the German date format stay on the stats
   pages? Without a decision, new screens are English and old ones stay as they
   are, which is the mixed state K6 wanted to remove.
4. **Translation readiness.** If German may return, user-visible texts should go
   through one translation mechanism (for example Flask-Babel) from the start,
   instead of strings in templates and routes. This costs more now and saves a
   rewrite later. Decide whether to build it in.
5. **Tests.** The plan needs a test list per phase. At minimum: printings never
   change without user action, imports never overwrite chosen printings, a deck
   with games cannot be deleted, a deck's commander and colors are locked after
   the first game, private card lists are hidden from non-owners and
   maintainers, every route requires login, folder delete moves contents up, and
   per-player deck name uniqueness.

**Decided on the open points above (2026-11-23)**
1. **Comments belong to the deckbuilder, not to statistics.** They live on the
   deck's card page. A private deck's card page is visible only to its owner and
   admins, so a private deck gets no comments from others. The statistics page
   has no comments.
2. **Existing screens are translated to English too**, not only new ones. This
   is a work item (see P2). Date format: see the open points in section 7.
3. **A translation mechanism is built in** (for example Flask-Babel), but
   **German is not shipped for now**. The mechanism exists so that German can
   be added later without rewriting the screens.
4. **Private-deck rule applies everywhere** a deck's cards appear for other
   users, as recorded above.

## 4. Final scope overview

State after going through sections A to K (2026-11-23). Items are named by
their catalogue ID.

### 4.1 In scope

| Area | Included |
|------|----------|
| Card data (A) | A1 printing attributes, A2 tokens with images, A3 produced mana and flags, A5 printing stability in updates, A6 sets, A7 double-faced cards, A8 rulings and oracle tags in the popup |
| Deck lifecycle (B) | B1 create decks, B2 formats (Commander first), B3 delete (hard, with guard) and archive, B4 clone, B5 primer (low), B6 versions chosen by the user with a card overview, B7 edit history and undo, B8 user-made snapshots, B9 templates shareable between users, B10 precons (very low), B11 cover image, B12 notes, B13 deck status, B14 linked source, B15 detach |
| Editing (C) | C1 add cards, C2 quantity, C3 boards with custom boards, C4 printing per line (same card twice allowed), C5 default printing "owned first", C6 categories, C7 tags (both kept for now), C8 bulk actions, C9 drag and drop, C10 land autofill, C11 text editor mode, C12 replace card, C13 pinned cards (lowest), C15 proxy marker, C16 shortcuts (later), C17 undo and redo, C18 illegal card flags, C20 Commander rules (warnings) |
| Views (D) | D1 group, D2 sort (two keys), D3 view modes, D4 table, D5 in-deck filter, D7 hover preview (long press on touch), D8 prices by finish, D9 views saved per deck, D10 compact list, D11 highlight |
| Analysis (E) | E1 tokens (collapsible, each once), E2 curve and distributions, E3 mana production, E4 legality, E5 estimated bracket with facts, E6 role counts, E7 price per board, E11 compare decks and versions, E13 game linked to deck version |
| Search (F) | F1 form, F2 require/ignore/exclude, F3 per card or per printing (owned first), F4 sort, F5 collection filters, F6 identity and format toggles, F7 presets (user and deck), F9 oracle tags, F10 decks containing the card |
| Organisation (G) | G1 folders, G2 rename and delete (move content up), G3 drag and drop, G4 sort and filter decks, G5 bulk select, G6 deck tags, G7 folder summary with tokens, G8 favorites, G9 breadcrumb |
| Collection (H) | H1 to H6 filters, sort, saved views, server side (25,000 entries), in-place edit, bulk edit; H7 one free-text location per entry; H9 current value; H10 acquire list and wishlist; H11 missing cards; H12 set completion; H13 condition, language, finish, price paid; H14 import (default add); H15 export; H16 duplicates |
| Import and export (I) | I1 paste or upload, I2 link import once, I3 export with marks, I5 backup (JSON and optional zip), I6 Scryfall ids, I7 diff sync for linked decks |
| Sharing (J) | J1 private or site-wide decks, J3 shared folder (site-wide decks only), J5 comments on the deck page with an in-site badge |
| Platform (K) | K1 permissions and privacy rule, K2 audit, K3 stale-edit warning, K4 speed, K5 mobile, K6 English with a translation mechanism, K7 tests, K8 migration, K9 limits, K10 accessibility |

### 4.2 Dropped

| ID | What | Why |
|----|------|-----|
| A4 (partly) | Price history, and any source beyond Cardmarket EUR and TCGplayer USD | Current-day prices are enough. USD is kept only for Value Vintage |
| C14 | Custom lists inside a deck | A custom board does the same |
| C19 | Custom cards | Not wanted |
| E12 | Per-card play statistics | Sample sizes too small in Commander |
| H8 (as first written) | Assigning copies to decks | The user's own "in deck" mark is the claim |
| H19 | Scanner | Use ManaBox and import the CSV |
| H20 | Proxy inventory | Not needed for now |
| J2 | Public pages without login | The site is private, nothing is public |
| J6 | Bookmarks of other users' decks | Not needed |
| J7 | Clone another user's deck | Not needed. Templates (B9) are a separate feature |
| J (moderation) | Hide or report buttons | Not needed |

### 4.3 Parked (wanted or possible later, not planned)

| ID | What |
|----|------|
| E8 | Playtester and goldfish simulator (wanted, comes after the core) |
| E9 | Combo detection (Commander Spellbook) |
| E10 | Recommendations (EDHREC) |
| J4 | Collaborators on a deck (keep the data model open for it) |
| H17 | Trade list and want list sharing |
| D6, F8 | Scryfall-style syntax boxes |
| D12, I4 | Print view, folder zip export |
| Other formats | Standard, Modern, Pauper and so on, after Commander |
| German UI | Mechanism is built, German text is not shipped (dates stay in the German format) |

### 4.4 Minimum to leave other sites

- Create a deck (B1), choose format and commander (B2, C20).
- Add, remove and change quantity of cards through search (C1, C2, F1 to F7).
- Boards: main, side, maybe, commander, companion and custom boards (C3),
  categories and tags (C6, C7).
- Choose a printing that stays (C4, C5, A5).
- Import a decklist from text or a link (I1, I2) and export it (I3).
- Sort, group and filter the deck (D1 to D5, D7).
- Legality check and price (E4, E7).
- Folders with rename and delete (G1 to G4).
- Edit history and undo (B7).
- Own the collection: filters, in-place edit, locations (H1 to H7, H14, H15).
- See availability and mark cards "in deck" (H8 as revised, H11).

## 5. Phased roadmap

Phases are ordered by dependency. Each phase ends with something usable.
Sizes are rough guesses. Every schema change runs on the local database first,
and production changes are handed over to the owner.

### P0: Decisions (mostly done)
- Decisions from A to K are recorded above. The remaining open points are in
  section 7.
- Already done on `main`: login required on all routes (commit `ab82765`).
- Outcome still needed: a short design note per phase and an agreed order.

### P1: Data foundation
A1, A2 (with token images), A3, A5, A6, A7.
Checks to run first: how the nightly update treats printings in use; how foreign
language copies map to English printings; whether digital-only printings are
already excluded.
Tests: card-data updates keep existing printings (K7).
Exit: every printing has the attributes needed for the filters, tokens and the
card to token link are queryable with images, and an update cannot change or
remove a printing that a deck or collection entry uses.

### P2: Make existing decks pleasant (read side) and translate
A8, D1 to D5, D7 to D11, E1, G2 to G9, K4, K5, K6.
Also in P2:
- **Deck pages by id** instead of by name (needed for per-player names).
- **Translation mechanism** and **English texts for existing screens**, including
  the German messages and labels listed under K.
- Folder delete rule (G2): move content up.
Exit: requirements R1, R2, R5, R6, R7 are met for current decks.

### P3: Native deck editing
Prerequisites in this phase, in order:
1. Per-player unique deck names (schema change, handed to the owner for
   production).
2. Participant snapshots for commander, partner, color identity and deck name,
   filled once for existing games.
3. Boards replace the `in_deck` flag, with a migration of existing cards.
4. Deck edit history (event log) and versions chosen by the user.

Formats: Commander first. Pauper, Value Vintage (needs the USD prices from A4 and
a community ban list) and Canadian Highlander (needs the points list from the
nightly update) follow once the Commander flow is stable.

Then: B1 to B4, B6 to B8, B11 to B15, C1 to C13, C15, C17, C18, C20, F1 to F7,
F10, I1 to I3, I6, I7, J1, K1 to K3, K7 to K9. The commander and format lock after
the first game, and the hard delete with warning for decks without games.
The nightly reload is removed and the single-deck reload becomes the diff sync.
Existing linked decks stay linked until detached.
Exit: a user can build, edit, export and restore a deck without leaving the
site. Requirements R3 and R8 are met.

### P4: Collection 2.0
H1 to H7, H9 to H16, G10 (as locations, not folders), availability hint on
deck cards, import default "add".
Exit: R4 is met at 25,000 entries. Free-text locations work, the collection shows
which deck uses a copy, and missing cards and the acquire list work.

### P5: Analysis and play integration
E2 to E7, E11, E13, F9, D6.
Exit: curve, mana, legality, bracket estimate, version comparison, and games
linked to the deck version that was played.

### P6: Sharing, backup, templates
B5, B9, D12, I4, I5, J3, J5 (comments and badge), H18 (the user decides who sees
their collection; logged-in users only).
Exit: backup and restore, shared templates, comments with an in-site badge.

### P7: Later
E8 (playtester), C13, C16, B10, H17, J4.

### Dependency summary

```
P0 decisions
 └─ P1 data foundation ─┬─ P2 read-side views, tokens, translation
                        ├─ P3 native editing (needs search filters from P1,
                        │    deck ids and boards from P2/P3 prerequisites)
                        │    └─ P4 collection 2.0
                        │         └─ P5 analysis + game integration
                        └─ P6 sharing/backup/templates (needs P3)
```

P2 and P3 can overlap once P1 is done. P4 can start in parallel with P3 for the
filter, edit and import parts (H1 to H6, H14, H15); the deck connection
(availability hint, missing cards) waits for P3 boards.

## 6. Data model implications (high level)

Not a schema. This lists what has to change so the plan holds together.

- **Card printing:** new columns from A1 to A3, including `price_eur_etched`.
  Index on `oracle_id` plus the first-print flag. Cards with no English printing are kept in their language.
- **Tokens:** token cards with front and back image, and a card to token
  relation. One token identity rule (open, see section 7) used for dedupe.
- **Deck:** `source` (local or linked), `source_url`, `format`, `visibility`
  (private or site-wide), `description`, `status`. Unique on
  (`player_id`, `name`) instead of globally.
- **Boards:** a `deck_board` table: name, kind (default or custom), hidden flag,
  counts toward deck, counts toward price. Board templates per user, and boards
  per deck. Default boards: mainboard, sideboard, maybeboard, companion, and a
  commander zone for Commander formats.
- **Deck component:** `board_id` instead of the `in_deck` flag, the printing, the
  finish and language, the marks (`physical_status`, unchanged), `sort_position`,
  `added_at`, `note`. The same card may appear on several lines with different
  printings. A card sits on exactly one board (to confirm).
- **Categories and tags:** per-deck category list with order, tags as a join
  table. Both kept.
- **History:** a `deck_event` log (add, remove, quantity, printing, board,
  category, tag) with enough data to undo; user-made `deck_snapshot` restore
  points; `deck_version` entries chosen by the user with the card overview and an
  optional comment; a "currently played" mark on one version.
- **Games:** participant rows get snapshot columns (commander, partner, color
  identity, deck name at game time) and an optional deck version id.
- **Collection entry:** one free-text `location`, `condition`, `purchase_price`,
  notes. No deck assignment column: the claim is the deck line's own "in deck"
  mark.
- **Saved views:** per user, per context (deck, collection, search), as JSON of
  filters and sort keys. Per-deck view settings are saved per deck.
- **User preferences:** default printing rule, fallback rule, price bands, default
  deck view, default search presets, board templates.
- **Comments:** `deck_comment` (deck, author, text, time) and `notification`
  (user, kind, comment, read time) for the in-site badge. Deleted users' comments
  stay labelled "deleted user".
- **Translation:** all user-visible text goes through one translation mechanism.
- **Prices:** Cardmarket EUR (normal, foil, etched) as today plus the new etched
  column, and TCGplayer USD (normal, foil, etched) for the Value Vintage budget.
- **Format rules:** a `format` rules table (deck size, copy limit, sideboard
  size, restricted handling, banned list source) and a `format_points` table for
  the Canadian Highlander points list, refreshed by the nightly update.
- **Not added:** price history, other price sources, custom cards, deck
  assignment of copies.
- Migrations follow the project's SQL migration approach (ADR-001). Every
  migration runs on the local database first.

## 7. Decisions

### 7.1 Decided

| Topic | Decision |
|-------|----------|
| Printing stability | A printing changes only by explicit user action or first import. Preferences apply to new cards only. A linked-source sync shows a diff and never overwrites silently. |
| Existing linked decks | They stay linked until detached. The nightly reload is removed. |
| Folder deletion | Move content up one level. Deleting the decks inside is a separate confirmed choice. Decks with games can only be archived. |
| Allocation | No assignment. The user's own "in deck" mark is the claim. Unmarked cards show a read-only availability hint. Each deck line is its own claim. |
| Search UI | Filter form with require/ignore/exclude. A syntax box comes later. |
| Formats | Commander first, other formats later at lower priority. |
| Language | English now, translation mechanism built in, German not shipped. Existing screens are translated. |
| Collaborators | Later, keep the model open. |
| Playtesting | Wanted, later. |
| Visibility | Private (card list hidden from everyone except owner and admins) or site-wide. Statistics are visible to all. Nothing is public. |
| Deck names | Unique per player. Game history shows the current name. |
| Deck lock | Commander, partner, color identity and format are fixed after the first game. Changing them means a new deck. |
| Renaming | Allowed at any time. |
| Registration | Open. New accounts need manual activation. No change to login. |
| Token identity | Two tokens are the same when **name, color, and power and toughness (if set) and abilities (if set)** are equal. Printing and art do not matter. |
| Etched prices | Etched printings use their **own price**. Scryfall provides `eur_etched`, so the card table gets a `price_eur_etched` column next to the existing normal and foil prices. Etched printings often have their own collector number, so they also appear as their own printing. |
| Date format | The **German format "D.M.YYYY" is used everywhere**, also in English screens. |
| Commander lock | Maintainers cannot edit commanders and that does not change. No exception flow for maintainers. An admin can still change data in the database. |
| Boards | A deck line sits on **exactly one board**. Categories and tags can show it in several places. |
| Collection visibility | **The user decides** whether others can see their collection. Default proposal: private. Visible means to logged-in users only. H18 is therefore in scope as a setting, not parked. |
| Next formats | After Commander: **Pauper, Value Vintage and Canadian Highlander**. See the open points for their rule sources. |
| Value Vintage prices | Value Vintage needs **other price sources**. The format caps deck and sideboard together at 30 US dollars, basic lands excluded, priced at **TCGplayer market price on the cheapest eligible English tournament-legal printing**. Scryfall provides this as `usd` (and `usd_foil`, `usd_etched`), so USD prices are added to the card data (A4, narrowed). Cardmarket EUR remains the displayed price. |
| Canadian Highlander points | The points list is **fetched with the nightly update** and stored, so the current point values are always used. |
| Board templates | A board added as a template to the user's profile exists in **every deck with the same values** (for example whether it counts toward price). They are profile-level boards. Deck-specific boards stay separate. |
| Template override | When a deck changes a value of a template board, that board becomes a **deck-specific board** and is no longer the template. |
| Canadian Highlander fetch failure | The **last stored list is kept**. |
| Collection visibility default | **Private** until the user changes it. |
| Card packages (B9) | A different feature from board templates: a shareable starter package of cards. **Metadata is decided while implementing**, not now. |

### 7.2 Still open

1. **Value Vintage rule details.** From the format's public rules (read on
   valuevintagemtg.com): at least 60 cards in the main deck, no maximum;
   optional sideboard of at most 15; at most four copies of a card across main
   deck and sideboard together; restricted cards at most one; the Vintage banned
   and restricted list plus community bans (for example Nadu, Winged Wisdom);
   non-snow basic lands and the budget excluded, snow basics and Wastes count.
   Open: where the community ban list comes from (it is not in Scryfall, so the
   site needs its own small list), and how "cheapest eligible printing" is
   computed: the lowest `usd` among English, tournament-legal printings of that
   card, excluding non-tournament runs such as Summer Magic and other oversized
   or novelty prints. Needs the printing attributes from A1.
2. **Canadian Highlander data source.** The points list is published at
   canadianhighlander.ca. Open: confirm it can be fetched in a machine-readable
   form (page or file) and what to do when the fetch fails (keep the last list).
   The nightly update lives in `scripts/fetch_card_data.py`, which writes to the
   production database, so the change is handed to the owner to run. Rules to
   encode: 100-card minimum, singleton, no sideboard, 10 points, extra points
   for larger decks, Vintage banned list.
3. **Pauper.** Scryfall provides a `pauper` legality, so no extra data is needed.
4. **Board templates, decided (2026-11-23).** A template board has the same
   values in every deck. A deck that **overrides** a value turns that board into
   a **deck-specific board**, which is no longer the template. When you change a
   template's values, **all decks that still use it follow**. When you delete a
   template, decks that hold cards on it **keep the board as a deck-specific
   board**, and decks where it is empty lose it.

Resolved on 2026-11-23, now part of 7.1:
- Canadian Highlander: if the nightly fetch fails, **the last list is kept**.
- Template override: **an overriding deck gets a deck-specific board**.
- Collection visibility: **private until the user changes it**.

## 8. Risks

- **Data loss on migration.** Existing collection marks, categories, versions and
  the `in_deck` flag must survive the move to boards. Needs a dry run on a copy
  of the local database and a restore path.
- **Card-data updates breaking printings.** A nightly Scryfall update can remove
  or change printings. A1 and A5 handle this in P1.
- **Scope.** The full list is a large product. P2 and P3 deliver most of the
  value. Do not start P5 to P7 before P3 is stable.
- **Privacy leaks.** Card lists of private decks can appear in the card popup, in
  "decks containing this card", in shared folders and in exports. Every place
  that shows deck cards needs the rule, and a test.
- **Search performance.** Printing-level search across about 100,000 printings with
  several filters needs indexes and server-side queries. The collection at
  25,000 entries needs the same.
- **Concurrency and undo.** Event-log based undo is easy to start and hard to
  retrofit. Add the log at the start of P3.
- **Removing the nightly reload.** The job lives in `scripts/fetch_card_data.py`,
  which runs against production. The change is handed to the owner.
- **Translating existing screens.** The German text is spread across templates,
  routes and forms, so it is easy to miss strings. Plan a search and a review.
- **Name-based URLs.** Moving deck pages to ids breaks old bookmarks and links.
  Plan a redirect for the old paths.

## UI direction (from the mockup review, 2026-11-23)

Three mockups were made and reviewed: A "Workbench", B "Table-first" and C "Deck
Hub". The files are kept in `docs/mockups/` (static HTML, open in a browser).
They are a **vibe check, not a specification**. Decisions about what fits are made
on the fly while building.

Direction given by the owner:
- **Image stack view is the default** view of a deck. It must be available
  whichever overall layout is used.
- **The navigation stays at the side** (the existing sidebar shell).
- Apart from that, the general look and feel of all three is liked: the dark and
  gold theme, dense but readable lists, a search panel with require/ignore/exclude
  filters, the version and snapshot timeline, the collapsible token section, and
  phone layouts with a long-press preview.
- No single mockup is preferred. Elements may be combined.

Rules that follow for every screen: English text, German date format, the
existing theme tokens in `app/static/css/theme.css`, and the app shell in
`app/templates/base.html`.

## 9. Sources

- EDHREC, [How to use Archidekt](https://edhrec.com/guides/how-to-use-archidekt-the-mtg-deckbuilding-site)
- [Moxfield primer (Gist)](https://gist.github.com/Jerakin/24be913c6106546136c45d1d028f9af9) and the
  [Moxfield feedback board](https://moxfield.nolt.io/315), including the
  threads on [bulk tags](https://moxfield.nolt.io/956),
  [sub-grouping](https://moxfield.nolt.io/2653),
  [custom lists within decks](https://moxfield.nolt.io/1834),
  [collection tracker rules](https://moxfield.nolt.io/2240) and
  [splitting copies across tags](https://moxfield.nolt.io/1453)
- [Moxfield Commander brackets](https://moxfield.com/commanderbrackets) (search snippet only; page needs JavaScript)
- ManaBox guides: [deck basics](https://manabox.app/guides/decks/getting-started/),
  [decks in the collection](https://manabox.app/guides/decks/collection-decks/),
  [collection FAQ](https://manabox.app/guides/collection/faq/)
- TappedOut help: [decks](https://tappedout.net/help-desk/decks/), plus the
  [inventory overhaul post](https://tappedout.net/mtg-forum/site-updates/inventory-overhaul-part-deux/)
- AetherHub: [deck builder docs](https://aetherhub.com/Docs/DeckBuilder)
- [Deckbox](https://deckbox.org/) and [Deckstats](https://deckstats.net/)
  (home page snippets only)

Content is paraphrased from these sources.
