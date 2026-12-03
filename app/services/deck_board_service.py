"""Boards of a deck (S6b): create, rename, hide, switches, delete, move cards.

Nothing here commits; the caller owns the transaction. Every change writes a
deck event. Only the owner may change boards (``can_edit``).
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import BOARD_COMMANDER, BOARD_CUSTOM, DeckBoard, DeckComponent
from app.services.deck_edit_service import DeckEditError, can_edit, commander_guarded
from app.services.deck_history import record_event

MAX_BOARDS = 30
MAX_MOVE_LINES = 500
BOARD_NAME_MAX = 100
# Formats with a commander zone; S9 adds the real rules (backgrounds, partners).
COMMANDER_FORMATS = ('Commander', 'EDH Lingen', 'Brawl')
COMMANDER_ZONE_LIMIT = 2
EVENT_NAME_LIMIT = 50


def _check_owner(deck, user) -> None:
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))


def board_state(board: DeckBoard) -> dict:
    """Everything needed to recreate a board (for undo)."""
    return {'board_id': board.id, 'name': board.name, 'kind': board.kind, 'position': board.position,
            'hidden': bool(board.hidden), 'counts_deck': bool(board.counts_deck),
            'counts_price': bool(board.counts_price)}


def deck_boards(deck_id: int, include_hidden: bool = True) -> list[DeckBoard]:
    query = sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id)
    if not include_hidden:
        query = query.where(DeckBoard.hidden.is_(False))
    return list(db.session.scalars(query.order_by(DeckBoard.position, DeckBoard.id)))


def board_line_counts(deck_id: int) -> dict[int, int]:
    """Number of card lines per board id."""
    rows = db.session.execute(
        sa.select(DeckComponent.board_id, sa.func.count())
        .where(DeckComponent.deck_id == deck_id).group_by(DeckComponent.board_id))
    return {board_id: count for board_id, count in rows}


def get_board(deck, board_id) -> DeckBoard:
    """The board of this deck, else a DeckEditError (a board of another deck never matches)."""
    from app.i18n import _
    board = db.session.get(DeckBoard, board_id) if board_id is not None else None
    if board is None or board.deck_id != deck.id:
        raise DeckEditError(_('Board not found.'))
    return board


def _clean_board_name(deck, name, ignore_board_id=None) -> str:
    from app.i18n import _
    name = (name or '').strip()
    if not name:
        raise DeckEditError(_('Name is required.'))
    if len(name) > BOARD_NAME_MAX:
        raise DeckEditError(_('The name is too long.'))
    query = sa.select(DeckBoard.id).where(
        DeckBoard.deck_id == deck.id, sa.func.lower(DeckBoard.name) == name.lower())
    if ignore_board_id is not None:
        query = query.where(DeckBoard.id != ignore_board_id)
    if db.session.scalar(query) is not None:
        raise DeckEditError(_('This deck already has a board with this name.'))
    return name


def create_board(deck, user, name) -> DeckBoard:
    """A new custom board. It counts toward nothing until the owner turns that on."""
    from app.i18n import _
    _check_owner(deck, user)
    if len(deck_boards(deck.id)) >= MAX_BOARDS:
        raise DeckEditError(_('A deck can have at most %(max)s boards.', max=MAX_BOARDS))
    name = _clean_board_name(deck, name)
    position = (db.session.scalar(
        sa.select(sa.func.max(DeckBoard.position)).where(DeckBoard.deck_id == deck.id)) or 0) + 1
    board = DeckBoard(deck_id=deck.id, name=name, kind=BOARD_CUSTOM, position=position,
                      hidden=False, counts_deck=False, counts_price=False)
    db.session.add(board)
    db.session.flush()
    record_event(deck.id, 'board_create', {'board': name, 'board_id': board.id})
    return board


def update_board(deck, user, board, *, name=None, hidden=None, counts_deck=None,
                 counts_price=None) -> dict:
    """Change a board. A None argument leaves the field alone.

    Rules (owner answer Q1): default boards keep their name and their "counts toward
    deck" value, because that is part of what the deck is; every board can be hidden and
    can change "counts toward price". Custom boards can change everything.
    Returns ``{field: [before, after]}`` and records one event. Does not commit.
    """
    from app.i18n import _
    _check_owner(deck, user)
    board = get_board(deck, board.id)
    is_custom = board.kind == BOARD_CUSTOM
    new = {}
    if name is not None and name.strip() != board.name:
        if not is_custom:
            raise DeckEditError(_('A default board cannot be renamed.'))
        new['name'] = _clean_board_name(deck, name, ignore_board_id=board.id)
    if hidden is not None:
        new['hidden'] = bool(hidden)
    if counts_deck is not None and bool(counts_deck) != board.counts_deck:
        if not is_custom:
            raise DeckEditError(_('Whether a default board counts toward the deck cannot be changed.'))
        new['counts_deck'] = bool(counts_deck)
    if counts_price is not None:
        new['counts_price'] = bool(counts_price)

    changed = {}
    for field, value in new.items():
        before = getattr(board, field)
        if before != value:
            changed[field] = [before, value]
            setattr(board, field, value)
    if changed and board.template_id is not None:
        # A change inside one deck turns a template board into a deck-specific board (S6e). The
        # old link is part of the change, so an undo links the board again.
        changed['template_id'] = [board.template_id, None]
        board.template_id = None
    if 'counts_deck' in changed:
        # The lines' in_deck flag always equals their board's counts_deck.
        db.session.execute(
            sa.update(DeckComponent).where(DeckComponent.board_id == board.id)
            .values(in_deck=board.counts_deck))
    if changed:
        record_event(deck.id, 'board_update', {'board': changed.get('name', [board.name])[0],
                                               'board_id': board.id, 'changes': changed})
    return changed


@commander_guarded
def move_lines(deck, user, line_ids, target) -> int:
    """Move card lines of this deck to another board. Returns how many lines moved.

    Only ``board_id`` changes; the line keeps its printing, categories, collection mark and
    finish. ``in_deck`` follows the new board (hook). A linked deck is locked (S6c). Does not
    commit.
    """
    from app.i18n import _
    from app.services.deck_card_service import check_cards_editable
    check_cards_editable(deck, user)   # owner only, and not while the deck is linked
    target = get_board(deck, target.id)
    ids = sorted({int(i) for i in line_ids})
    if not ids:
        raise DeckEditError(_('No cards selected.'))
    if len(ids) > MAX_MOVE_LINES:
        raise DeckEditError(_('At most %(max)s cards can be moved at once.', max=MAX_MOVE_LINES))
    lines = list(db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.id.in_(ids), DeckComponent.deck_id == deck.id)))
    if len(lines) != len(ids):
        raise DeckEditError(_('Card not found in this deck.'))
    lines = [line for line in lines if line.board_id != target.id]
    if not lines:
        return 0

    if target.kind == BOARD_COMMANDER:
        if deck.format not in COMMANDER_FORMATS:
            raise DeckEditError(_('This format has no commander zone.'))
        already = db.session.scalar(
            sa.select(sa.func.count()).select_from(DeckComponent)
            .where(DeckComponent.board_id == target.id)) or 0
        if already + len(lines) > COMMANDER_ZONE_LIMIT:
            raise DeckEditError(_('The commander zone holds at most %(max)s cards.',
                                  max=COMMANDER_ZONE_LIMIT))

    from app.services.deck_card_service import _event_lines, _states
    from_boards = {db.session.get(DeckBoard, line.board_id).name for line in lines}
    names = [line.name for line in lines]
    before = _event_lines(_states(lines))   # what an undo needs (spec S6d)
    for line in lines:
        line.board_id = target.id
    db.session.flush()
    record_event(deck.id, 'board_move', {
        'to': target.name, 'from': sorted(from_boards), 'count': len(lines),
        'cards': names[:EVENT_NAME_LIMIT], 'before': before})
    return len(lines)


def delete_board(deck, user, board, target) -> int:
    """Delete a custom board; its cards move to ``target`` first. Returns lines moved.

    A board is never deleted together with its cards. Default boards cannot be deleted
    (they can be hidden). Does not commit.
    """
    from app.i18n import _
    _check_owner(deck, user)
    board = get_board(deck, board.id)
    if board.kind != BOARD_CUSTOM:
        raise DeckEditError(_('A default board cannot be deleted. Hide it instead.'))
    target = get_board(deck, target.id) if target is not None else None
    if target is not None and target.id == board.id:
        raise DeckEditError(_('Choose another board for the cards.'))
    line_ids = list(db.session.scalars(
        sa.select(DeckComponent.id).where(DeckComponent.board_id == board.id)))
    if line_ids and target is None:
        raise DeckEditError(_('This board has cards. Choose a board to move them to.'))
    moved = 0
    if line_ids:
        for start in range(0, len(line_ids), MAX_MOVE_LINES):   # the per-request limit applies per chunk
            moved += move_lines(deck, user, line_ids[start:start + MAX_MOVE_LINES], target)
    name = board.name
    state = board_state(board)   # an undo recreates the (empty) board with the same id
    db.session.delete(board)
    db.session.flush()
    record_event(deck.id, 'board_delete', {'board': name, 'moved': moved, 'board_state': state,
                                           'to': target.name if target else None})
    return moved
