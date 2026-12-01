"""Sharing (spec S12c): shared deck folders, collection visibility and card packages.

"Shared" and "public" mean visible to every logged-in user; nothing here is reachable without login.
Shared folders: each folder has its own switch; others see the site-wide decks in it (archived ones marked),
never private decks, and only the sub-folders that are shared themselves. Collections are private unless the
owner makes them visible; others then see a read-only page without locations, notes and prices paid.
Card packages name cards (oracle id), not printings. Nothing here commits.
"""
from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.auth import is_admin
from app.models import (
    DECK_FORMATS, VISIBILITY_SITE, Card, CardColorIdentity, CardPackage, CardPackageLine, Deck, DeckFolder, Player,
    User)

PACKAGE_NAME_MAX = 100
PACKAGE_DESCRIPTION_MAX = 2000
PACKAGE_LINES_MAX = 250
PACKAGE_COUNT_MAX = 99
CATEGORY_MAX = 60
WUBRG = 'WUBRG'


def _t(message, **kw):
    from app.i18n import _
    return _(message, **kw)


class SharingError(Exception):
    """``str(error)`` is a translated message fit for the user."""


class NotVisible(SharingError):
    """The thing does not exist for this user (HTTP 404, so nothing leaks)."""


class NotAllowed(SharingError):
    """The user may see it but not change it (HTTP 403)."""


def _player_id(user):
    return getattr(user, 'player_id', None)


# --- shared folders (J3) -------------------------------------------------------------------------

def set_folder_shared(folder: DeckFolder, user, shared: bool) -> None:
    if folder.player_id != _player_id(user):
        raise NotAllowed(_t('Not allowed.'))
    folder.shared = bool(shared)


def folder_view(folder_id: int, user) -> dict:
    """What the read-only folder page shows. The owner sees everything, with notes on what others do not see."""
    folder = db.session.get(DeckFolder, folder_id)
    owner = folder is not None and folder.player_id == _player_id(user)
    if folder is None or not (folder.shared or owner or is_admin(user)):
        raise NotVisible(_t('Folder not found.'))
    player = db.session.get(Player, folder.player_id)
    subfolders = [f for f in db.session.scalars(
        sa.select(DeckFolder).where(DeckFolder.parent_id == folder.id).order_by(DeckFolder.name))
        if f.shared or owner]
    decks = []
    for deck in db.session.scalars(sa.select(Deck).where(Deck.folder_id == folder.id).order_by(Deck.name)):
        hidden = deck.visibility != VISIBILITY_SITE
        if hidden and not (owner or is_admin(user)):
            continue
        decks.append({'id': deck.id, 'name': deck.name, 'commander': deck.commander,
                      'color_identity': deck.color_identity, 'format': deck.format, 'status': deck.status,
                      'archived': not deck.active, 'private': hidden, 'last_change': deck.last_change})
    parent = db.session.get(DeckFolder, folder.parent_id) if folder.parent_id else None
    return {'folder': folder, 'owner': owner, 'player': player, 'decks': decks,
            'subfolders': [{'id': f.id, 'name': f.name, 'shared': bool(f.shared)} for f in subfolders],
            'parent': parent if parent is not None and (parent.shared or owner) else None}


def shared_folders_of(player_id: int) -> list[DeckFolder]:
    return list(db.session.scalars(sa.select(DeckFolder).where(
        DeckFolder.player_id == player_id, DeckFolder.shared.is_(True)).order_by(DeckFolder.name)))


# --- collection visibility (H18) -----------------------------------------------------------------

def user_of_player(player_id: int) -> User | None:
    return db.session.scalar(sa.select(User).where(User.player_id == player_id).limit(1))


def may_see_collection(owner: User | None, viewer) -> bool:
    if owner is None:
        return False
    if owner.id == getattr(viewer, 'id', None) or is_admin(viewer):
        return True
    return bool(owner.collection_visible)


def set_collection_visible(user, visible: bool) -> None:
    user.collection_visible = bool(visible)


# --- card packages (B9) --------------------------------------------------------------------------

def _clean_name(name) -> str:
    name = (name or '').strip()
    if not 1 <= len(name) <= PACKAGE_NAME_MAX:
        raise SharingError(_t('A package name must be 1 to %(max)s characters.', max=PACKAGE_NAME_MAX))
    return name


def _clean_description(text) -> str | None:
    text = (text or '').replace('\r\n', '\n').strip()
    if len(text) > PACKAGE_DESCRIPTION_MAX:
        raise SharingError(_t('The description can have at most %(max)s characters.', max=PACKAGE_DESCRIPTION_MAX))
    return text or None


def _clean_format(value) -> str | None:
    value = (value or '').strip()
    if not value:
        return None
    if value not in DECK_FORMATS:
        raise SharingError(_t('Unknown format.'))
    return value


def _clean_category(value) -> str | None:
    value = (value or '').strip()
    return value[:CATEGORY_MAX] or None


def _clean_count(value) -> int:
    try:
        count = int(str(value).strip())
    except (TypeError, ValueError):
        raise SharingError(_t('The number of copies must be a whole number.'))
    if not 1 <= count <= PACKAGE_COUNT_MAX:
        raise SharingError(_t('The number of copies must be between 1 and %(max)s.', max=PACKAGE_COUNT_MAX))
    return count


def get_package(package_id: int, user, *, edit: bool = False) -> CardPackage:
    """The package if the user may see it (own or public); with ``edit`` only the owner's own."""
    package = db.session.get(CardPackage, package_id)
    if package is None:
        raise NotVisible(_t('Package not found.'))
    own = package.user_id == getattr(user, 'id', None)
    if not (own or package.public or is_admin(user)):
        raise NotVisible(_t('Package not found.'))
    if edit and not own:
        raise NotAllowed(_t('Only the owner can change this package.'))
    return package


def create_package(user, name, description=None, fmt=None, public=False) -> CardPackage:
    package = CardPackage(user_id=user.id, name=_clean_name(name), description=_clean_description(description),
                          format=_clean_format(fmt), public=bool(public))
    db.session.add(package)
    db.session.flush()
    return package


def update_package(package: CardPackage, user, name, description, fmt, public) -> None:
    get_package(package.id, user, edit=True)
    package.name = _clean_name(name)
    package.description = _clean_description(description)
    package.format = _clean_format(fmt)
    package.public = bool(public)


def delete_package(package: CardPackage, user) -> None:
    get_package(package.id, user, edit=True)
    db.session.delete(package)


def _card_by_name(name: str) -> Card | None:
    from app.services.decklist_import_service import _printings_by_name
    printings = [c for c in _printings_by_name((name or '').strip()) if c.layout not in ('token', 'emblem',
                                                                                         'double_faced_token',
                                                                                         'art_series')]
    return printings[0] if printings else None


def _add(package: CardPackage, card: Card, count: int, category: str | None) -> bool:
    """Add copies of a card; the same card adds to its line. Returns True when a new line was made."""
    for line in package.lines:
        if line.oracle_id == card.oracle_id:
            line.count = min(line.count + count, PACKAGE_COUNT_MAX)
            if category and not line.category:
                line.category = category
            return False
    if len(package.lines) >= PACKAGE_LINES_MAX:
        raise SharingError(_t('A package can have at most %(max)s cards.', max=PACKAGE_LINES_MAX))
    package.lines.append(CardPackageLine(oracle_id=card.oracle_id, name=card.name, count=count, category=category))
    return True


def add_line(package: CardPackage, user, name, count=1, category=None) -> None:
    get_package(package.id, user, edit=True)
    card = _card_by_name(name)
    if card is None:
        raise SharingError(_t('This card does not exist in the database.'))
    _add(package, card, _clean_count(count), _clean_category(category))
    db.session.flush()


def add_list(package: CardPackage, user, text) -> dict:
    """Add a pasted list ("4 Lightning Bolt", Moxfield or Archidekt text). Unknown lines are reported."""
    from app.services.deck_edit_service import DeckEditError
    from app.services.decklist_import_service import parse_text
    get_package(package.id, user, edit=True)
    try:
        parsed, unknown = parse_text(text or '')
    except DeckEditError as error:
        raise SharingError(str(error))
    added = 0
    for line in parsed:
        card = _card_by_name(line.name)
        if card is None:
            unknown.append({'lineno': line.lineno, 'raw': line.raw})
            continue
        _add(package, card, min(line.quantity, PACKAGE_COUNT_MAX), _clean_category(
            line.categories[0] if line.categories else None))
        added += 1
    db.session.flush()
    return {'added': added, 'unknown': sorted(unknown, key=lambda u: u['lineno'])}


def set_line_count(package: CardPackage, user, line_id: int, count) -> None:
    get_package(package.id, user, edit=True)
    line = next((ln for ln in package.lines if ln.id == line_id), None)
    if line is None:
        raise SharingError(_t('Card not found in this package.'))
    line.count = _clean_count(count)


def remove_line(package: CardPackage, user, line_id: int) -> None:
    get_package(package.id, user, edit=True)
    line = next((ln for ln in package.lines if ln.id == line_id), None)
    if line is None:
        raise SharingError(_t('Card not found in this package.'))
    package.lines.remove(line)
    db.session.flush()


def colour_identity(package: CardPackage) -> str:
    """The colour identity letters of the package's cards in WUBRG order ('' = colourless)."""
    oracles = {ln.oracle_id for ln in package.lines}
    if not oracles:
        return ''
    letters = set(db.session.scalars(
        sa.select(CardColorIdentity.color).join(Card, Card.id == CardColorIdentity.card_id)
        .where(Card.oracle_id.in_(oracles)).distinct()))
    return ''.join(c for c in WUBRG if c in letters)


def package_summary(package: CardPackage) -> dict:
    owner = db.session.get(User, package.user_id)
    return {'id': package.id, 'name': package.name, 'description': package.description, 'format': package.format,
            'public': package.public, 'owner': owner.username if owner else None, 'user_id': package.user_id,
            'cards': sum(ln.count for ln in package.lines), 'lines': len(package.lines),
            'identity': colour_identity(package)}


def own_packages(user) -> list[dict]:
    return [package_summary(p) for p in db.session.scalars(
        sa.select(CardPackage).where(CardPackage.user_id == user.id).order_by(sa.func.lower(CardPackage.name)))]


def public_packages(user) -> list[dict]:
    """Public packages of other users."""
    return [package_summary(p) for p in db.session.scalars(
        sa.select(CardPackage).where(CardPackage.public.is_(True), CardPackage.user_id != user.id)
        .order_by(sa.func.lower(CardPackage.name)))]


def copy_package(package: CardPackage, user) -> CardPackage:
    """An independent copy of a package the user may see."""
    get_package(package.id, user)
    names = {n.lower() for n in db.session.scalars(sa.select(CardPackage.name).where(CardPackage.user_id == user.id))}
    name, number = package.name, 2
    while name.lower() in names:
        suffix = f' ({number})'
        name = package.name[:PACKAGE_NAME_MAX - len(suffix)] + suffix
        number += 1
    copy = CardPackage(user_id=user.id, name=name, description=package.description, format=package.format,
                       public=False)
    copy.lines = [CardPackageLine(oracle_id=ln.oracle_id, name=ln.name, count=ln.count, category=ln.category)
                  for ln in package.lines]
    db.session.add(copy)
    db.session.flush()
    return copy


def add_package_to_deck(package: CardPackage, deck, user, board=None) -> dict:
    """Add every card of the package to the deck's board: the owned printing first, a card already on the board
    with the same printing adds to its count. One "import" event for the whole package. Does not commit."""
    from app.services.deck_card_service import (DEFAULT_FINISH, DEFAULT_LANGUAGE, MAX_LINES_PER_DECK, MAX_QUANTITY,
                                                _main_board, _write_categories, check_cards_editable,
                                                choose_default_printing)
    from app.services.deck_edit_service import DeckEditError
    from app.services.deck_history import diff_lines, record_event, snapshot_lines
    from app.models import DeckComponent
    get_package(package.id, user)
    check_cards_editable(deck, user)
    board = board or _main_board(deck)
    if board is None or board.deck_id != deck.id:
        raise DeckEditError(_t('Board not found.'))
    if board.kind == 'commander':
        raise DeckEditError(_t('A package cannot be added to the commander zone.'))
    before = snapshot_lines(deck.id)
    count = db.session.scalar(sa.select(sa.func.count()).select_from(DeckComponent)
                              .where(DeckComponent.deck_id == deck.id)) or 0
    added = merged = missing = 0
    for ln in package.lines:
        printings = list(db.session.scalars(sa.select(Card).where(
            Card.oracle_id == ln.oracle_id, Card.layout.not_in(('token', 'emblem', 'double_faced_token',
                                                               'art_series')))))
        if not printings:
            missing += 1
            continue
        card = choose_default_printing(getattr(user, 'player_id', None), printings)
        same = db.session.scalar(sa.select(DeckComponent).where(
            DeckComponent.deck_id == deck.id, DeckComponent.card_id == card.id,
            DeckComponent.board_id == board.id,
            sa.func.lower(DeckComponent.physical_finish) == DEFAULT_FINISH.lower(),
            sa.func.lower(DeckComponent.physical_language) == DEFAULT_LANGUAGE.lower()).limit(1))
        if same is not None:
            same.count = min((same.count or 0) + ln.count, MAX_QUANTITY)
            merged += 1
            continue
        if count >= MAX_LINES_PER_DECK:
            raise DeckEditError(_t('A deck can have at most %(max)s card lines.', max=MAX_LINES_PER_DECK))
        line = DeckComponent(deck_id=deck.id, card_id=card.id, name=card.name, count=ln.count, board_id=board.id,
                             in_deck=board.counts_deck, physical_status='unset', physical_finish=DEFAULT_FINISH,
                             physical_language=DEFAULT_LANGUAGE)
        _write_categories(line, [ln.category] if ln.category else [])
        db.session.add(line)
        count += 1
        added += 1
    db.session.flush()
    diff = diff_lines(before, snapshot_lines(deck.id))
    record_event(deck.id, 'import', {'source': 'package', 'package': package.name,
                                     'added': diff['added'][:200], 'removed': [], 'changed': diff['changed'][:200],
                                     'added_total': len(diff['added']), 'removed_total': 0,
                                     'changed_total': len(diff['changed'])})
    return {'added': added, 'merged': merged, 'missing': missing}
