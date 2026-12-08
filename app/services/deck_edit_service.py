"""Deck editing rules (S6a): who may edit or see a deck, create, update, delete, clone, detach.

Nothing here commits; the caller owns the transaction. Every change writes a
deck event (the audit log entry is written by the route, as elsewhere).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import sqlalchemy as sa
from flask_login import current_user

from app import db
from app.auth import is_admin
from app.models import (
    DECK_FORMATS, DECK_STATUSES, VISIBILITIES, VISIBILITY_PRIVATE, VISIBILITY_SITE, Card, ColorIdentity, Deck,
    CardFace, DeckBoard, DeckComponent, DeckComponentCategory, DeckTag, TAG_SOURCE_USER,
    User,
)
from app.services.deck_history import record_event

NOTES_MAX_LENGTH = 20000
NAME_MAX_LENGTH = 255


class DeckEditError(Exception):
    """A rule was broken. ``str(error)`` is a translated message fit for the user."""


def _player_id(user) -> int | None:
    return getattr(user, 'player_id', None)


def is_owner(deck: Deck, user) -> bool:
    """True when the user's player owns the deck."""
    player_id = _player_id(user)
    return player_id is not None and deck.player_id == player_id


def can_edit(deck: Deck, user) -> bool:
    """Only the owner edits a deck. Maintainers and admins get no extra edit right."""
    return is_owner(deck, user)


def visibility_of(deck) -> str:
    """A decklist's visibility; a statistics deck has the visibility of its linked list, else site-wide (12.8)."""
    from app.models import StatsDeck
    if isinstance(deck, StatsDeck):
        from app.services.deck_link_service import decklist_of
        deck = decklist_of(deck)
        if deck is None:
            return VISIBILITY_SITE
    return deck.visibility


def can_view_cards(deck, user) -> bool:
    """Privacy rule: a private deck hides its card list from everyone but owner and admins."""
    if visibility_of(deck) != VISIBILITY_PRIVATE:
        return True
    return is_owner(deck, user) or is_admin(user)


def visible_deck_ids_clause(user):
    """SQL condition: decks whose card list ``user`` may see (for card-derived statistics)."""
    clause = Deck.visibility != VISIBILITY_PRIVATE
    if is_admin(user):
        return sa.true()
    player_id = _player_id(user)
    if player_id is not None:
        clause = sa.or_(clause, Deck.player_id == player_id)
    return clause


def _clean_name(name) -> str:
    from app.i18n import _
    name = (name or '').strip()
    if not name:
        raise DeckEditError(_('Name is required.'))
    if len(name) > NAME_MAX_LENGTH:
        raise DeckEditError(_('The name is too long.'))
    return name


def _check_name_free(player_id: int, name: str, ignore_deck_id: int | None = None,
                     stats_deck_id: int | None = None) -> None:
    """No other decklist and no other statistics deck of the player has the name (the linked statistics deck
    follows the list's name). ``stats_deck_id``: a statistics deck whose name does not count."""
    from app.i18n import _
    from app.models import StatsDeck
    query = sa.select(Deck.id).where(Deck.player_id == player_id, Deck.name == name)
    if ignore_deck_id is not None:
        query = query.where(Deck.id != ignore_deck_id)
    stats = sa.select(StatsDeck.id).where(StatsDeck.player_id == player_id, StatsDeck.name == name)
    if ignore_deck_id is not None:
        stats = stats.where(sa.or_(StatsDeck.decklist_id.is_(None), StatsDeck.decklist_id != ignore_deck_id))
    if stats_deck_id is not None:
        stats = stats.where(StatsDeck.id != stats_deck_id)
    with db.session.no_autoflush:
        taken = db.session.scalar(query) is not None or db.session.scalar(stats.limit(1)) is not None
    if taken:
        raise DeckEditError(_('You already have a deck with this name.'))


def _name_taken(player_id: int, name: str) -> bool:
    from app.services.deck_link_service import stats_name_taken
    return db.session.scalar(sa.select(Deck.id).where(
        Deck.player_id == player_id, Deck.name == name)) is not None or stats_name_taken(player_id, name)


def unique_copy_name(player_id: int, name: str) -> str:
    """'<name> copy', then '<name> copy 2', ... until the player has no deck of that name."""
    from app.i18n import _
    base = _('%(name)s copy', name=name)[:NAME_MAX_LENGTH - 6]
    candidate, number = base, 1
    while _name_taken(player_id, candidate):
        number += 1
        candidate = f'{base} {number}'
    return candidate


def _check_choice(value, allowed, message: str):
    if value not in allowed:
        raise DeckEditError(message)
    return value


WUBRG = 'WUBRG'


def identity_of(*card_names) -> dict:
    """The colour identity that is the sum of the identities of the named cards.

    Izzet and Dimir together are Grixis: blue, red and black. Returns ``{'name', 'letters', 'imgs',
    'known': [bool per non-empty name]}``; ``name`` is None when a name is not a card or the sum has no
    colour identity row. Blank names are skipped.
    """
    from app.services.my_decks_service import _color_lookup
    from app.models import CardColorIdentity
    letters, known = set(), []
    for raw in card_names:
        card_name = (raw or '').strip()
        if not card_name:
            continue
        ids = db.session.scalars(sa.select(Card.id).where(Card.name == card_name)).all()
        known.append(bool(ids))
        if ids:
            letters.update(db.session.scalars(
                sa.select(CardColorIdentity.color).where(CardColorIdentity.card_id.in_(ids))))
    ordered = ''.join(c for c in WUBRG if c in letters)
    lookup = _color_lookup()
    if not known or not all(known):
        return {'name': None, 'letters': ordered, 'imgs': [], 'known': known}
    if not ordered:
        colorless = lookup.get('\x00colorless', {})
        return {'name': 'Colorless', 'letters': '', 'imgs': colorless.get('imgs', []), 'known': known}
    for found, info in lookup.items():
        if info['letters'] == ordered and not found.startswith('\x00'):
            return {'name': found, 'letters': ordered, 'imgs': info['imgs'], 'known': known}
    return {'name': None, 'letters': ordered, 'imgs': [], 'known': known}


def create_deck(user, *, name, commander, color_identity=None, partner=None,
                format='Commander', visibility='site', stats_deck=True, name_of_stats_deck=None) -> Deck:
    """Create an empty deck for the user's player. Does not commit.

    Without ``color_identity`` it is the sum of the commander's and the partner's (``identity_of``).
    ``stats_deck``: also create a linked statistics deck (the page asks, decoupling plan 12.8).
    ``name_of_stats_deck``: the id of the statistics deck the list is made for, whose name it may share."""
    from app.i18n import _
    player_id = _player_id(user)
    if player_id is None:
        raise DeckEditError(_('Your account is not linked to a player yet.'))
    name = _clean_name(name)
    commander = (commander or '').strip()
    if not commander:
        raise DeckEditError(_('Commander is required.'))
    if db.session.scalar(sa.select(Card.id).where(Card.name == commander).limit(1)) is None:
        raise DeckEditError(_('The commander does not exist in the database.'))
    partner = (partner or '').strip() or None
    if partner and db.session.scalar(sa.select(Card.id).where(Card.name == partner).limit(1)) is None:
        raise DeckEditError(_('The partner does not exist in the database.'))
    if not color_identity:
        color_identity = identity_of(commander, partner)['name']
    if color_identity is None or db.session.get(ColorIdentity, color_identity) is None:
        raise DeckEditError(_('Color identity does not exist.'))
    _check_choice(format, DECK_FORMATS, _('Unknown format.'))
    _check_choice(visibility, VISIBILITIES, _('Unknown visibility.'))
    _check_name_free(player_id, name, stats_deck_id=name_of_stats_deck)

    deck = Deck(name=name, commander=commander, partner=partner, color_identity=color_identity,
                player_id=player_id, format=format, visibility=visibility, active=True,
                version=1, patch=0, change=0,
                last_rework=sa.func.current_date(), last_patch=sa.func.current_date(),
                last_change=sa.func.current_date())
    db.session.add(deck)
    db.session.flush()
    record_event(deck.id, 'create', {'name': name, 'format': format, 'visibility': visibility})
    # The chosen commander (and partner) is a card of the deck: it goes on the commander board.
    from app.models import BOARD_COMMANDER
    from app.services.deck_card_service import add_card
    board = db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id,
                                                          DeckBoard.kind == BOARD_COMMANDER))
    for card_name in (commander, partner):
        if card_name and board is not None:
            line = add_card(deck, user, card_name, board=board)
            # The deck image is the commander's (the printing the deck uses) from the start.
            if card_name == commander and deck.image_uri is None and line.card_id:
                face = db.session.scalar(sa.select(CardFace.image_uri).where(
                    CardFace.card_id == line.card_id, CardFace.face_index == 0))
                deck.image_uri = face or db.session.scalar(sa.select(CardFace.image_uri).where(
                    CardFace.card_id == line.card_id, CardFace.image_uri.is_not(None)).limit(1))
    db.session.flush()
    if stats_deck:
        from app.services.deck_link_service import create_stats_deck
        create_stats_deck(deck)
    return deck


def update_details(deck: Deck, user, *, name=None, status=None, format=None, notes=None,
                   visibility=None) -> dict:
    """Change the deck's details. A None argument leaves the field alone.

    Returns the changed fields as ``{field: [before, after]}`` and records one event.
    Does not commit.
    """
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    new = {}
    if name is not None:
        new['name'] = _clean_name(name)
        _check_name_free(deck.player_id, new['name'], ignore_deck_id=deck.id)
    if status is not None:
        new['status'] = _check_choice(status, DECK_STATUSES, _('Unknown status.'))
    if format is not None:
        new['format'] = _check_choice(format, DECK_FORMATS, _('Unknown format.'))
    if visibility is not None:
        new['visibility'] = _check_choice(visibility, VISIBILITIES, _('Unknown visibility.'))
    if notes is not None:
        notes = notes.strip()
        if len(notes) > NOTES_MAX_LENGTH:
            raise DeckEditError(_('The note is too long.'))
        new['notes'] = notes or None

    # The status "Archived" (stored as 'retired') is the Archive button: choosing it archives the list, choosing
    # another status brings an archived list back. The linked statistics deck is not touched (its own setting).
    if 'status' in new and new['status'] != deck.status:
        from app.models import DECK_STATUS_RETIRED
        new['active'] = new['status'] != DECK_STATUS_RETIRED

    changed = {}
    for field, value in new.items():
        before = getattr(deck, field)
        if before != value:
            changed[field] = [before, value]
            setattr(deck, field, value)
    if changed:
        # The values are kept in full so an undo can restore them (including the note). The
        # history is visible to the owner and admins only (S6d).
        record_event(deck.id, 'details', changed)
    return changed


BUDGET_MAX = 1_000_000


def parse_budget(raw) -> Decimal | None:
    """A budget typed by the owner: ``''`` means none; a comma or a point may be the decimal mark."""
    from app.i18n import _
    text = (str(raw) if raw is not None else '').strip().replace(',', '.')
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise DeckEditError(_('The budget must be a number.'))
    if not value.is_finite() or value < 0 or value > BUDGET_MAX:
        raise DeckEditError(_('The budget must be between 0 and %(max)s.', max=BUDGET_MAX))
    return value.quantize(Decimal('0.01'))


def set_budget(deck: Deck, user, raw) -> bool:
    """Set or clear the optional budget in EUR (S11a). A warning only, not part of the undo history.

    Does not commit. Returns True when the value changed.
    """
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    value = parse_budget(raw)
    before = Decimal(str(deck.budget_eur)) if deck.budget_eur is not None else None
    if before == value:
        return False
    deck.budget_eur = value
    return True


def game_count(deck_id: int) -> int:
    """Recorded games of the deck's linked statistics deck (decoupling plan 12.3)."""
    from app.services.deck_link_service import game_count as linked_game_count
    return linked_game_count(deck_id)


STATS_ACTIONS = ('keep', 'archive', 'delete')


def delete_deck(deck: Deck, user, stats_action: str = 'keep') -> str:
    """Delete a decklist. Returns its name. Does not commit.

    A decklist has no games (decoupling plan 12.8), so it can always be deleted. Its linked statistics deck and
    its games stay; ``stats_action`` says what happens to that deck: ``'keep'`` (as it is), ``'archive'``, or
    ``'delete'``, which only deletes a statistics deck without games (one with games is kept).
    """
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    if stats_action not in STATS_ACTIONS:
        raise DeckEditError(_('Unknown choice for the statistics deck.'))
    name = deck.name
    from app.services.deck_link_service import release_stats_deck
    release_stats_deck(deck, stats_action)
    db.session.delete(deck)
    return name


def clone_deck(deck: Deck, user, stats_deck: bool = False) -> Deck:
    """Copy one of the user's own decks: boards, cards, printings, categories and tags.

    Not copied: games, versions, events, the link to a source, collection marks.
    The copy is local, so imported tags become the owner's own tags. ``stats_deck``: the copy also gets a
    linked statistics deck (the page asks, decoupling plan 12.8). Does not commit.
    """
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    copy = Deck(
        name=unique_copy_name(deck.player_id, deck.name), commander=deck.commander,
        partner=deck.partner, color_identity=deck.color_identity, player_id=deck.player_id,
        image_uri=deck.image_uri, format=deck.format, status=deck.status,
        visibility=deck.visibility, notes=deck.notes, active=True, folder_id=deck.folder_id,
        version=1, patch=0, change=0,
        last_rework=sa.func.current_date(), last_patch=sa.func.current_date(),
        last_change=sa.func.current_date())
    db.session.add(copy)
    db.session.flush()   # the Deck hook creates the default boards

    new_boards = {(b.kind, b.name): b for b in db.session.scalars(
        sa.select(DeckBoard).where(DeckBoard.deck_id == copy.id))}
    board_map = {}
    for board in db.session.scalars(sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id)):
        target = new_boards.get((board.kind, board.name))
        if target is None and board.kind != 'custom':
            target = next((b for b in new_boards.values() if b.kind == board.kind), None)
        if target is None:
            target = DeckBoard(deck_id=copy.id, name=board.name, kind=board.kind)
            db.session.add(target)
        target.position, target.hidden = board.position, board.hidden
        target.counts_deck, target.counts_price = board.counts_deck, board.counts_price
        target.template_id = None     # board templates are gone (design pass)
        board_map[board.id] = target
    db.session.flush()

    line_pairs = []
    for line in db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == deck.id)):
        new_line = DeckComponent(
            deck_id=copy.id, card_id=line.card_id, count=line.count, name=line.name,
            in_deck=board_map[line.board_id].counts_deck, board_id=board_map[line.board_id].id,
            physical_status='unset', physical_finish=line.physical_finish,
            physical_language=line.physical_language)
        new_line.categories = [DeckComponentCategory(category=c.category, position=c.position)
                               for c in line.categories]
        db.session.add(new_line)
        line_pairs.append((line, new_line))
    for tag in db.session.scalars(sa.select(DeckTag).where(DeckTag.deck_id == deck.id)):
        db.session.add(DeckTag(deck_id=copy.id, tag=tag.tag, source=TAG_SOURCE_USER))
    db.session.flush()
    # Card tags (S6e): global tags are shared, the deck's own tags are copied to the new deck.
    from app.services.card_tag_service import copy_line_tags
    copy_line_tags({old.id: new.id for old, new in line_pairs}, deck.id, copy.id, getattr(user, 'id', None))
    record_event(copy.id, 'clone', {'from_deck_id': deck.id})
    if stats_deck:
        from app.services.deck_link_service import create_stats_deck
        create_stats_deck(copy)
    return copy


def detach_deck(deck: Deck, user) -> None:
    """Clear the link to the external source. Cards, marks and categories stay. Does not commit."""
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    if not deck.decklist and not deck.archidekt_id:
        raise DeckEditError(_('This deck is not linked to a source.'))
    record_event(deck.id, 'detach', {'decksite': deck.decksite})
    deck.decklist = None
    deck.decksite = None
    deck.archidekt_id = None


# --- The commander follows the commander board (decoupling plan 12.9) ------------------------------
# A decklist has no games, so nothing locks its commander any more. Every edit that can change the
# Commander board updates the deck's commander, partner and colour identity from it: the first card is
# the commander (the current commander stays first while it is on the board), a second card the partner,
# the colour identity is the sum of the two. An empty board leaves the names alone. A changed commander
# breaks the link to the statistics deck and spawns a new one (deck_link_service.commander_changed).

def commander_board_names(deck_id: int) -> list[str]:
    """The card names on the Commander board, in the order they were added, without repeats."""
    names = db.session.scalars(
        sa.select(DeckComponent.name)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(DeckComponent.deck_id == deck_id, DeckBoard.kind == 'commander')
        .order_by(DeckComponent.id)).all()
    out = []
    for name in names:
        if name and name not in out:
            out.append(name)
    return out


def follow_commander_board(deck: Deck, automatic: bool = False, prefer: str | None = None) -> bool:
    """Take the commander, partner and colour identity from the Commander board. Returns True on a change.

    Only for formats with Commander rules and a non-empty board. ``automatic``: the board came from a source site
    (a reload, possibly the nightly one); a new commander then only unlinks the statistics deck. ``prefer``: the
    board card that becomes the commander ("Set as commander"); the other board card is the partner.
    Does not commit."""
    from app.models import COMMANDER_RULE_FORMATS
    from app.services.deck_view_service import name_keys
    if deck.format not in COMMANDER_RULE_FORMATS:
        return False
    db.session.flush()
    names = commander_board_names(deck.id)
    if not names:
        return False
    # A board card that is the deck's commander or partner keeps the deck's spelling ("A // B" is "A").
    def same(name, deck_name):
        return bool(deck_name) and bool(name_keys(name) & name_keys(deck_name))
    chosen = prefer if prefer in names else None
    if chosen is not None:
        first = chosen
        commander = deck.commander if same(chosen, deck.commander) else chosen
    else:
        first = next((n for n in names if same(n, deck.commander)), None)
        if first is None:
            # The commander left the board: the partner stays the partner while another card is there
            # (an undo of "Set as commander" brings the old commander back, not the partner).
            first = next((n for n in names if not same(n, deck.partner)), names[0])
            commander = first
        else:
            commander = deck.commander
    others = [n for n in names if n != (first or names[0])]
    partner = None
    if others:
        if same(others[0], deck.partner):
            partner = deck.partner
        elif same(others[0], deck.commander):
            partner = deck.commander     # commander and partner swapped places
        else:
            partner = others[0]
    if commander == deck.commander and partner == deck.partner:
        return False
    identity = identity_of(commander, partner)['name'] or deck.color_identity
    before = {'commander': deck.commander, 'partner': deck.partner, 'color_identity': deck.color_identity}
    after = {'commander': commander, 'partner': partner, 'color_identity': identity}
    if before == after:
        return False
    deck.commander, deck.partner, deck.color_identity = commander, partner, identity
    # Its own kind: an undo of the board edit changes the board back, and the commander follows it again.
    record_event(deck.id, 'commander', {k: [before[k], after[k]] for k in before if before[k] != after[k]})
    from app.services.deck_link_service import commander_changed
    commander_changed(deck, automatic=automatic)
    return True


def commander_signature(deck_id: int) -> tuple:
    """The commander board as a comparable value: (lower-case name, quantity) per line."""
    rows = db.session.execute(
        sa.select(DeckComponent.name, DeckComponent.count)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(DeckComponent.deck_id == deck_id, DeckBoard.kind == 'commander')).all()
    return tuple(sorted(((name or '').lower(), count or 1) for name, count in rows))


def commander_guarded(func):
    """Decorator for service functions ``func(deck, user, ...)`` that can change the commander board.

    After the edit the deck's commander follows the board (``follow_commander_board``). The name stays from
    the time of the commander lock, so the decorated services did not change."""
    import functools

    @functools.wraps(func)
    def wrapper(deck, user, *args, **kwargs):
        before = commander_signature(deck.id)
        result = func(deck, user, *args, **kwargs)
        db.session.flush()
        if commander_signature(deck.id) != before:
            follow_commander_board(deck)
        return result
    return wrapper
