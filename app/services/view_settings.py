"""Validated deck overview settings (spec S4a, Requirement 7).

Settings come from the browser, so they are treated as untrusted input:
`clean_settings` keeps only known keys with allowed values and fills the rest
from `DEFAULT_SETTINGS`. Unknown keys are dropped, bad values fall back to the
default instead of failing.
"""
from __future__ import annotations

import json
from typing import Any, Optional

import sqlalchemy as sa

from app import db
from app.models import DeckViewSettings

MAX_BYTES = 4096

VIEW_MODES = ('stacks', 'table', 'list')
GROUP_KEYS = ('type', 'category', 'color', 'color_identity', 'cmc', 'rarity', 'set',
              'collection', 'price', 'none')
SORT_KEYS = ('name', 'cmc', 'type', 'color', 'rarity', 'set', 'price', 'count', 'collection')
CATEGORY_MODES = ('main', 'all')
TABLE_COLUMNS = ('count', 'name', 'mana_cost', 'type', 'set', 'finish', 'price', 'collection')
COLLECTION_STATUSES = ('in_deck_ok', 'in_deck_faulty', 'proxy', 'available',
                       'owned_no_copy', 'owned_other', 'not_owned')
COLORS = ('W', 'U', 'B', 'R', 'G', 'C', 'M')

DEFAULT_SETTINGS: dict[str, Any] = {
    'mode': 'stacks',
    'group': 'type',
    'sort': [{'key': 'name', 'dir': 'asc'}],
    'category_mode': 'main',
    'columns': list(TABLE_COLUMNS),
    'tokens_open': False,
    'filter': {},
}


def _choice(value, allowed, default):
    return value if isinstance(value, str) and value in allowed else default


def _number(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float('inf'), float('-inf')) or not -1e6 <= value <= 1e6:
        return None
    return float(value)


def _text(value, limit=100) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()[:limit]
    return value or None


def _clean_sort(value) -> list[dict]:
    out = []
    if isinstance(value, list):
        for item in value[:2]:
            if not isinstance(item, dict):
                continue
            key = _choice(item.get('key'), SORT_KEYS, None)
            if key is None or any(s['key'] == key for s in out):
                continue
            out.append({'key': key, 'dir': _choice(item.get('dir'), ('asc', 'desc'), 'asc')})
    return out or [dict(s) for s in DEFAULT_SETTINGS['sort']]


def _clean_filter(value) -> dict:
    if not isinstance(value, dict):
        return {}
    out: dict[str, Any] = {}
    for key in ('name', 'text', 'type', 'category'):
        t = _text(value.get(key))
        if t:
            out[key] = t
    colors = value.get('colors')
    if isinstance(colors, list):
        picked = [c for c in COLORS if c in colors]
        if picked:
            out['colors'] = picked
    statuses = value.get('collection')
    if isinstance(statuses, list):
        picked = [s for s in COLLECTION_STATUSES if s in statuses]
        if picked:
            out['collection'] = picked
    for lo, hi in (('cmc_min', 'cmc_max'), ('price_min', 'price_max')):
        a, b = _number(value.get(lo)), _number(value.get(hi))
        if a is not None:
            out[lo] = a
        if b is not None:
            out[hi] = b
    return out


def clean_settings(raw: Any) -> dict:
    """Return a complete, valid settings dict built from ``raw``."""
    raw = raw if isinstance(raw, dict) else {}
    columns = raw.get('columns')
    if isinstance(columns, list):
        columns = [c for c in TABLE_COLUMNS if c in columns]
    if not columns:
        columns = list(DEFAULT_SETTINGS['columns'])
    return {
        'mode': _choice(raw.get('mode'), VIEW_MODES, DEFAULT_SETTINGS['mode']),
        'group': _choice(raw.get('group'), GROUP_KEYS, DEFAULT_SETTINGS['group']),
        'sort': _clean_sort(raw.get('sort')),
        'category_mode': _choice(raw.get('category_mode'), CATEGORY_MODES, DEFAULT_SETTINGS['category_mode']),
        'columns': columns,
        'tokens_open': raw.get('tokens_open') is True,
        'filter': _clean_filter(raw.get('filter')),
    }


def too_large(raw: Any) -> bool:
    return len(json.dumps(raw, separators=(',', ':'), default=str)) > MAX_BYTES


def _row(user_id: int, deck_id: Optional[int]) -> Optional[DeckViewSettings]:
    cond = DeckViewSettings.deck_id.is_(None) if deck_id is None else DeckViewSettings.deck_id == deck_id
    return db.session.scalar(sa.select(DeckViewSettings).where(DeckViewSettings.user_id == user_id, cond))


def load_settings(user_id: int, deck_id: int) -> tuple[dict, str]:
    """Settings for a deck: the saved ones, else the user default, else the built-in default.

    Returns (settings, source) with source 'deck', 'default' or 'builtin'.
    """
    for key, source in ((deck_id, 'deck'), (None, 'default')):
        row = _row(user_id, key)
        if row is not None:
            return clean_settings(row.settings), source
    return clean_settings({}), 'builtin'


def save_settings(user_id: int, deck_id: Optional[int], raw: Any) -> dict:
    """Validate and store settings for a deck (or the default when deck_id is None)."""
    settings = clean_settings(raw)
    row = _row(user_id, deck_id)
    if row is None:
        row = DeckViewSettings(user_id=user_id, deck_id=deck_id, settings=settings)
        db.session.add(row)
    else:
        row.settings = settings
    db.session.commit()
    return settings
