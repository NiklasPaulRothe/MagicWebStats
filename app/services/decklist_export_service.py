"""Deck exports (S8, I3 and I6).

Seven formats (owner answer Q2): plain text, Arena, MTGO text, Moxfield text, Archidekt text, CSV
and a Cardmarket wants list. Every line carries set code and collector number where the format
can hold them, so the printing survives the round trip (I6); CSV also carries the Scryfall id.
Owner answer Q3: the marks (in deck, proxy), finish, language and card tags are exported for the
owner only; everyone else who may see the card list gets the plain card list.
"""

from __future__ import annotations

import csv
import io
import re

import sqlalchemy as sa

from app import db
from app.models import (BOARD_COMMANDER, BOARD_COMPANION, BOARD_MAIN, BOARD_MAYBE, BOARD_SIDE, Card, DeckBoard,
                        DeckComponent)

FORMATS = {
    'text': ('Plain text', 'txt'),
    'arena': ('MTG Arena', 'txt'),
    'mtgo': ('MTGO (text)', 'txt'),
    'moxfield': ('Moxfield', 'txt'),
    'archidekt': ('Archidekt', 'txt'),
    'csv': ('CSV', 'csv'),
    'cardmarket': ('Cardmarket wants list', 'txt'),
}
BOARD_CHOICES = ('counted', 'all')
FINISH_MARK = {'foil': '*F*', 'etched': '*E*'}


def export_lines(deck, boards='counted') -> list[dict]:
    """The deck's lines with board and printing data, ordered by board then name."""
    from app.services.card_tag_service import tag_names_by_line
    query = (sa.select(DeckComponent, DeckBoard, Card)
             .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
             .outerjoin(Card, Card.id == DeckComponent.card_id)
             .where(DeckComponent.deck_id == deck.id)
             .order_by(DeckBoard.position, DeckBoard.id, DeckComponent.name, DeckComponent.id))
    if boards != 'all':
        query = query.where(DeckBoard.counts_deck.is_(True))
    rows = db.session.execute(query).all()
    tags = tag_names_by_line([line.id for line, _b, _c in rows])
    out = []
    for line, board, card in rows:
        out.append({
            'count': line.count or 1, 'name': line.name or (card.name if card else ''),
            'set_code': (card.set_code if card else '') or '', 'number': (card.collector_number if card else '') or '',
            'scryfall_id': line.card_id or '', 'board': board.name, 'kind': board.kind,
            'categories': [c.category for c in sorted(line.categories, key=lambda c: c.position)],
            'tags': tags.get(line.id, []), 'finish': line.physical_finish or 'Normal',
            'language': line.physical_language or 'EN', 'status': line.physical_status or 'unset',
        })
    return out


def _printing(line) -> str:
    return f" ({line['set_code'].upper()}) {line['number']}" if line['set_code'] else ''


def _finish(line, owner) -> str:
    mark = FINISH_MARK.get(line['finish'].lower()) if owner else None
    return f' {mark}' if mark else ''


def _sections(lines, order):
    """Lines grouped into (header, lines) in the given kind order; other kinds go last by board name."""
    groups: dict[str, list] = {}
    for line in lines:
        groups.setdefault(line['board'], []).append(line)
    kinds = {line['board']: line['kind'] for line in lines}
    ordered = sorted(groups, key=lambda name: (order.index(kinds[name]) if kinds[name] in order else 99, name))
    return [(name, groups[name]) for name in ordered]


def to_text(lines, owner):
    out = []
    for header, group in _sections(lines, [BOARD_COMMANDER, BOARD_COMPANION, BOARD_MAIN, BOARD_SIDE, BOARD_MAYBE]):
        out.append(header)
        out += [f"{l['count']} {l['name']}{_printing(l)}{_finish(l, owner)}" for l in group]
        out.append('')
    return '\n'.join(out).rstrip() + '\n'


def to_arena(lines, owner):
    names = {BOARD_COMMANDER: 'Commander', BOARD_COMPANION: 'Companion', BOARD_MAIN: 'Deck', BOARD_SIDE: 'Sideboard'}
    out = []
    for kind in (BOARD_COMMANDER, BOARD_COMPANION, BOARD_MAIN, BOARD_SIDE):
        group = [l for l in lines if l['kind'] == kind]
        if group:
            out.append(names[kind])
            out += [f"{l['count']} {l['name']}{_printing(l)}" for l in group]
            out.append('')
    return '\n'.join(out).rstrip() + '\n'


def to_mtgo(lines, owner):
    """MTGO text: the deck, a blank line, then the sideboard (where MTGO also expects the commander)."""
    main = [l for l in lines if l['kind'] in (BOARD_MAIN, BOARD_COMPANION)]
    side = [l for l in lines if l['kind'] in (BOARD_SIDE, BOARD_COMMANDER)]
    out = [f"{l['count']} {l['name']}" for l in main]
    if side:
        out += [''] + [f"{l['count']} {l['name']}" for l in side]
    return '\n'.join(out) + '\n'


def to_moxfield(lines, owner):
    out = []
    for header, group in _sections(lines, [BOARD_COMMANDER, BOARD_COMPANION, BOARD_MAIN, BOARD_SIDE, BOARD_MAYBE]):
        out.append(header.upper() + ':' if header.lower() != 'mainboard' else '')
        for l in group:
            tags = ''.join(f" #{t.replace(' ', '_')}" for t in l['tags']) if owner else ''
            out.append(f"{l['count']} {l['name']}{_printing(l)}{_finish(l, owner)}{tags}")
        out.append('')
    return '\n'.join(line for line in out).strip() + '\n'


def to_archidekt(lines, owner):
    """Archidekt text: `1x Name (set) 123 *F* [Category]`; the board travels as a category."""
    board_category = {BOARD_COMMANDER: 'Commander', BOARD_SIDE: 'Sideboard', BOARD_MAYBE: 'Maybeboard{noDeck}{noPrice}'}
    out = []
    for l in lines:
        cats = list(l['categories'])
        if l['kind'] in board_category:
            cats = [board_category[l['kind']]] + cats
        cat = f" [{','.join(c.replace(',', ' ') for c in cats)}]" if cats else ''
        printing = f" ({l['set_code'].lower()}) {l['number']}" if l['set_code'] else ''
        out.append(f"{l['count']}x {l['name']}{printing}{_finish(l, owner)}{cat}")
    return '\n'.join(out) + '\n'


def to_csv(lines, owner):
    buffer = io.StringIO()
    columns = ['count', 'name', 'set_code', 'collector_number', 'scryfall_id', 'board', 'categories']
    if owner:
        columns += ['tags', 'finish', 'language', 'collection_status']
    writer = csv.writer(buffer, lineterminator='\n')
    writer.writerow(columns)
    for l in lines:
        row = [l['count'], l['name'], l['set_code'].upper(), l['number'], l['scryfall_id'], l['board'],
               ';'.join(l['categories'])]
        if owner:
            row += [';'.join(l['tags']), l['finish'], l['language'], l['status']]
        writer.writerow([_csv_safe(v) for v in row])
    return buffer.getvalue()


def _csv_safe(value):
    """Guard against formula injection when the CSV is opened in a spreadsheet."""
    text = str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@') else text


def to_cardmarket(lines, owner):
    """Cardmarket wants list: one `count name` per card, the same card summed over boards."""
    totals: dict[str, int] = {}
    for l in lines:
        totals[l['name']] = totals.get(l['name'], 0) + l['count']
    return '\n'.join(f'{n} {name}' for name, n in totals.items()) + '\n'


WRITERS = {'text': to_text, 'arena': to_arena, 'mtgo': to_mtgo, 'moxfield': to_moxfield,
           'archidekt': to_archidekt, 'csv': to_csv, 'cardmarket': to_cardmarket}


def export_deck(deck, fmt='text', boards='counted', owner=False) -> tuple[str, str, str]:
    """(content, file name, mimetype) for a deck export."""
    fmt = fmt if fmt in FORMATS else 'text'
    boards = boards if boards in BOARD_CHOICES else 'counted'
    content = WRITERS[fmt](export_lines(deck, boards), owner)
    base = re.sub(r'[^A-Za-z0-9_-]+', '_', deck.name or 'deck').strip('_')[:60] or 'deck'
    extension = FORMATS[fmt][1]
    mimetype = 'text/csv' if extension == 'csv' else 'text/plain'
    return content, f'{base}_{fmt}.{extension}', mimetype
