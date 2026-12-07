"""Printing optimizer: every unmarked card of a deck gets a printing the owner owns (owner decision, 7.12.2026).

For each unmarked line ('unset') on any board of the deck, the optimizer looks at the owner's collection pools of
the same card (printing + finish + language). It keeps a line whose own pool still has a free copy. Otherwise it
takes the first owned pool with a free copy, in the order of the card popup's printing list (oldest release
first, then set code). Without any free copy it takes the first owned printing of that list; the line then shows
"no free copy". Cards the owner does not own, and lines marked In deck, Proxy or Paper proxy, stay as they are.

Free copies are handed out one line at a time, so two lines of the same card do not both count on one copy.
Copies claimed by the owner's decks (``in_deck`` marks of active decks) are not free.

Printing, finish and language are collection fields here, so the optimizer also works on a linked deck (the
nightly reload keeps the printings of cards already in the deck). The whole run is one undo step (one
``collection_mark`` event with the state of every changed line before). Does not commit.
"""
from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import Card, DeckBoard, DeckComponent, PlayerCollectionCard
from app.services.collection_service import _norm, _player_claimed_pools, _pool_key
from app.services.deck_card_service import _check_owner, _states
from app.services.deck_history import record_event


def _owned_pools_by_oracle(player_id: int, oracle_ids) -> dict[str, list[dict]]:
    """``{oracle id: [pool, ...]}`` in the popup's printing order. A pool is one owned printing + finish +
    language with its copy count and the spelling of finish and language as the collection stores them."""
    if not oracle_ids:
        return {}
    rows = db.session.execute(
        sa.select(PlayerCollectionCard.card_id, PlayerCollectionCard.finish, PlayerCollectionCard.language,
                  PlayerCollectionCard.count, Card.oracle_id, Card.released_at, Card.set_code)
        .join(Card, Card.id == PlayerCollectionCard.card_id)
        .where(PlayerCollectionCard.player_id == player_id, Card.oracle_id.in_(oracle_ids))).all()
    pools: dict[tuple, dict] = {}
    for card_id, finish, language, count, oracle_id, released_at, set_code in rows:
        key = _pool_key(card_id, finish, language)
        pool = pools.get(key)
        if pool is None:
            pool = pools[key] = {'key': key, 'card_id': card_id, 'finish': finish or 'Normal',
                                 'language': language or 'EN', 'owned': 0, 'oracle_id': oracle_id,
                                 'order': (released_at is None, released_at or '', set_code or '',
                                           _norm(finish), _norm(language))}
        pool['owned'] += count or 0
    out: dict[str, list[dict]] = {}
    for pool in pools.values():
        if pool['owned'] > 0:
            out.setdefault(pool['oracle_id'], []).append(pool)
    for items in out.values():
        items.sort(key=lambda p: (p['order'][0], str(p['order'][1]), p['order'][2], p['order'][3], p['order'][4]))
    return out


def optimize_printings(deck, user) -> dict:
    """Set every unmarked card of the deck to an owned printing (see the module text). Returns
    ``{'changed': n, 'free': n, 'no_copy': n, 'not_owned': n}``; the last three count the unmarked lines by what
    they show afterwards. Raises ``DeckEditError`` for anyone but the owner."""
    _check_owner(deck, user)
    player_id = deck.player_id
    # Lines of the boards that count toward the deck first, then the other boards; each in line order.
    lines = list(db.session.scalars(
        sa.select(DeckComponent)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(DeckComponent.deck_id == deck.id, DeckComponent.physical_status == 'unset',
               DeckComponent.card_id.is_not(None))
        .order_by(DeckBoard.counts_deck.desc(), DeckBoard.position, DeckComponent.id)))
    result = {'changed': 0, 'free': 0, 'no_copy': 0, 'not_owned': 0}
    if not lines:
        return result
    oracle_of = dict(db.session.execute(
        sa.select(Card.id, Card.oracle_id).where(Card.id.in_({line.card_id for line in lines}))).all())
    pools = _owned_pools_by_oracle(player_id, {o for o in oracle_of.values() if o})
    claimed = _player_claimed_pools(player_id)
    used: dict[tuple, int] = {}          # copies handed to lines by this run

    def free(pool) -> int:
        return pool['owned'] - claimed.get(pool['key'], 0) - used.get(pool['key'], 0)

    plan = []
    for line in lines:
        candidates = pools.get(oracle_of.get(line.card_id)) or []
        if not candidates:
            result['not_owned'] += 1
            continue
        need = line.count or 1
        current_key = _pool_key(line.card_id, line.physical_finish, line.physical_language)
        current = next((p for p in candidates if p['key'] == current_key), None)
        if current is not None and free(current) > 0:
            choice = current
        else:
            choice = (next((p for p in candidates if free(p) >= need), None)
                      or next((p for p in candidates if free(p) > 0), None))
            if choice is None:
                # No free copy anywhere: an owned printing all the same (the line shows "no free copy").
                choice = current or candidates[0]
        result['free' if free(choice) > 0 else 'no_copy'] += 1
        used[choice['key']] = used.get(choice['key'], 0) + need
        if choice['key'] != current_key:
            plan.append((line, choice))

    if not plan:
        return result
    before = _states([line for line, _choice in plan])
    for line, choice in plan:
        line.card_id = choice['card_id']
        line.physical_finish = choice['finish']
        line.physical_language = choice['language']
    db.session.flush()
    result['changed'] = len(plan)
    # The whole before-state (not cut at the bulk limit): the run is one undo step however many lines it touched.
    record_event(deck.id, 'collection_mark', {'optimize': True, 'count': len(plan),
                                              'before': {'lines': before, 'total': len(before)}})
    return result
