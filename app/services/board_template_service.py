"""Account-wide board templates (S6e).

A template is a board the user wants in every one of their decks, archived ones included
(owner answer Q3). Each deck gets a custom board with the template's name and values, linked by
``deck_boards.template_id``. The link holds only while the board still equals the template: when
the owner changes the board inside one deck, it becomes a deck-specific board (product decision
"Template override"). A board with cards is never deleted by a template change.

Owner answer Q1: a deck that already has a board with the template's name keeps it; it is linked
only when its values match.

Nothing here commits.
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import (BOARD_CUSTOM, DEFAULT_BOARDS, BoardTemplate, Deck, DeckBoard, DeckComponent)
from app.services.deck_edit_service import DeckEditError
from app.services.deck_history import record_event

MAX_TEMPLATES = 20
NAME_MAX = 100
VALUE_FIELDS = ('hidden', 'counts_deck', 'counts_price')
TEMPLATE_EVENT = 'template_board'     # informational: not undoable, does not block undo


def _player_id(user):
    return getattr(user, 'player_id', None)


def list_templates(user) -> list[BoardTemplate]:
    return list(db.session.scalars(
        sa.select(BoardTemplate).where(BoardTemplate.user_id == user.id)
        .order_by(BoardTemplate.position, BoardTemplate.id)))


def get_template(user, template_id) -> BoardTemplate:
    from app.i18n import _
    template = db.session.get(BoardTemplate, template_id) if template_id is not None else None
    if template is None or template.user_id != user.id:
        raise DeckEditError(_('Template not found.'))
    return template


def _owner_decks(user) -> list[Deck]:
    """Every deck of the user's player, archived ones included."""
    player_id = _player_id(user)
    if player_id is None:
        return []
    return list(db.session.scalars(sa.select(Deck).where(Deck.player_id == player_id).order_by(Deck.id)))


def _clean_name(user, name, ignore_id=None) -> str:
    from app.i18n import _
    name = (name or '').strip()
    if not name:
        raise DeckEditError(_('Name is required.'))
    if len(name) > NAME_MAX:
        raise DeckEditError(_('The name is too long.'))
    if name.lower() in {n.lower() for _k, n, _p, _c in DEFAULT_BOARDS}:
        raise DeckEditError(_('A default board already has this name.'))
    query = sa.select(BoardTemplate.id).where(
        BoardTemplate.user_id == user.id, sa.func.lower(BoardTemplate.name) == name.lower())
    if ignore_id is not None:
        query = query.where(BoardTemplate.id != ignore_id)
    if db.session.scalar(query) is not None:
        raise DeckEditError(_('You already have a template with this name.'))
    return name


def _values(obj) -> dict:
    return {field: bool(getattr(obj, field)) for field in VALUE_FIELDS}


def board_matches_template(board: DeckBoard, template: BoardTemplate) -> bool:
    return (board.kind == BOARD_CUSTOM and board.name == template.name
            and _values(board) == _values(template))


def unlink_if_different(board: DeckBoard) -> bool:
    """Keep the rule "a linked board equals its template". Returns True when the link was removed."""
    if board.template_id is None:
        return False
    template = db.session.get(BoardTemplate, board.template_id)
    if template is None or not board_matches_template(board, template):
        board.template_id = None
        return True
    return False


def _deck_board_count(deck_id) -> int:
    return db.session.scalar(sa.select(sa.func.count()).select_from(DeckBoard)
                             .where(DeckBoard.deck_id == deck_id)) or 0


def _apply_to_deck(template: BoardTemplate, deck: Deck) -> str:
    """Create or link the template's board in one deck. Returns 'added', 'linked', 'kept' or 'full'."""
    from app.services.deck_board_service import MAX_BOARDS
    existing = db.session.scalar(sa.select(DeckBoard).where(
        DeckBoard.deck_id == deck.id, sa.func.lower(DeckBoard.name) == template.name.lower()))
    if existing is not None:
        if existing.kind == BOARD_CUSTOM and _values(existing) == _values(template):
            existing.name = template.name
            existing.template_id = template.id
            return 'linked'
        return 'kept'
    if _deck_board_count(deck.id) >= MAX_BOARDS:
        return 'full'
    position = (db.session.scalar(sa.select(sa.func.max(DeckBoard.position))
                                  .where(DeckBoard.deck_id == deck.id)) or 0) + 1
    db.session.add(DeckBoard(deck_id=deck.id, name=template.name, kind=BOARD_CUSTOM, position=position,
                             template_id=template.id, **_values(template)))
    record_event(deck.id, TEMPLATE_EVENT, {'board': template.name, 'action': 'added'})
    return 'added'


def create_template(user, name, *, counts_deck=False, counts_price=False, hidden=False) -> tuple:
    """A new template, added to every deck of the user. Returns (template, {result: count})."""
    from app.i18n import _
    if len(list_templates(user)) >= MAX_TEMPLATES:
        raise DeckEditError(_('You can have at most %(max)s board templates.', max=MAX_TEMPLATES))
    name = _clean_name(user, name)
    position = (db.session.scalar(sa.select(sa.func.max(BoardTemplate.position))
                                  .where(BoardTemplate.user_id == user.id)) or 0) + 1
    template = BoardTemplate(user_id=user.id, name=name, position=position, counts_deck=bool(counts_deck),
                             counts_price=bool(counts_price), hidden=bool(hidden))
    db.session.add(template)
    db.session.flush()
    results = {'added': 0, 'linked': 0, 'kept': 0, 'full': 0}
    for deck in _owner_decks(user):
        results[_apply_to_deck(template, deck)] += 1
    db.session.flush()
    return template, results


def update_template(user, template_id, *, name=None, counts_deck=None, counts_price=None,
                    hidden=None) -> dict:
    """Change a template and every board still linked to it. Returns {'boards': n, 'unlinked': n}.

    A linked board whose deck already has another board with the new name is unlinked and keeps
    its old name; nothing is renamed over another board.
    """
    template = get_template(user, template_id)
    if name is not None and name.strip() != template.name:
        template.name = _clean_name(user, name, ignore_id=template.id)
    for field, value in (('counts_deck', counts_deck), ('counts_price', counts_price), ('hidden', hidden)):
        if value is not None:
            setattr(template, field, bool(value))
    changed = unlinked = 0
    for board in db.session.scalars(sa.select(DeckBoard).where(DeckBoard.template_id == template.id)):
        if board.name != template.name:
            clash = db.session.scalar(sa.select(DeckBoard.id).where(
                DeckBoard.deck_id == board.deck_id, DeckBoard.id != board.id,
                sa.func.lower(DeckBoard.name) == template.name.lower()))
            if clash is not None:
                board.template_id = None
                unlinked += 1
                continue
        counted_before = board.counts_deck
        board.name = template.name
        for field in VALUE_FIELDS:
            setattr(board, field, getattr(template, field))
        if board.counts_deck != counted_before:
            db.session.execute(sa.update(DeckComponent).where(DeckComponent.board_id == board.id)
                               .values(in_deck=board.counts_deck))
        record_event(board.deck_id, TEMPLATE_EVENT, {'board': template.name, 'action': 'updated'})
        changed += 1
    db.session.flush()
    return {'boards': changed, 'unlinked': unlinked}


def delete_template(user, template_id, *, remove_empty_boards=False) -> dict:
    """Delete a template. Its boards stay as deck-specific boards, or (when asked) the empty ones
    are removed. A board with cards is never removed. Returns {'kept': n, 'removed': n}."""
    template = get_template(user, template_id)
    kept = removed = 0
    for board in list(db.session.scalars(sa.select(DeckBoard).where(DeckBoard.template_id == template.id))):
        has_cards = db.session.scalar(sa.select(sa.func.count()).select_from(DeckComponent)
                                      .where(DeckComponent.board_id == board.id))
        if remove_empty_boards and not has_cards:
            record_event(board.deck_id, TEMPLATE_EVENT, {'board': board.name, 'action': 'removed'})
            db.session.delete(board)
            removed += 1
        else:
            board.template_id = None
            kept += 1
    db.session.flush()
    db.session.delete(template)
    db.session.flush()
    return {'kept': kept, 'removed': removed}
