# Deckbuilder: planned for later

Two lists. The first holds features that were **built and then moved out of the current patch**: they are switched
off or hidden, but their code, data and tests stay, so they can come back quickly. The second holds items that are
not part of any spec yet. Both stay in the plan (`deckbuilder-product-plan.md`, IDs in the first column) and are
picked up when the owner decides.

**Keep this file up to date:** whenever a feature is moved out, add a row to the first list in the same commit.

## 1. Built, moved out of the current patch

How to bring one back: set its switch in `config.py` to `True` (or restore the link named in the row), then check
the pages and their design. The tests of a parked feature switch it on themselves, so they keep running.

| ID | Feature | Moved out | Switch / where | What is hidden or off | What stays |
|----|---------|-----------|----------------|-----------------------|------------|
| H17, C13 (trade part) | Trade lists: copies offered for trade, offered want list, visibility switch, trade matches, "put extras on the trade list" (S13 `trade-lists`) | 2026-12, design pass: "not part of the current patch, refine later" | `ENABLE_TRADING = False` | Every `/trade` page answers 404 (`before_request` in `app/trade/routes.py`). Hidden: menu entry "Trading", the trade box on the collection edit page, "Trade lists" on the player page. | Migration 023 (`for_trade_count`, `offered`, `trade_visible`), `trade_service`, templates, backup and restore, `tests/test_trade.py`. Local demo data: `scripts/dev/seed_trade_demo.py` (`--undo`). To do: refine the pages and their design. |
| H10 | Wishlist and acquire list per deck, mark as bought, move into the collection, Cardmarket and CSV export of a list (S10c) | 2026-12, design pass: no trading for now | `ENABLE_ACQUIRE = False` | `/collection/acquire` with all its actions (add, item, selected, export) and `/decks/<id>/missing/add` answer 404 (`_PARKED` in `app/collection/routes.py`, check in `deck_missing_add`). Hidden: "Add to wishlist" in the card search of the deck page and of the card edit page; the acquire-list link and "Add all missing cards to the acquire list" on the missing-cards page. | `acquire_items` (migration 017), `deck_availability_service`, `collection/acquire.html`, tests in `tests/test_deck_availability.py`. The missing-cards page of a deck (H11) and its Cardmarket/CSV export stay **live**. |
| H12 | Set completion (own x of y per set, by rarity) (S10a) | 2026-12, design pass: not needed | `ENABLE_COLLECTION_EXTRAS = False` | `/collection/sets` answers 404; the tab above the collection is gone. | `set_completion` in `collection_browse_service`, `collection/sets.html`, tests in `tests/test_collection_browse.py`. |
| H7 | Locations: free-text location per entry, the locations page with rename and merge (S10b) | 2026-12, design pass: not needed | `ENABLE_COLLECTION_EXTRAS = False` | `/collection/locations` and its rename answer 404; the tab is gone; **the location filter in the filter rail is removed** (template `collection/_browse.html`), and the location field on the entry edit page is hidden (an edit without it keeps the entry's location). | The `location` column (migration 016) and its value on every entry, the "set location" bulk action, the Location column of the table view, the `location` filter of the service (still accepted in an address), `list_locations` / `rename_location`, `collection/locations.html`, tests in `tests/test_collection_edit.py`. To bring the filter back: the old select is in git history before commit `35ebee8`. |
| H16 | Extras ("trade bait"): cards of which the owner has more copies than the active decks use (S10b) | 2026-12, design pass: not needed | `ENABLE_COLLECTION_EXTRAS = False` | `/collection/extras` answers 404; the tab is gone. | `extras` in `collection_edit_service`, `collection/extras.html`, tests in `tests/test_collection_edit.py`. |
| (S10b) | The tags page (rename, merge, delete a tag) | 2026-12, design pass: "use the filters to search for tags" | No switch: only the link is gone | The "Tags" tab above the collection is gone; tags are filtered in the rail ("Tags" section). | `/collection/tags` still works when called directly, with all its actions; tags are still set on the entry edit page and with the bulk actions. Local demo tags: `scripts/dev/seed_tag_demo.py` (`--undo`). |
| H1 (part) | "One row per card" checkbox of the collection (one row per card with all its printings added up) | 2026-12, design pass: "doesn't do anything useful" | No switch: only the checkbox is gone | The checkbox above the cards. | Grouping itself: `?group=1` and saved views that use it still work and stay on while filtering (hidden field). |
| J5 | Deck comments with replies and the comments badge (S12b) | 2026-12, design pass: hidden for now | `SHOW_COMMENTS = False` | The comments box on the deck page and the menu entry "Comments". | Migration 021 (`deck_comments`, `users.comments_seen_at`), the routes, the service, the templates and their tests. The primer (B5) stays **live**. |
| F1 to F7 (page) | The standalone card search page `/cards/search` and its menu entry "Card searcher" (S7) | 2026-12, design pass: the search lives in the deck | **Removed** (not switched) | The page and the menu entry. | The search itself is live in the cards tab of a deck (search panel, "View all" gallery) and on the card edit page; the search presets and their routes, `card_search_service`, `cards/_search.html`. Bringing the page back means writing its route and template again. |

## 2. Not built yet

Moved here from the former S13 on 2026-11-23.

| ID | Item | Notes |
|----|------|-------|
| E8 | Goldfish and opening-hand simulator, draw probabilities | Wanted, comes after the core. |
| C16 | Keyboard shortcuts | Keep, later. |
| B10 | Precon library and "copy precon" | Very low priority. |
| J4 | Collaborators on a deck | Keep the data model open: decks have an owner and a visibility field; a collaborator table can be added later. |
| D12 | Print view of a deck | Moved from S12c earlier. |
| E9, E10 | Combo detection (Commander Spellbook), recommendations (EDHREC) | Parked ideas in the plan. |
| D6, F8 | Scryfall-style syntax boxes | Plan says later. |
| I4 | Folder zip export | Plan says later. |
| (go-live) | Format and colour-identity lock; one-click commander board fix | Collected during S11 and S12. |
