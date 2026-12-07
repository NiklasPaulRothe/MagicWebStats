"""Editing the cards of a deck (S6c): add, quantity, remove, printing, categories, bulk edits.

Nothing here commits; the caller owns the transaction. Every change writes a deck event that
holds the state of the touched lines *before* the change, so S6d can undo it.

Rules (owner answers): only the owner edits; a deck that is linked to an external source is
locked for card edits until it is detached (collection status, finish and language stay
editable); the same card may be on several lines with different printings; the owned-first
rule picks the printing only when a card is added.
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import (BOARD_MAIN, Card, DeckBoard, DeckComponent, DeckComponentCategory,
                        DeckComponentTag)
from app.services.deck_edit_service import DeckEditError, can_edit, commander_guarded
from app.services.deck_history import record_event

MAX_LINES_PER_DECK = 5000
MAX_QUANTITY = 999
MAX_BULK_LINES = 500
CATEGORY_MAX_LENGTH = 60
MAX_CATEGORIES_PER_CARD = 10
EVENT_LINE_LIMIT = MAX_BULK_LINES   # a request edits at most this many lines, so a before-state is never cut
DEFAULT_FINISH = 'Normal'
DEFAULT_LANGUAGE = 'EN'


def is_linked(deck) -> bool:
    """True when the deck is linked to an external source (its cards come from there)."""
    return bool(deck.decklist or deck.archidekt_id)


def _check_owner(deck, user) -> None:
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))


def check_cards_editable(deck, user) -> None:
    """Owner only, and not while the deck is linked (owner answer Q3)."""
    from app.i18n import _
    _check_owner(deck, user)
    if is_linked(deck):
        raise DeckEditError(_('This deck is linked to its source. Detach it to edit its cards.'))


# --- line state for events ---------------------------------------------------------------

def line_tag_ids(line_ids) -> dict[int, list[int]]:
    """Card tag ids per line id (S6e)."""
    ids = [i for i in line_ids if i is not None]
    out: dict[int, list[int]] = {i: [] for i in ids}
    if ids:
        for line_id, tag_id in db.session.execute(
                sa.select(DeckComponentTag.deck_component_id, DeckComponentTag.tag_id)
                .where(DeckComponentTag.deck_component_id.in_(ids))
                .order_by(DeckComponentTag.tag_id)):
            out[line_id].append(tag_id)
    return out


def line_state(line: DeckComponent, board_name: str | None = None, tags: list | None = None) -> dict:
    """What an undo needs to rebuild a line."""
    if tags is None:
        db.session.flush()
        tags = line_tag_ids([line.id]).get(line.id, [])
    return {
        'line_id': line.id, 'card_id': line.card_id, 'name': line.name, 'count': line.count,
        'board_id': line.board_id, 'board': board_name,
        'finish': line.physical_finish, 'language': line.physical_language,
        'status': line.physical_status,
        'categories': [c.category for c in sorted(line.categories, key=lambda c: c.position)],
        'tags': list(tags),
    }


def _states(lines) -> list[dict]:
    if not lines:
        return []
    db.session.flush()
    names = {b.id: b.name for b in db.session.scalars(
        sa.select(DeckBoard).where(DeckBoard.id.in_({line.board_id for line in lines})))}
    tags = line_tag_ids([line.id for line in lines])
    return [line_state(line, names.get(line.board_id), tags.get(line.id, [])) for line in lines]


def write_line_tags(line: DeckComponent, tag_ids) -> None:
    """Set the line's tags to ``tag_ids`` (ids of tags that no longer exist are skipped)."""
    from app.models import CardTag
    wanted = {int(t) for t in tag_ids or []}
    if wanted:
        wanted &= set(db.session.scalars(sa.select(CardTag.id).where(CardTag.id.in_(wanted))))
    db.session.flush()
    current = set(db.session.scalars(sa.select(DeckComponentTag.tag_id)
                                     .where(DeckComponentTag.deck_component_id == line.id)))
    if current - wanted:
        db.session.execute(sa.delete(DeckComponentTag).where(
            DeckComponentTag.deck_component_id == line.id, DeckComponentTag.tag_id.in_(current - wanted)))
    for tag_id in sorted(wanted - current):
        db.session.add(DeckComponentTag(deck_component_id=line.id, tag_id=tag_id))


def absent_lines(line_ids) -> dict:
    """Before-state of lines that did not exist yet (an undo removes them)."""
    return {'lines': [{'line_id': i, 'absent': True} for i in line_ids], 'total': len(line_ids)}


def absent_lines(line_ids) -> dict:
    """Before-state of lines that did not exist yet (an undo removes them)."""
    return {'lines': [{'line_id': i, 'absent': True} for i in line_ids], 'total': len(line_ids)}


def _event_lines(states: list[dict]) -> dict:
    return {'lines': states[:EVENT_LINE_LIMIT], 'total': len(states)}


# --- looking lines and boards up ----------------------------------------------------------

def _get_lines(deck, line_ids) -> list[DeckComponent]:
    """The lines (all of this deck), or a DeckEditError. All or nothing."""
    from app.i18n import _
    try:
        ids = sorted({int(i) for i in line_ids})
    except (TypeError, ValueError):
        raise DeckEditError(_('Card not found in this deck.'))
    if not ids:
        raise DeckEditError(_('No cards selected.'))
    if len(ids) > MAX_BULK_LINES:
        raise DeckEditError(_('At most %(max)s cards can be edited at once.', max=MAX_BULK_LINES))
    lines = list(db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.id.in_(ids), DeckComponent.deck_id == deck.id)))
    if len(lines) != len(ids):
        raise DeckEditError(_('Card not found in this deck.'))
    return lines


def _main_board(deck) -> DeckBoard:
    return db.session.scalar(sa.select(DeckBoard).where(
        DeckBoard.deck_id == deck.id, DeckBoard.kind == BOARD_MAIN))


def _line_count(deck) -> int:
    return db.session.scalar(
        sa.select(sa.func.count()).select_from(DeckComponent).where(DeckComponent.deck_id == deck.id)) or 0


def _check_quantity(quantity) -> int:
    from app.i18n import _
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        raise DeckEditError(_('The quantity must be a number from 1 to %(max)s.', max=MAX_QUANTITY))
    if not 1 <= quantity <= MAX_QUANTITY:
        raise DeckEditError(_('The quantity must be a number from 1 to %(max)s.', max=MAX_QUANTITY))
    return quantity


# --- default printing (C5, owned first) ---------------------------------------------------

def choose_default_printing(player_id: int | None, printings: list[Card]) -> Card:
    """Owned-first rule: an owned copy not assigned to another deck (oldest first), then the
    oldest owned printing, then the newest non-promo printing when nothing is owned."""
    owned_free, owned_any = [], []
    if player_id is not None:
        from app.services.collection_service import _player_claimed_pools, _player_owned_pools
        owned, claimed = _player_owned_pools(player_id), _player_claimed_pools(player_id)
        for card in printings:
            have = sum(n for key, n in owned.items() if key[0] == card.id)
            used = sum(n for key, n in claimed.items() if key[0] == card.id)
            if have > 0:
                owned_any.append(card)
                if have > used:
                    owned_free.append(card)

    def oldest(cards):
        return min(cards, key=lambda c: (c.released_at is None, c.released_at or 0, c.id))

    if owned_free:
        return oldest(owned_free)
    if owned_any:
        return oldest(owned_any)
    english = [c for c in printings if (c.lang or 'en').lower() == 'en'] or printings
    regular = [c for c in english if not c.promo] or english
    return max(regular, key=lambda c: (c.released_at is not None, c.released_at or 0, c.id))


# --- add, quantity, remove ---------------------------------------------------------------

@commander_guarded
def add_card(deck, user, name, *, board=None, quantity=1, card_id=None) -> DeckComponent:
    """Add a card by name, or a chosen printing by ``card_id`` (card search, S7). A line with the
    same printing, finish, language and board gets the quantity added; otherwise a new line is
    created. Without ``card_id`` the owned-first rule picks the printing. Does not commit."""
    from app.i18n import _
    check_cards_editable(deck, user)
    quantity = _check_quantity(quantity)
    if card_id:
        chosen = db.session.get(Card, card_id)
        if chosen is None:
            raise DeckEditError(_('This card does not exist in the database.'))
        printings = [chosen]
    else:
        name = (name or '').strip()
        if not name:
            raise DeckEditError(_('Name is required.'))
        printings = list(db.session.scalars(
            sa.select(Card).where(sa.func.lower(Card.name) == name.lower())))
        if not printings:
            raise DeckEditError(_('This card does not exist in the database.'))
    board = board or _main_board(deck)
    if board is None or board.deck_id != deck.id:
        raise DeckEditError(_('Board not found.'))

    card = printings[0] if card_id else choose_default_printing(getattr(user, 'player_id', None), printings)
    same = db.session.scalar(sa.select(DeckComponent).where(
        DeckComponent.deck_id == deck.id, DeckComponent.card_id == card.id,
        DeckComponent.board_id == board.id,
        sa.func.lower(DeckComponent.physical_finish) == DEFAULT_FINISH.lower(),
        sa.func.lower(DeckComponent.physical_language) == DEFAULT_LANGUAGE.lower()).limit(1))
    if same is not None:
        before = _states([same])
        same.count = min((same.count or 0) + quantity, MAX_QUANTITY)
        record_event(deck.id, 'card_add', {'merged': True, 'name': same.name, 'card_id': card.id,
                                           'board': board.name, 'quantity': quantity,
                                           'before': _event_lines(before)})
        return same
    if _line_count(deck) >= MAX_LINES_PER_DECK:
        raise DeckEditError(_('A deck can have at most %(max)s card lines.', max=MAX_LINES_PER_DECK))
    line = DeckComponent(
        deck_id=deck.id, card_id=card.id, name=card.name, count=quantity, board_id=board.id,
        in_deck=board.counts_deck,   # a write: the hook keeps in_deck equal to the board's flag
        physical_status='unset', physical_finish=DEFAULT_FINISH, physical_language=DEFAULT_LANGUAGE)
    db.session.add(line)
    db.session.flush()
    record_event(deck.id, 'card_add', {'merged': False, 'line_id': line.id, 'name': card.name,
                                       'card_id': card.id, 'board': board.name, 'quantity': quantity,
                                       'before': absent_lines([line.id])})
    return line


@commander_guarded
def set_quantity(deck, user, line_id, quantity) -> None:
    """Change one line's quantity. Does not commit."""
    check_cards_editable(deck, user)
    quantity = _check_quantity(quantity)
    line = _get_lines(deck, [line_id])[0]
    if line.count == quantity:
        return
    before = _states([line])
    line.count = quantity
    record_event(deck.id, 'card_quantity', {'name': line.name, 'old': before[0]['count'],
                                            'new': quantity, 'before': _event_lines(before)})


@commander_guarded
def remove_lines(deck, user, line_ids) -> int:
    """Remove lines (their categories and collection marks go with them). Returns how many."""
    check_cards_editable(deck, user)
    lines = _get_lines(deck, line_ids)
    before = _states(lines)
    names = [line.name for line in lines]
    db.session.execute(sa.delete(DeckComponentTag).where(
        DeckComponentTag.deck_component_id.in_([line.id for line in lines])))
    for line in lines:
        db.session.delete(line)
    db.session.flush()
    record_event(deck.id, 'card_remove', {'count': len(lines), 'cards': names[:EVENT_LINE_LIMIT],
                                          'before': _event_lines(before)})
    return len(lines)


# --- printing per line (C4) ---------------------------------------------------------------

def _same_card_printing(line: DeckComponent, card_id) -> Card:
    from app.i18n import _
    new = db.session.get(Card, card_id) if card_id else None
    if new is None:
        raise DeckEditError(_('Chosen printing not found.'))
    old = db.session.get(Card, line.card_id) if line.card_id else None
    if old is not None and new.oracle_id != old.oracle_id:
        raise DeckEditError(_('Printing does not match the card.'))
    return new


def change_printing(deck, user, line_id, card_id) -> None:
    """Choose the printing of ONE line. Quantity, board, categories and mark stay. No commit."""
    check_cards_editable(deck, user)
    line = _get_lines(deck, [line_id])[0]
    new = _same_card_printing(line, card_id)
    if line.card_id == new.id:
        return
    old_id = line.card_id
    before = _event_lines(_states([line]))
    line.card_id = new.id
    record_event(deck.id, 'printing_change', {'line_id': line.id, 'name': line.name,
                                              'old_card_id': old_id, 'new_card_id': new.id,
                                              'before': before})


def add_printing(deck, user, line_id, card_id) -> DeckComponent:
    """Add another printing of the same card: a new line with quantity 1 on the same board,
    with the same categories. Does not commit."""
    from app.i18n import _
    check_cards_editable(deck, user)
    line = _get_lines(deck, [line_id])[0]
    new = _same_card_printing(line, card_id)
    if _line_count(deck) >= MAX_LINES_PER_DECK:
        raise DeckEditError(_('A deck can have at most %(max)s card lines.', max=MAX_LINES_PER_DECK))
    copy = DeckComponent(
        deck_id=deck.id, card_id=new.id, name=line.name, count=1, board_id=line.board_id,
        physical_status='unset', physical_finish=line.physical_finish,
        physical_language=line.physical_language)
    copy.categories = [DeckComponentCategory(category=c.category, position=c.position)
                       for c in line.categories]
    db.session.add(copy)
    db.session.flush()
    write_line_tags(copy, line_tag_ids([line.id]).get(line.id, []))
    record_event(deck.id, 'card_add', {'merged': False, 'line_id': copy.id, 'name': copy.name,
                                       'card_id': new.id, 'board': None, 'quantity': 1,
                                       'from_line_id': line.id, 'before': absent_lines([copy.id])})
    return copy


# --- categories (C6) ----------------------------------------------------------------------

def clean_categories(categories) -> list[str]:
    """Trimmed, de-duplicated (case-insensitive) categories; at most 10, 1 to 60 characters each."""
    from app.i18n import _
    seen, result = set(), []
    for raw in categories or []:
        name = (raw or '').strip()
        if not name:
            continue
        if len(name) > CATEGORY_MAX_LENGTH:
            raise DeckEditError(_('A category name can have at most %(max)s characters.',
                                  max=CATEGORY_MAX_LENGTH))
        if name.lower() not in seen:
            seen.add(name.lower())
            result.append(name)
    if len(result) > MAX_CATEGORIES_PER_CARD:
        raise DeckEditError(_('A card can have at most %(max)s categories.', max=MAX_CATEGORIES_PER_CARD))
    return result


def _write_categories(line: DeckComponent, categories: list[str]) -> None:
    line.categories = [DeckComponentCategory(category=name, position=index)
                       for index, name in enumerate(categories)]


def set_categories(deck, user, line_ids, categories) -> int:
    """Replace the categories of the lines (first = primary). Returns the number of lines."""
    check_cards_editable(deck, user)
    categories = clean_categories(categories)
    lines = _get_lines(deck, line_ids)
    before = _states(lines)
    for line in lines:
        _write_categories(line, categories)
    db.session.flush()
    data = {'categories': categories, 'count': len(lines), 'before': _event_lines(before)}
    if len(lines) == 1:
        data['name'] = lines[0].name           # one card (the card popup): the history names it
    record_event(deck.id, 'category_set', data)
    return len(lines)


def set_line_categories(deck, user, line_id, categories) -> bool:
    """Replace the categories of one line from the card popup (first = main). Returns False when nothing changed.

    Removing the main category makes the next one the main; the others keep their order. Undoable.
    """
    from app.i18n import _
    check_cards_editable(deck, user)
    lines = _get_lines(deck, [line_id])
    if not lines:
        raise DeckEditError(_('Card not found in this deck.'))
    cleaned = clean_categories(categories)
    current = [c.category for c in sorted(lines[0].categories, key=lambda c: c.position)]
    if cleaned == current:
        return False
    set_categories(deck, user, [line_id], cleaned)
    return True


def rename_category(deck, user, old, new) -> int:
    """Rename a category on every line of the deck. A line that already has the new name
    just loses the old one. Returns the number of lines changed."""
    from app.i18n import _
    check_cards_editable(deck, user)
    old = (old or '').strip()
    new = clean_categories([new])
    if not old or not new:
        raise DeckEditError(_('Name is required.'))
    new = new[0]
    lines = [line for line in db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.deck_id == deck.id))
        if any(c.category == old for c in line.categories)]
    before = _states(lines)
    for line in lines:
        names = [c.category for c in sorted(line.categories, key=lambda c: c.position)]
        renamed = [new if n == old else n for n in names]
        _write_categories(line, clean_categories(renamed))
    db.session.flush()
    if lines:
        record_event(deck.id, 'category_rename', {'old': old, 'new': new, 'count': len(lines),
                                                  'before': _event_lines(before)})
    return len(lines)


def remove_category(deck, user, name) -> int:
    """Remove a category from every line of the deck. Returns the number of lines changed."""
    check_cards_editable(deck, user)
    name = (name or '').strip()
    lines = [line for line in db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.deck_id == deck.id))
        if any(c.category == name for c in line.categories)]
    before = _states(lines)
    for line in lines:
        names = [c.category for c in sorted(line.categories, key=lambda c: c.position) if c.category != name]
        _write_categories(line, names)
    db.session.flush()
    if lines:
        record_event(deck.id, 'category_remove', {'name': name, 'count': len(lines),
                                                  'before': _event_lines(before)})
    return len(lines)


# --- finish and language (collection fields; allowed on linked decks) ----------------------

def set_finish_language(deck, user, line_ids, *, finish=None, language=None) -> int:
    """Set finish and/or language of the lines. These belong to the collection mark, so they stay
    editable on a linked deck. Does not commit."""
    from app.i18n import _
    _check_owner(deck, user)
    finish = (finish or '').strip() or None
    language = (language or '').strip() or None
    if finish is None and language is None:
        raise DeckEditError(_('Nothing to change.'))
    lines = _get_lines(deck, line_ids)
    before = _states(lines)
    for line in lines:
        if finish is not None:
            line.physical_finish = finish
        if language is not None:
            line.physical_language = language
    db.session.flush()
    record_event(deck.id, 'collection_mark', {'finish': finish, 'language': language, 'count': len(lines),
                                              'before': _event_lines(before)})
    return len(lines)
