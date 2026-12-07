"""Trade lists (spec S13, plan H17).

The trade list is the part of the collection the owner offers: ``player_collection.for_trade_count`` copies per
entry, read as ``min(for_trade_count, count)`` because other code lowers counts. The want list is the general
wishlist (``acquire_items`` without a deck); an item is shown to others only while ``offered`` is true. Both lists
are visible to other users only when the owner switched ``users.trade_visible`` on; "visible" means every
logged-in user, never anonymous visitors. Others see printing, finish, condition, language, count and price,
never location, notes or the price paid. Nothing here commits.
"""
from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.auth import is_admin
from app.models import (
    AcquireItem, Card, Deck, DeckBoard, DeckComponent, Player, PlayerCollectionCard as E, User)

TRADE_LINES_MAX = 2000


def _t(message, **kw):
    from app.i18n import _
    return _(message, **kw)


class TradeError(Exception):
    """``str(error)`` is a translated message fit for the user."""


class NotVisible(TradeError):
    """The list does not exist for this user (HTTP 404, so nothing leaks)."""


def _norm(value) -> str:
    return (value or '').strip().lower()


def effective(entry: E) -> int:
    """Copies of the entry that are for trade."""
    return max(0, min(int(entry.for_trade_count or 0), int(entry.count or 0)))


def _price(card: Card | None, finish) -> float | None:
    from app.services.deck_view_service import display_price
    return display_price(card, finish) if card is not None else None


# --- visibility --------------------------------------------------------------------------------------

def user_of_player(player_id: int) -> User | None:
    return db.session.scalar(sa.select(User).where(User.player_id == player_id).limit(1))


def may_see(owner: User | None, viewer) -> bool:
    if owner is None:
        return False
    if owner.id == getattr(viewer, 'id', None) or is_admin(viewer):
        return True
    return bool(owner.trade_visible)


def set_visible(user, visible: bool) -> None:
    user.trade_visible = bool(visible)


# --- the trade list ----------------------------------------------------------------------------------

def _entries(player_id: int) -> list[tuple[E, Card | None]]:
    rows = db.session.execute(
        sa.select(E, Card).outerjoin(Card, Card.id == E.card_id)
        .where(E.player_id == player_id, E.for_trade_count > 0)).all()
    return [(e, c) for e, c in rows if effective(e) > 0]


def deck_use(player_id: int) -> dict[str, tuple[int, list[str]]]:
    """Per oracle id: copies the active decks use (counted boards) and the names of those decks."""
    rows = db.session.execute(
        sa.select(Card.oracle_id, Deck.name, sa.func.sum(sa.func.coalesce(DeckComponent.count, 1)))
        .join(DeckComponent, DeckComponent.card_id == Card.id)
        .join(Deck, Deck.id == DeckComponent.deck_id)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(Deck.player_id == player_id, Deck.active.is_(True), DeckBoard.counts_deck.is_(True),
               Card.oracle_id.is_not(None))
        .group_by(Card.oracle_id, Deck.name)).all()
    out: dict[str, tuple[int, list[str]]] = {}
    for oracle_id, deck_name, count in rows:
        used, names = out.get(oracle_id, (0, []))
        out[oracle_id] = (used + int(count), names + [deck_name])
    return out


def trade_rows(player_id: int, *, owner: bool) -> list[dict]:
    """The for-trade lines. The owner also gets the entry id and a deck warning; others never get location,
    notes or the price paid."""
    entries = _entries(player_id)
    owned_by_oracle: dict[str, int] = {}
    traded_by_oracle: dict[str, int] = {}
    if owner:
        for oracle_id, total in db.session.execute(
                sa.select(Card.oracle_id, sa.func.sum(E.count)).join(E, E.card_id == Card.id)
                .where(E.player_id == player_id, Card.oracle_id.is_not(None)).group_by(Card.oracle_id)).all():
            owned_by_oracle[oracle_id] = int(total)
        for entry, card in entries:
            if card is not None and card.oracle_id:
                traded_by_oracle[card.oracle_id] = traded_by_oracle.get(card.oracle_id, 0) + effective(entry)
        use = deck_use(player_id)
    else:
        use = {}
    rows = []
    for entry, card in entries:
        n = effective(entry)
        unit = _price(card, entry.finish)
        row = {'name': entry.name, 'set_code': entry.set_code, 'set_name': entry.set_name,
               'collector_number': entry.collector_number, 'finish': entry.finish, 'condition': entry.condition,
               'language': entry.language, 'count': n, 'unit_price': unit,
               'line_price': round(unit * n, 2) if unit is not None else None,
               'oracle_id': card.oracle_id if card is not None else None, 'card_id': entry.card_id}
        if owner:
            row['entry_id'] = entry.id
            row['owned_count'] = int(entry.count)
            row['deck_warning'] = []
            oracle_id = row['oracle_id']
            if oracle_id and oracle_id in use:
                used, names = use[oracle_id]
                if owned_by_oracle.get(oracle_id, 0) - traded_by_oracle.get(oracle_id, 0) < used:
                    row['deck_warning'] = sorted(set(names), key=str.lower)
        rows.append(row)
    rows.sort(key=lambda r: ((r['name'] or '').lower(), r['set_code'] or '', r['collector_number'] or ''))
    return rows


def totals(rows: list[dict]) -> dict:
    priced = [r['line_price'] for r in rows if r['line_price'] is not None]
    return {'copies': sum(r['count'] for r in rows), 'lines': len(rows), 'total': round(sum(priced), 2),
            'unpriced': sum(1 for r in rows if r['line_price'] is None)}


def trade_line_count(player_id: int) -> int:
    return len(_entries(player_id))


def _own_entry(player_id: int, entry_id: int) -> E:
    entry = db.session.scalar(sa.select(E).where(E.id == entry_id, E.player_id == player_id))
    if entry is None:
        raise TradeError(_t('This entry does not exist.'))
    return entry


def _clean_number(value, maximum: int) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise TradeError(_t('The number of copies must be a whole number.'))
    if not 0 <= number <= maximum:
        raise TradeError(_t('The number of copies must be between 0 and %(max)s.', max=maximum))
    return number


def set_for_trade(player_id: int, entry_id: int, number) -> E:
    """Offer ``number`` of the entry's copies (0 removes it from the list)."""
    entry = _own_entry(player_id, entry_id)
    number = _clean_number(number, int(entry.count))
    if number > 0 and effective(entry) == 0 and trade_line_count(player_id) >= TRADE_LINES_MAX:
        raise TradeError(_t('You can have at most %(max)s lines on your trade list.', max=TRADE_LINES_MAX))
    entry.for_trade_count = number
    return entry


def traded_away(player_id: int, entry_id: int, number) -> dict:
    """The copies left the owner's hands: remove them from the collection and from the trade list."""
    entry = _own_entry(player_id, entry_id)
    number = _clean_number(number, effective(entry))
    if number < 1:
        raise TradeError(_t('Choose at least one copy.'))
    name = entry.name
    entry.for_trade_count = max(0, effective(entry) - number)
    entry.count = int(entry.count) - number
    removed = entry.count <= 0
    if removed:
        db.session.delete(entry)
    db.session.flush()
    return {'name': name, 'copies': number, 'removed': removed}


# --- putting the extras on the list ------------------------------------------------------------------

def extras_plan(player_id: int) -> list[dict]:
    """For every card with extras (S10b): how many copies are not yet on the trade list and on which entries
    they would go. Cards whose extras are all offered already are left out."""
    from app.services import collection_edit_service as svc
    plan = []
    for row in svc.extras(player_id):
        entries = db.session.execute(
            sa.select(E).join(Card, Card.id == E.card_id)
            .where(E.player_id == player_id, Card.oracle_id == row['oracle_id'])
            .order_by(E.count.desc(), E.id)).scalars().all()
        already = sum(effective(e) for e in entries)
        wanted = row['extras'] - already
        if wanted <= 0:
            continue
        assignments = []
        for entry in entries:
            if wanted <= 0:
                break
            room = int(entry.count) - effective(entry)
            take = min(room, wanted)
            if take > 0:
                assignments.append({'entry_id': entry.id, 'copies': take,
                                    'description': f'{entry.set_code or ""} {entry.collector_number or ""} '
                                                   f'{entry.finish} {entry.condition}'.strip()})
                wanted -= take
        if assignments:
            plan.append({'oracle_id': row['oracle_id'], 'name': row['name'], 'extras': row['extras'],
                         'to_add': sum(a['copies'] for a in assignments), 'assignments': assignments})
    plan.sort(key=lambda p: p['name'].lower())
    return plan


def apply_extras(player_id: int, oracle_ids) -> dict:
    """Put the planned copies of the chosen cards on the trade list (the plan is recomputed here)."""
    chosen = set(oracle_ids)
    lines = trade_line_count(player_id)
    added_cards = added_copies = 0
    for item in extras_plan(player_id):
        if item['oracle_id'] not in chosen:
            continue
        for a in item['assignments']:
            entry = _own_entry(player_id, a['entry_id'])
            if effective(entry) == 0:
                if lines >= TRADE_LINES_MAX:
                    raise TradeError(_t('You can have at most %(max)s lines on your trade list.',
                                        max=TRADE_LINES_MAX))
                lines += 1
            entry.for_trade_count = effective(entry) + a['copies']
            added_copies += a['copies']
        added_cards += 1
    db.session.flush()
    return {'cards': added_cards, 'copies': added_copies}


# --- the want list -----------------------------------------------------------------------------------

def want_rows(player_id: int, *, owner: bool) -> list[dict]:
    """The general wishlist. Others see only the items marked as offered."""
    stmt = sa.select(AcquireItem, Card).join(Card, Card.id == AcquireItem.card_id).where(
        AcquireItem.player_id == player_id, AcquireItem.deck_id.is_(None))
    if not owner:
        stmt = stmt.where(AcquireItem.offered.is_(True))
    rows = []
    for item, card in db.session.execute(stmt.order_by(Card.name, AcquireItem.id)).all():
        unit = _price(card, item.finish)
        row = {'name': card.name, 'oracle_id': card.oracle_id, 'set_code': card.set_code,
               'collector_number': card.collector_number, 'finish': item.finish, 'language': item.language,
               'count': item.count, 'note': item.note, 'unit_price': unit,
               'line_price': round(unit * item.count, 2) if unit is not None else None}
        if owner:
            row['id'] = item.id
            row['offered'] = bool(item.offered)
        rows.append(row)
    return rows


def set_offered(player_id: int, item_ids, offered: bool) -> int:
    """Show (or hide) wishlist items to other users. Only the owner's general wishlist items count."""
    ids = {int(i) for i in item_ids}
    if not ids:
        return 0
    items = list(db.session.scalars(sa.select(AcquireItem).where(
        AcquireItem.id.in_(ids), AcquireItem.player_id == player_id, AcquireItem.deck_id.is_(None))))
    for item in items:
        item.offered = bool(offered)
    db.session.flush()
    return len(items)


# --- matches -----------------------------------------------------------------------------------------

def _want_matches(want: dict, trade: dict) -> bool:
    """Same card; finish and language count only when the want item asks for more than Normal and EN."""
    if not want['oracle_id'] or want['oracle_id'] != trade['oracle_id']:
        return False
    if _norm(want['finish']) not in ('', 'normal') and _norm(want['finish']) != _norm(trade['finish']):
        return False
    if _norm(want['language']) not in ('', 'en') and _norm(want['language']) != _norm(trade['language']):
        return False
    return True


def _pairs(wants: list[dict], trades: list[dict]) -> list[dict]:
    out = []
    for want in wants:
        found = [t for t in trades if _want_matches(want, t)]
        if found:
            out.append({'want': want, 'trades': found,
                        'value': round(sum(t['line_price'] for t in found if t['line_price'] is not None), 2)})
    return out


def matches(viewer) -> list[dict]:
    """For every other user whose lists are visible: their trade cards I want, and my trade cards they want."""
    if getattr(viewer, 'player_id', None) is None:
        return []
    mine_trade = trade_rows(viewer.player_id, owner=False)
    mine_want = want_rows(viewer.player_id, owner=True)
    result = []
    others = db.session.scalars(sa.select(User).where(
        User.id != viewer.id, User.player_id.is_not(None), User.trade_visible.is_(True)).order_by(User.username))
    for other in others:
        theirs_trade = trade_rows(other.player_id, owner=False)
        theirs_want = want_rows(other.player_id, owner=False)
        they_have = _pairs(mine_want, theirs_trade)
        i_have = _pairs(theirs_want, mine_trade)
        if not they_have and not i_have:
            continue
        player = db.session.get(Player, other.player_id)
        result.append({'user': other, 'player_id': other.player_id, 'name': player.name if player else other.username,
                       'they_have': they_have, 'i_have': i_have,
                       'they_have_value': round(sum(p['value'] for p in they_have), 2),
                       'i_have_value': round(sum(p['value'] for p in i_have), 2)})
    return result


def visible_users(viewer) -> list[dict]:
    """The users whose trade lists the viewer may open, with the size of each list."""
    result = []
    for other in db.session.scalars(sa.select(User).where(User.player_id.is_not(None)).order_by(User.username)):
        if other.id == getattr(viewer, 'id', None) or not may_see(other, viewer):
            continue
        rows = trade_rows(other.player_id, owner=False)
        wants = want_rows(other.player_id, owner=False)
        if not rows and not wants and not other.trade_visible:
            continue
        player = db.session.get(Player, other.player_id)
        result.append({'player_id': other.player_id, 'name': player.name if player else other.username,
                       'trade_lines': len(rows), 'want_lines': len(wants),
                       'hidden': not other.trade_visible})
    return result
