"""Drag and drop on the deck's cards page.

Two operations, both for the owner of a deck that is not linked (the services check it):

* ``drop_line``: a card line dropped on another board and/or category stack. The board and the category list
  change together and are recorded as ONE change (``card_drop``), so a single undo puts both back.
* ``drop_new_card``: a card dragged in from the card search panel, Scryfall or EDHREC. What the browser hands
  over (links, image addresses, plain text) is turned into a card of the local card data by
  ``resolve_dropped``; then the card is added like any other (``card_add``).

Does not commit.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional
from urllib.parse import unquote, urlsplit

import sqlalchemy as sa

from app import db
from app.models import BOARD_COMMANDER, BOARD_COMPANION, Card, DeckBoard, DeckComponent
from app.services.deck_board_service import COMMANDER_FORMATS, COMMANDER_ZONE_LIMIT, get_board
from app.services.deck_card_service import (_event_lines, _get_lines, _states, _write_categories, add_card,
                                            check_cards_editable, choose_default_printing, clean_categories)
from app.services.deck_edit_service import DeckEditError, commander_guarded
from app.services.deck_history import record_event

MAX_CANDIDATES = 20          # strings tried per drop
MAX_CANDIDATE_LENGTH = 2000

_UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
_UUID_RE = re.compile(_UUID, re.I)
_SCRYFALL_CARD_PATH = re.compile(r'^/card/([a-z0-9]{2,8})/([^/]+)', re.I)
_EDHREC_PATH = re.compile(r'^/(?:cards|commanders)/([a-z0-9-]+)', re.I)
_NAME_RE = re.compile(r"^[^\n\r<>{}]{2,150}$")


# --- turning a drop into a card --------------------------------------------------------------

def slugify(name: str) -> str:
    """EDHREC's slug of a card name: lower case, letters and digits, words joined by "-"."""
    name = (name or '').lower().replace("'", '').replace('’', '')
    return re.sub(r'[^a-z0-9]+', '-', name).strip('-')


def _by_slug(slug: str) -> list[Card]:
    words = [w for w in slug.split('-') if w]
    if not words:
        return []
    pattern = '%'.join(words) + '%'
    found = db.session.scalars(sa.select(Card).where(sa.func.lower(Card.name).like(pattern)).limit(400)).all()
    # The front face of a double-faced card is enough (EDHREC uses it for the slug).
    return [c for c in found if slug in (slugify(c.name), slugify((c.name or '').split('//')[0]))]


def _by_name(name: str) -> list[Card]:
    name = name.strip()
    if not _NAME_RE.match(name):
        return []
    found = db.session.scalars(sa.select(Card).where(sa.func.lower(Card.name) == name.lower())).all()
    if not found:
        found = db.session.scalars(
            sa.select(Card).where(sa.func.lower(Card.name).like(name.lower().replace('%', '') + ' // %'))).all()
    return list(found)


def _from_url(text: str) -> tuple[Optional[Card], list[Card]]:
    """(the exact printing, or None; else the printings of a card) for a Scryfall or EDHREC address."""
    try:
        parts = urlsplit(text)
    except ValueError:
        return None, []
    host = (parts.hostname or '').lower()
    path = unquote(parts.path or '')
    if host.endswith('scryfall.io') or host.endswith('scryfall.com'):
        uuid = _UUID_RE.search(path)
        if uuid:                                     # image address or api.scryfall.com/cards/<id>
            card = db.session.get(Card, uuid.group(0).lower())
            if card is not None:
                return card, []
        match = _SCRYFALL_CARD_PATH.match(path)
        if match:                                    # scryfall.com/card/<set>/<number>/<name>
            card = db.session.scalar(sa.select(Card).where(
                sa.func.lower(Card.set_code) == match.group(1).lower(),
                Card.collector_number == match.group(2)).limit(1))
            if card is not None:
                return card, []
    if host.endswith('edhrec.com'):
        match = _EDHREC_PATH.match(path)
        if match:
            return None, _by_slug(match.group(1).lower())
    return None, []


def resolve_dropped(candidates: Iterable, player_id: Optional[int]) -> Optional[Card]:
    """The card behind what was dropped, or None. ``candidates`` are the strings the browser handed over
    (links, image addresses, text), best first. A link to one printing gives that printing; a card name or an
    EDHREC link gives the default printing (owned first)."""
    seen = 0
    for raw in candidates or []:
        if not isinstance(raw, str):
            continue
        seen += 1
        if seen > MAX_CANDIDATES:
            break
        for text in raw[:MAX_CANDIDATE_LENGTH].splitlines():
            text = text.strip()
            if not text or text.startswith('#'):     # text/uri-list comments
                continue
            if text.lower().startswith(('http://', 'https://')):
                exact, printings = _from_url(text)
            else:
                exact, printings = None, _by_name(text)
            if exact is not None:
                return exact
            if printings:
                return choose_default_printing(player_id, printings)
    return None


# --- moving a line -------------------------------------------------------------------------

def _check_target(deck, line: DeckComponent, target: DeckBoard) -> None:
    from app.i18n import _
    if target.kind == BOARD_COMMANDER and line.board_id != target.id:
        if deck.format not in COMMANDER_FORMATS:
            raise DeckEditError(_('This format has no commander zone.'))
        already = db.session.scalar(sa.select(sa.func.count()).select_from(DeckComponent)
                                    .where(DeckComponent.board_id == target.id)) or 0
        if already + 1 > COMMANDER_ZONE_LIMIT:
            raise DeckEditError(_('The commander zone holds at most %(max)s cards.', max=COMMANDER_ZONE_LIMIT))
    if target.kind == BOARD_COMPANION and line.board_id != target.id:
        already = db.session.scalar(sa.select(sa.func.count()).select_from(DeckComponent)
                                    .where(DeckComponent.board_id == target.id)) or 0
        if already >= 1:
            raise DeckEditError(_('A deck has at most one companion.'))


@commander_guarded
def drop_line(deck, user, line_id, *, board_id=None, categories=None) -> bool:
    """Move one line (all its copies) to ``board_id`` and/or set its categories (first = primary).

    ``None`` leaves that part as it is. Returns False when nothing changed. One ``card_drop`` event.
    """
    check_cards_editable(deck, user)
    line = _get_lines(deck, [line_id])[0]
    target = get_board(deck, board_id) if board_id is not None else None
    new_categories = clean_categories(categories) if categories is not None else None
    current = [c.category for c in sorted(line.categories, key=lambda c: c.position)]

    move = target is not None and target.id != line.board_id
    recategorise = new_categories is not None and new_categories != current
    if not move and not recategorise:
        return False
    if move:
        _check_target(deck, line, target)

    before = _event_lines(_states([line]))
    from_board = db.session.get(DeckBoard, line.board_id).name
    if move:
        line.board_id = target.id
    if recategorise:
        _write_categories(line, new_categories)
    db.session.flush()
    record_event(deck.id, 'card_drop', {
        'name': line.name, 'count': 1, 'from': from_board, 'to': target.name if move else None,
        'categories': new_categories if recategorise else None, 'before': before})
    return True


def drop_new_card(deck, user, candidates, *, board_id=None, category=None, card_id=None,
                  quantity=1) -> DeckComponent:
    """Add the dropped (or picked) card to ``board_id`` (default: the main board), ``quantity`` copies (one by
    default). A new line gets ``category`` as its first category. ``card_id`` (from the card search panel) wins
    over ``candidates``."""
    from app.i18n import _
    check_cards_editable(deck, user)
    card = db.session.get(Card, card_id) if card_id else None
    if card is None:
        card = resolve_dropped(candidates, getattr(user, 'player_id', None))
    if card is None:
        raise DeckEditError(_('This card could not be found in the card data.'))
    board = get_board(deck, board_id) if board_id is not None else None
    if board is not None and board.kind == BOARD_COMMANDER and deck.format not in COMMANDER_FORMATS:
        raise DeckEditError(_('This format has no commander zone.'))
    existing = {c.id for c in db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == deck.id))}
    line = add_card(deck, user, card.name, board=board, quantity=quantity, card_id=card.id)
    if line.id not in existing and category:
        names = clean_categories([category])
        if names:
            _write_categories(line, names)   # the card_add event removes the whole line on undo
            db.session.flush()
    return line
