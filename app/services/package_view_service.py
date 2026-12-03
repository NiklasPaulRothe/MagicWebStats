"""What the card package pages show (S12c, design pass): every card of a package resolved to a printing, so the
pages can show pictures, prices, types and a mana curve like a deck, plus the format check of a package.

A package names cards only (oracle id). For showing them, one printing per card is picked: a printing the viewer
owns first, else the newest regular English printing. Nothing is stored; nothing here writes.

The colour identity is the one of the cards in the package; it is never compared with a commander. A package with
a format that has rules is checked for the legality of every card and the number of copies (Commander: one each,
basics and "any number of" cards excepted). Deck size and the commander are not checked.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa
from sqlalchemy.orm import selectinload

from app import db
from app.models import Card, CardPackage, PlayerCollectionCard

SKIPPED_LAYOUTS = ('token', 'emblem', 'double_faced_token', 'art_series')
WUBRG = 'WUBRG'
CURVE_MAX = 7                 # the last column of the curve is "7+"
PREVIEW_NAMES = 4


def _owned(player_id: Optional[int]) -> tuple[set[str], dict[str, int]]:
    """(card ids the player owns, copies owned per oracle id)."""
    if player_id is None:
        return set(), {}
    rows = db.session.execute(
        sa.select(PlayerCollectionCard.card_id, Card.oracle_id, PlayerCollectionCard.count)
        .join(Card, Card.id == PlayerCollectionCard.card_id)
        .where(PlayerCollectionCard.player_id == player_id)).all()
    ids, per_oracle = set(), {}
    for card_id, oracle_id, count in rows:
        ids.add(card_id)
        per_oracle[oracle_id] = per_oracle.get(oracle_id, 0) + int(count or 0)
    return ids, per_oracle


def _pick(printings: list[Card], owned_ids: set[str]) -> Card:
    def newest(cards):
        return max(cards, key=lambda c: (c.released_at is not None, c.released_at or 0, c.id))
    mine = [c for c in printings if c.id in owned_ids]
    if mine:
        return newest(mine)
    english = [c for c in printings if (c.lang or 'en').lower() == 'en'] or printings
    regular = [c for c in english if not c.promo] or english
    return newest(regular)


def printings_for(oracle_ids: Iterable[str], owned_ids: set[str]) -> dict[str, Card]:
    """One printing per oracle id (see module docstring), with faces, colours and legalities loaded."""
    ids = sorted({o for o in oracle_ids if o})
    if not ids:
        return {}
    cards = db.session.scalars(
        sa.select(Card).where(Card.oracle_id.in_(ids), Card.layout.not_in(SKIPPED_LAYOUTS))
        .options(selectinload(Card.faces), selectinload(Card.colors), selectinload(Card.color_identity),
                 selectinload(Card.legalities))).all()
    by_oracle: dict[str, list[Card]] = {}
    for card in cards:
        by_oracle.setdefault(card.oracle_id, []).append(card)
    return {oracle: _pick(group, owned_ids) for oracle, group in by_oracle.items()}


def _letters(colors) -> str:
    present = {c.color for c in colors}
    return ''.join(c for c in WUBRG if c in present)


def _entry(line, card: Optional[Card], owned: dict[str, int]) -> dict:
    """A package line in the shape of a deck entry (deck_view_service.build_deck_entries)."""
    from app.services.deck_view_service import classify_type, display_price, has_fuse
    faces = sorted(card.faces, key=lambda f: f.face_index) if card else []
    price_each = display_price(card, 'Normal') if card else None
    have = owned.get(line.oracle_id, 0)
    return {
        'component_id': line.id, 'card_id': card.id if card else None, 'oracle_id': line.oracle_id,
        'name': line.name, 'count': line.count,
        'image': faces[0].image_uri if faces else None,
        'image_back': faces[1].image_uri if len(faces) > 1 else None,
        'mana_cost': (card.mana_cost if card else None) or (faces[0].mana_cost if faces else None),
        'cmc': float(card.cmc) if card and card.cmc is not None else None,
        'type_line': card.type_line if card else '',
        'oracle_text': ((card.oracle_text or '\n'.join(f.oracle_text for f in faces if f.oracle_text))
                        if card else ''),
        'type_group': classify_type(card.type_line if card else '', has_fuse(card)),
        'colors': _letters(card.colors) if card else '',
        'color_identity': _letters(card.color_identity) if card else '',
        'rarity': card.rarity if card else None,
        'set_code': card.set_code if card else None, 'set_name': card.set_name if card else None,
        'price_each': price_each,
        'price_total': round(price_each * line.count, 2) if price_each is not None else None,
        'categories': [line.category] if line.category else [],
        'owned': have, 'owned_enough': have >= line.count,
        'rule_notes': [],
    }


def check_package(package: CardPackage, cards: dict[str, Card]) -> dict:
    """The format check of a package (legality and copies), or ``has_rules`` False for "any format"."""
    from app.services.format_rules_service import FORMATS, Context, Line, evaluate_cards
    from app.models import FormatBan
    fmt = package.format or ''
    rules = FORMATS.get(fmt)
    if rules is None:
        return evaluate_cards(fmt, [], Context(format=fmt))
    lines = []
    for ln in package.lines:
        card = cards.get(ln.oracle_id)
        faces = sorted(card.faces, key=lambda f: f.face_index) if card else []
        status = next((lg.status for lg in card.legalities if lg.format == rules['key']), None) if card else None
        lines.append(Line(
            component_id=ln.id, name=ln.name, count=ln.count, board_kind='main', counts_deck=True,
            oracle_id=ln.oracle_id, type_line=(card.type_line if card else '') or '',
            oracle_text=((card.oracle_text or '\n'.join(f.oracle_text for f in faces if f.oracle_text))
                         if card else '') or '',
            status=status if card else None))
    ctx = Context(format=fmt)
    if rules.get('community_bans'):
        ctx.bans = {n.lower() for n in db.session.scalars(
            sa.select(FormatBan.card_name).where(FormatBan.format == fmt))}
    return evaluate_cards(fmt, lines, ctx)


def _identity(entries: list[dict]) -> str:
    letters = {c for e in entries for c in e['color_identity']}
    return ''.join(c for c in WUBRG if c in letters)


def _cover(entries: list[dict]) -> Optional[str]:
    from app.services.deck_hub_service import art_crop
    for e in entries:
        if e['image']:
            return art_crop(e['image'])
    return None


def _totals(entries: list[dict]) -> dict:
    priced = [e['price_total'] for e in entries if e['price_total'] is not None]
    return {'cards': sum(e['count'] for e in entries), 'lines': len(entries),
            'price': round(sum(priced), 2), 'unpriced': sum(1 for e in entries if e['price_total'] is None),
            'owned': sum(min(e['owned'], e['count']) for e in entries)}


def facts(entries: list[dict]) -> dict:
    """Mana curve (nonland cards, 0 to 7+) and the number of cards per type group."""
    from app.services.deck_view_service import TYPE_GROUP_ORDER
    curve = [0] * (CURVE_MAX + 1)
    types: dict[str, int] = {}
    for e in entries:
        types[e['type_group']] = types.get(e['type_group'], 0) + e['count']
        if e['type_group'] != 'Land':
            curve[min(int(e['cmc'] or 0), CURVE_MAX)] += e['count']
    order = {t: i for i, t in enumerate(TYPE_GROUP_ORDER)}
    type_rows = sorted(types.items(), key=lambda kv: (order.get(kv[0], 99), kv[0]))
    return {'curve': curve, 'curve_max': max(curve) or 1, 'types': type_rows,
            'types_max': max(types.values()) if types else 1}


def package_view(package: CardPackage, viewer) -> dict:
    """Everything the package page needs."""
    owned_ids, owned = _owned(getattr(viewer, 'player_id', None))
    cards = printings_for((ln.oracle_id for ln in package.lines), owned_ids)
    entries = [_entry(ln, cards.get(ln.oracle_id), owned) for ln in package.lines]
    rules = check_package(package, cards)
    for e in entries:
        e['rule_notes'] = rules['by_line'].get(e['component_id'], [])
    entries.sort(key=lambda e: (e['name'].casefold(), e['component_id']))
    return {'entries': entries, 'rules': rules, 'identity': _identity(entries), 'cover': _cover(entries),
            'totals': _totals(entries), 'facts': facts(entries)}


def tiles(packages: list[CardPackage], viewer) -> list[dict]:
    """One tile per package for the overview (cover, identity, check, counts, price, owned, a few names)."""
    from app.models import User
    owned_ids, owned = _owned(getattr(viewer, 'player_id', None))
    cards = printings_for((ln.oracle_id for p in packages for ln in p.lines), owned_ids)
    owners = {u.id: u.username for u in db.session.scalars(
        sa.select(User).where(User.id.in_({p.user_id for p in packages} or {0})))}
    out = []
    for p in packages:
        entries = [_entry(ln, cards.get(ln.oracle_id), owned) for ln in p.lines]
        rules = check_package(p, cards)
        names = sorted((e['name'] for e in entries), key=str.casefold)
        out.append({'id': p.id, 'name': p.name, 'description': p.description, 'format': p.format,
                    'public': bool(p.public), 'owner': owners.get(p.user_id), 'user_id': p.user_id,
                    'identity': _identity(entries), 'cover': _cover(entries), 'totals': _totals(entries),
                    'has_rules': rules['has_rules'], 'problems': rules['problems'],
                    'findings': [f['message'] for f in rules['findings']][:3],
                    'names': names[:PREVIEW_NAMES], 'more': max(0, len(names) - PREVIEW_NAMES),
                    'search': ' '.join([p.name] + names).lower(),
                    'updated': p.updated_at.isoformat() if p.updated_at else ''})
    return out


def add_preview(package: CardPackage, deck, viewer) -> dict:
    """What adding the package to ``deck`` would do: new cards, cards already in the deck (they add to the count)
    and cards outside the deck's colours (a warning only)."""
    from app.models import DeckComponent
    from app.services.card_search_service import deck_letters
    owned_ids, owned = _owned(getattr(viewer, 'player_id', None))
    cards = printings_for((ln.oracle_id for ln in package.lines), owned_ids)
    in_deck = set(db.session.scalars(
        sa.select(Card.oracle_id).join(DeckComponent, DeckComponent.card_id == Card.id)
        .where(DeckComponent.deck_id == deck.id)))
    letters = deck_letters(deck)
    new, already, outside = [], [], []
    for ln in package.lines:
        (already if ln.oracle_id in in_deck else new).append(ln.name)
        card = cards.get(ln.oracle_id)
        if card is not None and letters is not None and set(_letters(card.color_identity)) - letters:
            outside.append(ln.name)
    return {'new': sorted(new, key=str.casefold), 'already': sorted(already, key=str.casefold),
            'outside': sorted(outside, key=str.casefold), 'cards': sum(ln.count for ln in package.lines)}


def export_text(package: CardPackage) -> str:
    """The package as a plain list: "2 Rampant Growth [Ramp]" per line (it can be pasted back)."""
    rows = sorted(package.lines, key=lambda ln: ((ln.category or '').casefold(), ln.name.casefold()))
    return '\n'.join(f'{ln.count} {ln.name}' + (f' [{ln.category}]' if ln.category else '') for ln in rows) + '\n'
