"""A new deck with a different commander (spec S9, Requirement 7.3, owner answers Q5 and Q14).

A Commander deck with recorded games keeps its commander. The owner who wants another commander
gets a copy of the deck with the new commander. The old deck and its games stay as they are, the
new deck starts without games and as "building". Nothing here commits.
"""
from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import (BOARD_COMMANDER, DECK_STATUS_BUILDING, Card, ColorIdentity, Deck, DeckBoard,
                        DeckComponent)
from app.services.deck_edit_service import (DeckEditError, _check_name_free, can_edit, clone_deck,
                                            NAME_MAX_LENGTH)
from app.services.deck_history import record_event


def _free_name(player_id: int, base: str) -> str:
    base = base[:NAME_MAX_LENGTH - 6]
    name, n = base, 1
    while db.session.scalar(sa.select(Deck.id).where(Deck.player_id == player_id, Deck.name == name)):
        n += 1
        name = f'{base} {n}'
    return name


def new_deck_with_commander(deck: Deck, user, *, commander: str, partner: str | None,
                            color_identity: str) -> Deck:
    """Copy the deck with ``commander`` (and ``partner``) in the commander zone. Does not commit."""
    from app.i18n import _
    from app.services.deck_card_service import add_card
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    commander = (commander or '').strip()
    partner = (partner or '').strip() or None
    if not commander:
        raise DeckEditError(_('Commander is required.'))
    for label, value in ((_('The commander'), commander), (_('The partner'), partner)):
        if value and db.session.scalar(
                sa.select(Card.id).where(sa.func.lower(Card.name) == value.lower()).limit(1)) is None:
            raise DeckEditError(_('%(what)s does not exist in the database.', what=label))
    if db.session.get(ColorIdentity, color_identity) is None:
        raise DeckEditError(_('Color identity does not exist.'))

    copy = clone_deck(deck, user)
    name = _free_name(deck.player_id, f'{deck.name} ({commander})')
    _check_name_free(deck.player_id, name, ignore_deck_id=copy.id)
    copy.name = name
    copy.commander, copy.partner, copy.color_identity = commander, partner, color_identity
    copy.status = DECK_STATUS_BUILDING

    # The old commander leaves the copy's commander zone; the new one takes its place.
    board = db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == copy.id,
                                                          DeckBoard.kind == BOARD_COMMANDER))
    if board is not None:
        for line in db.session.scalars(sa.select(DeckComponent).where(DeckComponent.board_id == board.id)):
            db.session.delete(line)
        db.session.flush()
        for card_name in (commander, partner):
            if card_name:
                add_card(copy, user, card_name, board=board)
    record_event(copy.id, 'new_commander', {'from_deck_id': deck.id, 'commander': commander,
                                             'partner': partner})
    return copy
