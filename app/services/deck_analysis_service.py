"""Analysis of a deck (spec S11a): curve, pips, types, mana production, roles, bracket estimate, prices.

``analyse`` is pure: it takes ``AnalysisLine`` objects and returns a dict for the page. ``load_lines``
reads them from the database in a fixed number of statements. The deck is the lines on boards that
count toward the deck, without the companion board (as in the format rules). Read only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.orm import selectinload

from app import db
from app.models import BOARD_COMPANION, Card, DeckBoard, DeckComponent, DeckComponentCategory, OracleTag
from app.services.deck_view_service import OTHER_GROUP, classify_type, display_price

IGNORED_LAYOUTS = ('token', 'double_faced_token', 'emblem', 'art_series')
COLORS = 'WUBRG'
CURVE_MAX = 7
TOP_PRICES = 10
BRACKET_GAME_CHANGER_LIMIT = 3

# Oracle tag labels per role (checked against the real tag data and approved by the owner, S11a Q9).
ROLE_TAGS = {
    'ramp': {'ramp', 'land ramp', 'multi land ramp', 'mana dork', 'mana rock', 'utility mana rock',
             'combat ramp'},
    'draw': {'pure draw', 'repeatable pure draw', 'burst draw', 'draw engine'},
    'removal': {'spot removal', 'multi removal', 'repeatable removal'},
    'wipes': {'sweeper'},
}
MLD_TAGS = {'mass land denial'}
EXTRA_TURN_TAGS = {'extra turn'}
TUTOR_PREFIX = 'tutor-'
TUTOR_EXCLUDED_PREFIX = 'tutor-land'      # fetching a land is ramp, not a tutor


def _t(message, **kw):
    from app.i18n import _
    return _(message, **kw)


@dataclass
class AnalysisLine:
    name: str
    count: int
    board_id: int = 0
    board_name: str = ''
    board_kind: str = 'main'
    board_position: int = 0
    counts_deck: bool = True
    counts_price: bool = True
    type_line: str = ''
    front_cost: str = ''                      # mana cost of the front face
    mv: float = 0.0                           # mana value of the front face
    produced: frozenset = frozenset()         # W, U, B, R, G, C
    game_changer: bool = False
    tags: frozenset = frozenset()             # lower-case oracle tags
    price_each: Optional[float] = None

    @property
    def front_type(self) -> str:
        return (self.type_line or '').split('//')[0].strip()

    @property
    def is_land(self) -> bool:
        return 'Land' in self.front_type

    @property
    def front_name(self) -> str:
        return (self.name or '').split('//')[0].strip()


# --- mana cost helpers -------------------------------------------------------------------------

_SYMBOL = re.compile(r'\{([^}]+)\}')


def front_cost(cost: Optional[str]) -> str:
    """The cost of the front face of ``{1}{U} // {2}{R}``."""
    return (cost or '').split('//')[0].strip()


def mana_value(cost: Optional[str]) -> float:
    """Mana value of a cost string; X, Y and Z count as 0."""
    total = 0.0
    for sym in _SYMBOL.findall(front_cost(cost)):
        sym = sym.upper()
        if sym.isdigit():
            total += int(sym)
        elif sym in ('X', 'Y', 'Z'):
            continue
        elif '/' in sym and sym.split('/')[0].isdigit():      # {2/W}: the generic part counts
            total += int(sym.split('/')[0])
        elif sym in ('HW', 'HR'):
            total += 0.5
        else:
            total += 1
    return total


def count_pips(cost: Optional[str]) -> dict:
    """Coloured, generic and colourless symbols of the front face (spec S11a, Q5).

    A hybrid symbol counts for each of its colours, a Phyrexian symbol for its colour, a
    ``{2/W}`` symbol for W. Generic mana is a number or snow; X is not counted.
    """
    out = {c: 0 for c in COLORS}
    out['generic'] = 0
    out['colorless'] = 0
    for sym in _SYMBOL.findall(front_cost(cost)):
        sym = sym.upper()
        if sym.isdigit():
            out['generic'] += int(sym)
            continue
        if sym in ('X', 'Y', 'Z'):
            continue
        if sym == 'S':
            out['generic'] += 1
            continue
        if sym == 'C':
            out['colorless'] += 1
            continue
        parts = sym.split('/')
        letters = [p for p in parts if p in tuple(COLORS)]
        if letters:
            for c in letters:
                out[c] += 1
        elif parts[0] == 'C':
            out['colorless'] += 1
    return out


# --- the analysis ------------------------------------------------------------------------------

def in_deck(line: AnalysisLine) -> bool:
    return line.counts_deck and line.board_kind != BOARD_COMPANION


def _names(lines) -> list[str]:
    return sorted({ln.front_name for ln in lines}, key=str.casefold)


def _share(part: float, whole: float) -> int:
    return int(round(100 * part / whole)) if whole else 0


def _is_tutor(line: AnalysisLine) -> bool:
    return any(t.startswith(TUTOR_PREFIX) and not t.startswith(TUTOR_EXCLUDED_PREFIX) for t in line.tags)


def curve(deck: list[AnalysisLine]) -> dict:
    buckets = [0] * (CURVE_MAX + 1)
    by_color: list[dict] = [{} for _ in buckets]       # per bucket: W, U, B, R, G, M (multicolor), C (colorless)
    total_mv, n = 0.0, 0
    for ln in deck:
        if ln.is_land:
            continue
        i = min(int(ln.mv), CURVE_MAX)
        buckets[i] += ln.count
        key = spell_color(ln)
        by_color[i][key] = by_color[i].get(key, 0) + ln.count
        total_mv += ln.mv * ln.count
        n += ln.count
    labels = [str(i) for i in range(CURVE_MAX)] + [f'{CURVE_MAX}+']
    return {'buckets': [{'label': lab, 'count': c, 'colors': by_color[i]}
                        for i, (lab, c) in enumerate(zip(labels, buckets))],
            'average': round(total_mv / n, 2) if n else None, 'nonland': n, 'max': max(buckets)}


def spell_color(line: AnalysisLine) -> str:
    """The colour of a spell for the stacked curve: its one colour, ``M`` for several, ``C`` for none."""
    p = count_pips(line.front_cost)
    present = [c for c in COLORS if p[c]]
    if len(present) == 1:
        return present[0]
    return 'M' if present else 'C'


def pips(deck: list[AnalysisLine]) -> dict:
    total = {c: 0 for c in COLORS}
    generic = colorless = 0
    for ln in deck:
        if ln.is_land:
            continue
        p = count_pips(ln.front_cost)
        for c in COLORS:
            total[c] += p[c] * ln.count
        generic += p['generic'] * ln.count
        colorless += p['colorless'] * ln.count
    coloured = sum(total.values())
    return {'colors': [{'color': c, 'count': total[c], 'share': _share(total[c], coloured)} for c in COLORS],
            'generic': generic, 'colorless': colorless, 'coloured': coloured,
            'max': max(total.values())}


def types(deck: list[AnalysisLine]) -> list[dict]:
    counts: dict[str, int] = {}
    for ln in deck:
        group = classify_type(ln.type_line)
        counts[group] = counts.get(group, 0) + ln.count
    order = ['Creature', 'Instant', 'Sorcery', 'Artifact', 'Enchantment', 'Planeswalker', 'Battle', 'Land',
             OTHER_GROUP]
    labels = {'Creature': _t('Creature'), 'Instant': _t('Instant'), 'Sorcery': _t('Sorcery'),
              'Artifact': _t('Artifact'), 'Enchantment': _t('Enchantment'),
              'Planeswalker': _t('Planeswalker'), 'Battle': _t('Battle'), 'Land': _t('Land'),
              OTHER_GROUP: _t('Other')}
    rows = [{'key': k, 'label': labels[k], 'count': counts.get(k, 0)} for k in order]
    top = max((r['count'] for r in rows), default=0)
    for r in rows:
        r['max'] = top
    return rows


def production(deck: list[AnalysisLine], pip_data: dict) -> list[dict]:
    """Cards that can produce each colour, lands and others apart (spec S11a, Q6)."""
    lands = {c: 0 for c in COLORS + 'C'}
    others = {c: 0 for c in COLORS + 'C'}
    for ln in deck:
        for c in ln.produced:
            if c in lands:
                (lands if ln.is_land else others)[c] += ln.count
    sources = sum(lands[c] + others[c] for c in COLORS)
    pip_by = {p['color']: p for p in pip_data['colors']}
    rows = []
    for c in COLORS + 'C':
        total = lands[c] + others[c]
        rows.append({'color': c, 'lands': lands[c], 'others': others[c], 'total': total,
                     'pip_share': pip_by[c]['share'] if c in pip_by else None,
                     'source_share': _share(total, sources) if c in COLORS else None})
    return rows


def roles(deck: list[AnalysisLine]) -> dict:
    out = {'lands': sum(ln.count for ln in deck if ln.is_land),
           'tag_data': any(ln.tags for ln in deck)}
    for role, tags in ROLE_TAGS.items():
        out[role] = sum(ln.count for ln in deck if ln.tags & tags)
    return out


def bracket(deck: list[AnalysisLine], fmt: str, cedh: bool) -> Optional[dict]:
    """Estimated Commander bracket and the facts behind it (spec S11a, Q8). None outside Commander."""
    if fmt not in ('Commander', 'EDH Lingen'):
        return None
    gc = [ln for ln in deck if ln.game_changer]
    mld = [ln for ln in deck if ln.tags & MLD_TAGS]
    extra = [ln for ln in deck if ln.tags & EXTRA_TURN_TAGS]
    tutors = [ln for ln in deck if _is_tutor(ln)]
    gc_count = sum(ln.count for ln in gc)
    if cedh:
        value, reason = '5', 'cedh'
    elif gc_count > BRACKET_GAME_CHANGER_LIMIT:
        value, reason = '4', 'game_changers'
    elif mld:
        value, reason = '4', 'mld'
    elif gc_count >= 1:
        value, reason = '3', 'game_changers'
    else:
        value, reason = '1-2', 'none'
    return {'value': value, 'reason': reason, 'cedh': bool(cedh),
            'game_changers': _names(gc), 'game_changer_count': gc_count,
            'mld': _names(mld), 'extra_turns': _names(extra), 'extra_turn_count': sum(ln.count for ln in extra),
            'tutors': _names(tutors), 'tutor_count': sum(ln.count for ln in tutors),
            'tag_data': any(ln.tags for ln in deck)}


def prices(lines: list[AnalysisLine]) -> dict:
    """Price per board, the total of the boards that count toward price and the most expensive cards."""
    from app.services.deck_board_service import board_label
    boards: dict[int, dict] = {}
    for ln in lines:
        b = boards.setdefault(ln.board_id, {'name': board_label({'kind': ln.board_kind, 'name': ln.board_name}),
                                            'position': ln.board_position,
                                            'counts_price': ln.counts_price, 'cards': 0, 'price': 0.0,
                                            'missing': 0, 'id': ln.board_id})
        b['cards'] += ln.count
        if ln.price_each is None:
            b['missing'] += 1
        else:
            b['price'] += ln.price_each * ln.count
    rows = sorted(boards.values(), key=lambda b: (b['position'], b['id']))
    for b in rows:
        b['price'] = round(b['price'], 2)
    counted = [b for b in rows if b['counts_price']]
    total = round(sum(b['price'] for b in counted), 2)
    priced = [ln for ln in lines if ln.counts_price and ln.price_each is not None]
    priced.sort(key=lambda ln: (-ln.price_each, ln.name.casefold()))
    top = [{'name': ln.front_name, 'count': ln.count, 'price_each': ln.price_each,
            'price': round(ln.price_each * ln.count, 2)} for ln in priced[:TOP_PRICES]]
    return {'boards': rows, 'total': total, 'missing': sum(b['missing'] for b in counted), 'top': top}


def budget_status(total: float, limit) -> Optional[dict]:
    if limit is None:
        return None
    limit = float(limit)
    return {'limit': limit, 'total': total, 'over': total > limit, 'difference': round(abs(total - limit), 2)}


def analyse(lines: list[AnalysisLine], *, fmt: str = 'Commander', cedh: bool = False, budget=None) -> dict:
    """The whole analysis of a deck (pure)."""
    deck = [ln for ln in lines if in_deck(ln)]
    pip_data = pips(deck)
    price_data = prices(lines)
    return {
        'cards': sum(ln.count for ln in deck),
        'curve': curve(deck),
        'pips': pip_data,
        'types': types(deck),
        'production': production(deck, pip_data),
        'roles': roles(deck),
        'bracket': bracket(deck, fmt, cedh),
        'prices': price_data,
        'budget': budget_status(price_data['total'], budget),
    }


# --- loading -----------------------------------------------------------------------------------

def load_lines(deck) -> list[AnalysisLine]:
    """Every line of the deck with its card data: a fixed number of statements."""
    rows = db.session.execute(
        sa.select(DeckComponent, DeckBoard, Card)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .outerjoin(Card, Card.id == DeckComponent.card_id)
        .where(DeckComponent.deck_id == deck.id)
        .options(selectinload(Card.faces), selectinload(Card.produced_mana))).all()
    oracle_ids = {card.oracle_id for _c, _b, card in rows if card is not None}
    tags: dict[str, set] = {}
    if oracle_ids:
        for oid, tag in db.session.execute(
                sa.select(OracleTag.oracle_id, OracleTag.tag).where(OracleTag.oracle_id.in_(oracle_ids))):
            tags.setdefault(oid, set()).add(tag.lower())
    lines = []
    for comp, board, card in rows:
        if card is None or card.layout in IGNORED_LAYOUTS:
            continue
        faces = sorted(card.faces, key=lambda f: f.face_index)
        cost = front_cost(card.mana_cost or (faces[0].mana_cost if faces and faces[0].mana_cost else ''))
        split = card.layout == 'split' or '//' in (card.mana_cost or '')
        mv = mana_value(cost) if split else float(card.cmc or 0)
        lines.append(AnalysisLine(
            name=comp.name or card.name, count=comp.count or 1, board_id=board.id, board_name=board.name,
            board_kind=board.kind, board_position=board.position or 0, counts_deck=bool(board.counts_deck),
            counts_price=bool(board.counts_price), type_line=card.type_line or '', front_cost=cost, mv=mv,
            produced=frozenset(p.color for p in card.produced_mana),
            game_changer=bool(card.game_changer), tags=frozenset(tags.get(card.oracle_id, ())),
            price_each=display_price(card, comp.physical_finish)))
    return lines


def categories_of(deck) -> list[dict]:
    """The user's categories of the deck: the cards of each one (the main category of a card), most cards first.
    Cards without a category are counted as ``None``. Only boards that count toward the deck, no companion."""
    rows = db.session.execute(
        sa.select(DeckComponent.id, DeckComponent.count, DeckComponentCategory.category,
                  DeckComponentCategory.position)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .outerjoin(DeckComponentCategory, DeckComponentCategory.deck_component_id == DeckComponent.id)
        .where(DeckComponent.deck_id == deck.id, DeckBoard.counts_deck.is_(True), DeckBoard.kind != BOARD_COMPANION)
    ).all()
    main: dict[int, tuple] = {}              # line id -> (position, category, count): the first category wins
    for line_id, count, category, position in rows:
        best = main.get(line_id)
        if best is None or (category is not None and (best[1] is None or (position or 0) < best[0])):
            main[line_id] = (position or 0, category, count or 1)
    totals: dict = {}
    for _pos, category, count in main.values():
        totals[category] = totals.get(category, 0) + count
    named = sorted(((c, n) for c, n in totals.items() if c is not None), key=lambda t: (-t[1], t[0].casefold()))
    out = [{'name': c, 'count': n} for c, n in named]
    if totals.get(None):
        out.append({'name': None, 'count': totals[None]})
    return out


def identity_letters(deck) -> Optional[str]:
    """The colors the commander allows, as letters (``''`` for a colorless commander). None when the deck is
    not a Commander deck or its identity is unknown, so nothing is hidden then."""
    from app.models import COMMANDER_RULE_FORMATS
    if deck.format not in COMMANDER_RULE_FORMATS:
        return None
    from app.services.my_decks_service import _color_lookup
    known = _color_lookup().get(deck.color_identity)
    if known is not None:
        return ''.join(c for c in COLORS if c in known['letters'])
    return '' if deck.color_identity == 'Colorless' else None


def analyse_deck(deck) -> dict:
    # A cEDH deck (bracket 5) is one whose games are mostly cEDH games; the deck flag is gone.
    from app.services.deck_mode_service import is_cedh_deck
    result = analyse(load_lines(deck), fmt=deck.format, cedh=is_cedh_deck(deck.id), budget=deck.budget_eur)
    result['categories'] = categories_of(deck)
    result['identity'] = identity_letters(deck)
    return result
