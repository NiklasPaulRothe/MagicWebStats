# Deckbuilder: planned for later

Items that are not part of any current spec. They stay in the plan (`deckbuilder-product-plan.md`) and are picked up
when the owner decides. Moved here from the former S13 on 2026-11-23.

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
| H5, H6, H8, H12 | Set completion, locations, extras (S10a, S10b) and the wishlist and acquire lists (S10c) | **Built, parked** (owner decision, design pass: not needed for now). The switches `ENABLE_COLLECTION_EXTRAS` and `ENABLE_ACQUIRE` in `config.py` are off: `/collection/sets`, `/collection/locations`, `/collection/extras` and `/collection/acquire` (with its actions) answer 404, the row of tabs above the collection is gone, and the wishlist buttons in the card searches and the acquire links on the missing-cards page are hidden. Code, data and tests stay (the tests switch the feature on). The tags page stays. |
| C13 | Wishlist and trade list | The general wishlist (S10c) is live. The trade list part is parked with H17. |
| H17 | Trade list and want list sharing (S13 `trade-lists`) | **Built, parked until it is refined** (owner decision, design pass). Not part of the current patch: the switch `ENABLE_TRADING` in `config.py` is off, so the `/trade` pages answer 404 and the links (menu "Trading", the trade box on the collection edit page, "Trade lists" on the player page) are hidden. Everything else stays: migration 023 (`for_trade_count`, `offered`, `trade_visible`), `trade_service`, the templates, backup and restore, the tests (`tests/test_trade.py` switches it on). Local demo data: `scripts/dev/seed_trade_demo.py` (`--undo` removes it). To do when it is picked up: refine the pages and their design, then set `ENABLE_TRADING = True`. |

