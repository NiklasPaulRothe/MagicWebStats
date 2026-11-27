"""Pure extraction functions for the Scryfall card import (spec S1).

Everything here works on one Scryfall card dict (or a list of plain dicts) and
has no database or network access, so it can be unit- and property-tested.
`scripts/fetch_card_data.py` uses these functions to build the rows it writes.

Rules (see .kiro/specs/deckbuilder-card-data/design.md):
- Missing fields never raise. They become None, False or an empty list.
- A missing price is None, never 0.
- English paper printings are imported in pass 1. Paper printings of cards
  that have no English paper printing are imported in pass 2, one language per
  set and collector number.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Iterable

# ---------------------------------------------------------------------------
# Shared helpers (also re-exported by fetch_card_data.py)
# ---------------------------------------------------------------------------

def card_type_line(card: dict) -> str:
    """Return a non-null type_line for a card.

    Most cards carry a top-level `type_line`, but reversible_card (and some
    other multi-face layouts) have `type_line: null` at the top level, with the
    real types living on each face. The `cards.type_line` column is NOT NULL, so
    for those cards we synthesize a top-level value by joining the face type
    lines with " // " (e.g. "Land // Land"), falling back to the first non-empty
    face type, then to an empty string as a last resort.
    """
    tl = card.get('type_line')
    if isinstance(tl, str) and tl:
        return tl
    faces = card.get('card_faces')
    faces = faces if isinstance(faces, list) else []
    face_types = [f.get('type_line') for f in faces
                  if isinstance(f, dict) and isinstance(f.get('type_line'), str) and f.get('type_line')]
    if face_types:
        return ' // '.join(face_types)
    return ''


def card_oracle_id(card: dict) -> str | None:
    """Return a card's oracle_id, falling back to a face for reversible cards.

    Reversible cards have no top-level `oracle_id`; it lives on each face
    (both faces share it). Returns None only when none can be found anywhere.
    """
    oid = card.get('oracle_id')
    if isinstance(oid, str) and oid:
        return oid
    faces = card.get('card_faces')
    for face in faces if isinstance(faces, list) else []:
        face_oid = face.get('oracle_id') if isinstance(face, dict) else None
        if isinstance(face_oid, str) and face_oid:
            return face_oid
    return None


# ---------------------------------------------------------------------------
# Simple field helpers
# ---------------------------------------------------------------------------

def price(card: dict, key: str) -> str | None:
    """Scryfall price string for `key` (eur, eur_foil, eur_etched, usd, ...).

    The string is passed to psycopg2, which casts it to NUMERIC. A missing,
    null or empty price is None, so the column stays NULL (never 0).
    """
    prices = card.get('prices') or {}
    value = prices.get(key)
    if value is None or value == '':
        return None
    return str(value)


def _list(card: dict, key: str) -> list:
    value = card.get(key)
    return list(value) if isinstance(value, (list, tuple)) else []


def _bool(card: dict, key: str) -> bool | None:
    value = card.get(key)
    return bool(value) if value is not None else None


def is_universes_beyond(card: dict) -> bool:
    """Decision D1: UB when promo_types contains 'universesbeyond', or the
    printing carries the triangle security stamp (used only on UB cards)."""
    return ('universesbeyond' in _list(card, 'promo_types')
            or card.get('security_stamp') == 'triangle')


def finish_flags(card: dict) -> tuple[bool, bool, bool]:
    """(has_nonfoil, has_foil, has_etched) from Scryfall `finishes`."""
    finishes = set(_list(card, 'finishes'))
    return 'nonfoil' in finishes, 'foil' in finishes, 'etched' in finishes


def _int(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Token identity (decision D4)
# ---------------------------------------------------------------------------

TOKEN_LAYOUTS = frozenset({'token', 'double_faced_token', 'emblem'})
_WS = re.compile(r'\s+')


def _norm(text) -> str:
    return _WS.sub(' ', str(text or '').strip()).casefold()


def _colors(face: dict, card: dict) -> list:
    colors = face.get('colors')
    if not isinstance(colors, (list, tuple)):
        colors = card.get('colors')
    return list(colors) if isinstance(colors, (list, tuple)) else []


def _faces(card: dict) -> list[dict]:
    faces = card.get('card_faces')
    if isinstance(faces, list):
        return [f for f in faces if isinstance(f, dict)]
    return []


def token_identity(card: dict) -> str | None:
    """The "same token" key, for token and emblem layouts only (else None).

    Built from name, colors, power and toughness (when set) and ability text
    (when set), per face. Set, collector number, art, id and printing never
    take part.
    """
    layout = card.get('layout')
    if not isinstance(layout, str) or layout not in TOKEN_LAYOUTS:
        return None
    faces = _faces(card) or [card]
    parts = []
    for face in faces:
        colors = _colors(face, card)
        parts.append('|'.join([
            _norm(face.get('name') or card.get('name')),
            ''.join(c for c in 'WUBRG' if c in colors),
            str(face.get('power') or ''),
            str(face.get('toughness') or ''),
            _norm(face.get('oracle_text')),
        ]))
    return ' // '.join(parts)


# ---------------------------------------------------------------------------
# Row builders
# ---------------------------------------------------------------------------

# Column order of the `cards` upsert. card_row() returns values in this order.
CARD_COLUMNS = (
    'id', 'oracle_id', 'name', 'mana_cost', 'cmc', 'type_line', 'oracle_text',
    'layout', 'set_code', 'set_name', 'rarity', 'released_at',
    'price_eur', 'price_eur_foil',
    'collector_number', 'lang', 'set_type', 'border_color', 'frame',
    'security_stamp', 'promo', 'full_art', 'oversized', 'reprint', 'booster',
    'has_nonfoil', 'has_foil', 'has_etched', 'is_universes_beyond',
    'game_changer', 'edhrec_rank', 'power', 'toughness', 'token_identity',
    'price_eur_etched', 'price_usd', 'price_usd_foil', 'price_usd_etched',
)


def card_row(card: dict) -> tuple:
    """Values for one `cards` row, in CARD_COLUMNS order.

    `first_print` is not part of the row: it is computed after the import over
    all rows (choose_first_prints).
    """
    has_nonfoil, has_foil, has_etched = finish_flags(card)
    return (
        card.get('id'),
        card_oracle_id(card),
        card.get('name'),
        card.get('mana_cost'),
        card.get('cmc', 0) or 0,
        card_type_line(card),
        card.get('oracle_text'),
        card.get('layout'),
        card.get('set'),
        card.get('set_name'),
        card.get('rarity'),
        card.get('released_at'),
        price(card, 'eur'),
        price(card, 'eur_foil'),
        card.get('collector_number'),
        card.get('lang'),
        card.get('set_type'),
        card.get('border_color'),
        card.get('frame'),
        card.get('security_stamp'),
        _bool(card, 'promo'),
        _bool(card, 'full_art'),
        _bool(card, 'oversized'),
        _bool(card, 'reprint'),
        _bool(card, 'booster'),
        has_nonfoil,
        has_foil,
        has_etched,
        is_universes_beyond(card),
        _bool(card, 'game_changer'),
        _int(card.get('edhrec_rank')),
        card.get('power'),
        card.get('toughness'),
        token_identity(card),
        price(card, 'eur_etched'),
        price(card, 'usd'),
        price(card, 'usd_foil'),
        price(card, 'usd_etched'),
    )


def _face_image(face: dict, card: dict) -> str | None:
    """'large' image of a face, falling back to the card's top-level image.

    Transform / modal_dfc / reversible cards put `image_uris` on each face.
    Single-image two-name layouts (split, flip, adventure, ...) carry one
    top-level image and none per face, so both faces get the card image.
    """
    for source in (face.get('image_uris'), card.get('image_uris')):
        if isinstance(source, dict) and source.get('large'):
            return source['large']
    return None


def face_rows(card: dict) -> list[tuple]:
    """(card_id, face_index, name, mana_cost, type_line, oracle_text, image_uri, power, toughness)."""
    card_id = card.get('id')
    faces = _faces(card)
    if faces:
        return [
            (card_id, idx, face.get('name') or card.get('name'), face.get('mana_cost'),
             face.get('type_line'), face.get('oracle_text'), _face_image(face, card),
             face.get('power'), face.get('toughness'))
            for idx, face in enumerate(faces)
        ]
    return [(card_id, 0, card.get('name'), card.get('mana_cost'), card.get('type_line'),
             card.get('oracle_text'), _face_image({}, card),
             card.get('power'), card.get('toughness'))]


def promo_type_rows(card: dict) -> list[tuple]:
    return [(card.get('id'), p) for p in dict.fromkeys(_list(card, 'promo_types')) if p]


def frame_effect_rows(card: dict) -> list[tuple]:
    return [(card.get('id'), f) for f in dict.fromkeys(_list(card, 'frame_effects')) if f]


PRODUCED_MANA_COLORS = frozenset('WUBRGC')


def produced_mana_rows(card: dict) -> list[tuple]:
    return [(card.get('id'), c) for c in dict.fromkeys(_list(card, 'produced_mana'))
            if c in PRODUCED_MANA_COLORS]


def token_link_rows(card: dict) -> list[tuple]:
    """(source_card_id, token_card_id, token_name, token_type_line), decision D5.

    Every all_parts entry with component 'token', plus every entry whose type
    line starts with 'Emblem' (Scryfall lists emblems as combo_piece). Self
    references are skipped; one row per token id.
    """
    source_id = card.get('id')
    rows = {}
    for part in _list(card, 'all_parts'):
        if not isinstance(part, dict):
            continue
        token_id = part.get('id')
        if not token_id or token_id == source_id:
            continue
        type_line = part.get('type_line') if isinstance(part.get('type_line'), str) else ''
        if part.get('component') == 'token' or type_line.startswith('Emblem'):
            rows.setdefault(token_id, (source_id, token_id, part.get('name') or '',
                                       part.get('type_line')))
    return list(rows.values())


# ---------------------------------------------------------------------------
# Selection rules (decision D3, requirements 9 and 10)
# ---------------------------------------------------------------------------

def _is_paper_candidate(card: dict) -> bool:
    """Paper, not art series, not a 'Card'-type object, has the NOT NULL fields."""
    if card.get('layout') == 'art_series':
        return False
    if 'paper' not in _list(card, 'games'):
        return False
    type_line = card_type_line(card)
    if not type_line or 'Card' in type_line:
        return False
    return bool(card_oracle_id(card)) and bool(card.get('id'))


def keep_in_pass1(card: dict) -> bool:
    """English paper printing (today's import rule)."""
    return _is_paper_candidate(card) and card.get('lang') == 'en'


def keep_in_pass2(card: dict, english_oracles: set) -> bool:
    """Non-English paper printing of a card that has no English paper printing."""
    return (_is_paper_candidate(card)
            and card.get('lang') not in (None, 'en')
            and card_oracle_id(card) not in english_oracles)


LANGUAGE_PREFERENCE = ('ja', 'de', 'fr', 'it', 'es', 'pt', 'ko', 'ru', 'zhs', 'zht')


def language_rank(lang: str | None) -> tuple:
    """Sort key for choosing one language per set and collector number."""
    if lang in LANGUAGE_PREFERENCE:
        return (0, LANGUAGE_PREFERENCE.index(lang), '')
    return (1, 0, lang or '')


def pass2_key(card: dict) -> tuple:
    """Group key for pass 2: one printing per card, set and collector number.

    The oracle id is part of the key so two different cards can never collapse
    into one, even if a set ever reused a collector number.
    """
    return (card_oracle_id(card), card.get('set'), card.get('collector_number'))


def select_printings(cards: Iterable[dict]) -> list[dict]:
    """Apply both passes to an in-memory list (pure version of the import).

    Returns the cards that would be stored: every English paper printing, plus,
    for cards without one, one paper printing per (set, collector number) in
    the preferred language. The import streams the file twice and applies the
    same rules; this function exists so the rule can be tested as a whole.
    """
    cards = list(cards)
    kept = [c for c in cards if keep_in_pass1(c)]
    english_oracles = {card_oracle_id(c) for c in kept}
    best: dict[tuple, dict] = {}
    for card in cards:
        if not keep_in_pass2(card, english_oracles):
            continue
        key = pass2_key(card)
        current = best.get(key)
        if current is None or (language_rank(card.get('lang')), card['id']) < (
                language_rank(current.get('lang')), current['id']):
            best[key] = card
    return kept + list(best.values())


# ---------------------------------------------------------------------------
# First printing (decision D2)
# ---------------------------------------------------------------------------

SET_TYPE_RANK = {'core': 0, 'expansion': 1, 'masters': 2, 'draft_innovation': 3, 'commander': 4}
_NUM_PREFIX = re.compile(r'^(\d+)')


def _as_date(value) -> date:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            pass
    return date.max


def first_print_key(row: dict) -> tuple:
    """Total order used to pick the first printing of an oracle card."""
    number = row.get('collector_number') or ''
    match = _NUM_PREFIX.match(number)
    return (
        _as_date(row.get('released_at')),
        row.get('reprint') is True,          # original-release printings first
        row.get('promo') is True,            # non-promo first
        row.get('booster') is not True,      # booster printings first
        SET_TYPE_RANK.get(row.get('set_type'), 5),
        int(match.group(1)) if match else 10 ** 9,
        number,
        str(row.get('id') or ''),
    )


def choose_first_prints(rows: Iterable[dict]) -> set[str]:
    """Ids of the first printing of each oracle_id: exactly one per oracle."""
    winners: dict[str, tuple] = {}
    for row in rows:
        oracle = row.get('oracle_id')
        if not oracle or not row.get('id'):
            continue
        key = first_print_key(row)
        if oracle not in winners or key < winners[oracle][0]:
            winners[oracle] = (key, row['id'])
    return {card_id for _, card_id in winners.values()}
