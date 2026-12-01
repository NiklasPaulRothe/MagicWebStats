"""Collection import with a preview (spec S10b, plan H14).

``parse`` turns a CSV of one of five formats into plain rows, ``resolve`` finds the printing of each
row, ``preview`` says what the import would do and ``apply`` does it. Nothing is guessed: a line is
matched by Scryfall id, else by set and collector number, else by name and set, and a name alone only
when the card has one printing. An unclear line is listed, never matched to "some" printing.

Formats: Archidekt (the standard export), ManaBox, Moxfield, Deckbox and any CSV with a column
mapping chosen by the owner. ``apply`` does not commit.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa

from app import db
from app.models import Card, CollectionEntryTag, CollectionTag, PlayerCollectionCard as E
from app.services.collection_edit_service import (LANGUAGES, MAX_COUNT, clean_location, clean_tag_names,
                                                   merge_price, set_entry_tags, tag_names_by_entry, _tags_for)
from app.services.collection_service import (CONDITION_CHOICES, _MANABOX_CONDITION, _MANABOX_LANGUAGE)

FORMATS = ('archidekt', 'manabox', 'moxfield', 'deckbox', 'generic')
FIELDS = ('name', 'set', 'number', 'scryfall_id', 'count', 'finish', 'condition', 'language', 'location',
          'tags', 'price', 'notes')
MAX_LINES = 50000
CHUNK = 5000
NOT_A_PRINTING_LAYOUTS = ('token', 'double_faced_token', 'emblem', 'art_series')

# Header names (lower case) per format, field -> header
COLUMNS = {
    'archidekt': {'count': 'quantity', 'name': 'name', 'finish': 'finish', 'condition': 'condition',
                  'language': 'language', 'set': 'edition code', 'number': 'collector number',
                  'scryfall_id': 'scryfall id', 'tags': 'tags', 'price': 'purchase price',
                  'location': 'location', 'notes': 'notes'},
    'manabox': {'count': 'quantity', 'name': 'name', 'finish': 'foil', 'condition': 'condition',
                'language': 'language', 'set': 'set code', 'number': 'collector number',
                'scryfall_id': 'scryfall id', 'price': 'purchase price', 'location': 'binder name'},
    'moxfield': {'count': 'count', 'name': 'name', 'finish': 'foil', 'condition': 'condition',
                 'language': 'language', 'set': 'edition', 'number': 'collector number', 'tags': 'tags',
                 'price': 'purchase price'},
    'deckbox': {'count': 'count', 'name': 'name', 'finish': 'foil', 'condition': 'condition',
                'language': 'language', 'set': 'edition', 'number': 'card number'},
}

_CONDITIONS = {
    'nm': 'NM', 'mint': 'NM', 'near mint': 'NM', 'near_mint': 'NM', 'm': 'NM',
    'lp': 'LP', 'light played': 'LP', 'lightly played': 'LP', 'slightly played': 'LP', 'excellent': 'LP',
    'light_played': 'LP', 'good (lightly played)': 'LP', 'ex': 'LP',
    'mp': 'MP', 'moderately played': 'MP', 'good': 'MP', 'gd': 'MP',
    'hp': 'HP', 'heavily played': 'HP', 'played': 'HP', 'pl': 'HP',
    'd': 'D', 'damaged': 'D', 'poor': 'D', 'po': 'D',
}
_LANGUAGES = {
    'english': 'EN', 'german': 'DE', 'french': 'FR', 'italian': 'IT', 'spanish': 'SP', 'portuguese': 'PT',
    'japanese': 'JP', 'korean': 'KR', 'russian': 'RU', 'chinese simplified': 'CS', 'simplified chinese': 'CS',
    'chinese traditional': 'CT', 'traditional chinese': 'CT', 'chinese': 'CS',
    'en': 'EN', 'de': 'DE', 'fr': 'FR', 'it': 'IT', 'es': 'SP', 'sp': 'SP', 'pt': 'PT', 'ja': 'JP', 'jp': 'JP',
    'ko': 'KR', 'kr': 'KR', 'ru': 'RU', 'zhs': 'CS', 'cs': 'CS', 'zht': 'CT', 'ct': 'CT',
}


class ImportError_(Exception):
    """The file cannot be read; ``str(error)`` is fit for the user."""


@dataclass
class Row:
    line: int
    name: str = ''
    count: int = 1
    scryfall_id: str = ''
    set_text: str = ''
    number: str = ''
    finish: str = 'Normal'
    condition: str = 'NM'
    language: str = 'EN'
    location: str = ''
    tags: list[str] = field(default_factory=list)
    price: Decimal | None = None
    notes: str | None = None
    foreign_price: bool = False
    card_id: str | None = None
    error: str | None = None


# --- token normalisers -------------------------------------------------------------------------

def norm_finish(value: str) -> str:
    v = (value or '').strip().lower()
    if v in ('foil', 'yes', 'true', '1', 'y', 'foil etched'):
        return 'Foil'
    if v == 'etched':
        return 'Etched'
    return 'Normal'


def norm_condition(value: str) -> str | None:
    v = (value or '').strip().lower()
    if not v:
        return 'NM'
    if v in _CONDITIONS:
        return _CONDITIONS[v]
    if v in _MANABOX_CONDITION:
        return _MANABOX_CONDITION[v]
    v2 = v.upper()
    return v2 if v2 in CONDITION_CHOICES else None


def norm_language(value: str) -> str | None:
    v = (value or '').strip().lower()
    if not v:
        return 'EN'
    code = _LANGUAGES.get(v) or _MANABOX_LANGUAGE.get(v)
    return code if code in LANGUAGES else None


def _price(value) -> Decimal | None:
    text = str(value or '').strip().replace(',', '.')
    text = re.sub(r'[^\d.]', '', text)
    if not text:
        return None
    try:
        price = Decimal(text).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return None
    return price if 0 <= price <= Decimal('100000') else None


# --- reading the file --------------------------------------------------------------------------

def read_table(text: str) -> tuple[list[str], list[dict]]:
    """Headers and rows (dicts with the headers as they are in the file)."""
    from app.i18n import _
    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip() for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        raise ImportError_(_('The file has no header line.'))
    rows = []
    for raw in reader:
        rows.append({(k or '').strip(): v for k, v in raw.items() if k is not None})
        if len(rows) > MAX_LINES:
            raise ImportError_(_('The file has more than %(max)s lines.', max=MAX_LINES))
    return headers, rows


def detect_format(headers: list[str]) -> str:
    h = {x.strip().lower() for x in headers}
    if 'manabox id' in h or {'set code', 'foil', 'scryfall id'} <= h:
        return 'manabox'
    if {'quantity', 'name', 'finish', 'scryfall id'} <= h:
        return 'archidekt'
    if {'count', 'name', 'edition', 'collector number'} <= h:
        return 'moxfield'
    if {'count', 'name', 'edition', 'card number'} <= h:
        return 'deckbox'
    return 'generic'


def guess_mapping(headers: list[str]) -> dict[str, str]:
    """A first guess of the column mapping for a generic file, by common header names."""
    names = {
        'name': ('name', 'card', 'card name'), 'count': ('count', 'quantity', 'qty', 'amount'),
        'set': ('set', 'set code', 'edition', 'edition code', 'expansion'),
        'number': ('collector number', 'card number', 'number', 'cn'),
        'scryfall_id': ('scryfall id', 'scryfall_id', 'scryfallid'),
        'finish': ('finish', 'foil'), 'condition': ('condition',), 'language': ('language', 'lang'),
        'location': ('location', 'binder', 'binder name', 'box'), 'tags': ('tags', 'tag'),
        'price': ('purchase price', 'price paid', 'price'), 'notes': ('notes', 'note', 'comment'),
    }
    lower = {h.lower(): h for h in headers}
    return {field_: next((lower[n] for n in options if n in lower), '') for field_, options in names.items()}


def parse(text: str, fmt: str, mapping: dict | None = None) -> tuple[list[Row], str]:
    """Rows of the file. ``fmt`` is one of FORMATS, 'auto' detects it; 'generic' needs ``mapping``
    (field -> header). A line that cannot be read keeps its ``error``."""
    from app.i18n import _
    headers, table = read_table(text)
    if fmt == 'auto':
        fmt = detect_format(headers)
    if fmt not in FORMATS:
        raise ImportError_(_('Unknown file format.'))
    lower = {h.lower(): h for h in headers}
    if fmt == 'generic':
        mapping = {k: v for k, v in (mapping or {}).items() if k in FIELDS and v in headers}
    else:
        mapping = {f_: lower[h] for f_, h in COLUMNS[fmt].items() if h in lower}
    if not ({'scryfall_id'} <= set(mapping) or 'name' in mapping):
        raise ImportError_(_('The file needs a card name or a Scryfall ID column.'))
    if 'count' not in mapping:
        raise ImportError_(_('The file needs a column with the number of copies.'))

    def cell(raw, field_):
        header = mapping.get(field_)
        return (raw.get(header) or '').strip() if header else ''

    rows = []
    for index, raw in enumerate(table, start=2):
        row = Row(line=index, name=cell(raw, 'name'), scryfall_id=cell(raw, 'scryfall_id'),
                  set_text=cell(raw, 'set'), number=cell(raw, 'number'))
        try:
            row.count = int(float(cell(raw, 'count') or '0'))
        except ValueError:
            row.count = 0
        if row.count <= 0 or row.count > MAX_COUNT:
            row.error = _('The number of copies is missing or not between 1 and %(max)s.', max=MAX_COUNT)
        if not row.name and not row.scryfall_id:
            row.error = row.error or _('The line has no card name and no Scryfall ID.')
        row.finish = norm_finish(cell(raw, 'finish'))
        condition = norm_condition(cell(raw, 'condition'))
        language = norm_language(cell(raw, 'language'))
        if condition is None:
            row.error = row.error or _('Unknown condition "%(value)s".', value=cell(raw, 'condition'))
        else:
            row.condition = condition
        if language is None:
            row.error = row.error or _('Unknown language "%(value)s".', value=cell(raw, 'language'))
        else:
            row.language = language
        row.location = clean_location(cell(raw, 'location'))
        row.tags = [t for t in re.split(r'[;,]', cell(raw, 'tags')) if t.strip()]
        try:
            row.tags = clean_tag_names(row.tags)
        except Exception:
            row.error = row.error or _('The tags of this line are not valid.')
        price = _price(cell(raw, 'price'))
        if fmt == 'manabox':
            currency = (raw.get('Purchase price currency') or 'EUR').strip().upper()
            if price is not None and currency not in ('EUR', ''):
                price, row.foreign_price = None, True
        row.price = price
        note = cell(raw, 'notes')
        row.notes = note[:500] or None
        rows.append(row)
    return rows, fmt


# --- finding the printing of every row ----------------------------------------------------------

def _chunks(items, size=CHUNK):
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start:start + size]


def resolve(rows: list[Row]) -> None:
    """Set ``card_id`` on every row that matches exactly one printing, or ``error`` on the others."""
    from app.i18n import _
    todo = [r for r in rows if not r.error]
    ids = {r.scryfall_id for r in todo if r.scryfall_id}
    known: set[str] = set()
    for part in _chunks(ids):
        known.update(db.session.scalars(sa.select(Card.id).where(Card.id.in_(part))))
    rest = []
    for row in todo:
        if row.scryfall_id and row.scryfall_id in known:
            row.card_id = row.scryfall_id
        else:
            rest.append(row)

    searchable = Card.layout.not_in(NOT_A_PRINTING_LAYOUTS)
    by_set_number: dict[tuple, list] = {}
    wanted = [(r.set_text.lower(), r.number.lower()) for r in rest if r.set_text and r.number]
    for part in _chunks({s for s, _n in wanted}):
        numbers = {n for _s, n in wanted}
        for card_id, name, code, set_name, number in db.session.execute(
                sa.select(Card.id, Card.name, Card.set_code, Card.set_name, Card.collector_number)
                .where(searchable, sa.or_(sa.func.lower(Card.set_code).in_(part),
                                          sa.func.lower(Card.set_name).in_(part)),
                       sa.func.lower(Card.collector_number).in_(list(numbers)))):
            for s in {(code or '').lower(), (set_name or '').lower()}:
                by_set_number.setdefault((s, (number or '').lower()), []).append((card_id, (name or '').lower()))

    by_name_set: dict[tuple, list] = {}
    by_name: dict[str, list] = {}
    names = {r.name.lower() for r in rest if r.name}
    for part in _chunks(names):
        for card_id, name, code, set_name in db.session.execute(
                sa.select(Card.id, Card.name, Card.set_code, Card.set_name)
                .where(searchable, sa.func.lower(Card.name).in_(part))):
            lname = (name or '').lower()
            by_name.setdefault(lname, []).append(card_id)
            for s in {(code or '').lower(), (set_name or '').lower()}:
                by_name_set.setdefault((lname, s), []).append(card_id)

    for row in rest:
        lname = row.name.lower()
        found = None
        if row.set_text and row.number:
            hits = by_set_number.get((row.set_text.lower(), row.number.lower()), [])
            if lname:
                narrowed = [c for c, n in hits if n == lname or lname in n or n in lname]
                hits = [(c, '') for c in narrowed] if narrowed else (hits if not lname else [])
            ids_ = sorted({c for c, _n in hits})
            if len(ids_) == 1:
                found = ids_[0]
            elif len(ids_) > 1:
                row.error = _('Several printings fit this set and number.')
                continue
            else:
                # A set and a number that match nothing are not replaced by a guess.
                row.error = _('No printing has this set and collector number.')
                continue
        if found is None and row.set_text and lname:
            ids_ = sorted(set(by_name_set.get((lname, row.set_text.lower()), [])))
            if len(ids_) == 1:
                found = ids_[0]
            elif len(ids_) > 1:
                row.error = _('Several printings of this card exist in that set.')
                continue
        if found is None and lname and not row.set_text:
            ids_ = sorted(set(by_name.get(lname, [])))
            if len(ids_) == 1:
                found = ids_[0]
            elif len(ids_) > 1:
                row.error = _('This card has several printings and the line does not say which.')
                continue
        if found is None:
            row.error = _('No printing of this card was found.')
        else:
            row.card_id = found


# --- preview and apply ----------------------------------------------------------------------------

def _key(row: Row) -> tuple:
    return (row.card_id, row.finish, row.condition, row.language, row.location)


def collapse(rows: list[Row]) -> dict[tuple, dict]:
    """Matched rows grouped by entry key: summed count, weighted price, joined tags, first note."""
    groups: dict[tuple, dict] = {}
    for row in rows:
        if row.error or not row.card_id:
            continue
        group = groups.setdefault(_key(row), {'count': 0, 'price': None, 'tags': [], 'notes': None})
        group['price'] = merge_price(group['count'], group['price'], row.count, row.price)
        group['count'] += row.count
        group['tags'] = clean_tag_names(group['tags'] + row.tags) if row.tags else group['tags']
        group['notes'] = group['notes'] or row.notes
    return groups


def _existing(player_id: int) -> dict[tuple, E]:
    return {(e.scryfall_id, e.finish, e.condition, e.language, e.location or ''): e
            for e in db.session.scalars(sa.select(E).where(E.player_id == player_id))}


def preview(player_id: int, rows: list[Row], mode: str) -> dict:
    """What the import would do. Changes nothing."""
    resolve(rows)
    groups = collapse(rows)
    existing = _existing(player_id) if mode == 'add' else {}
    merges = sum(1 for key in groups if key in existing)
    problems = [r for r in rows if r.error]
    stored = db.session.execute(sa.select(sa.func.count(E.id), sa.func.coalesce(sa.func.sum(E.count), 0))
                                .where(E.player_id == player_id)).one()
    return {
        'rows': len(rows), 'matched': sum(1 for r in rows if r.card_id and not r.error),
        'problems': problems, 'problem_count': len(problems),
        'entries_new': len(groups) - merges, 'entries_merged': merges,
        'cards': sum(g['count'] for g in groups.values()),
        'foreign_prices': sum(1 for r in rows if r.foreign_price),
        'with_location': sum(1 for r in rows if r.location), 'with_tags': sum(1 for r in rows if r.tags),
        'with_price': sum(1 for r in rows if r.price is not None),
        'removed_entries': int(stored[0]) if mode == 'replace' else 0,
        'removed_cards': int(stored[1]) if mode == 'replace' else 0,
        'mode': mode,
    }


def apply(player_id: int, rows: list[Row], mode: str) -> dict:
    """Write the matched rows. ``replace`` empties the collection first. Does not commit."""
    from app.i18n import _
    if mode not in ('add', 'replace'):
        raise ImportError_(_('Unknown import mode.'))
    resolve(rows)
    groups = collapse(rows)
    if not groups:
        raise ImportError_(_('Nothing to import: no line matches a printing.'))
    if mode == 'replace':
        db.session.execute(sa.delete(E).where(E.player_id == player_id))
        db.session.flush()
    existing = _existing(player_id) if mode == 'add' else {}

    card_ids = {key[0] for key in groups}
    cards = {}
    for part in _chunks(card_ids):
        for card in db.session.scalars(sa.select(Card).where(Card.id.in_(part))):
            cards[card.id] = card

    tag_names = sorted({name for g in groups.values() for name in g['tags']}, key=str.lower)
    tags = {t.name.lower(): t for t in _tags_for(player_id, tag_names)} if tag_names else {}

    created = merged = 0
    link_entries: list[tuple[E, list[str]]] = []
    for key, group in groups.items():
        entry = existing.get(key)
        if entry is not None:
            entry.purchase_price = merge_price(entry.count, entry.purchase_price, group['count'], group['price'])
            entry.count += group['count']
            if not entry.notes and group['notes']:
                entry.notes = group['notes']
            merged += 1
        else:
            card = cards[key[0]]
            entry = E(player_id=player_id, card_id=card.id, scryfall_id=card.id, finish=key[1], condition=key[2],
                      language=key[3], location=key[4], name=card.name, set_code=card.set_code,
                      set_name=card.set_name, collector_number=card.collector_number, count=group['count'],
                      purchase_price=group['price'], notes=group['notes'])
            db.session.add(entry)
            created += 1
        if group['tags']:
            link_entries.append((entry, group['tags']))
    db.session.flush()
    old_ids = {e.id for e in existing.values()}
    for entry, names in link_entries:
        have = tag_names_by_entry([entry.id]).get(entry.id, []) if entry.id in old_ids else []
        wanted = {n.lower() for n in have}
        for name in names:
            if name.lower() not in wanted:
                db.session.add(CollectionEntryTag(entry_id=entry.id, tag_id=tags[name.lower()].id))
                wanted.add(name.lower())
    db.session.flush()
    return {'created': created, 'merged': merged, 'cards': sum(g['count'] for g in groups.values()),
            'skipped': sum(1 for r in rows if r.error)}
