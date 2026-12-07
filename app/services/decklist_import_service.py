"""Text import of decklists (S8, I1): parse, preview, apply.

Rules (product plan, section I): every import shows a preview and saves nothing until confirmed;
a line with set and collector number uses that printing, a set only the newest printing of that
set, nothing the owned-first rule (C5); a card already in the deck is asked about once, default
"add to the count"; unknown lines do not stop the import, they are listed; an import never touches
games, versions or history entries, and writes one ``import`` event. Owner answer Q4: besides
"add" there is "replace the whole card list". A linked deck is locked (S6c).

The preview is rebuilt from the posted text on confirm, so nothing is kept between requests.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import sqlalchemy as sa

from app import db
from app.models import (BOARD_COMMANDER, BOARD_COMPANION, BOARD_MAIN, BOARD_MAYBE, BOARD_SIDE, Card, DeckBoard,
                        DeckComponent)
from app.services.deck_card_service import (MAX_LINES_PER_DECK, MAX_QUANTITY, check_cards_editable,
                                            choose_default_printing, clean_categories)
from app.services.deck_edit_service import DeckEditError, commander_guarded
from app.services.deck_history import diff_lines, record_event, snapshot_lines

MAX_TEXT_BYTES = 200 * 1024
MAX_TEXT_LINES = 1000
CONFLICT_CHOICES = ('add', 'keep', 'set')       # add to the count (default), keep as is, set the count
MODES = ('add', 'replace')

SECTION_HEADERS = {
    'commander': BOARD_COMMANDER, 'commanders': BOARD_COMMANDER,
    'companion': BOARD_COMPANION, 'companions': BOARD_COMPANION,
    'deck': BOARD_MAIN, 'main': BOARD_MAIN, 'mainboard': BOARD_MAIN, 'main deck': BOARD_MAIN,
    'sideboard': BOARD_SIDE, 'side': BOARD_SIDE,
    'maybeboard': BOARD_MAYBE, 'maybe': BOARD_MAYBE, 'considering': BOARD_MAYBE,
}
SKIPPED_HEADERS = ('about', 'name ', 'tokens')

_QTY = re.compile(r'^(\d{1,3})\s*[xX]?\s+(.*)$')
_SET_NUMBER = re.compile(r'\s+\(([A-Za-z0-9]{2,6})\)(?:\s+([A-Za-z0-9\-\u2605]+))?\s*$')
_FINISH = re.compile(r'\s\*([FfEe])\*(?=\s|$)')
_CATEGORIES = re.compile(r'\s\[([^\]]*)\]\s*$')
_ARCHIDEKT_LABEL = re.compile(r'\s\^[^\^]*\^')
_TAG = re.compile(r'\s#([^\s#]+)')


@dataclass
class ParsedLine:
    lineno: int
    raw: str
    quantity: int
    name: str
    set_code: str | None = None
    number: str | None = None
    finish: str = 'Normal'
    kind: str = BOARD_MAIN
    categories: list = field(default_factory=list)
    tags: list = field(default_factory=list)


def _board_from_categories(categories):
    """Archidekt text puts the board into the category: [Commander], [Sideboard], [Maybeboard{noDeck}]."""
    for category in categories:
        key = re.sub(r'\{[^}]*\}', '', category).strip().lower()
        if key in SECTION_HEADERS:
            return SECTION_HEADERS[key]
    return None


def parse_text(text: str) -> tuple[list[ParsedLine], list[dict]]:
    """Parse a decklist. Returns (lines, unrecognised) where unrecognised is [{lineno, raw}]."""
    from app.i18n import _
    if len(text.encode('utf-8')) > MAX_TEXT_BYTES:
        raise DeckEditError(_('The list is too large (at most 200 KB).'))
    rows = text.splitlines()
    if len(rows) > MAX_TEXT_LINES:
        raise DeckEditError(_('The list has too many lines (at most %(max)s).', max=MAX_TEXT_LINES))
    kind = BOARD_MAIN
    lines, unknown = [], []
    for lineno, raw in enumerate(rows, 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith('//'):                       # comment, or "// Sideboard"
            header = line.lstrip('/').strip().rstrip(':').lower()
            kind = SECTION_HEADERS.get(header, kind)
            continue
        if line.upper().startswith('SB:'):              # MTGO sideboard prefix
            line, line_kind = line[3:].strip(), BOARD_SIDE
        else:
            line_kind = None
        header = line.rstrip(':').strip().lower()
        if header in SECTION_HEADERS and not _QTY.match(line):
            kind = SECTION_HEADERS[header]
            continue
        if header.startswith(SKIPPED_HEADERS) and not _QTY.match(line):
            continue
        match = _QTY.match(line)
        quantity, rest = (int(match.group(1)), match.group(2)) if match else (1, line)
        if quantity < 1 or quantity > MAX_QUANTITY:
            unknown.append({'lineno': lineno, 'raw': raw})
            continue
        rest = ' ' + rest + ' '
        finish = 'Normal'
        found = _FINISH.search(rest)
        if found:
            finish = 'Foil' if found.group(1).upper() == 'F' else 'Etched'
            rest = _FINISH.sub(' ', rest)
        rest = _ARCHIDEKT_LABEL.sub(' ', rest)
        tags = [t for t in _TAG.findall(rest)]
        rest = _TAG.sub(' ', rest)
        categories = []
        found = _CATEGORIES.search(rest.rstrip())
        if found:
            categories = [c.strip() for c in found.group(1).split(',') if c.strip()]
            rest = rest[:found.start()]
        rest = ' ' + rest.strip()
        set_code = number = None
        found = _SET_NUMBER.search(rest)
        if found:
            set_code, number = found.group(1).lower(), found.group(2)
            rest = rest[:found.start()]
        name = ' '.join(rest.split())
        if not name:
            unknown.append({'lineno': lineno, 'raw': raw})
            continue
        board = _board_from_categories(categories)
        plain_categories = [c for c in categories
                            if re.sub(r'\{[^}]*\}', '', c).strip().lower() not in SECTION_HEADERS]
        try:
            plain_categories = clean_categories([re.sub(r'\{[^}]*\}', '', c).strip() for c in plain_categories])
        except DeckEditError:
            plain_categories = []
        lines.append(ParsedLine(lineno=lineno, raw=raw, quantity=quantity, name=name, set_code=set_code,
                                number=number, finish=finish, kind=line_kind or board or kind,
                                categories=plain_categories, tags=tags[:20]))
    return lines, unknown


# --- resolving printings -----------------------------------------------------------------------

def _printings_by_name(name: str) -> list[Card]:
    lowered = name.lower()
    found = list(db.session.scalars(sa.select(Card).where(sa.func.lower(Card.name) == lowered)))
    if not found:                                    # a double-faced card by its front face
        found = list(db.session.scalars(sa.select(Card).where(sa.func.lower(Card.name).like(lowered + ' // %'))))
    return found


def resolve(line: ParsedLine, player_id) -> Card | None:
    """The printing for a parsed line, or None when the card is unknown."""
    printings = _printings_by_name(line.name)
    if not printings:
        return None
    if line.set_code:
        in_set = [p for p in printings if (p.set_code or '').lower() == line.set_code]
        if line.number:
            exact = [p for p in in_set if (p.collector_number or '') == line.number]
            if exact:
                return exact[0]
        if in_set:
            return max(in_set, key=lambda c: (c.released_at is not None, c.released_at or 0, c.id))
    return choose_default_printing(player_id, printings)


# --- preview ----------------------------------------------------------------------------------

def _deck_boards(deck) -> dict[str, DeckBoard]:
    return {b.kind: b for b in db.session.scalars(sa.select(DeckBoard).where(
        DeckBoard.deck_id == deck.id, DeckBoard.kind != 'custom'))}


def build_preview(deck, user, text: str, mode: str = 'add') -> dict:
    """Everything the preview page shows. Saves nothing."""
    from app.i18n import _
    check_cards_editable(deck, user)
    if mode not in MODES:
        raise DeckEditError(_('Unknown import mode.'))
    parsed, unknown = parse_text(text or '')
    boards = _deck_boards(deck)
    player_id = getattr(user, 'player_id', None)
    existing = {}
    for line, board, card in db.session.execute(
            sa.select(DeckComponent, DeckBoard, Card).join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
            .outerjoin(Card, Card.id == DeckComponent.card_id).where(DeckComponent.deck_id == deck.id)):
        if card is not None:
            existing.setdefault((card.oracle_id, board.kind), 0)
            existing[(card.oracle_id, board.kind)] += line.count or 1
    rows = []
    for index, line in enumerate(parsed):
        card = resolve(line, player_id)
        if card is None:
            unknown.append({'lineno': line.lineno, 'raw': line.raw})
            continue
        board = boards.get(line.kind) or boards.get(BOARD_MAIN)
        in_deck = existing.get((card.oracle_id, board.kind), 0) if mode == 'add' else 0
        # A commander that is already in the commander zone is not counted twice by default.
        default = 'keep' if in_deck and board.kind == BOARD_COMMANDER else 'add'
        rows.append({'index': index, 'default_choice': default,
                     'lineno': line.lineno, 'quantity': line.quantity, 'name': card.name,
                     'card_id': card.id, 'set_code': (card.set_code or '').upper(),
                     'number': card.collector_number, 'finish': line.finish, 'board': board.name,
                     'board_id': board.id, 'categories': line.categories, 'tags': line.tags,
                     'in_deck': in_deck, 'status': 'existing' if in_deck else 'new'})
    unknown.sort(key=lambda u: u['lineno'])
    return {'rows': rows, 'unknown': unknown, 'mode': mode,
            'total': sum(r['quantity'] for r in rows),
            'conflicts': sum(1 for r in rows if r['status'] == 'existing')}


# --- apply ---------------------------------------------------------------------------------------

def _add_tags(deck, user, line, names):
    if not names:
        return
    from app.services.card_tag_service import resolve_tag
    from app.services.deck_card_service import line_tag_ids, write_line_tags
    db.session.flush()
    ids = set(line_tag_ids([line.id]).get(line.id, []))
    for name in names:
        try:
            ids.add(resolve_tag(deck, user, name).id)
        except DeckEditError:
            continue
    write_line_tags(line, sorted(ids)[:20])


@commander_guarded
def apply_import(deck, user, text: str, mode: str = 'add', choices: dict | None = None,
                 snapshot_name: str | None = None) -> dict:
    """Apply the import that ``build_preview`` showed. Returns counts. Does not commit.

    ``choices`` maps a row index to 'add' (default), 'keep' or 'set' for rows already in the deck.
    """
    from app.i18n import _
    preview = build_preview(deck, user, text, mode)
    choices = choices or {}
    if snapshot_name:
        from app.services.deck_snapshot_service import create_snapshot
        create_snapshot(deck, user, snapshot_name)
    before = snapshot_lines(deck.id)
    added = merged = kept = 0
    if mode == 'replace':
        # Keep the collection marks of lines that come back with the same printing, finish and
        # board; everything else is replaced.
        from app.services.deck_undo_service import _h_deck_state, deck_state
        current = deck_state(deck)
        free: dict[tuple, list[dict]] = {}
        for st in current['lines']:
            free.setdefault((st['card_id'], (st['finish'] or '').lower(), st['board_id']), []).append(st)
        lines = []
        for row in preview['rows']:
            match = (free.get((row['card_id'], row['finish'].lower(), row['board_id'])) or [None])
            match = match.pop(0) if match and match[0] is not None else None
            lines.append({'line_id': match['line_id'] if match else None, 'card_id': row['card_id'],
                          'name': row['name'], 'count': row['quantity'], 'board_id': row['board_id'],
                          'board': row['board'], 'finish': row['finish'],
                          'language': match['language'] if match else 'EN',
                          'status': match['status'] if match else 'unset', 'categories': row['categories'],
                          'tags': match['tags'] if match else []})
        if len(lines) > MAX_LINES_PER_DECK:
            raise DeckEditError(_('A deck can have at most %(max)s card lines.', max=MAX_LINES_PER_DECK))
        _h_deck_state(deck, {'boards': current['boards'], 'lines': lines})
        for row in preview['rows']:
            line = db.session.scalar(sa.select(DeckComponent).where(
                DeckComponent.deck_id == deck.id, DeckComponent.card_id == row['card_id'],
                DeckComponent.board_id == row['board_id']).limit(1))
            if line is not None:
                _add_tags(deck, user, line, row['tags'])
        added = len(lines)
    else:
        count = db.session.scalar(sa.select(sa.func.count()).select_from(DeckComponent)
                                  .where(DeckComponent.deck_id == deck.id)) or 0
        for row in preview['rows']:
            choice = choices.get(row['index'], row['default_choice']) if row['status'] == 'existing' else 'add'
            if choice not in CONFLICT_CHOICES:
                choice = 'add'
            if choice == 'keep':
                kept += 1
                continue
            same = db.session.scalar(sa.select(DeckComponent).where(
                DeckComponent.deck_id == deck.id, DeckComponent.card_id == row['card_id'],
                DeckComponent.board_id == row['board_id'],
                sa.func.lower(DeckComponent.physical_finish) == row['finish'].lower()).limit(1))
            if row['status'] == 'existing' and same is None:
                # the same card in another printing: "set" sets that line's count, "add" adds a line
                same_card = db.session.scalar(sa.select(DeckComponent).join(Card, Card.id == DeckComponent.card_id)
                                              .where(DeckComponent.deck_id == deck.id,
                                                     DeckComponent.board_id == row['board_id'],
                                                     Card.oracle_id == db.session.get(Card, row['card_id']).oracle_id)
                                              .limit(1))
                if choice == 'set' and same_card is not None:
                    same_card.count = row['quantity']
                    merged += 1
                    continue
            if same is not None:
                same.count = row['quantity'] if choice == 'set' else min((same.count or 0) + row['quantity'],
                                                                         MAX_QUANTITY)
                _add_tags(deck, user, same, row['tags'])
                merged += 1
                continue
            if count >= MAX_LINES_PER_DECK:
                raise DeckEditError(_('A deck can have at most %(max)s card lines.', max=MAX_LINES_PER_DECK))
            line = DeckComponent(deck_id=deck.id, card_id=row['card_id'], name=row['name'], count=row['quantity'],
                                 board_id=row['board_id'], physical_status='unset', physical_finish=row['finish'],
                                 physical_language='EN')
            from app.services.deck_card_service import _write_categories
            _write_categories(line, row['categories'])
            db.session.add(line)
            db.session.flush()
            _add_tags(deck, user, line, row['tags'])
            count += 1
            added += 1
    db.session.flush()
    diff = diff_lines(before, snapshot_lines(deck.id))
    record_event(deck.id, 'import', {'source': 'text', 'mode': mode,
                                     'added': diff['added'][:200], 'removed': diff['removed'][:200],
                                     'changed': diff['changed'][:200], 'added_total': len(diff['added']),
                                     'removed_total': len(diff['removed']), 'changed_total': len(diff['changed']),
                                     'unknown': len(preview['unknown'])})
    return {'added': added, 'merged': merged, 'kept': kept, 'unknown': len(preview['unknown'])}
