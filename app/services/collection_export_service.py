"""Collection export as CSV with chosen columns (spec S10b, plan H15).

The file is built in chunks of 1,000 entries from one streamed query, so a big collection is never
held in memory. Two ready-made column sets can be imported again by this site: ``site`` (every column,
read back as an Archidekt-style file) and ``manabox``.

Text typed by the owner (location, tags, notes) that starts with = + - or @ gets a leading apostrophe,
so a spreadsheet does not run it as a formula.
"""
from __future__ import annotations

import csv
import io
from typing import Iterator

import sqlalchemy as sa

from app import db
from app.models import Card, PlayerCollectionCard as E
from app.services import collection_browse_service as browse
from app.services.collection_edit_service import tag_names_by_entry

CHUNK = 1000

# key -> (header, which cell it reads)
COLUMNS = {
    'name': 'Name', 'set_name': 'Edition Name', 'set_code': 'Edition Code', 'collector_number': 'Collector Number',
    'count': 'Quantity', 'finish': 'Finish', 'condition': 'Condition', 'language': 'Language',
    'location': 'Location', 'tags': 'Tags', 'notes': 'Notes', 'purchase_price': 'Purchase Price',
    'price': 'Current Price', 'value': 'Current Value', 'scryfall_id': 'Scryfall ID',
}
DEFAULT_COLUMNS = ('name', 'set_code', 'collector_number', 'count', 'finish', 'condition', 'language',
                   'scryfall_id')
SITE_COLUMNS = ('count', 'name', 'finish', 'condition', 'language', 'set_name', 'set_code', 'collector_number',
                'scryfall_id', 'location', 'tags', 'notes', 'purchase_price')
MANABOX_HEADER = ['Name', 'Set code', 'Set name', 'Collector number', 'Foil', 'Rarity', 'Quantity', 'ManaBox ID',
                  'Scryfall ID', 'Purchase price', 'Misprint', 'Altered', 'Signed', 'Condition', 'Language',
                  'Proxy', 'Purchase price currency', 'Added', 'Binder Name']
_MANABOX_CONDITION = {'NM': 'near_mint', 'LP': 'light_played', 'MP': 'good', 'HP': 'played', 'D': 'poor'}
_MANABOX_LANGUAGE = {'EN': 'en', 'DE': 'de', 'FR': 'fr', 'IT': 'it', 'SP': 'es', 'PT': 'pt', 'JP': 'ja',
                     'KR': 'ko', 'RU': 'ru', 'CS': 'zhs', 'CT': 'zht'}
PRESETS = ('site', 'manabox')


def _safe(text) -> str:
    text = '' if text is None else str(text)
    return "'" + text if text[:1] in ('=', '+', '-', '@') else text


def _money(value) -> str:
    return '' if value is None else f'{float(value):.2f}'


def entries(player_id: int, filters: dict) -> Iterator[dict]:
    """The entries matching the filters as dicts, tags and prices filled, in a stable order."""
    parts = browse.Parts(player_id)
    stmt = browse._statement(parts, player_id, filters, E, Card.rarity, parts.price.label('price'))
    stmt = stmt.order_by(sa.func.lower(E.name), E.set_code, E.finish, E.id)
    result = db.session.execute(stmt.execution_options(yield_per=CHUNK))
    buffer = []

    def flush():
        tags = tag_names_by_entry([row[0].id for row in buffer])
        for entry, rarity, price in buffer:
            unit = float(price) if price is not None else None
            yield {
                'name': entry.name, 'set_name': entry.set_name or '', 'set_code': entry.set_code or '',
                'collector_number': entry.collector_number or '', 'count': entry.count, 'finish': entry.finish,
                'condition': entry.condition, 'language': entry.language, 'location': entry.location or '',
                'tags': ', '.join(tags.get(entry.id, [])), 'notes': entry.notes or '',
                'purchase_price': entry.purchase_price, 'price': unit,
                'value': unit * entry.count if unit is not None else None,
                'scryfall_id': entry.scryfall_id, 'rarity': rarity or '',
            }
        buffer.clear()

    for row in result:
        buffer.append((row[0], row[1], row[2]))
        if len(buffer) >= CHUNK:
            yield from flush()
    yield from flush()


def _line(values) -> str:
    out = io.StringIO()
    csv.writer(out, lineterminator='\n').writerow(values)
    return out.getvalue()


def clean_columns(raw) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    picked = [c for c in COLUMNS if c in (raw or [])]
    return picked or list(DEFAULT_COLUMNS)


def export_csv(player_id: int, filters: dict, *, preset: str | None = None, columns=None) -> Iterator[str]:
    """CSV text in chunks. ``preset`` is 'site' or 'manabox'; otherwise ``columns`` (keys of COLUMNS)."""
    if preset == 'manabox':
        yield _line(MANABOX_HEADER)
        for e in entries(player_id, filters):
            foil = {'Foil': 'foil', 'Etched': 'etched'}.get(e['finish'], 'normal')
            yield _line([
                e['name'], e['set_code'], e['set_name'], e['collector_number'], foil, e['rarity'], e['count'], '',
                e['scryfall_id'], _money(e['purchase_price']), 'false', 'false', 'false',
                _MANABOX_CONDITION.get(e['condition'], 'near_mint'), _MANABOX_LANGUAGE.get(e['language'], 'en'),
                'false', 'EUR' if e['purchase_price'] is not None else '', '', _safe(e['location'])])
        return
    keys = list(SITE_COLUMNS) if preset == 'site' else clean_columns(columns)
    yield _line([COLUMNS[k] for k in keys])
    for e in entries(player_id, filters):
        cells = []
        for key in keys:
            value = e[key]
            if key in ('purchase_price', 'price', 'value'):
                value = _money(value)
            elif key in ('location', 'tags', 'notes'):
                value = _safe(value)
            cells.append(value)
        yield _line(cells)
