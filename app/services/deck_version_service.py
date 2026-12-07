"""Deck versions (spec S11b): the version names, the "currently played" mark, the version of a game,
the results per version and the comparison of two card lists.

A version is named by its text ``V.P.C`` (for example ``2.1.0``). The numbers of a deck only grow and each
bump writes one ``deck_version_history`` row, so the text names the version without an id. The start version
``0.0.0`` has no row. The card list stored with a row is the deck at the moment of the bump, that is the state of
the row's *new* version. Nothing here commits.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

import sqlalchemy as sa

from app import db
from app.models import Card, Deck, DeckVersionCard, DeckVersionHistory, Player, StatsDeck, StatsDeckVersion
from app.services.deck_edit_service import (
    DeckEditError, can_edit, can_view_cards, visible_deck_ids_clause)
from app.services.deck_history import snapshot_lines, version_cards_as_lines
from app.services.deck_view_service import display_price

START_VERSION = '0.0.0'
NOT_RECORDED = ''                                # the stored value for "not recorded" is NULL; '' in forms
COUNTED_KINDS = ('main', 'commander', 'companion')    # boards that count for totals and prices when comparing
_LABEL = re.compile(r'^\d+\.\d+\.\d+$')


def _t(message, **kw):
    from app.i18n import _
    return _(message, **kw)


class CompareError(Exception):
    """A side of a comparison cannot be used. ``str(error)`` is a translated message."""


class CompareForbidden(CompareError):
    """The viewer may not see the card list of a side."""


class GameVersionError(ValueError):
    """A version chosen for a game row does not exist for its deck."""


# --- names ---------------------------------------------------------------------------------------

def label_of(version: int, patch: int, change: int) -> str:
    return f'{version or 0}.{patch or 0}.{change or 0}'


def current_label(deck: Deck) -> str:
    return label_of(deck.version, deck.patch, deck.change)


def played_label(deck) -> Optional[str]:
    """The version a new game of this deck records: the marked one, else the current one.

    For a decklist it is the played version of its linked statistics deck (None without a link): the played mark
    belongs to the statistics deck (decoupling plan 11.4)."""
    if not isinstance(deck, StatsDeck):
        from app.services.deck_link_service import stats_deck_of
        stats = stats_deck_of(deck)
        return played_label(stats) if stats is not None else None
    return deck.played_version or current_label(deck)


def played_mark(deck) -> Optional[str]:
    """The explicitly marked played version (None = it follows the current one), of the linked deck for a list."""
    if not isinstance(deck, StatsDeck):
        from app.services.deck_link_service import stats_deck_of
        deck = stats_deck_of(deck)
    return deck.played_version if deck is not None else None


def _history_model(deck):
    return StatsDeckVersion if isinstance(deck, StatsDeck) else DeckVersionHistory


def is_label(text) -> bool:
    return bool(text) and bool(_LABEL.match(str(text)))


def label_key(label: Optional[str]) -> tuple:
    """Sort key: newest first when reversed; an unknown or missing version sorts lowest."""
    if not is_label(label):
        return (-1, -1, -1)
    return tuple(int(x) for x in label.split('.'))


@dataclass
class VersionInfo:
    label: str
    row: Optional[DeckVersionHistory]       # None for the start version
    has_cards: bool
    is_current: bool
    is_played: bool


def list_versions(deck) -> list[VersionInfo]:
    """Every version of the deck, newest first, ending with the start version.

    A decklist lists its own versions (with card lists); a statistics deck its own (without card lists)."""
    model = _history_model(deck)
    rows = db.session.scalars(
        sa.select(model).where(model.deck_id == deck.id).order_by(model.id.desc())).all()
    with_cards = set(db.session.scalars(
        sa.select(DeckVersionCard.version_history_id).where(
            DeckVersionCard.version_history_id.in_([r.id for r in rows])).distinct())) \
        if rows and model is DeckVersionHistory else set()
    current, played = current_label(deck), played_label(deck)
    out, seen = [], set()
    for row in rows:
        label = label_of(row.new_version, row.new_patch, row.new_change)
        if label in seen:
            continue
        seen.add(label)
        out.append(VersionInfo(label, row, row.id in with_cards, label == current, label == played))
    if START_VERSION not in seen:
        out.append(VersionInfo(START_VERSION, None, False, current == START_VERSION, played == START_VERSION))
    return out


def version_lines(deck_id: int, label: str) -> Optional[list[dict]]:
    """The card list stored with a version, or None when none was recorded."""
    if not is_label(label):
        return None
    major, minor, patch = (int(x) for x in label.split('.'))
    row = db.session.scalars(
        sa.select(DeckVersionHistory).where(
            DeckVersionHistory.deck_id == deck_id, DeckVersionHistory.new_version == major,
            DeckVersionHistory.new_patch == minor, DeckVersionHistory.new_change == patch)
        .order_by(DeckVersionHistory.id.desc())).first()
    if row is None or not row.cards:
        return None
    return version_cards_as_lines(row)


# --- the "currently played" mark -------------------------------------------------------------------

def set_played_version(deck, user, label: Optional[str]) -> bool:
    """Mark a version as currently played, or clear the mark (``None`` or ``''``). Returns True on a change.

    Only the owner may do this and only an existing version can be marked. For a decklist the mark is set on its
    linked statistics deck (decoupling plan 11.4). Does not commit.
    """
    if not can_edit(deck, user):
        raise DeckEditError(_t('You are not allowed to edit this deck.'))
    if not isinstance(deck, StatsDeck):
        from app.services.deck_link_service import stats_deck_of
        deck = stats_deck_of(deck)
        if deck is None:
            raise DeckEditError(_t('This deck has no statistics deck, so no version is played.'))
    label = (label or '').strip() or None
    if label is not None and label not in {v.label for v in list_versions(deck)}:
        raise DeckEditError(_t('This version does not exist.'))
    if deck.played_version == label:
        return False
    deck.played_version = label
    return True


def played_after_new_version(deck: Deck, played_before: str, *, keep: bool) -> None:
    """After a new version was made: it becomes the played version (the mark is cleared, so the deck follows its
    newest version), unless ``keep``: then the version played before stays the played one (it is marked if it was
    not). Does not commit; the caller checked that the user owns the deck (design pass)."""
    deck.played_version = played_before if keep else None


# --- the version of a game -------------------------------------------------------------------------

def check_game_version(deck: Deck, text: Optional[str]) -> Optional[str]:
    """A version chosen for a game row: ``''`` or None means "not recorded"; else it must exist for the deck."""
    text = (text or '').strip()
    if not text:
        return None
    if text not in {v.label for v in list_versions(deck)}:
        raise GameVersionError(_t('Version %(version)s does not exist for the deck %(deck)s.', version=text, deck=deck.name))
    return text


def version_choices(deck: Deck, current_value: Optional[str] = None) -> list[tuple[str, str]]:
    """``(value, label)`` options for a game's version select: not recorded, then every version, newest first."""
    options = [(NOT_RECORDED, _t('not recorded'))]
    labels = [v.label for v in list_versions(deck)]
    if current_value and current_value not in labels:
        labels.insert(0, current_value)         # keep a stored value that no longer matches a version
    options += [(label, label) for label in labels]
    return options


# --- results per version ---------------------------------------------------------------------------

def results_per_version(participants, games: dict, field: str = 'deck_version') -> list[dict]:
    """Games, wins, win rate and first and last date per stored version of the deck's game rows.

    Same rules as the deck performance: one row per game, a win when the game's winner is the player
    who piloted the deck. Rows without a version are one group, "not recorded", shown last.
    ``field``: the statistics deck's version (``deck_version``) or the linked list's (``decklist_version``,
    decoupling plan 11.4 rule 4).
    """
    groups: dict[Optional[str], list] = {}
    for p in participants:
        game = games.get(p.game_id)
        if game is None:
            continue
        groups.setdefault(getattr(p, field), []).append((p, game))
    rows = []
    for version, items in groups.items():
        wins = sum(1 for p, g in items if g.winner_id == p.player_id)
        dates = [g.date for _p, g in items if g.date]
        rows.append({'version': version, 'games': len(items), 'wins': wins,
                     'winrate': round(100 * wins / len(items), 1) if items else None,
                     'first': min(dates) if dates else None, 'last': max(dates) if dates else None})
    rows.sort(key=lambda r: (r['version'] is None, tuple(-n for n in label_key(r['version']))))
    return rows


# --- compare ---------------------------------------------------------------------------------------

SNAPSHOT_PREFIX = 's'                # a compare side ``s12`` is snapshot 12 of the deck (owner only)
_SNAPSHOT = re.compile(r'^s(\d+)$')


@dataclass
class Side:
    deck: Deck
    label: Optional[str]            # None: the deck as it is now
    lines: list[dict]
    snapshot_name: Optional[str] = None     # set when the side is a snapshot

    @property
    def title(self) -> str:
        if self.snapshot_name is not None:
            return _t('%(deck)s, snapshot "%(name)s"', deck=self.deck.name, name=self.snapshot_name)
        if self.label:
            return _t('%(deck)s, version %(version)s', deck=self.deck.name, version=self.label)
        return _t('%(deck)s, as it is now', deck=self.deck.name)

    @property
    def short(self) -> str:
        """A short name for a column head: the version, the snapshot, or "now"."""
        if self.snapshot_name is not None:
            return self.snapshot_name
        return self.label or _t('now')


def snapshot_side_lines(snapshot) -> list[dict]:
    """The lines of a snapshot in the shape of ``snapshot_lines`` (the board kind from the snapshot's boards)."""
    kinds = {b.name: b.kind for b in snapshot.boards}
    return [{'board_kind': kinds.get(line.board_name, 'custom'), 'board_name': line.board_name,
             'card_id': line.card_id, 'name': line.name or '', 'count': line.count or 1, 'finish': line.finish,
             'language': line.language} for line in snapshot.lines]


def snapshot_options(deck: Deck, user) -> list[dict]:
    """The deck's snapshots as compare choices ``{value, name}``, newest first; only for the owner."""
    if not can_edit(deck, user):
        return []
    from app.services.deck_snapshot_service import list_snapshots
    return [{'value': f'{SNAPSHOT_PREFIX}{s.id}', 'name': s.name} for s in list_snapshots(deck.id)]


def resolve_side(deck_id: int, label: Optional[str], user) -> Side:
    """The card list of a deck now (``label`` None), of one of its versions, or of one of its snapshots
    (``s<id>``, owner only). Checks the privacy rule."""
    deck = db.session.get(Deck, deck_id)
    if deck is None:
        raise CompareError(_t('Deck not found.'))
    if not can_view_cards(deck, user):
        raise CompareForbidden(_t('You may not see the card list of this deck.'))
    label = (label or '').strip() or None
    if label is None:
        return Side(deck, None, snapshot_lines(deck.id))
    match = _SNAPSHOT.match(label)
    if match:
        if not can_edit(deck, user):
            raise CompareForbidden(_t('Only the owner can compare snapshots.'))
        from app.models import DeckSnapshot
        snapshot = db.session.get(DeckSnapshot, int(match.group(1)))
        if snapshot is None or snapshot.deck_id != deck.id:
            raise CompareError(_t('This snapshot does not exist.'))
        return Side(deck, None, snapshot_side_lines(snapshot), snapshot_name=snapshot.name)
    if not is_label(label):
        raise CompareError(_t('This is not a version.'))
    lines = version_lines(deck.id, label)
    if lines is None:
        raise CompareError(_t('No card list was recorded for version %(version)s of %(deck)s.',
                              version=label, deck=deck.name))
    return Side(deck, label, lines)


def _totals(lines) -> dict[tuple[str, str], int]:
    totals: dict[tuple[str, str], int] = {}
    for line in lines:
        key = (line['board_name'], line['name'])
        totals[key] = totals.get(key, 0) + (line['count'] or 1)
    return totals


def _priced(lines) -> tuple[int, float, int]:
    """Cards, price today and the number of lines without a price, over the counted boards."""
    counted = [ln for ln in lines if ln['board_kind'] in COUNTED_KINDS]
    ids = {ln['card_id'] for ln in counted if ln['card_id']}
    cards = {c.id: c for c in db.session.scalars(sa.select(Card).where(Card.id.in_(ids)))} if ids else {}
    total, missing = 0.0, 0
    for ln in counted:
        each = display_price(cards.get(ln['card_id']), ln['finish'])
        if each is None:
            missing += 1
        else:
            total += each * (ln['count'] or 1)
    return sum(ln['count'] or 1 for ln in counted), round(total, 2), missing


def compare_lists(a: list[dict], b: list[dict]) -> dict:
    """Compare two card lists by board name and card name, as the version history does (spec S11b, Q3).

    ``only_a`` is in A and not in B, ``only_b`` the other way round, ``changed`` has another count,
    ``both`` is the same count on both sides.
    """
    before, after = _totals(a), _totals(b)
    only_a = [{'board': k[0], 'name': k[1], 'count': c} for k, c in sorted(before.items()) if k not in after]
    only_b = [{'board': k[0], 'name': k[1], 'count': c} for k, c in sorted(after.items()) if k not in before]
    changed = [{'board': k[0], 'name': k[1], 'a': before[k], 'b': c}
               for k, c in sorted(after.items()) if k in before and before[k] != c]
    both = [{'board': k[0], 'name': k[1], 'count': c}
            for k, c in sorted(after.items()) if k in before and before[k] == c]
    cards_a, price_a, missing_a = _priced(a)
    cards_b, price_b, missing_b = _priced(b)
    return {'only_a': only_a, 'only_b': only_b, 'changed': changed, 'both': both,
            'cards_a': cards_a, 'cards_b': cards_b, 'price_a': price_a, 'price_b': price_b,
            'price_diff': round(price_b - price_a, 2), 'missing_a': missing_a, 'missing_b': missing_b}


def compare_view(a: list[dict], b: list[dict], result: dict) -> dict:
    """The comparison as columns for the page: ``{'only_a', 'changed', 'only_b', 'both'}``, each a list of groups
    ``{'label', 'count', 'items'}``. Cards on the counted boards are grouped by type (the commander zone first);
    every other board is one group at the end. An item adds ``type_group``, ``mana_cost``, ``price`` (each, today)
    and ``image`` to the entry of ``compare_lists``."""
    from sqlalchemy.orm import selectinload
    from app.models import CardFace
    from app.services.deck_view_service import TYPE_GROUP_ORDER, classify_type, has_fuse
    line_of: dict[tuple[str, str], dict] = {}
    for line in list(a) + list(b):                      # B wins: the deck as it is now when one side is now
        line_of[(line['board_name'], line['name'])] = line
    ids = {ln['card_id'] for ln in line_of.values() if ln['card_id']}
    cards = {c.id: c for c in db.session.scalars(
        sa.select(Card).where(Card.id.in_(ids)).options(selectinload(Card.faces)))} if ids else {}
    order = {name: i for i, name in enumerate(TYPE_GROUP_ORDER)}
    special = {'commander': _t('Commander'), 'companion': _t('Companion')}

    def detail(entry):
        line = line_of.get((entry['board'], entry['name']), {})
        card = cards.get(line.get('card_id'))
        faces = sorted(card.faces, key=lambda f: f.face_index) if card else []
        kind = line.get('board_kind', 'custom')
        if kind in special:
            group, rank = special[kind], (0, 0)
        elif kind in COUNTED_KINDS:
            group = classify_type(card.type_line if card else '', has_fuse(card))
            rank = (1, order.get(group, len(order)))
        else:
            group, rank = entry['board'], (2, 0)
        return {**entry, 'type_group': group, 'rank': rank,
                'mana_cost': (card.mana_cost if card else None) or (faces[0].mana_cost if faces else None),
                'price': display_price(card, line.get('finish')) if card else None,
                'image': next((f.image_uri for f in faces if f.image_uri), None)}

    def groups(entries):
        # The list of a group is called ``cards``: in a template ``group.items`` would be the dict's own method.
        out: dict[tuple, dict] = {}
        for item in (detail(e) for e in entries):
            key = (item['rank'], item['type_group'])
            group = out.setdefault(key, {'label': item['type_group'], 'count': 0, 'cards': []})
            group['cards'].append(item)
            group['count'] += item.get('count', item.get('b', 0)) or 0
        for group in out.values():
            group['cards'].sort(key=lambda i: i['name'].casefold())
        return [out[k] for k in sorted(out)]

    return {key: groups(result[key]) for key in ('only_a', 'changed', 'only_b', 'both')}


def changes_since_version(deck: Deck) -> Optional[int]:
    """Cards that differ between the deck as it is now and the card list saved with its current version.

    Counts every card added, removed or with another count (per board). None when no list was saved for
    the current version, so there is nothing to compare with.
    """
    saved = version_lines(deck.id, current_label(deck))
    if saved is None:
        return None
    diff = compare_lists(saved, snapshot_lines(deck.id))
    return len(diff['only_a']) + len(diff['only_b']) + len(diff['changed'])


def chooser_decks(user) -> list[dict]:
    """The decks whose card list the user may see, for the comparison choosers."""
    rows = db.session.execute(
        sa.select(Deck.id, Deck.name, Deck.commander, Deck.active, Player.name)
        .join(Player, Player.id == Deck.player_id)
        .where(visible_deck_ids_clause(user))
        .order_by(Deck.active.desc(), Player.name, Deck.name)).all()
    return [{'id': r[0], 'name': r[1], 'commander': r[2], 'active': r[3], 'owner': r[4]} for r in rows]

