"""Boards of a deck (S6b, design pass): create and rename custom boards, delete them with their cards, move cards.

Nothing here commits; the caller owns the transaction. Every change writes a
deck event. Only the owner may change boards (``can_edit``).
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import BOARD_COMMANDER, BOARD_CUSTOM, BOARD_MAIN, DeckBoard, DeckComponent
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


def board_label(board) -> str:
    """The name shown for a board: the main board is "Deck" (design pass), every other board its own name.

    Takes a DeckBoard or a dict with ``kind`` and ``name``. The stored name stays "Mainboard", because
    exports and backups use it.
    """
    from app.i18n import _
    kind = board.get('kind') if isinstance(board, dict) else getattr(board, 'kind', None)
    name = board.get('name') if isinstance(board, dict) else getattr(board, 'name', '')
    return _('Deck') if kind == BOARD_MAIN else (name or '')


def rename_board(deck, user, board, name) -> dict:
    """Rename a custom board. Returns ``{'name': [before, after]}`` (empty when unchanged). Does not commit.

    Custom boards work like the maybeboard: they never count toward the deck or the price, so the name is
    the only thing to change. Default boards keep their names.
    """
    from app.i18n import _
    _check_owner(deck, user)
    board = get_board(deck, board.id)
    if board.kind != BOARD_CUSTOM:
        raise DeckEditError(_('A default board cannot be renamed.'))
    new = _clean_board_name(deck, name, ignore_board_id=board.id)
    if new == board.name:
        return {}
    changed = {'name': [board.name, new]}
    board.name = new
    db.session.flush()
    record_event(deck.id, 'board_update', {'board': changed['name'][0], 'board_id': board.id,
                                           'changes': changed})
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


def set_as_commander(deck, user, line_id) -> bool:
    """Make one card line the deck's commander (card popup). Returns False when it already is.

    The line moves to the Commander board, the old commander moves to the Mainboard, a partner stays. The deck's
    commander, partner and colour identity follow (``follow_commander_board``), and a linked statistics deck
    follows the commander change like after any board edit. One undoable board move. Owner only, not while the
    deck is linked to its source. Does not commit.
    """
    from app.i18n import _
    from app.services.deck_card_service import _event_lines, _states, check_cards_editable
    from app.services.deck_edit_service import follow_commander_board
    from app.services.deck_view_service import name_keys
    check_cards_editable(deck, user)
    if deck.format not in COMMANDER_FORMATS:
        raise DeckEditError(_('This format has no commander zone.'))
    line = db.session.get(DeckComponent, int(line_id))
    if line is None or line.deck_id != deck.id:
        raise DeckEditError(_('Card not found in this deck.'))
    boards = {b.kind: b for b in deck_boards(deck.id) if b.kind in (BOARD_COMMANDER, BOARD_MAIN)}
    zone, main = boards.get(BOARD_COMMANDER), boards.get(BOARD_MAIN)
    if zone is None or main is None:
        raise DeckEditError(_('Board not found.'))
    commander_keys = name_keys(deck.commander)
    if line.board_id == zone.id and name_keys(line.name) & commander_keys:
        return False
    if (line.count or 1) > 1:
        raise DeckEditError(_('Only one copy can be the commander. Set the quantity to 1 first.'))

    on_zone = list(db.session.scalars(sa.select(DeckComponent).where(DeckComponent.board_id == zone.id)))
    moving = []
    if line.board_id != zone.id:
        # The old commander makes room; the partner stays.
        moving = [ln for ln in on_zone if name_keys(ln.name) & commander_keys] + [line]
        if len(on_zone) - (len(moving) - 1) + 1 > COMMANDER_ZONE_LIMIT:
            raise DeckEditError(_('The commander zone holds at most %(max)s cards.', max=COMMANDER_ZONE_LIMIT))
    if moving:
        from_boards = {db.session.get(DeckBoard, ln.board_id).name for ln in moving}
        before = _event_lines(_states(moving))   # one undo puts every moved line back
        for ln in moving:
            ln.board_id = main.id if ln is not line else zone.id
        db.session.flush()
        record_event(deck.id, 'board_move', {
            'to': zone.name, 'from': sorted(from_boards), 'count': len(moving),
            'cards': [ln.name for ln in moving][:EVENT_NAME_LIMIT], 'before': before, 'set_commander': True})
    return follow_commander_board(deck, prefer=line.name) or bool(moving)


def delete_board(deck, user, board) -> int:
    """Delete a custom board together with its cards (owner decision, design pass). Returns the lines deleted.

    Default boards cannot be deleted. One event holds the board and its lines, so one undo brings both back.
    A board with cards cannot be deleted while the deck is linked (its cards are locked then). Does not commit.
    """
    from app.i18n import _
    from app.models import DeckComponentTag
    from app.services.deck_card_service import _states, check_cards_editable
    _check_owner(deck, user)
    board = get_board(deck, board.id)
    if board.kind != BOARD_CUSTOM:
        raise DeckEditError(_('A default board cannot be deleted.'))
    lines = list(db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.board_id == board.id).order_by(DeckComponent.id)))
    if lines:
        check_cards_editable(deck, user)
    states = _states(lines)
    names = [line.name for line in lines]
    if lines:
        db.session.execute(sa.delete(DeckComponentTag).where(
            DeckComponentTag.deck_component_id.in_([line.id for line in lines])))
        for line in lines:
            db.session.delete(line)
        db.session.flush()
    name = board.name
    state = board_state(board)   # an undo recreates the board with the same id, then its lines
    db.session.delete(board)
    db.session.flush()
    record_event(deck.id, 'board_delete', {'board': name, 'deleted': len(lines), 'board_state': state,
                                           'lines': states, 'cards': names[:EVENT_NAME_LIMIT]})
    return len(lines)
