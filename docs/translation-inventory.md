# Translation inventory (spec S2)

What changed when the interface became English, so wording can be reviewed. The
English texts were written from the German originals; corrections are text-only
edits (change the English id in the code or, later, the catalog entry).

`python scripts/i18n_scan.py` (German), `--bare` (template text outside `_()`),
`--js` (script text outside `t()`) and `--dates` list what is left. All four are
also guard tests in `tests/test_i18n_guard.py`.

## German texts that were replaced

| Where | German | English |
|-------|--------|---------|
| `decks/routes.py` | Du bist nicht berechtigt dieses Deck zu bearbeiten | You are not allowed to edit this deck. |
| `decks/routes.py` | Deck "…" wurde archiviert | Deck "%(name)s" was archived. |
| `decks/routes.py` | Karten für dieses Deck konnten nicht korrekt geladen werden. | Cards for this deck could not be loaded correctly. |
| `decks/routes.py` | Fehler beim Aktualisieren des Bildes | Could not update the image. |
| `decks/routes.py` | Commander-Bild aktualisiert! | Commander image updated. |
| `decks/routes.py` | Ein Fehler ist aufgetreten beim Laden der Spielhistorie. | An error occurred while loading the game history. |
| `decks`, `collection` routes | Nicht berechtigt. | Not allowed. |
| `decks/routes.py` | Deckname und Titel sind erforderlich. | Deck name and title are required. |
| `api/routes.py` | Ein Spieler mit diesem Namen existiert bereits. | A player with this name already exists. |
| `api/routes.py`, both forms | Es gibt schon ein Deck mit diesem Namen. | A deck with this name already exists. |
| `api/routes.py` | Der Commander existiert nicht in der Datenbank. | The commander does not exist in the database. |
| `api/routes.py` | Spieler existiert nicht. | Player does not exist. |
| `api/routes.py` | Color Identity existiert nicht. | Color identity does not exist. |
| `auth/routes.py` | Account ist nicht aktiviert | Account is not activated |
| `stats/forms.py` | Ein User mit diesem Namen existiert bereits. | A user with this name already exists. |
| `stats/forms.py` | Der Commander existiert nicht. | The commander does not exist. |
| `stats/forms.py` | Genug Mana / Genug Möglichkeiten / Deckplan umgesetzt | Enough Mana / Enough Options / Deck Plan Executed |
| `stats/forms.py` | Lockout/Loss ohne Antwort / Selbst erspielter Sieg | Lockout/Loss Without Answer / Self-Made Win |
| `stats/forms.py` | Geliehen von / Abschicken | Borrowed from / Submit |
| `decks/forms.py` | Deck ändern / Archivieren | Change Deck / Archive |
| `stats/routes.py` | Spieler oder Deck nicht gefunden: … Nichts wurde gespeichert. | Player or deck not found: %(error)s Nothing was saved. |
| `stats/routes.py` | Spieler oder Deck nicht gefunden. / Ein Fehler ist aufgetreten. | Player or deck not found. / An error occurred. |
| `profile.html` | Mitglied seit, Spiele, Siege, Nied., Gegner, Lieblingsfarbe | Member since, Games, Wins, Losses, Opponent, Favorite color |
| `profile.html` | Letzte Spiele, Sieg/Niederlage, Züge, Unbekanntes Deck | Recent games, Win/Loss, turn(s), Unknown deck |
| `profile.html` | Häufigster Finisher, Schnellster/Spätester Sieg, Ø Züge pro Sieg | Most common finisher, Fastest/Slowest win, Avg. turns per win |
| `profile.html` | Interaktion, Removal gespielt (Ø), Von Removal getargeted (Ø) | Interaction, Removal played (avg.), Targeted by removal (avg.) |
| `profile.html` | Farbnutzung, Ø Anzahl Farben, Deckübersicht ansehen | Color usage, Avg. number of colors, View deck overview |
| `profile.html` | Noch keine … (empty states) | No … yet |
| `profile.html` | „Sp." (games per seat) | „g." |
| `decks/show.html` | Bild ändern, Achievement löschen/hinzufügen, Neues Achievement | Change image, Delete/Add achievement, New achievement |
| `decks/show.html` | Titel, Beschreibung, Anzahl, Abbrechen, Speichern | Title, Description, Count, Cancel, Save |
| `decks/show.html` | Selbsterspielter Sieg, erreicht/offen | Self-made win, achieved/open |
| `decks/edit.html` | Version Update Erklärung and the three explanations | Version update explained and three English explanations |
| `decks/archive.html` | …'s Archiv, Archiv leer, Farbe, Reaktivieren | …'s archive, Archive is empty, Color, Reactivate |
| `decks/choose_image.html` | Wähle ein Bild für … | Choose an image for … |
| `cards/show.html` | Kartenmeta, Anzahl Decks, Spieler, Anzahl, Minimum Anzahl | Card metadata, Number of decks, Player, Count, Minimum count |
| `GameAdd.html`, `game_edit.html` | Sol Ring oder ähnliches in Turn 1-2 | Sol Ring or similar in turn 1-2 |
| `deckdetail.js` | Speichern/Löschen fehlgeschlagen, Fehler beim …, Achievement wirklich löschen?, Keine Achievements vorhanden. | Saving/Deleting failed., Error while …, Delete this achievement?, No achievements yet. |
| 5 places | Daten konnten nicht geladen werden. | Could not load data. |

## Dates

| Place | Before | After |
|-------|--------|-------|
| Profile "member since" | `%d.%m.%Y` (zero padded) | `date_de` |
| Profile recent games | ISO | `date_de` |
| Version history, audit log | `%Y-%m-%d %H:%M` | `datetime_de` |
| Deck page "updated" | `%b %d` (English month) | `format_date` |
| Deck page "last played", game history | ISO | `date_de` (service keeps ISO for sorting) |
| Deck page private comments | ISO | `date_display` (ISO `date` kept as sort key) |
| My Deck Stats cards and summary | ISO | `formatDate()` in `i18n.js` |

Kept as machine values (allow-listed with a reason in `tests/i18n_allowlist.txt`):
`deck_service` game history `datum`, `stats_service.last_played`, the `DateField` input format.

## Deliberately not translated

- Card data from Scryfall: names, type lines, card types used as group headings (Creature, Land, …), rules text.
- User data: deck names, categories, tags, comments, achievements.
- Brand-like terms used as-is in English UI: Elo, cEDH, Pod, Seat, Winrate.
- JSON and form field names (`titel`, `beschreibung`, `anzahl`, `datum`, `spieler` in URLs).
- Key names compared in scripts (`Enter`, `Escape`) and the `Accept` header.

## Not done from the task list

- Task 1.3 / 6.4 (byte-identical render snapshots before and after wrapping) was not done.
  Wrapping collapsed whitespace inside some multi-line texts, so the output is not byte-identical
  anyway; the rendered text is the same. The template-compile test, the full suite and the guard
  scans cover the change instead.
