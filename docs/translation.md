# Translation

The interface is English. Texts go through Flask-Babel so another language can be
added later with data only (spec S2, `.kiro/specs/english-and-translation/`).

## Writing texts

| Where | How |
|-------|-----|
| Template text and attributes | `{{ _('Text') }}` |
| Template text with a count | `{{ ngettext('%(n)s turn', '%(n)s turns', t, n=t) }}` |
| Flash and JSON messages in a route | `from app.i18n import _` then `flash(_('Not allowed.'))` |
| Form labels and validators (module or class level) | `from app.i18n import _l` then `_l('Save')` |
| Text for a script | add the id to `JS_MESSAGES` in `app/i18n.py` (wrap it in `N_()`), use `t('id')` in JavaScript |

Rules:
- The English sentence is the message id. Do not use symbolic ids.
- Values go in as named placeholders: `_('Deck "%(name)s" was archived', name=deck.name)`.
  Never use an f-string or concatenation inside `_()`.
- Counts use `ngettext`.
- No HTML inside a message. Split the sentence around the markup with placeholders.
- Do not translate card data from Scryfall, or text the user typed.
- Do not rename JSON field names, form field names, URLs or endpoints.

## Dates

Dates are shown as `D.M.YYYY` and date-times as `D.M.YYYY HH:MM`, in every language.
Use the filters `{{ value|date_de }}` and `{{ value|datetime_de }}`, or
`app.formatting.format_date` / `format_datetime` in Python. Machine values (sorting
keys, `<input type="date">`) stay ISO 8601.

## Commands

Run from the project root with the virtual environment active.

```
pybabel extract -F babel.cfg -k _l -k N_ -o app/translations/messages.pot .
pybabel init -i app/translations/messages.pot -d app/translations -l de
pybabel update -i app/translations/messages.pot -d app/translations
pybabel compile -d app/translations
```

## Adding a language (for example German)

1. Extract (first command) and `pybabel init ... -l de`.
2. Fill `app/translations/de/LC_MESSAGES/messages.po`. Keep every `%(name)s` placeholder.
3. `pybabel compile -d app/translations`.
4. Change `select_locale()` in `app/i18n.py` (for example read a user setting). It is the only
   place that decides the language.
5. Commit the `.po` file. Decide whether the compiled `.mo` is committed or built on deploy.

Until a catalog exists, every message shows its English id.

## Tests

- `tests/test_i18n_mechanism.py` builds a throwaway German catalog and checks Python, templates,
  lazy labels, plurals and the JavaScript catalog.
- `tests/test_i18n_guard.py` fails when German text or a stray date format returns.
  Allowed exceptions are in `tests/i18n_allowlist.txt`, each with a reason.
- `python scripts/i18n_scan.py` lists the same German hits from the command line.
