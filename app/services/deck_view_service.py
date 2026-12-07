"""Card data for the deck overview (spec S4a).

`build_deck_entries` returns one plain dict per deck line on the chosen board (by default
every board that counts toward the deck, S6b). The page embeds the list as JSON and the browser
groups, sorts and filters it, so everything a view needs is in each entry.

All data is loaded in bulk: the number of database statements does not grow
with the number of cards in the deck (Requirement 19.1).

The type rules (front face only unless Fuse, commander first) live here so the
grouping stays in Python and is tested once.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.orm import selectinload

from app import db
from app.models import Card, DeckBoard, DeckComponent

COMMANDER_GROUP = 'Commander'
OTHER_GROUP = 'Other'
UNCATEGORIZED_GROUP = 'Uncategorized'

# Display order of the type groups (after the commander group).
TYPE_GROUP_ORDER = ['Artifact', 'Creature', 'Planeswalker', 'Battle', 'Enchantment',
                    'Sorcery', 'Instant', 'Land']

# Classification priority when a card has several types: the first match wins
# (Creature > Land > Planeswalker > Battle > Artifact > Enchantment > Sorcery > Instant).
TYPE_PRIORITY = ['Creature', 'Land', 'Planeswalker', 'Battle', 'Artifact', 'Enchantment',
                 'Sorcery', 'Instant']

COLOR_ORDER = 'WUBRG'

# Which price column belongs to which finish (plan D8). Etched has its own price.
FINISH_PRICE_COLUMN = {
    'normal': 'price_eur',
    'foil': 'price_eur_foil',
    'etched': 'price_eur_etched',
}


def name_keys(name: Optional[str]) -> set[str]:
    """Comparable keys for a card name: the full name and each face of "A // B"."""
    if not name:
        return set()
    full = name.strip().lower()
    keys = {full}
    if '//' in full:
        keys.update(part.strip() for part in full.split('//') if part.strip())
    return keys


def has_fuse(card: Optional[Card]) -> bool:
    """True if the card is a split card with the Fuse keyword."""
    if card is None:
        return False
    texts = [card.oracle_text] + [f.oracle_text for f in card.faces]
    return any(t and 'fuse' in t.lower() for t in texts)


def classify_type(type_line: Optional[str], fuse: bool = False) -> str:
    """One type group for a type line; only the front face counts unless Fuse."""
    tl = type_line or ''
    if not fuse and '//' in tl:
        tl = tl.split('//', 1)[0]
    for keyword in TYPE_PRIORITY:
        if keyword in tl:
            return keyword
    return OTHER_GROUP


def display_price(card: Optional[Card], finish: Optional[str]) -> Optional[float]:
    """Cardmarket EUR price for the finish (Normal, Foil, Etched), or None.

    A missing price stays None; it is never treated as 0 (plan D8).
    """
    if card is None:
        return None
    column = FINISH_PRICE_COLUMN.get((finish or 'Normal').strip().lower())
    if column is None:
        return None
    value = getattr(card, column, None)
    if value is None:
        return None
    return float(Decimal(str(value)).quantize(Decimal('0.01')))


def _colors(rows) -> str:
    present = {r.color for r in rows}
    return ''.join(c for c in COLOR_ORDER if c in present)


BOARD_COUNTED = 'counted'   # the tab that shows every board counting toward the deck


def build_deck_entries(deck, viewer_player_id: Optional[int] = None, board=BOARD_COUNTED) -> list[dict]:
    """The lines of ``deck`` as JSON-ready dicts, sorted by name.

    ``board`` is ``'counted'`` (every board that counts toward the deck, the default) or the
    id of one board of this deck. ``collection_status`` is filled for a viewer with a linked
    player and is None otherwise. Lines of the companion board carry ``is_companion``: the page shows
    them apart, on the right of the stacks.
    """
    query = (sa.select(DeckComponent, DeckBoard)
             .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
             .where(DeckComponent.deck_id == deck.id)
             .options(selectinload(DeckComponent.categories)))
    if board == BOARD_COUNTED:
        query = query.where(DeckBoard.counts_deck.is_(True))
    else:
        query = query.where(DeckBoard.id == int(board))
    pairs = db.session.execute(query).all()
    components = [comp for comp, _board in pairs]
    boards_by_line = {comp.id: brd for comp, brd in pairs}
    from app.services.card_tag_service import tag_names_by_line
    tags_by_line = tag_names_by_line([comp.id for comp in components])

    card_ids = {c.card_id for c in components if c.card_id}
    cards: dict[str, Card] = {}
    if card_ids:
        cards = {
            c.id: c for c in db.session.scalars(
                sa.select(Card)
                .where(Card.id.in_(card_ids))
                .options(selectinload(Card.faces), selectinload(Card.colors),
                         selectinload(Card.color_identity))
            ).all()
        }

    statuses: dict[int, dict] = {}
    if viewer_player_id is not None and components:
        from app.services.collection_service import compute_deck_collection_status
        statuses = compute_deck_collection_status(viewer_player_id, deck.id)

    # Colours the deck may use (S6c, C20); None when the deck's identity is unknown, then nothing is flagged.
    from app.services.my_decks_service import _color_lookup
    known = _color_lookup().get(deck.color_identity)
    if known is not None:
        deck_letters = set(known['letters'])
    else:
        deck_letters = set() if deck.color_identity == 'Colorless' else None

    entries = []
    for comp in components:
        card = cards.get(comp.card_id)
        name = comp.name or (card.name if card else 'Unknown')
        faces = sorted(card.faces, key=lambda f: f.face_index) if card else []
        image = faces[0].image_uri if faces else None
        image_back = faces[1].image_uri if len(faces) > 1 else None

        keys = name_keys(name) | (name_keys(card.name) if card else set())
        # Only the Commander board makes a card a commander. A copy of the commander on another board stays in
        # its own stack, so a commander that is missing from the Commander board shows (format check
        # "commander_sync").
        on_commander_board = boards_by_line[comp.id].kind == 'commander'
        is_commander = on_commander_board
        # The deck's commander itself (not the partner): the popup offers "Set as commander" for every other card.
        is_deck_commander = on_commander_board and bool(keys & name_keys(deck.commander))
        # The commander shows its own chosen printing like every other card.
        # deck.image_uri (the deck's cover image) is used for deck tiles only.

        count = comp.count or 1
        price_each = display_price(card, comp.physical_finish)
        categories = [c.category for c in sorted(comp.categories, key=lambda c: c.position)]
        info = statuses.get(comp.id) if viewer_player_id is not None else None

        entries.append({
            'component_id': comp.id,
            'card_id': comp.card_id,
            'oracle_id': card.oracle_id if card else None,
            'name': name,
            'count': count,
            'image': image,
            'image_back': image_back,
            'mana_cost': (card.mana_cost if card else None) or (faces[0].mana_cost if faces else None),
            'cmc': float(card.cmc) if card and card.cmc is not None else None,
            'type_line': card.type_line if card else '',
            # Rules text for the in-deck filter: card-level text, else the faces' texts.
            'oracle_text': ((card.oracle_text or '\n'.join(f.oracle_text for f in faces if f.oracle_text))
                            if card else ''),
            'type_group': COMMANDER_GROUP if is_commander else classify_type(card.type_line if card else '', has_fuse(card)),
            'colors': _colors(card.colors) if card else '',
            'color_identity': _colors(card.color_identity) if card else '',
            'rarity': card.rarity if card else None,
            'set_code': card.set_code if card else None,
            'set_name': card.set_name if card else None,
            'finish': comp.physical_finish,
            'language': comp.physical_language,
            'price_each': price_each,
            'price_total': round(price_each * count, 2) if price_each is not None else None,
            'categories': categories,
            'tags': tags_by_line.get(comp.id, []),
            'is_commander': is_commander and boards_by_line[comp.id].kind != 'companion',
            'is_companion': boards_by_line[comp.id].kind == 'companion',
            'is_deck_commander': is_deck_commander,
            'physical_status': comp.physical_status,
            # A warning only, never a block: the card has a colour the deck's identity lacks.
            'outside_identity': bool(card and deck_letters is not None
                                     and set(_colors(card.color_identity)) - deck_letters),
            'board_id': boards_by_line[comp.id].id,
            'counts_price': bool(boards_by_line[comp.id].counts_price),
            'board_name': boards_by_line[comp.id].name,
            'collection_status': (info['status'] if info else 'not_owned') if viewer_player_id is not None else None,
        })
    entries.sort(key=lambda e: (e['name'].casefold(), e['component_id']))
    return entries


def type_order() -> list[str]:
    """Display order of the type groups, commander first and Other last."""
    return [COMMANDER_GROUP] + TYPE_GROUP_ORDER + [OTHER_GROUP]


def price_summary(entries: list[dict]) -> dict:
    """Total of all priced lines and the number of lines without a price."""
    # Only lines on boards that count toward price are part of the price (S6b).
    on_price_boards = [e for e in entries if e.get('counts_price', True)]
    priced = [e['price_total'] for e in on_price_boards if e['price_total'] is not None]
    return {
        'total': round(sum(priced), 2),
        'missing': sum(1 for e in on_price_boards if e['price_total'] is None),
    }

def deck_price_total(deck_id: int) -> dict:
    """Price of the boards that count toward price (spec S6b, owner answer Q4).

    Returns ``{'total', 'missing', 'boards'}``: the sum, the number of lines without a
    price and the names of the boards included, for the tooltip. Finish decides the
    price column, as in the overview.
    """
    rows = db.session.execute(
        sa.select(DeckComponent, DeckBoard, Card)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .outerjoin(Card, Card.id == DeckComponent.card_id)
        .where(DeckComponent.deck_id == deck_id, DeckBoard.counts_price.is_(True))).all()
    total, missing = 0.0, 0
    for comp, _board, card in rows:
        each = display_price(card, comp.physical_finish)
        if each is None:
            missing += 1
        else:
            total += each * (comp.count or 1)
    from app.services.deck_board_service import board_label
    boards = [board_label(b) for b in db.session.scalars(
        sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.counts_price.is_(True))
        .order_by(DeckBoard.position, DeckBoard.id))]
    return {'total': round(total, 2), 'missing': missing, 'boards': boards}
