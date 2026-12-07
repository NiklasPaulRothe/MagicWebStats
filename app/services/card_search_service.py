"""Card search (S7): filters, tri-state printing filters, collection and deck filters, paging.

The search runs on the server: the cards table holds about 100,000 printings. ``clean_filters``
turns untrusted request values into a small dict; ``search`` returns one page of results.

Rules settled with the owner: every filter is off by default, also in the deck editor (seeing
cards that are illegal for a deck matters); with a deck chosen, results outside the deck's color
identity or not legal in its format carry a warning instead of being hidden; Universes Beyond is
the stored flag ``cards.is_universes_beyond``; "every printing" lists owned printings first; no
popularity sort; 60 results per page.
"""

from __future__ import annotations

import re
from typing import Any

import sqlalchemy as sa

from app import db
from app.models import (Card, CardColor, CardColorIdentity, CardFace, CardLegality, Deck, DeckBoard,
                        DeckComponent, OracleTag, PlayerCollectionCard)

PAGE_SIZE = 60
TEXT_MAX = 100
COLORS = ('W', 'U', 'B', 'R', 'G')
COLOR_MODES = ('including', 'exactly', 'at_most')
RARITIES = ('common', 'uncommon', 'rare', 'mythic', 'special', 'bonus')
SORTS = ('name', 'price', 'cmc', 'released')
VIEWS = ('cards', 'prints')
TRISTATE = ('require', 'exclude')                      # anything else = ignore
# Printing attribute filters with three states (F2). Values are SQL conditions on Card.
FLAG_FILTERS = {
    'first_print': lambda: Card.first_print.is_(True),
    'ub': lambda: Card.is_universes_beyond.is_(True),
    'promo': lambda: Card.promo.is_(True),
    'funny': lambda: Card.set_type == 'funny',
    'oversized': lambda: Card.oversized.is_(True),
    'full_art': lambda: Card.full_art.is_(True),
    'reprint': lambda: Card.reprint.is_(True),
}
FRAMES = ('1993', '1997', '2003', '2015', 'future')
BORDERS = ('black', 'white', 'borderless', 'silver', 'gold', 'yellow')
FINISHES = {'nonfoil': 'has_nonfoil', 'foil': 'has_foil', 'etched': 'has_etched'}
COLLECTION_FILTERS = ('owned', 'free')                 # tri-state each
# Deck format -> legality key in card_legalities.
FORMAT_LEGALITY = {'Commander': 'commander', 'EDH Lingen': 'commander', 'Brawl': 'brawl', 'Pauper': 'pauper', 'Modern': 'modern',
                   'Standard': 'standard', 'Value Vintage': 'vintage', 'Canadian Highlander': 'vintage'}
NOT_SEARCHABLE_LAYOUTS = ('token', 'double_faced_token', 'emblem', 'art_series')
NUMBER_RANGE = range(0, 21)


# --- cleaning untrusted input -----------------------------------------------------------------

def _text(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split())[:TEXT_MAX]
    return value or None


def _int(value, lo=0, hi=1000) -> int | None:
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None
    return number if lo <= number <= hi else None


def _float(value) -> float | None:
    try:
        number = round(float(str(value).replace(',', '.').strip()), 2)
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 100000 else None


def _colors(value) -> list[str]:
    if isinstance(value, str):
        value = list(value.upper())
    if not isinstance(value, (list, tuple)):
        return []
    picked = {str(v).upper() for v in value}
    return [c for c in COLORS + ('C',) if c in picked]


def clean_filters(raw: Any) -> dict:
    """A small, valid filter dict from untrusted ``raw`` (request args or a stored preset)."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    for key in ('name', 'type', 'text', 'set', 'oracle_tag'):
        value = _text(raw.get(key))
        if value:
            out[key] = value.lower() if key == 'set' else value
    for key in ('colors', 'identity'):
        picked = _colors(raw.get(key))
        if picked:
            out[key] = picked
            mode = raw.get(f'{key}_mode')
            out[f'{key}_mode'] = mode if mode in COLOR_MODES else 'including'
    for lo, hi in (('cmc_min', 'cmc_max'), ('power_min', 'power_max'), ('toughness_min', 'toughness_max')):
        for key in (lo, hi):
            value = _int(raw.get(key), 0, 20)
            if value is not None:
                out[key] = value
    for key in ('price_min', 'price_max'):
        value = _float(raw.get(key))
        if value is not None:
            out[key] = value
    rarities = raw.get('rarity')
    if isinstance(rarities, str):
        rarities = [rarities]
    if isinstance(rarities, (list, tuple)):
        picked = [r for r in RARITIES if r in rarities]
        if picked:
            out['rarity'] = picked
    legal = _text(raw.get('legal'))
    if legal and legal.lower() in FORMAT_LEGALITY.values():
        out['legal'] = legal.lower()
    for key in list(FLAG_FILTERS) + list(COLLECTION_FILTERS) + ['deck_identity', 'deck_legal']:
        state = raw.get(key)
        if state in TRISTATE:
            out[key] = state
    for key, allowed in (('frame', FRAMES), ('border', BORDERS), ('finish', tuple(FINISHES))):
        value = raw.get(key)
        state = raw.get(f'{key}_state')
        if value in allowed and state in TRISTATE:
            out[key] = value
            out[f'{key}_state'] = state
    return out


def clean_options(raw: Any) -> dict:
    """View, sort, direction and page."""
    raw = raw if isinstance(raw, dict) else {}
    return {
        'view': raw.get('view') if raw.get('view') in VIEWS else 'cards',
        'sort': raw.get('sort') if raw.get('sort') in SORTS else 'name',
        'dir': 'desc' if raw.get('dir') == 'desc' else 'asc',
        'page': _int(raw.get('page'), 1, 10000) or 1,
    }


# --- the search line: optional Scryfall-like syntax ----------------------------------------------
# "elf t:creature c:g mv<=3" -> name "elf", type "creature", colors G, mana value at most 3. Plain words stay
# the name. Unknown keys stay part of the name, so nothing typed is lost. The result is merged over the form's
# own filters and cleaned by ``clean_filters`` like any other input.

_TOKEN = re.compile(r'(-?)([a-z]+)(:|<=|>=|=|<|>)("[^"]*"|\S+)|("[^"]*"|\S+)', re.I)
_TEXT_KEYS = {'t': 'type', 'type': 'type', 'o': 'text', 'oracle': 'text', 'text': 'text',
              's': 'set', 'set': 'set', 'e': 'set', 'edition': 'set', 'tag': 'oracle_tag', 'otag': 'oracle_tag',
              'function': 'oracle_tag', 'name': 'name', 'n': 'name'}
_COLOR_KEYS = {'c': 'colors', 'color': 'colors', 'id': 'identity', 'ci': 'identity', 'identity': 'identity',
               'commander': 'identity'}
_NUMBER_KEYS = {'mv': 'cmc', 'cmc': 'cmc', 'pow': 'power', 'power': 'power', 'tou': 'toughness',
                'toughness': 'toughness', 'eur': 'price', 'price': 'price'}
_RARITY_WORDS = {'c': 'common', 'common': 'common', 'u': 'uncommon', 'uncommon': 'uncommon', 'r': 'rare',
                 'rare': 'rare', 'm': 'mythic', 'mythic': 'mythic', 's': 'special', 'special': 'special'}
_COLOR_WORDS = {'white': 'W', 'blue': 'U', 'black': 'B', 'red': 'R', 'green': 'G', 'colorless': 'C',
                'azorius': 'WU', 'dimir': 'UB', 'rakdos': 'BR', 'gruul': 'RG', 'selesnya': 'GW',
                'orzhov': 'WB', 'izzet': 'UR', 'golgari': 'BG', 'boros': 'RW', 'simic': 'GU'}
_LEGAL_WORDS = {'commander': 'commander', 'edh': 'commander', 'brawl': 'brawl', 'pauper': 'pauper',
                'modern': 'modern', 'standard': 'standard', 'vintage': 'vintage'}


def _unquote(value: str) -> str:
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] == '"' else value


def parse_query(text: str) -> dict:
    """Filters from the search line (raw values; ``clean_filters`` validates them)."""
    out: dict[str, Any] = {}
    words: list[str] = []
    for m in _TOKEN.finditer((text or '')[:TEXT_MAX * 3]):
        neg, key, op, value, plain = m.groups()
        if plain is not None:
            words.append(_unquote(plain))
            continue
        k, v = key.lower(), _unquote(value)
        if k in _TEXT_KEYS and op == ':' and not neg:
            field = _TEXT_KEYS[k]
            if field == 'name':
                words.append(v)
            else:
                out[field] = (out.get(field, '') + ' ' + v).strip() if field in ('type', 'text') else v
        elif k in _COLOR_KEYS and not neg:
            letters = _COLOR_WORDS.get(v.lower(), v.upper())
            if letters and all(ch in 'WUBRGC' for ch in letters):
                field = _COLOR_KEYS[k]
                out[field] = list(dict.fromkeys(letters))
                out[f'{field}_mode'] = {'=': 'exactly', '<=': 'at_most', '<': 'at_most'}.get(
                    op, 'at_most' if field == 'identity' and op == ':' else 'including')
            else:
                words.append(m.group(0))
        elif k in _NUMBER_KEYS and not neg:
            field = _NUMBER_KEYS[k]
            try:
                number = float(v.replace(',', '.'))
            except ValueError:
                words.append(m.group(0))
                continue
            if field != 'price':
                number = int(number)
            lo, hi = f'{field}_min', f'{field}_max'
            if op in (':', '='):
                out[lo] = out[hi] = number
            elif op in ('<=', '<'):
                out[hi] = number - (1 if op == '<' and field != 'price' else 0)
            else:
                out[lo] = number + (1 if op == '>' and field != 'price' else 0)
        elif k in ('r', 'rarity') and v.lower() in _RARITY_WORDS and not neg:
            out.setdefault('rarity', []).append(_RARITY_WORDS[v.lower()])
        elif k in ('f', 'format', 'legal') and v.lower() in _LEGAL_WORDS and not neg:
            out['legal'] = _LEGAL_WORDS[v.lower()]
        elif k == 'is' and v.lower() in ('owned', 'free', 'firstprint', 'promo', 'ub', 'fullart', 'reprint'):
            field = {'firstprint': 'first_print', 'fullart': 'full_art'}.get(v.lower(), v.lower())
            out[field] = 'exclude' if neg else 'require'
        else:
            words.append(m.group(0))
    if words:
        out['name'] = ' '.join(words)
    return out


def expand_query(values: dict) -> dict:
    """``values`` with the search line's syntax turned into filters (the keys win over the form's fields)."""
    values = dict(values or {})
    line = values.get('name')
    if isinstance(line, str) and has_syntax(line):
        parsed = parse_query(line)
        values.pop('name', None)
        values.update(parsed)
    return values


def has_syntax(text: str) -> bool:
    """True when the search line uses at least one key (``t:``, ``mv<=3`` …)."""
    for m in _TOKEN.finditer(text or ''):
        neg, key, op, value, plain = m.groups()
        if plain is None and key and key.lower() in (set(_TEXT_KEYS) | set(_COLOR_KEYS) | set(_NUMBER_KEYS)
                                                     | {'r', 'rarity', 'f', 'format', 'legal', 'is'}):
            return True
    return False


def request_values(args) -> dict:
    """Flatten a Werkzeug MultiDict: list for multi-value keys, else the single value."""
    out = {}
    for key in args.keys():
        values = args.getlist(key)
        out[key] = values if key in ('colors', 'identity', 'rarity') else values[-1]
    return out


# --- deck context ----------------------------------------------------------------------------

def deck_letters(deck: Deck) -> set[str] | None:
    """The colors the deck may use, or None when unknown."""
    if deck is None:
        return None
    from app.services.my_decks_service import _color_lookup
    known = _color_lookup().get(deck.color_identity)
    if known is not None:
        return set(known['letters'])
    return set() if deck.color_identity == 'Colorless' else None


# --- the collection --------------------------------------------------------------------------

def collection_counts(player_id: int | None) -> tuple[dict[str, int], dict[str, int]]:
    """({card_id: owned copies}, {card_id: copies claimed in active decks}) for a player."""
    if player_id is None:
        return {}, {}
    from app.services.collection_service import _player_claimed_pools, _player_owned_pools
    owned: dict[str, int] = {}
    for (card_id, _f, _l), n in _player_owned_pools(player_id).items():
        owned[card_id] = owned.get(card_id, 0) + n
    claimed: dict[str, int] = {}
    for (card_id, _f, _l), n in _player_claimed_pools(player_id).items():
        claimed[card_id] = claimed.get(card_id, 0) + n
    return owned, claimed


def _oracles_of(card_ids) -> dict[str, str]:
    ids = list(card_ids)
    if not ids:
        return {}
    return dict(db.session.execute(sa.select(Card.id, Card.oracle_id).where(Card.id.in_(ids))).all())


# --- building the query ------------------------------------------------------------------------

def _words(column, text):
    return [column.ilike(f'%{word}%') for word in text.split()]


def _tristate(condition, state):
    return condition if state == 'require' else sa.not_(condition)


def _color_condition(table, colors: list[str], mode: str):
    """Colors of a card (table: CardColor or CardColorIdentity) by mode. 'C' means colorless."""
    wanted = [c for c in colors if c != 'C']
    has = lambda color: sa.exists().where(table.card_id == Card.id, table.color == color)   # noqa: E731
    has_other = sa.exists().where(table.card_id == Card.id, table.color.not_in(wanted or ['-']))
    none = ~sa.exists().where(table.card_id == Card.id)
    if not wanted:                                   # only "colorless" chosen
        return none
    if mode == 'exactly':
        return sa.and_(*[has(c) for c in wanted], ~has_other)
    if mode == 'at_most':                            # no other color; colorless cards fit too
        return ~has_other
    return sa.and_(*[has(c) for c in wanted])        # including


def _number_range(column, lo, hi):
    lo = 0 if lo is None else lo
    hi = 20 if hi is None else hi
    return column.in_([str(n) for n in NUMBER_RANGE if lo <= n <= hi])


def _legal_in(fmt: str):
    return sa.exists().where(CardLegality.card_id == Card.id, CardLegality.format == fmt,
                             CardLegality.status.in_(('legal', 'restricted')))


def _outside_identity(letters: set[str]):
    return sa.exists().where(CardColorIdentity.card_id == Card.id,
                             CardColorIdentity.color.not_in(sorted(letters) or ['-']))


def conditions(filters: dict, *, deck=None, owned=None, claimed=None) -> list:
    """SQL conditions on Card for the cleaned filters."""
    f = filters
    conds = [Card.layout.not_in(NOT_SEARCHABLE_LAYOUTS)]
    if f.get('name'):
        conds += _words(Card.name, f['name'])
    if f.get('type'):
        conds += _words(Card.type_line, f['type'])
    if f.get('text'):
        for word in f['text'].split():
            conds.append(sa.or_(Card.oracle_text.ilike(f'%{word}%'),
                                sa.exists().where(CardFace.card_id == Card.id,
                                                  CardFace.oracle_text.ilike(f'%{word}%'))))
    if f.get('set'):
        conds.append(sa.func.lower(Card.set_code) == f['set'])
    if f.get('colors'):
        conds.append(_color_condition(CardColor, f['colors'], f.get('colors_mode', 'including')))
    if f.get('identity'):
        conds.append(_color_condition(CardColorIdentity, f['identity'], f.get('identity_mode', 'including')))
    if 'cmc_min' in f:
        conds.append(Card.cmc >= f['cmc_min'])
    if 'cmc_max' in f:
        conds.append(Card.cmc <= f['cmc_max'])
    if 'power_min' in f or 'power_max' in f:
        conds.append(_number_range(Card.power, f.get('power_min'), f.get('power_max')))
    if 'toughness_min' in f or 'toughness_max' in f:
        conds.append(_number_range(Card.toughness, f.get('toughness_min'), f.get('toughness_max')))
    if 'price_min' in f:
        conds.append(Card.price_eur >= f['price_min'])
    if 'price_max' in f:
        conds.append(Card.price_eur <= f['price_max'])
    if f.get('rarity'):
        conds.append(Card.rarity.in_(f['rarity']))
    if f.get('legal'):
        conds.append(_legal_in(f['legal']))
    if f.get('oracle_tag'):
        conds.append(sa.exists().where(OracleTag.oracle_id == Card.oracle_id,
                                       sa.func.lower(OracleTag.tag) == f['oracle_tag'].lower()))
    for key, make in FLAG_FILTERS.items():
        if f.get(key) in TRISTATE:
            conds.append(_tristate(sa.func.coalesce(make(), False), f[key]))
    if f.get('frame'):
        conds.append(_tristate(sa.func.coalesce(Card.frame == f['frame'], False), f['frame_state']))
    if f.get('border'):
        conds.append(_tristate(sa.func.coalesce(Card.border_color == f['border'], False), f['border_state']))
    if f.get('finish'):
        column = getattr(Card, FINISHES[f['finish']])
        conds.append(_tristate(sa.func.coalesce(column.is_(True), False), f['finish_state']))
    # Collection (F5): by oracle id, so any printing counts as "in my collection".
    if owned is not None and (f.get('owned') or f.get('free')):
        oracles = _oracles_of(owned)
        if f.get('owned'):
            ids = sorted(set(oracles.values())) or ['-']
            conds.append(_tristate(Card.oracle_id.in_(ids), f['owned']))
        if f.get('free'):
            free_ids = [cid for cid, n in owned.items() if n > (claimed or {}).get(cid, 0)]
            ids = sorted({oracles[c] for c in free_ids if c in oracles}) or ['-']
            conds.append(_tristate(Card.oracle_id.in_(ids), f['free']))
    # Deck (F6): off by default; when turned on, require or exclude.
    if deck is not None:
        letters = deck_letters(deck)
        if f.get('deck_identity') and letters is not None:
            conds.append(_tristate(~_outside_identity(letters), f['deck_identity']))
        fmt = FORMAT_LEGALITY.get(deck.format)
        if f.get('deck_legal') and fmt:
            conds.append(_tristate(_legal_in(fmt), f['deck_legal']))
    return conds


SORT_COLUMNS = {'name': Card.name, 'price': Card.price_eur, 'cmc': Card.cmc, 'released': Card.released_at}


def search(filters: dict, options: dict, *, player_id=None, deck=None, page_size: int = PAGE_SIZE) -> dict:
    """One page of results: ``{'results', 'total', 'page', 'pages', 'view'}``. ``page_size`` is at most
    ``PAGE_SIZE`` (the panel beside the cards shows a short list)."""
    PAGE = max(1, min(int(page_size), PAGE_SIZE))
    owned, claimed = collection_counts(player_id)
    conds = conditions(filters, deck=deck, owned=owned, claimed=claimed)
    page, view = options['page'], options['view']
    desc = options['dir'] == 'desc'
    column = SORT_COLUMNS[options['sort']]

    if view == 'prints':
        total = db.session.scalar(sa.select(sa.func.count()).select_from(Card).where(*conds)) or 0
        owned_ids = sorted(owned) or ['-']
        order = [sa.case((Card.id.in_(owned_ids), 0), else_=1),          # owned printings first
                 (column.desc() if desc else column.asc()).nulls_last(), Card.name, Card.id]
        cards = list(db.session.scalars(sa.select(Card).where(*conds).order_by(*order)
                                        .offset((page - 1) * PAGE).limit(PAGE)))
    else:
        agg = {'name': sa.func.min(Card.name), 'price': sa.func.min(Card.price_eur),
               'cmc': sa.func.min(Card.cmc), 'released': sa.func.max(Card.released_at)}[options['sort']]
        grouped = (sa.select(Card.oracle_id, agg.label('k'), sa.func.min(Card.name).label('n'))
                   .where(*conds).group_by(Card.oracle_id).subquery())
        total = db.session.scalar(sa.select(sa.func.count()).select_from(grouped)) or 0
        key = grouped.c.k.desc() if desc else grouped.c.k.asc()
        oracle_ids = list(db.session.scalars(
            sa.select(grouped.c.oracle_id).order_by(key.nulls_last(), grouped.c.n, grouped.c.oracle_id)
            .offset((page - 1) * PAGE).limit(PAGE)))
        printings = list(db.session.scalars(sa.select(Card).where(Card.oracle_id.in_(oracle_ids or ['-']), *conds)))
        cards = [representative([p for p in printings if p.oracle_id == oid], owned) for oid in oracle_ids]
    results = describe(cards, owned=owned, claimed=claimed, player_id=player_id, deck=deck)
    pages = max(1, (total + PAGE - 1) // PAGE)
    return {'results': results, 'total': total, 'page': page, 'pages': pages, 'view': view}


def representative(printings: list[Card], owned: dict[str, int]) -> Card:
    """The printing shown for a card: an owned one (newest), else the newest non-promo, else newest."""
    def newest(cards):
        return max(cards, key=lambda c: (c.released_at is not None, c.released_at or 0, c.id))
    mine = [p for p in printings if owned.get(p.id)]
    if mine:
        return newest(mine)
    regular = [p for p in printings if not p.promo]
    return newest(regular or printings)


def _decks_with(player_id, oracle_ids) -> dict[str, list[dict]]:
    """The player's active decks that contain each oracle id on a board that counts toward the deck (F10)."""
    out: dict[str, list[dict]] = {}
    if player_id is None or not oracle_ids:
        return out
    rows = db.session.execute(
        sa.select(Card.oracle_id, Deck.id, Deck.name)
        .select_from(DeckComponent)
        .join(Deck, Deck.id == DeckComponent.deck_id)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .join(Card, Card.id == DeckComponent.card_id)
        .where(Deck.player_id == player_id, Deck.active.is_(True),      # active decks only (owner, S9 review)
               DeckBoard.counts_deck.is_(True), Card.oracle_id.in_(oracle_ids))
        .distinct().order_by(Deck.name)).all()
    for oracle_id, deck_id, name in rows:
        out.setdefault(oracle_id, []).append({'id': deck_id, 'name': name})
    return out


def describe(cards: list[Card], *, owned, claimed, player_id, deck) -> list[dict]:
    """JSON-ready rows for the result list (with warnings when a deck is chosen)."""
    if not cards:
        return []
    ids = [c.id for c in cards]
    images = dict(db.session.execute(sa.select(CardFace.card_id, CardFace.image_uri)
                                     .where(CardFace.card_id.in_(ids), CardFace.face_index == 0)).all())
    decks = _decks_with(player_id, sorted({c.oracle_id for c in cards}))
    letters = deck_letters(deck) if deck is not None else None
    outside, illegal = set(), set()
    if deck is not None:
        if letters is not None:
            outside = set(db.session.scalars(sa.select(CardColorIdentity.card_id).where(
                CardColorIdentity.card_id.in_(ids), CardColorIdentity.color.not_in(sorted(letters) or ['-']))))
        fmt = FORMAT_LEGALITY.get(deck.format)
        if fmt:
            legal = set(db.session.scalars(sa.select(CardLegality.card_id).where(
                CardLegality.card_id.in_(ids), CardLegality.format == fmt,
                CardLegality.status.in_(('legal', 'restricted')))))
            illegal = set(ids) - legal
    rows = []
    for c in cards:
        have = owned.get(c.id, 0)
        rows.append({
            'card_id': c.id, 'oracle_id': c.oracle_id, 'name': c.name, 'mana_cost': c.mana_cost,
            'type_line': c.type_line, 'set_code': (c.set_code or '').upper(), 'set_name': c.set_name,
            'collector_number': c.collector_number, 'released_at': c.released_at,
            'price_eur': float(c.price_eur) if c.price_eur is not None else None,
            'image': images.get(c.id), 'owned': have, 'free': max(0, have - claimed.get(c.id, 0)),
            'decks': decks.get(c.oracle_id, []),
            'outside_identity': c.id in outside, 'not_legal': c.id in illegal,
            'is_ub': bool(c.is_universes_beyond),
        })
    return rows
