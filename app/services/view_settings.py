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

MAX_BYTES = 8192
# The arrangement of the category stacks (drag and drop): lanes from left to right, each a list of stack keys
# from top to bottom. Per user and deck, never part of the default.
LAYOUT_MAX_LANES = 16
LAYOUT_MAX_KEYS = 120
LAYOUT_KEY_MAX = 80

VIEW_MODES = ('stacks', 'table', 'list')
GROUP_KEYS = ('type', 'category', 'tag', 'color', 'color_identity', 'cmc', 'rarity', 'set',
              'collection', 'price', 'none')
SORT_KEYS = ('name', 'cmc', 'type', 'color', 'rarity', 'set', 'price', 'count', 'collection')
CATEGORY_MODES = ('main', 'all')
TABLE_COLUMNS = ('count', 'name', 'mana_cost', 'type', 'set', 'finish', 'price', 'collection')
COLLECTION_STATUSES = ('in_deck_ok', 'in_deck_faulty', 'proxy', 'paper_proxy', 'available',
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
    'layout': [],
    # Sideboard, maybeboard and custom boards have their own sort and filter (design pass):
    # {'side': {'sort', 'filter'}, 'maybe': {...}, '<board id>': {...}}.
    'boards': {},
}
BOARD_SETTING_KINDS = ('side', 'maybe')
BOARD_SETTING_MAX = 30          # custom boards with their own sort and filter (a deck has at most 30 boards)


def _clean_layout(value) -> list[list[str]]:
    """Lanes of stack keys: strings only, each key once, within the limits; empty lanes are kept (a stack may
    be moved into a lane of its own)."""
    if not isinstance(value, list):
        return []
    seen, lanes, total = set(), [], 0
    for lane in value[:LAYOUT_MAX_LANES]:
        keys = []
        for key in lane if isinstance(lane, list) else []:
            if not isinstance(key, str) or not key or len(key) > LAYOUT_KEY_MAX or key in seen:
                continue
            if any(ord(ch) < 32 or ch in '\ufffe\uffff' for ch in key):   # Postgres JSON refuses \u0000
                continue
            if total >= LAYOUT_MAX_KEYS:
                break
            seen.add(key)
            keys.append(key)
            total += 1
        lanes.append(keys)
    while lanes and not lanes[-1]:
        lanes.pop()
    return lanes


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
    for key in ('name', 'text', 'type', 'category', 'tag'):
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
        'layout': _clean_layout(raw.get('layout')),
        'boards': _clean_boards(raw.get('boards')),
    }


def _clean_boards(value) -> dict:
    """The own sort and filter of each list above the stacks: ``side`` and ``maybe`` by kind, a custom board by
    its id (digits). Other keys are dropped; at most BOARD_SETTING_MAX custom boards are kept."""
    out: dict[str, dict] = {}
    if not isinstance(value, dict):
        return out
    keys = [k for k in BOARD_SETTING_KINDS if k in value]
    keys += sorted((k for k in value if isinstance(k, str) and k.isdigit() and len(k) <= 12),
                   key=int)[:BOARD_SETTING_MAX]
    for key in keys:
        item = value.get(key)
        if isinstance(item, dict):
            out[key] = {'sort': _clean_sort(item.get('sort')), 'filter': _clean_filter(item.get('filter'))}
    return out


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
        # A default row may hold only the My Decks list settings; that is not
        # a deck-view default.
        if row is not None and isinstance(row.settings, dict) and 'mode' in row.settings:
            return clean_settings(row.settings), source
    return clean_settings({}), 'builtin'


def save_settings(user_id: int, deck_id: Optional[int], raw: Any) -> dict:
    """Validate and store settings for a deck (or the default when deck_id is None).

    The default row also carries the My Decks list settings under LIST_KEY;
    saving the deck default keeps them.
    """
    settings = clean_settings(raw)
    if deck_id is None:
        settings['layout'] = []        # the stack layout belongs to one deck, never to the default
    row = _row(user_id, deck_id)
    stored = dict(settings)
    if deck_id is None and row is not None and isinstance(row.settings, dict) and LIST_KEY in row.settings:
        stored[LIST_KEY] = row.settings[LIST_KEY]
    if row is None:
        row = DeckViewSettings(user_id=user_id, deck_id=deck_id, settings=stored)
        db.session.add(row)
    else:
        row.settings = stored
    db.session.commit()
    return settings


# --- My Decks list settings (spec S4b, Requirement 13.4) --------------------
# Per user, not per folder. Stored in the user's default row (deck_id NULL)
# under LIST_KEY, so no extra table is needed.

LIST_KEY = 'my_decks'
LIST_SORT_KEYS = ('name', 'updated', 'color_identity', 'price', 'games', 'elo')
DEFAULT_LIST_SETTINGS: dict[str, Any] = {
    'sort': 'name',
    'dir': 'asc',
    'all_folders': False,
    'filter': {},
}


def clean_list_settings(raw: Any) -> dict:
    """A complete, valid My Decks settings dict built from untrusted ``raw``."""
    raw = raw if isinstance(raw, dict) else {}
    f = raw.get('filter') if isinstance(raw.get('filter'), dict) else {}
    clean_filter: dict[str, Any] = {}
    for key in ('name', 'color_identity', 'tag'):
        t = _text(f.get(key))
        if t:
            clean_filter[key] = t
    if f.get('pinned') is True:
        clean_filter['pinned'] = True
    return {
        'sort': _choice(raw.get('sort'), LIST_SORT_KEYS, DEFAULT_LIST_SETTINGS['sort']),
        'dir': _choice(raw.get('dir'), ('asc', 'desc'), DEFAULT_LIST_SETTINGS['dir']),
        'all_folders': raw.get('all_folders') is True,
        'filter': clean_filter,
    }


def load_list_settings(user_id: int) -> dict:
    row = _row(user_id, None)
    stored = row.settings.get(LIST_KEY) if row is not None and isinstance(row.settings, dict) else None
    return clean_list_settings(stored)


def save_list_settings(user_id: int, raw: Any) -> dict:
    """Validate and store the My Decks settings, keeping the deck-view default intact."""
    settings = clean_list_settings(raw)
    row = _row(user_id, None)
    if row is None:
        # Only the list key: the deck view keeps treating the user as having no
        # deck default (load_settings checks for a deck-view key).
        db.session.add(DeckViewSettings(user_id=user_id, deck_id=None, settings={LIST_KEY: settings}))
    else:
        current = dict(row.settings) if isinstance(row.settings, dict) else {}
        current[LIST_KEY] = settings
        row.settings = current          # new dict, so the JSON change is detected
    db.session.commit()
    return settings
