"""Missing cards of a deck, the acquire list and the wishlist (spec S10c, plan H10, H11).

Nothing here assigns a copy to a deck. A deck line is covered when the owner marked it "in deck" (the
copy is physically in the paper deck) or "proxy", or when the collection holds a free copy of its exact
printing, finish and language. A free copy is an owned copy that no "in deck" mark of an ACTIVE deck
claims. Unmarked lines of one pool share its free copies in the order of the lines. A card owned only in
another printing is still missing, with a note.

Prices are Cardmarket EUR by the finish of the line; a missing price stays missing.

``add_missing``, ``add_item``, ``update_item``, ``remove_items`` and ``mark_bought`` do not commit: the
caller rolls back on ``AcquireError``, so each action is all or nothing.
"""
from __future__ import annotations

from decimal import Decimal

import sqlalchemy as sa

from app import db
from app.models import AcquireItem, Card, Deck, DeckBoard, DeckComponent, PlayerCollectionCard as E
from app.services.collection_service import (FINISH_CHOICES, LANGUAGE_CHOICES, _norm, _player_claimed_pools,
                                             _player_owned_pools, _pool_key)
from app.services.deck_view_service import display_price

LANGUAGES = tuple(code for code, _label in LANGUAGE_CHOICES)
MAX_ITEMS = 2000
MAX_COPIES = 99
NOTE_MAX = 200


class AcquireError(Exception):
    """A rule was broken. ``str(error)`` is a translated message fit for the user."""


# --- missing cards of a deck (H11) --------------------------------------------------------------

def _oracle_free(player_id: int, owned: dict, claimed: dict, extra_card_ids) -> tuple[dict, dict]:
    """(oracle id of every card id involved, free copies per oracle id across all printings)."""
    ids = {k[0] for k in owned} | {k[0] for k in claimed} | set(extra_card_ids)
    oracle = {}
    if ids:
        oracle = dict(db.session.execute(sa.select(Card.id, Card.oracle_id).where(Card.id.in_(ids))).all())
    owned_by: dict[str, int] = {}
    for (card_id, _f, _l), n in owned.items():
        if oracle.get(card_id):
            owned_by[oracle[card_id]] = owned_by.get(oracle[card_id], 0) + n
    claimed_by: dict[str, int] = {}
    for (card_id, _f, _l), n in claimed.items():
        if oracle.get(card_id):
            claimed_by[oracle[card_id]] = claimed_by.get(oracle[card_id], 0) + n
    free = {o: max(0, owned_by.get(o, 0) - claimed_by.get(o, 0)) for o in owned_by}
    return oracle, free


def deck_lines(deck_id: int) -> list[DeckComponent]:
    return list(db.session.scalars(
        sa.select(DeckComponent).join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(DeckComponent.deck_id == deck_id, DeckBoard.counts_deck.is_(True))
        .order_by(DeckComponent.id)))


def missing_cards(player_id: int, deck: Deck) -> dict:
    """Every counted line of the deck with how it is covered, and the lines that still miss copies."""
    lines = deck_lines(deck.id)
    owned = _player_owned_pools(player_id)
    claimed = _player_claimed_pools(player_id)
    card_ids = {line.card_id for line in lines if line.card_id}
    cards = {c.id: c for c in db.session.scalars(sa.select(Card).where(Card.id.in_(card_ids)))} if card_ids else {}
    oracle, oracle_free = _oracle_free(player_id, owned, claimed, card_ids)

    free_left = {}                      # free copies of a pool still available to unmarked lines
    rows, missing_rows = [], []
    for line in lines:
        key = _pool_key(line.card_id, line.physical_finish, line.physical_language)
        count = line.count or 1
        card = cards.get(line.card_id)
        if line.physical_status in ('in_deck', 'proxy', 'paper_proxy'):
            covered, missing = count, 0
            state = 'in_deck' if line.physical_status == 'in_deck' else 'proxy'   # both proxies count as proxy
        else:
            pool_free = free_left.setdefault(key, max(0, owned.get(key, 0) - claimed.get(key, 0)))
            covered = min(count, pool_free)
            free_left[key] = pool_free - covered
            missing = count - covered
            state = 'free_copy' if missing == 0 else 'missing'
        other_free = 0
        if missing and card is not None:
            # Copies of the card in other printings, finishes or languages that no deck claims.
            same_pool_free = max(0, owned.get(key, 0) - claimed.get(key, 0))
            other_free = max(0, oracle_free.get(oracle.get(line.card_id), 0) - same_pool_free)
        unit = display_price(card, line.physical_finish)
        row = {
            'line_id': line.id, 'card_id': line.card_id, 'name': (card.name if card else line.name) or '?',
            'set_code': card.set_code if card else None, 'set_name': card.set_name if card else None,
            'collector_number': card.collector_number if card else None,
            'finish': line.physical_finish, 'language': line.physical_language, 'count': count,
            'state': state, 'missing': missing, 'unit_price': unit,
            'line_price': round(unit * missing, 2) if unit is not None else None,
            'other_free': min(other_free, missing) if missing else 0,
        }
        rows.append(row)
        if missing:
            missing_rows.append(row)
    priced = [r['line_price'] for r in missing_rows if r['line_price'] is not None]
    return {
        'lines': rows, 'missing': missing_rows,
        'missing_copies': sum(r['missing'] for r in missing_rows),
        'total': round(sum(priced), 2), 'unpriced': sum(1 for r in missing_rows if r['line_price'] is None),
    }


def has_collection(player_id: int) -> bool:
    return db.session.scalar(sa.select(sa.exists().where(E.player_id == player_id))) or False


def missing_summary(player_id: int, deck: Deck) -> dict | None:
    """Copies missing and their price for the deck page, or None when nothing is missing."""
    if not has_collection(player_id):          # no collection: the site does not nag about missing cards
        return None
    result = missing_cards(player_id, deck)
    if not result['missing_copies']:
        return None
    return {'copies': result['missing_copies'], 'total': result['total'], 'unpriced': result['unpriced']}


# --- the acquire list (H10) --------------------------------------------------------------------------

def _clean_finish(value) -> str:
    from app.i18n import _
    finish = str(value or 'Normal').strip().title()
    if finish not in FINISH_CHOICES:
        raise AcquireError(_('Unknown finish.'))
    return finish


def _clean_language(value) -> str:
    from app.i18n import _
    language = str(value or 'EN').strip().upper()
    if language not in LANGUAGES:
        raise AcquireError(_('Unknown language.'))
    return language


def _clean_count(value) -> int:
    from app.i18n import _
    try:
        count = int(str(value).strip())
    except (TypeError, ValueError):
        raise AcquireError(_('The number of copies must be a whole number.'))
    if not 1 <= count <= MAX_COPIES:
        raise AcquireError(_('The number of copies must be between 1 and %(max)s.', max=MAX_COPIES))
    return count


def _clean_note(value) -> str | None:
    from app.i18n import _
    note = ' '.join(str(value or '').split())
    if len(note) > NOTE_MAX:
        raise AcquireError(_('A note can have at most %(max)s characters.', max=NOTE_MAX))
    return note or None


def _own_deck(player_id: int, deck_id: int | None) -> Deck | None:
    from app.i18n import _
    if deck_id is None:
        return None
    deck = db.session.get(Deck, deck_id)
    if deck is None or deck.player_id != player_id:
        raise AcquireError(_('This deck does not exist.'))
    return deck


def _find(player_id: int, deck_id, card_id, finish, language) -> AcquireItem | None:
    stmt = sa.select(AcquireItem).where(
        AcquireItem.player_id == player_id, sa.func.coalesce(AcquireItem.deck_id, 0) == (deck_id or 0),
        AcquireItem.card_id == card_id, AcquireItem.finish == finish, AcquireItem.language == language)
    return db.session.scalars(stmt.limit(1)).first()


def _count_items(player_id: int) -> int:
    return db.session.scalar(sa.select(sa.func.count()).select_from(AcquireItem)
                             .where(AcquireItem.player_id == player_id)) or 0


def add_item(player_id: int, deck_id, card_id, finish='Normal', language='EN', count=1, note=None,
             *, raise_to=False) -> AcquireItem:
    """Put copies of a printing on the list. An item that exists gets the copies added, or with
    ``raise_to`` its count is raised to ``count`` when that is higher."""
    from app.i18n import _
    _own_deck(player_id, deck_id)
    card = db.session.get(Card, card_id) if card_id else None
    if card is None:
        raise AcquireError(_('Card not found.'))
    finish, language, count, note = _clean_finish(finish), _clean_language(language), _clean_count(count), \
        _clean_note(note)
    item = _find(player_id, deck_id, card.id, finish, language)
    if item is not None:
        item.count = max(item.count, count) if raise_to else min(item.count + count, MAX_COPIES)
        if note:
            item.note = note
        return item
    if _count_items(player_id) >= MAX_ITEMS:
        raise AcquireError(_('You can have at most %(max)s items on your lists.', max=MAX_ITEMS))
    item = AcquireItem(player_id=player_id, deck_id=deck_id, card_id=card.id, finish=finish, language=language,
                       count=count, note=note)
    db.session.add(item)
    db.session.flush()
    return item


def add_missing(player_id: int, deck: Deck) -> dict:
    """Add every missing line of the deck to its acquire list. Returns how many items were added or raised."""
    result = missing_cards(player_id, deck)
    added = 0
    per_pool: dict[tuple, int] = {}
    for row in result['missing']:
        if not row['card_id']:
            continue
        key = (row['card_id'], row['finish'], row['language'])
        per_pool[key] = per_pool.get(key, 0) + row['missing']
    for (card_id, finish, language), missing in per_pool.items():
        before = _find(player_id, deck.id, card_id, _clean_finish(finish), _clean_language(language))
        old_count = before.count if before is not None else None      # the same object changes below
        item = add_item(player_id, deck.id, card_id, finish, language, min(missing, MAX_COPIES), raise_to=True)
        if old_count is None or item.count != old_count:
            added += 1
    return {'items': added, 'copies': result['missing_copies']}


def get_item(player_id: int, item_id: int) -> AcquireItem:
    from app.i18n import _
    # A query, not session.get(): an item deleted in this transaction must not be found again.
    item = db.session.scalar(sa.select(AcquireItem).where(AcquireItem.id == item_id,
                                                          AcquireItem.player_id == player_id))
    if item is None:
        raise AcquireError(_('This item does not exist.'))
    return item


def update_item(player_id: int, item_id: int, count, note) -> AcquireItem:
    item = get_item(player_id, item_id)
    item.count = _clean_count(count)
    item.note = _clean_note(note)
    return item


def remove_items(player_id: int, item_ids) -> int:
    items = [get_item(player_id, int(i)) for i in set(item_ids)]
    for item in items:
        db.session.delete(item)
    db.session.flush()
    return len(items)


def list_items(player_id: int, deck_id=None) -> list[dict]:
    """The items of one list (a deck's, or the wishlist when ``deck_id`` is None) with prices."""
    items = list(db.session.scalars(
        sa.select(AcquireItem).where(AcquireItem.player_id == player_id,
                                     sa.func.coalesce(AcquireItem.deck_id, 0) == (deck_id or 0))
        .order_by(AcquireItem.created_at, AcquireItem.id)))
    cards = {c.id: c for c in db.session.scalars(
        sa.select(Card).where(Card.id.in_({i.card_id for i in items})))} if items else {}
    owned, claimed = _player_owned_pools(player_id), _player_claimed_pools(player_id)
    rows = []
    for item in items:
        card = cards.get(item.card_id)
        unit = display_price(card, item.finish)
        key = _pool_key(item.card_id, item.finish, item.language)
        rows.append({
            'id': item.id, 'card_id': item.card_id, 'name': card.name if card else '?',
            'set_code': card.set_code if card else None, 'set_name': card.set_name if card else None,
            'collector_number': card.collector_number if card else None, 'finish': item.finish,
            'language': item.language, 'count': item.count, 'note': item.note, 'unit_price': unit,
            'line_price': round(unit * item.count, 2) if unit is not None else None,
            'covered': max(0, owned.get(key, 0) - claimed.get(key, 0)) >= item.count,
        })
    return rows


def list_summary(player_id: int) -> list[dict]:
    """Every list the owner has items on: the wishlist first, then the decks by name."""
    rows = db.session.execute(
        sa.select(AcquireItem.deck_id, Deck.name, sa.func.count(AcquireItem.id), sa.func.sum(AcquireItem.count))
        .outerjoin(Deck, Deck.id == AcquireItem.deck_id).where(AcquireItem.player_id == player_id)
        .group_by(AcquireItem.deck_id, Deck.name)).all()
    out = [{'deck_id': d, 'name': n, 'items': int(i), 'copies': int(c)} for d, n, i, c in rows]
    out.sort(key=lambda r: (r['deck_id'] is not None, (r['name'] or '').lower()))
    return out


def totals(rows: list[dict]) -> dict:
    priced = [r['line_price'] for r in rows if r['line_price'] is not None]
    return {'copies': sum(r['count'] for r in rows), 'total': round(sum(priced), 2),
            'unpriced': sum(1 for r in rows if r['line_price'] is None)}


# --- bought -----------------------------------------------------------------------------------------------

def mark_bought(player_id: int, item_ids, condition='NM', location='', price_each=None) -> dict:
    """Move items into the collection (S10b entry rules) and remove them. Marks no deck line "in deck"."""
    from app.i18n import _
    from app.services.collection_edit_service import (CollectionEditError, _find_same, clean_location, clean_price,
                                                      merge_price)
    from app.services.collection_service import CONDITION_CHOICES
    condition = str(condition or 'NM').strip().upper()
    if condition not in CONDITION_CHOICES:
        raise AcquireError(_('Unknown condition.'))
    try:
        location = clean_location(location)
        price = clean_price(price_each)
    except CollectionEditError as error:
        raise AcquireError(str(error))
    items = [get_item(player_id, int(i)) for i in sorted(set(item_ids))]
    if not items:
        raise AcquireError(_('No items selected.'))
    created = merged = copies = 0
    for item in items:
        card = db.session.get(Card, item.card_id)
        key = (card.id, item.finish, condition, item.language, location)
        entry = _find_same(player_id, key)
        if entry is not None:
            entry.purchase_price = merge_price(entry.count, entry.purchase_price, item.count, price)
            entry.count += item.count
            merged += 1
        else:
            db.session.add(E(player_id=player_id, card_id=card.id, scryfall_id=card.id, finish=item.finish,
                             condition=condition, language=item.language, location=location, name=card.name,
                             set_code=card.set_code, set_name=card.set_name,
                             collector_number=card.collector_number, count=item.count, purchase_price=price))
            db.session.flush()
            created += 1
        copies += item.count
        db.session.delete(item)
    db.session.flush()
    return {'items': len(items), 'created': created, 'merged': merged, 'copies': copies}


# --- export -----------------------------------------------------------------------------------------------------

def wants_list(rows: list[dict]) -> str:
    """Cardmarket wants list: ``count name`` per card, finishes and printings of one card summed."""
    totals_by_name: dict[str, int] = {}
    for r in rows:
        totals_by_name[r['name']] = totals_by_name.get(r['name'], 0) + r['count']
    return ''.join(f'{n} {name}\n' for name, n in sorted(totals_by_name.items(), key=lambda x: x[0].lower()))


def csv_text(rows: list[dict]) -> str:
    import csv
    import io
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(['Quantity', 'Name', 'Edition Code', 'Collector Number', 'Finish', 'Language', 'Price', 'Note'])
    for r in rows:
        note = r.get('note') or ''
        if note[:1] in ('=', '+', '-', '@'):
            note = "'" + note
        price = r.get('line_price') if 'line_price' in r else None
        unit = r.get('unit_price')
        writer.writerow([r['count'], r['name'], (r.get('set_code') or '').upper(),
                         r.get('collector_number') or '', r['finish'], r['language'],
                         f'{unit:.2f}' if unit is not None else '', note])
    return out.getvalue()
