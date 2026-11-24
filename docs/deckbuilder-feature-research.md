# Deckbuilder: Feature Research

Status: research only. Nothing in this document is implemented or scheduled.
Branch: `feature/deckbuilder-research` (created from `main`).
Date: 2026-11-23

> **Superseded in scope.** This document covers the stated must-have
> requirements (R1 to R8) and the first catalogue. The full plan for complete
> deck and collection management on this site (more sites reviewed, all
> features, phases, data model, decisions) is in
> [deckbuilder-product-plan.md](deckbuilder-product-plan.md). Direction
> decided: decks are edited on this site, not mirrored from Archidekt/Moxfield.

Purpose: list the features a full deckbuilder, deck manager and collection
manager offers, show which of them the app already has, and record the
requirements that must be covered. Which features get built, and in what order,
is decided later.

## 1. How this was researched

- **App state:** read from the code on `main` (routes, templates, models,
  services). Statements about the app are checked against code unless marked
  "to verify".
- **Competitor features:** two sources were read in full: the EDHREC guide to
  Archidekt and the community Moxfield primer. Search snippets from Archidekt's
  own site and the Moxfield feedback board were also used. The remaining
  competitor entries (Scryfall, ManaBox, Deckbox, MTGGoldfish, TappedOut,
  Deckstats, Cube Cobra, EDHREC) come from general knowledge and were **not
  re-checked online**. Treat their cells in section 3 as "believed", and
  re-check any single feature before relying on it.
- The reference sites are:
  - **Archidekt**: visual deckbuilder, folders, categories, playtester, collection.
  - **Moxfield**: fast text and visual builder, tags, bulk edit, primers, collection (beta).
  - **Scryfall**: card search and its query syntax, which Archidekt and Moxfield both reuse.
  - **ManaBox / Deckbox**: collection managers (scanner, binders, lists, trade, wishlist).
  - **EDHREC, Commander Spellbook**: recommendations and combo detection.
  - **MTGGoldfish, TappedOut, Deckstats**: pricing, stats and older builders.

Legend for section 3 columns: `A` Archidekt, `M` Moxfield, `S` Scryfall,
`C` collection managers (ManaBox/Deckbox), `E` EDHREC/Spellbook and similar.
`Y` = offered, `-` = not offered or not relevant, `?` = unsure.

Legend for the "App" column: **Have** = works today, **Partial** = exists but
limited (what is missing is stated), **Missing** = no code found.

## 2. What the app already does (baseline)

Verified from code on `main`.

**Deck management**
- Decks are loaded from an external Archidekt or Moxfield link
  (`app/third_party_data/deckbuilder.py`), nightly and on demand
  ("reload from link"). Cards are **not edited inside the app**. The deck list
  is a mirror of the source site.
- Per-card data kept per deck: count, `in_deck` (main vs maybeboard/sideboard),
  primary and secondary categories, physical status (`unset` / `in_deck` /
  `proxy`), finish, language (`deck_component`).
- **Folders with sub-folders** for the owner's decks ("My Decks"):
  `deck_folders` with `parent_id`. Create folder, move deck into folder, move
  folder under another folder (cycle-protected), drag and drop of decks onto
  folders, a ⋮ menu for moving. No route found for **renaming or deleting** a
  folder, and no sorting, search or filter on the My Decks page (to verify in
  the UI).
- Deck tags (free text), version history (rework/patch/change with comment),
  archive and reactivate, achievements, commander image choice.

**Deck view** (`decks/overview.html`)
- Image stacks grouped **by type**, **by category**, or **by collection
  status**. The grouping toggle is client-side.
- Card popup with oracle text and an "in your decks" list.
- **Printing picker per deck card**, stored as the component's `card_id`.
  Printings are therefore stable unless the deck is reloaded from its source
  (to verify: reload snapshots collection marks by `card_id`, but it is not
  confirmed that a manually chosen printing survives a reload).
- Owner can mark a card as in-deck / proxy / unset and edit finish and
  language; the card is matched against the collection.

**Collection** (`app/collection`, `collection_service.py`)
- CSV import (standard format and ManaBox), replace or add mode.
- Add a single card (name autocomplete, printing, count, finish, language),
  remove an entry.
- Gallery with **one** sort key at a time (name, price, availability and a few
  more), name search (from 3 characters), client-side paging (50/100/150),
  total card count and total value (Cardmarket EUR, non-foil and foil).
- Per entry status: in a deck / spare available / no copy available.
- Read-only printing slider on the card popup.

**Card database** (`cards` and child tables)
- Per printing: name, mana cost, cmc, type line, oracle text, layout, set,
  rarity, release date, EUR prices (normal and foil), faces with images, colors,
  color identity, keywords, legalities, oracle tags, rulings.
- Name autocomplete endpoint (`/api/cards/autocomplete`).

**Not in the card data today** (matters for several features below)
- Collector number, promo flag, border color, frame, full art, security stamp,
  `finishes`/`games` (paper/MTGO/Arena), `produced_mana`, `all_parts`
  (the link from a card to the tokens it makes), EDHREC rank, game-changer flag.
- **Correction (2026-11-23):** this document first said tokens are not stored.
  That was wrong. The local database holds token rows (layout `token`, 2,911)
  and emblems (140) in the `cards` table. What is missing is the link from a card
  to the tokens it creates (`all_parts`).

## 3. Feature catalogue

Priority column uses: **MUST** (stated requirement), **HIGH** (every
comparable site has it and it gates daily use), **MED**, **LOW**.
The "Req" column points at the requirement list in section 4.

### 3.1 Deck organisation (folders, lists, decks)

| ID | Feature | A | M | C | App | Priority | Req |
|----|---------|---|---|---|-----|----------|-----|
| D1 | Folders for decks | Y | Y | - | Have (create, move) | MUST | R1 |
| D2 | Sub-folders (nested) | Y | ? | - | Have (move); rename/delete missing | MUST | R1 |
| D3 | Rename and delete folder (decks return to parent, not deleted) | Y | Y | - | Missing | MUST | R1 |
| D4 | Drag and drop decks into folders and between folders | Y | Y | - | Have (deck → folder); folder → folder only via menu | HIGH | R7 |
| D5 | Sort and filter the deck list (name, updated, colors, format, tag, price) | Y | Y | - | Missing | HIGH | R2 |
| D6 | Breadcrumb path and "up" navigation | Y | - | - | Have ("up" card) | MED | R1 |
| D7 | Bulk actions on decks (move many, delete many) | ? | Y | - | Missing | MED | R1 |
| D8 | Clone deck | Y | Y | - | Missing | MED | |
| D9 | Deck privacy (private, unlisted, public) | Y | Y | - | Partial (overview link is public; no setting) | MED | |
| D10 | Folder-level stats (deck count, total price, aggregated tokens) | - | - | - | Missing | MED | R6 |
| D11 | Deck tags and filter by tag | Y | Y | - | Partial (tags exist; no filter on My Decks) | MED | |
| D12 | Deck history and restore a past state | Y | ? | - | Partial (version history is a log only, no card-level snapshots) | LOW | |
| D13 | Compare two decks | Y | Y | - | Missing | LOW | |
| D14 | Collaborators on a deck | Y | ? | - | Missing | LOW | |

### 3.2 Deck editing

| ID | Feature | A | M | C | App | Priority | Req |
|----|---------|---|---|---|-----|----------|-----|
| E1 | Add and remove cards inside the app (search, quick add) | Y | Y | - | Missing (decks are imported) | HIGH | |
| E2 | Change quantity (+/-) | Y | Y | - | Missing | HIGH | |
| E3 | Choose printing per card, and keep it | Y | Y | Y | Have (picker); stability after reload to verify | MUST | R8 |
| E4 | Default printing preference (oldest, newest, cheapest, owned first) used **only when adding**, never on existing cards | Y | Y | - | Missing | HIGH | R8 |
| E5 | Categories / tags per card, drag a card into a category | Y | Y | - | Partial (stored, read-only) | HIGH | R2 |
| E6 | Multi-select, bulk move, bulk tag | ? | Y (requested, partly there) | - | Missing | MED | |
| E7 | Mainboard, sideboard, maybeboard (considering), commander zone | Y | Y | - | Partial (`in_deck` flag only) | HIGH | |
| E8 | Text import and export (Archidekt, Moxfield, MTGO, Arena, plain list) | Y | Y | Y | Missing (only link import) | HIGH | |
| E9 | Bulk edit as text, with set, collector number, foil, tags | Y | Y | - | Missing | MED | |
| E10 | Pin cards / scratchpad of candidate cards | Y | - | - | Missing | LOW | |
| E11 | Undo / redo | ? | ? | - | Missing | LOW | |
| E12 | Per-card notes | Y | Y | - | Missing | LOW | |
| E13 | Custom cards | Y | - | - | Missing | LOW | |
| E14 | Card packages (reusable card groups, e.g. a mana base) | Y | - | - | Missing | LOW | |
| E15 | Keyboard shortcuts | Y | Y | - | Missing | LOW | |

### 3.3 Viewing, sorting, grouping, filtering a deck

| ID | Feature | A | M | C | App | Priority | Req |
|----|---------|---|---|---|-----|----------|-----|
| V1 | Group by type | Y | Y | - | Have | MUST | R2 |
| V2 | Group by category / tag | Y | Y | - | Have | MUST | R2 |
| V3 | Group by color, color identity, mana value, rarity, set, owned/not owned, price band, custom | Y | Y | - | Partial (only type, category, collection) | MUST | R2 |
| V4 | Sort inside a group by name, mana value, price, color, type, rarity, set, collector number; ascending/descending | Y (17 options) | Y | - | Missing | MUST | R2 |
| V5 | Several sort keys at once (primary, secondary, tertiary) | ? | Y (table) | - | Missing | HIGH | R2 |
| V6 | View modes: stacks, grid, table, text | Y | Y | - | Partial (stacks only) | HIGH | |
| V7 | Table view with sortable columns (name, cost, type, price, set, owned) | Y | Y | - | Missing | HIGH | R2 |
| V8 | Price source switch and deck total (Cardmarket, TCGplayer, Card Kingdom) | Y (two sources) | Y | Y | Partial (CM EUR only; no deck total seen) | HIGH | |
| V9 | In-deck filter by name, type, color, text, collection status | Y (local + Scryfall syntax) | Y | - | Missing | HIGH | |
| V10 | Hover preview of the **selected printing** (not just the default art) | Y | Y | - | Missing | MUST | R5 |
| V11 | Compact list view without images (low data use) | Y (text) | Y | - | Missing | MED | R5 |
| V12 | Per-user view settings that do not affect other viewers | Y | Y | - | Missing | LOW | |

### 3.4 Card search while building

| ID | Feature | A | M | S | App | Priority | Req |
|----|---------|---|---|---|-----|----------|-----|
| S1 | Name search with autocomplete | Y | Y | Y | Have (`/api/cards/autocomplete`) | HIGH | |
| S2 | Filter by type, color, color identity, mana value, rarity, set, text | Y | Y | Y | Missing | HIGH | R3 |
| S3 | Include and exclude toggles per filter (tri-state: require / ignore / exclude) | Y (via syntax) | Y (via syntax) | Y | Missing | MUST | R3 |
| S4 | "Only original printings" (`is:firstprint`) | Y | Y | Y | Missing | MUST | R3 |
| S5 | "Exclude Universes Beyond" (`-is:ub` style) | Y | Y | Y | Missing | MUST | R3 |
| S6 | Exclude promos, funny/un-sets, digital-only, oversized, tokens | Y | Y | Y | Missing | MUST | R3 |
| S7 | Printing filters: frame, border, finish, full art, language, set type | Y | Y | Y | Missing | HIGH | R3 |
| S8 | Legal in the deck's format; within the commander's color identity | Y | Y | Y | Partial (legalities and color identity stored; no search UI) | HIGH | R3 |
| S9 | Scryfall-style query syntax box | Y | Y | Y | Missing | MED | R3 |
| S10 | Search only my collection / only cards I do not own | Y | Y | - | Missing | HIGH | R3 |
| S11 | Sort results (price, mana value, name, popularity, release date) | Y | Y | Y | Missing | HIGH | R3 |
| S12 | Saved searches / filter presets (e.g. "no UB, first prints only") | ? | ? | - | Missing | HIGH | R3 |
| S13 | Search by oracle tag (function tags like "ramp", "removal") | - | Y | Y | Partial (`oracle_tags` stored, no UI) | MED | |
| S14 | Recommendations for the commander (EDHREC) | Y | - | - | Missing | LOW | |
| S15 | Combo detection (Commander Spellbook) | Y | - | - | Missing | LOW | |

### 3.5 Collection management

| ID | Feature | A | M | C | App | Priority | Req |
|----|---------|---|---|---|-----|----------|-----|
| C1 | CSV import (own format, ManaBox, Archidekt, Moxfield, Deckbox) | Y | Y | Y | Partial (standard + ManaBox) | HIGH | |
| C2 | CSV export with selectable columns | Y | Y | Y | Missing | HIGH | |
| C3 | Add and remove single cards, edit count/finish/language/condition | Y | Y | Y | Partial (add, remove; no in-place edit of an entry) | HIGH | |
| C4 | Sort by one key | Y | Y | Y | Have | HIGH | R4 |
| C5 | **Combine** filters and sort keys (e.g. uncommon + white + sorcery, price descending) | Y | Y | Y | Missing (one sort key, name search only) | MUST | R4 |
| C6 | Filter by rarity, color, type, set, price range, finish, language, condition | Y | Y | Y | Missing | MUST | R4 |
| C7 | Multi-level sort (primary + secondary) | ? | Y | Y | Missing | MUST | R4 |
| C8 | Saved views / filter presets | ? | ? | Y | Missing | MED | R4 |
| C9 | Collection value, and value history | Y | Y | Y | Partial (current total; no history) | MED | |
| C10 | Show which deck(s) use each owned copy | Y | Y | Y | Partial (status label; deck list in card popup) | HIGH | |
| C11 | Missing cards for a deck (own vs need), with cost | Y | Y | Y | Partial (collection board per deck) | HIGH | |
| C12 | Binders / lists / tags inside the collection | ? | - | Y | Missing | MED | |
| C13 | Wishlist and trade list | - | - | Y | Missing | LOW | |
| C14 | Server-side paging for large collections | - | - | - | Missing (client-side paging of the whole list) | MED | R4 |
| C15 | Public / shareable collection link | Y | ? | Y | Missing | LOW | |
| C16 | Card condition, language, signed/altered flags | Y | Y | Y | Partial (condition, language, finish) | MED | |
| C17 | Scanner (mobile) | - | - | Y (ManaBox) | Missing | out of scope | |

### 3.6 Tokens and card relations

| ID | Feature | A | M | C | App | Priority | Req |
|----|---------|---|---|---|-----|----------|-----|
| T1 | List tokens produced by the cards in a deck | ? | Y (token list in deck export/print) | - | Missing | MUST | R6 |
| T2 | Same, deduplicated (each distinct token once, optional count of source cards) | - | - | - | Missing | MUST | R6 |
| T3 | Token info on folder level (all decks in folder, each token listed once) | - | - | - | Missing | MUST (premium) | R6 |
| T4 | Show which card creates which token | - | ? | - | Missing | HIGH | R6 |
| T5 | Token image on hover | - | ? | - | Missing | MED | R6 |
| T6 | Emblems, counters and other helper cards (Monarch, Initiative, Dungeon, Day/Night) | - | ? | - | Missing | LOW | R6 |
| T7 | Printable token list for a pod night | - | - | - | Missing | LOW | R6 |

Token data comes from Scryfall's `all_parts` field (components with
`component: token`). (Corrected: tokens are already imported as card rows, but the link is not stored, so this
needs a data change before any token feature works.

### 3.7 Analysis and statistics

| ID | Feature | A | M | C | App | Priority |
|----|---------|---|---|---|-----|----------|
| X1 | Mana curve, color distribution, type counts | Y | Y | - | Missing | HIGH |
| X2 | Mana production / color source counts (needs `produced_mana`) | Y | Y | - | Missing | MED |
| X3 | Format legality check with an error list | Y | Y | - | Missing | HIGH |
| X4 | Commander bracket / game changer count | Y | Y | - | Missing | MED |
| X5 | Deck price total and per-card price | Y | Y | - | Partial | HIGH |
| X6 | Goldfish / sample hand / playtester | Y | Y | - | Missing | LOW |
| X7 | Game results per deck | - | - | - | **Have** (the app's core feature; no other site has it) | n/a |

### 3.8 Interaction and presentation

| ID | Feature | A | M | C | App | Priority | Req |
|----|---------|---|---|---|-----|----------|-----|
| I1 | Drag and drop for cards, decks, folders | Y | Y | - | Partial (deck → folder only) | HIGH | R7 |
| I2 | Hover preview, with selected printing | Y | Y | Y | Missing | MUST | R5 |
| I3 | Card popup with details, rulings, printings | Y | Y | Y | Have (details, printing picker) | HIGH | |
| I4 | Keyboard navigation | Y | Y | - | Missing | LOW | |
| I5 | Mobile-friendly layout | Y | Y | Y | Partial (to verify) | MED | |
| I6 | Responsive image sizes / lazy loading for big lists | Y | Y | Y | Partial (to verify) | MED | |

## 4. Requirements checklist

The requirements as stated, with a reference to the catalogue and a first
read on the gap.

| Req | Requirement (original wording in German in quotes) | Catalogue IDs | Gap today |
|-----|------------|---------------|-----------|
| R1 | "Ordner, besser auch Unterordner": folders and sub-folders for decks | D1, D2, D3, D6, D7 | Create, nest and move work. Rename, delete and bulk actions are missing. |
| R2 | "Karten in einem Deck nach verschiedenen Kriterien sortieren": sort and group deck cards by type, category, price, color and so on | V1 to V5, V7, E5 | Only group by type, category, collection. No sort keys, no table view. |
| R3 | "Beim Suchen bestimmte Dinge ausschließen oder forcieren" (nur ursprüngliche Printings, kein UB): include/exclude filters in card search | S2 to S12 | No card search with filters exists beyond name autocomplete. Needs new printing attributes in the card data (see section 5). |
| R4 | "Sortierbarkeit der Sammlung mit mehreren Kriterien" (nur Uncommons, weiß, Sorcery, absteigend nach Preis): combined filter and sort on the collection | C5 to C8, C14 | One sort key and a name search. Rarity, color and type are not filterable. |
| R5 | "Bilder bei Hover": show the card image on hover, using the printing selected in the deck | V10, V11, I2 | No hover preview. The selected printing is known per component, so the data is there. |
| R6 | "Info, welche Tokens die Karten in einem Deck produzieren", plus on folder level, each token once | T1 to T7, D10 | Not possible yet: no token data, no `all_parts`. |
| R7 | "Drag & Drop ist nice" | D4, I1 | Decks onto folders work. Cards and folders by drag and drop do not. |
| R8 | "Versionen von Karten dürfen sich nicht random ändern": printings never change on their own | E3, E4 | The chosen printing is stored per deck card. Needs a rule and a check that a reload, a nightly import or a bulk card-data update never rewrites it. |

## 5. Data and technical gaps

These decide how much of section 3 is cheap and how much needs new data.

1. **Printing attributes missing from `cards`.** Needed for R3: collector
   number, promo flag/types, border color, frame, full art, security stamp,
   `finishes`, `games`, set type, `lang`, "is Universes Beyond", "is first
   printing". Scryfall provides all of them in its bulk data. "First printing"
   can also be derived by comparing `released_at` across the same `oracle_id`,
   but the Scryfall flags are more reliable (reprints, reserved list, and
   reissues in odd sets).
2. **Tokens.** Needed for R6: store the `all_parts` relation
   card → token (the token cards themselves are already imported). Folder-level
   aggregation (T3) is then a query over the folder's decks, deduplicated by
   token identity. Decide what "same token" means (name + type + P/T + colors +
   abilities, i.e. Scryfall's oracle id for tokens) before building it.
3. **Card editing inside the app (E1, E2).** Today decks are mirrors of
   Archidekt/Moxfield links and are overwritten by a reload. Any editing
   feature needs a decision: stay a read-only mirror, or become the source of
   truth. If both exist, a reload must not destroy local edits. This also
   drives R8.
4. **Printing stability (R8).** Archidekt's problem (printings changing by
   themselves, e.g. when a default-printing preference or a card update is
   applied to existing cards) must be ruled out by design:
   - a printing is only ever set by an explicit user action or by the initial
     import;
   - preference settings apply to newly added cards only;
   - a reload that finds a different printing in the source should not silently
     replace a printing the user chose here (open question below);
   - card-data updates must keep printing ids that still exist.
5. **Collection filtering (R4).** Filtering on rarity, color and type needs
   joins from collection entries to `cards`. At collection sizes of a few
   thousand rows, client-side filtering works. Server-side filtering is the
   safer base for combined criteria, saved views and paging.
6. **Prices.** Only Cardmarket EUR for the current day is stored. Price
   history, a second source and price bands for grouping need new storage.
7. **Folders.** Rename and delete are missing, along with a decision on
   what happens to decks and sub-folders on delete (current model: decks go
   to the top level, sub-folders are deleted by cascade, which loses the
   structure).
8. **Hover images (R5).** Front-face image URLs exist per printing. Only
   front-end work and a choice of image size is needed. Double-faced cards
   need a face flip or a second image.

## 6. Pain points seen on other sites, to avoid

- Printings change without the user asking (Archidekt, stated requirement).
- Moxfield: a card's language cannot be changed after adding (remove and
  re-add), and bulk operations on cards are limited (user requests for
  multi-select tagging and bulk move exist on its feedback board).
- Filters that apply only to the search view and not to the deck view, or the
  reverse.
- Collection and deck lists that sort differently for the same key
  (reported on Moxfield's issue tracker).

## 7. Open questions

1. Should the app stay a read-only mirror of Archidekt/Moxfield decks, or
   should decks become editable here? This is the largest scope decision.
2. Should the chosen printing win over the source on reload (R8)?
3. For tokens at folder level: show each token once, or once with the list of
   cards that make it? (Requirement says once; a "made by" tooltip may still
   help.)
4. Which folders matter: only decks, or also collection binders/lists?
5. Search: build a form with tri-state toggles (require / ignore / exclude),
   a Scryfall-syntax box, or both? Saved presets for the "usual" exclusions
   (no UB, first printings only)?
6. Is a hover preview enough on mobile, or does it need a tap equivalent?
7. Languages: UI text is currently a mix of German and English; settle this
   before new screens are added.

## 8. Sources

- EDHREC, [How to use Archidekt](https://edhrec.com/guides/how-to-use-archidekt-the-mtg-deckbuilding-site):
  view, group, sort and filter options, pin cards, collection import and export,
  folders on deck creation, collaborators, playtester, card packages.
- Moxfield primer on GitHub Gist, [A primer of Moxfield](https://gist.github.com/Jerakin/24be913c6106546136c45d1d028f9af9):
  Scryfall syntax search, bulk edit format, tags (global and local), collection
  match markers.
- Moxfield feedback board, [bulk move and tags](https://moxfield.nolt.io/315),
  [bulk tags](https://moxfield.nolt.io/956): requests and partial solutions
  for multi-select.
- [Scryfall syntax](https://scryfall.com/docs/syntax): the query language used
  as the model for the search requirements (`is:firstprint`, `-is:ub` style
  filters). The page was not re-read for this document; exact keywords must be
  checked before implementation.

Content in this document is paraphrased from the sources above.
