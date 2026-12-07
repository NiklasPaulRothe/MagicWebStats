"""Format rules for decks (spec S9, plan B2, C18, C20).

``check_deck(deck)`` loads the deck's lines and returns the findings of its format. Findings are
warnings only: nothing is blocked. ``evaluate(...)`` is the pure part: it works on plain ``Line``
objects and a ``Context`` so every rule is testable without a database.

Boards: the deck is every line on a board that counts toward the deck, except the companion board
(a companion is outside the deck). The sideboard is the board of kind ``side``, whatever its
"counts toward deck" switch says. The companion counts as a sideboard card in constructed formats.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.orm import selectinload

from app import db
from app.models import (BOARD_COMMANDER, BOARD_COMPANION, BOARD_SIDE, Card, DeckBoard, DeckComponent,
                        FormatBan, FormatPoints)

PROBLEM = 'problem'
NOTE = 'note'

IGNORED_LAYOUTS = ('token', 'double_faced_token', 'emblem', 'art_series')

# One description per format. ``key`` is the Scryfall legality key.
FORMATS = {
    'Commander': dict(key='commander', min=100, exact=True, side=False, copies=1, commander=True),
    # Commander with the ban list of the Lingen playgroup (a Moxfield deck, fetched nightly into format_bans).
    'EDH Lingen': dict(key='commander', min=100, exact=True, side=False, copies=1, commander=True,
                       community_bans=True),
    'Pauper': dict(key='pauper', min=60, side=15, copies=4),
    'Modern': dict(key='modern', min=60, side=15, copies=4),
    'Standard': dict(key='standard', min=60, side=15, copies=4),
    'Value Vintage': dict(key='vintage', min=60, side=15, copies=4, restricted_one=True,
                          budget=30.0, community_bans=True),
    'Canadian Highlander': dict(key='vintage', min=100, side=False, copies=1, points=10),
}
NUMBER_WORDS = {'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8,
                'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'thirteen': 13, 'fourteen': 14,
                'fifteen': 15}
PERMANENT_TYPES = ('Creature', 'Artifact', 'Enchantment', 'Land', 'Planeswalker', 'Battle')
CARD_TYPES = ('Artifact', 'Battle', 'Creature', 'Enchantment', 'Instant', 'Kindred', 'Land',
              'Planeswalker', 'Sorcery', 'Tribal')


@dataclass
class Line:
    component_id: int
    name: str
    count: int
    board_kind: str
    counts_deck: bool
    oracle_id: Optional[str] = None
    type_line: str = ''
    oracle_text: str = ''
    mana_cost: str = ''
    cmc: float = 0.0
    power: Optional[str] = None
    identity: frozenset = frozenset()
    keywords: frozenset = frozenset()
    status: Optional[str] = None            # legality of this printing in the format, None = unknown

    @property
    def front_type(self) -> str:
        return (self.type_line or '').split('//')[0].strip()

    @property
    def front_name(self) -> str:
        return (self.name or '').split('//')[0].strip()

    @property
    def is_basic(self) -> bool:
        return bool(re.search(r'\bBasic\b.*\bLand\b', self.front_type))

    @property
    def is_snow(self) -> bool:
        return 'Snow' in self.front_type

    @property
    def is_land(self) -> bool:
        return 'Land' in self.front_type

    @property
    def is_permanent(self) -> bool:
        return any(t in self.front_type for t in PERMANENT_TYPES)

    def card_types(self) -> set[str]:
        before_dash = re.split(r'[—-]', self.front_type)[0]
        return {t for t in CARD_TYPES if t in before_dash}

    def subtypes(self) -> set[str]:
        parts = re.split(r'\s+[—-]\s+', self.front_type, maxsplit=1)
        return set(parts[1].split()) if len(parts) > 1 else set()


@dataclass
class Context:
    format: str
    letters: Optional[set] = None                     # colours the deck may use; None = unknown
    deck_commander: Optional[str] = None
    deck_partner: Optional[str] = None
    bans: set = field(default_factory=set)            # lower-case names (community bans)
    points: dict = field(default_factory=dict)        # lower-case name -> points
    points_date: object = None
    cheapest: dict = field(default_factory=dict)      # oracle_id -> USD of the cheapest eligible printing


def _t(message, **kw):
    from app.i18n import _
    return _(message, **kw)


def finding(code, message, lines=(), severity=PROBLEM) -> dict:
    return {'code': code, 'severity': severity, 'message': message,
            'lines': sorted({ln.component_id if isinstance(ln, Line) else ln for ln in lines})}


# --- card helpers -----------------------------------------------------------------------------

def copies_allowed(line: Line, default: int) -> Optional[int]:
    """How many copies a card may have: None = any number."""
    if line.is_basic:
        return None
    text = line.oracle_text or ''
    if re.search(r'any number of cards named', text, re.I):
        return None
    m = re.search(r'up to (\w+) cards named', text, re.I)
    if m and m.group(1).lower() in NUMBER_WORDS:
        return NUMBER_WORDS[m.group(1).lower()]
    return default


def _by_oracle(lines):
    groups: dict[str, list[Line]] = {}
    for ln in lines:
        groups.setdefault(ln.oracle_id or ln.name.lower(), []).append(ln)
    return groups


def _total(lines) -> int:
    return sum(ln.count for ln in lines)


# --- commanders -------------------------------------------------------------------------------

def _partner_kind(line: Line) -> Optional[str]:
    """'Partner' or 'Partner—<group>' for a plain partner card, else None."""
    for text_line in (line.oracle_text or '').splitlines():
        m = re.match(r'^Partner(?!\s+with)\s*(?:[—-]\s*(.+?))?\s*(?:\(.*)?$', text_line.strip())
        if m:
            return (m.group(1) or '').strip().lower() or 'partner'
    return None


def _partner_with(line: Line) -> Optional[str]:
    m = re.search(r'Partner with ([^\n(]+)', line.oracle_text or '')
    return m.group(1).strip().lower() if m else None


def can_be_commander(line: Line) -> bool:
    ft = line.front_type
    if 'Legendary' in ft and 'Creature' in ft:
        return True
    if 'Legendary' in ft and ('Vehicle' in ft or 'Spacecraft' in ft) and line.power not in (None, ''):
        return True
    return bool(re.search(r'can be your commander', line.oracle_text or '', re.I))


def _is_background(line: Line) -> bool:
    return 'Background' in line.front_type


def pair_allowed(a: Line, b: Line) -> bool:
    pa, pb = _partner_kind(a), _partner_kind(b)
    if pa and pb and pa == pb:
        return True
    wa, wb = _partner_with(a), _partner_with(b)
    if wa and wb and wa == b.front_name.lower() and wb == a.front_name.lower():
        return True
    text_a, text_b = a.oracle_text or '', b.oracle_text or ''
    if 'Friends forever' in text_a and 'Friends forever' in text_b:
        return True
    for x, y in ((a, b), (b, a)):
        if 'Choose a Background' in (x.oracle_text or '') and _is_background(y):
            return True
        if "Doctor's companion" in (x.oracle_text or '') and 'Doctor' in y.front_type and 'Time Lord' in y.front_type:
            return True
    return False


def check_commanders(lines: list[Line], ctx: Context) -> list[dict]:
    out = []
    board = [ln for ln in lines if ln.board_kind == BOARD_COMMANDER]
    if not board:
        if not (ctx.deck_commander or ctx.deck_partner):
            out.append(finding('no_commander', _t('The deck has no commander.')))
        return out
    if len(board) > 2:
        out.append(finding('commander_count', _t('A deck has at most two commanders.'), board))
    elif len(board) == 2 and not pair_allowed(board[0], board[1]):
        out.append(finding('commander_pair', _t('These two cards cannot be commanders together.'), board))
    else:
        pair = len(board) == 2
        for ln in board:
            if can_be_commander(ln) or (pair and _is_background(ln)):
                continue
            out.append(finding('commander_invalid',
                               _t('%(name)s cannot be a commander.', name=ln.front_name), [ln]))
    return out


def check_commander_sync(lines: list[Line], ctx: Context) -> list[dict]:
    """The commander board and the deck's commander and partner names must be the same cards."""
    from app.services.deck_view_service import name_keys
    board = [ln for ln in lines if ln.board_kind == BOARD_COMMANDER]
    fields = [n for n in (ctx.deck_commander, ctx.deck_partner) if n]
    if not board and not fields:
        return []
    board_keys = [name_keys(ln.name) | name_keys(ln.front_name) for ln in board]
    field_keys = [name_keys(n) for n in fields]
    # Every card on the commander board is the deck's commander or partner.
    on_board_ok = all(any(bk & fk for fk in field_keys) for bk in board_keys)
    # The commander itself must be on the board. The partner is a commander too, but it may sit in another
    # stack or not be in the list yet; that is not a mismatch.
    required = field_keys[:1] if board_keys else field_keys
    present = all(any(fk & bk for bk in board_keys) for fk in required)
    ok = on_board_ok and present
    if ok:
        return []
    return [finding('commander_sync',
                    _t('The commander board and the deck\'s commander names are not the same cards.'), board)]


# --- companions -------------------------------------------------------------------------------

def _symbols(mana_cost: str) -> list[str]:
    return [s for s in re.findall(r'\{([^}]+)\}', mana_cost or '') if not s.isdigit()]


_ACTIVATED_KEYWORDS = ('Equip', 'Crew', 'Level up', 'Cycling', 'Channel', 'Fortify', 'Reconfigure',
                       'Outlast', 'Ninjutsu', 'Unearth', 'Embalm', 'Eternalize', 'Monstrosity',
                       'Adapt', 'Boast', 'Bestow', 'Transmute', 'Landcycling', 'Forecast')


def _has_activated_ability(line: Line) -> bool:
    for text_line in (line.oracle_text or '').splitlines():
        text_line = re.sub(r'\(.*?\)', '', text_line)
        if ':' in text_line and not re.search(r':\s*Add\b', text_line):
            return True
        if any(text_line.strip().startswith(k) for k in _ACTIVATED_KEYWORDS):
            return True
    return False


def _nonland(deck):
    return [ln for ln in deck if not ln.is_land]


COMPANIONS = {
    'gyruda, doom of depths': ('every nonland card has an even mana value',
                               lambda deck, min_size: [ln for ln in _nonland(deck) if int(ln.cmc) % 2 != 0]),
    'jegantha, the wellspring': ('no card has the same mana symbol twice in its cost',
                                 lambda deck, min_size: [
                                     ln for ln in deck
                                     if len(set(_symbols(ln.mana_cost))) != len(_symbols(ln.mana_cost))]),
    'kaheera, the orphanguard': ('every creature is a Cat, Elemental, Nightmare, Dinosaur or Beast',
                                 lambda deck, min_size: [
                                     ln for ln in deck if 'Creature' in ln.front_type
                                     and not ln.subtypes() & {'Cat', 'Elemental', 'Nightmare', 'Dinosaur', 'Beast'}]),
    'keruga, the macrocosm': ('every nonland card has mana value 3 or more',
                              lambda deck, min_size: [ln for ln in _nonland(deck) if ln.cmc < 3]),
    'lurrus of the dream-den': ('every permanent card has mana value 2 or less',
                                lambda deck, min_size: [ln for ln in deck if ln.is_permanent and ln.cmc > 2]),
    'lutri, the spellchaser': ('no nonland card appears more than once',
                               lambda deck, min_size: [
                                   ln for g in _by_oracle(_nonland(deck)).values()
                                   if _total(g) > 1 for ln in g]),
    'obosh, the preypiercer': ('every nonland card has an odd mana value',
                               lambda deck, min_size: [ln for ln in _nonland(deck) if int(ln.cmc) % 2 != 1]),
    'umori, the collector': ('all nonland cards share a card type',
                             lambda deck, min_size: (
                                 [] if not _nonland(deck) or set.intersection(
                                     *[ln.card_types() for ln in _nonland(deck)])
                                 else _nonland(deck))),
    'yorion, sky nomad': ('the deck has at least 20 cards more than the minimum',
                          lambda deck, min_size: (
                              [] if _total(deck) >= min_size + 20 else [])),
    'zirda, the dawnwaker': ('every permanent card has an activated ability that is not a mana ability',
                             lambda deck, min_size: [
                                 ln for ln in deck if ln.is_permanent and not _has_activated_ability(ln)]),
}


def check_companion(lines: list[Line], deck: list[Line], rules: dict, ctx: Context) -> list[dict]:
    out = []
    comp = [ln for ln in lines if ln.board_kind == BOARD_COMPANION]
    if not comp:
        return out
    if _total(comp) > 1:
        out.append(finding('companion_count', _t('A deck has at most one companion.'), comp))
    for ln in comp:
        if 'Companion' not in (ln.oracle_text or ''):
            out.append(finding('not_companion', _t('%(name)s is not a companion.', name=ln.front_name), [ln]))
            continue
        entry = COMPANIONS.get(ln.front_name.lower())
        if entry is None:
            continue
        label, check = entry
        bad = check(deck, rules['min'])
        yorion_short = ln.front_name.lower().startswith('yorion') and _total(deck) < rules['min'] + 20
        if bad or yorion_short:
            out.append(finding('companion_condition',
                               _t('%(name)s needs a deck where %(rule)s.', name=ln.front_name, rule=label),
                               bad or [ln]))
        if rules.get('commander') and ctx.letters is not None and ln.identity - ctx.letters:
            out.append(finding('outside_identity',
                               _t('%(name)s is outside the commander\'s colors.', name=ln.front_name), [ln]))
    return out


# --- the main entry ---------------------------------------------------------------------------

def evaluate_cards(fmt: str, lines: list[Line], ctx: Context) -> dict:
    """The checks that make sense for a part of a deck (a card package, S12c): legality of every card and the
    number of copies (Commander: one each, basics and "any number of" cards excepted). Deck size, sideboard,
    commander, colour identity and companion are not checked. Same result shape as ``evaluate`` (pure)."""
    rules = FORMATS.get(fmt)
    result = {'format': fmt, 'has_rules': rules is not None, 'findings': [], 'problems': 0,
              'budget': None, 'points': None, 'by_line': {}}
    if rules is None:
        return result
    out = result['findings']
    for group in _by_oracle(lines).values():
        first = group[0]
        limit = copies_allowed(first, rules['copies'])
        if limit is not None and rules.get('restricted_one') and any(ln.status == 'restricted' for ln in group):
            limit = 1
        if limit is not None and _total(group) > limit:
            out.append(finding('copies', _t('%(name)s: %(n)s copies, at most %(max)s allowed.',
                                            name=first.front_name, n=_total(group), max=limit), group))
    for ln in lines:
        if ln.status == 'banned' or (rules.get('community_bans') and (ln.name.lower() in ctx.bans
                                                                     or ln.front_name.lower() in ctx.bans)):
            out.append(finding('banned', _t('%(name)s is banned in %(format)s.', name=ln.front_name, format=fmt), [ln]))
        elif ln.status == 'not_legal':
            out.append(finding('not_legal', _t('%(name)s is not legal in %(format)s.', name=ln.front_name,
                                               format=fmt), [ln]))
    result['problems'] = sum(1 for f in out if f['severity'] == PROBLEM)
    for f in out:
        for cid in f['lines']:
            result['by_line'].setdefault(cid, []).append(f['message'])
    return result


def evaluate(fmt: str, lines: list[Line], ctx: Context) -> dict:
    """Findings of the deck for its format (pure)."""
    rules = FORMATS.get(fmt)
    result = {'format': fmt, 'has_rules': rules is not None, 'findings': [], 'problems': 0,
              'budget': None, 'points': None, 'by_line': {}}
    if rules is None:
        return result
    out = result['findings']
    deck = [ln for ln in lines if ln.counts_deck and ln.board_kind != BOARD_COMPANION]
    side = [ln for ln in lines if ln.board_kind == BOARD_SIDE]
    companion = [ln for ln in lines if ln.board_kind == BOARD_COMPANION]
    has_side = bool(rules.get('side', True))
    played = deck + (side if has_side else []) + (companion if has_side else [])

    # Size
    size = _total(deck)
    if rules.get('exact') and size != rules['min']:
        out.append(finding('deck_size', _t('The deck has %(n)s cards, it needs exactly %(min)s.',
                                           n=size, min=rules['min'])))
    elif not rules.get('exact') and size < rules['min']:
        out.append(finding('deck_size', _t('The deck has %(n)s cards, it needs at least %(min)s.',
                                           n=size, min=rules['min'])))
    if has_side:
        side_size = _total(side) + _total(companion)
        if side_size > rules['side']:
            out.append(finding('sideboard_size', _t('The sideboard has %(n)s cards, at most %(max)s are allowed.',
                                                    n=side_size, max=rules['side']), side + companion))
    elif side:
        out.append(finding('sideboard_ignored', _t('This format has no sideboard, its cards are ignored.'),
                           side, NOTE))

    # Copies
    for group in _by_oracle(played).values():
        first = group[0]
        limit = copies_allowed(first, rules['copies'])
        if limit is not None and rules.get('restricted_one') and any(ln.status == 'restricted' for ln in group):
            limit = 1
        if limit is not None and _total(group) > limit:
            out.append(finding('copies', _t('%(name)s: %(n)s copies, at most %(max)s allowed.',
                                            name=first.front_name, n=_total(group), max=limit), group))

    # Legality of each line by its own printing, and community bans
    key = rules['key']
    for ln in played:
        if ln.status == 'banned':
            out.append(finding('banned', _t('%(name)s is banned in %(format)s.', name=ln.front_name, format=fmt), [ln]))
        elif ln.status == 'not_legal':
            out.append(finding('not_legal', _t('%(name)s is not legal in %(format)s.', name=ln.front_name,
                                               format=fmt), [ln]))
        elif rules.get('community_bans') and (ln.name.lower() in ctx.bans or ln.front_name.lower() in ctx.bans):
            out.append(finding('banned', _t('%(name)s is banned in %(format)s.', name=ln.front_name, format=fmt), [ln]))

    # Commander
    if rules.get('commander'):
        out += check_commanders(lines, ctx)
        out += check_commander_sync(lines, ctx)
        if ctx.letters is not None:
            for ln in deck + companion:
                if ln.identity - ctx.letters and ln.board_kind != BOARD_COMPANION:
                    out.append(finding('outside_identity',
                                       _t('%(name)s is outside the commander\'s colors.', name=ln.front_name), [ln]))
    out += check_companion(lines, deck, rules, ctx)

    # Value Vintage budget
    if rules.get('budget'):
        used, missing, free = 0.0, [], 0
        for ln in deck + side + companion:
            if ln.is_basic and not ln.is_snow:
                free += ln.count
                continue
            price = ctx.cheapest.get(ln.oracle_id)
            if price is None:
                missing.append(ln.front_name)
            else:
                used += price * ln.count
        used = round(used, 2)
        result['budget'] = {'used': used, 'limit': rules['budget'], 'missing': sorted(set(missing)),
                            'free_basics': free}
        if used > rules['budget']:
            out.append(finding('budget', _t('The deck costs USD %(used).2f, the limit is USD %(limit).2f.',
                                            used=used, limit=rules['budget'])))

    # Canadian Highlander points
    if rules.get('points'):
        pointed, total = [], 0
        for ln in deck + side + companion:
            pts = ctx.points.get(ln.name.lower(), ctx.points.get(ln.front_name.lower()))
            if pts:
                pointed.append({'name': ln.front_name, 'points': pts * ln.count, 'component_id': ln.component_id})
                total += pts * ln.count
        result['points'] = {'used': total, 'limit': rules['points'], 'cards': sorted(pointed, key=lambda p: -p['points']),
                            'fetched_at': ctx.points_date, 'list_known': bool(ctx.points)}
        if total > rules['points']:
            out.append(finding('points', _t('The deck uses %(used)s points, the limit is %(limit)s.',
                                            used=total, limit=rules['points']),
                               [p['component_id'] for p in pointed]))

    result['problems'] = sum(1 for f in out if f['severity'] == PROBLEM)
    for f in out:
        for cid in f['lines']:
            result['by_line'].setdefault(cid, []).append(f['message'])
    return result


# --- loading ----------------------------------------------------------------------------------

def cheapest_usd(oracle_ids) -> dict[str, float]:
    """Cheapest eligible printing per card (Value Vintage): English, not oversized, not gold or
    silver bordered, not a memorabilia set. Non-foil first; foil or etched only when a card has no
    non-foil price."""
    ids = [i for i in set(oracle_ids) if i]
    if not ids:
        return {}
    eligible = [Card.oracle_id.in_(ids),
                sa.or_(Card.lang.is_(None), Card.lang == 'en'),
                sa.func.coalesce(Card.oversized, False).is_(False),
                sa.func.coalesce(Card.border_color, '').not_in(('gold', 'silver')),
                sa.func.coalesce(Card.set_type, '') != 'memorabilia']
    prices: dict[str, float] = {}
    fallback = sa.func.coalesce(Card.price_usd_foil, Card.price_usd_etched)
    for column, extra in ((sa.func.min(Card.price_usd), Card.price_usd.is_not(None)),
                          (sa.func.min(fallback), fallback.is_not(None))):
        rows = db.session.execute(sa.select(Card.oracle_id, column).where(*eligible, extra)
                                  .group_by(Card.oracle_id)).all()
        for oracle_id, price in rows:
            prices.setdefault(oracle_id, float(price))
    return prices


def load_lines(deck, key: Optional[str]) -> list[Line]:
    rows = db.session.execute(
        sa.select(DeckComponent, DeckBoard, Card)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .outerjoin(Card, Card.id == DeckComponent.card_id)
        .where(DeckComponent.deck_id == deck.id)
        .options(selectinload(Card.faces), selectinload(Card.color_identity),
                 selectinload(Card.keywords), selectinload(Card.legalities))).all()
    lines = []
    for comp, board, card in rows:
        if card is None or card.layout in IGNORED_LAYOUTS:
            continue
        faces = sorted(card.faces, key=lambda f: f.face_index)
        text = card.oracle_text or '\n'.join(f.oracle_text for f in faces if f.oracle_text)
        status = next((lg.status for lg in card.legalities if lg.format == key), None) if key else None
        lines.append(Line(
            component_id=comp.id, name=comp.name or card.name, count=comp.count or 1,
            board_kind=board.kind, counts_deck=bool(board.counts_deck), oracle_id=card.oracle_id,
            type_line=card.type_line or '', oracle_text=text,
            mana_cost=card.mana_cost or (faces[0].mana_cost if faces and faces[0].mana_cost else ''),
            cmc=float(card.cmc or 0), power=card.power,
            identity=frozenset(c.color for c in card.color_identity),
            keywords=frozenset(k.keyword for k in card.keywords), status=status))
    return lines


def check_deck(deck) -> dict:
    """The findings for a deck, from the database."""
    rules = FORMATS.get(deck.format)
    if rules is None:
        return evaluate(deck.format, [], Context(format=deck.format))
    from app.services.card_search_service import deck_letters
    lines = load_lines(deck, rules['key'])
    ctx = Context(format=deck.format, letters=deck_letters(deck),
                  deck_commander=deck.commander, deck_partner=deck.partner)
    if rules.get('community_bans'):
        ctx.bans = {n.lower() for n in db.session.scalars(
            sa.select(FormatBan.card_name).where(FormatBan.format == deck.format))}
    if rules.get('points'):
        rows = db.session.execute(sa.select(FormatPoints.card_name, FormatPoints.points, FormatPoints.fetched_at)
                                  .where(FormatPoints.format == deck.format)).all()
        ctx.points = {name.lower(): pts for name, pts, _when in rows}
        ctx.points_date = max((when for _n, _p, when in rows if when), default=None)
    if rules.get('budget'):
        ctx.cheapest = cheapest_usd(ln.oracle_id for ln in lines)
    return evaluate(deck.format, lines, ctx)
