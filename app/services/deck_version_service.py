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
from app.models import Card, Deck, DeckVersionCard, DeckVersionHistory, Player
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


def played_label(deck: Deck) -> str:
    """The version a new game of this deck records: the marked one, else the current one."""
    return deck.played_version or current_label(deck)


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


def list_versions(deck: Deck) -> list[VersionInfo]:
    """Every version of the deck, newest first, ending with the start version."""
    rows = db.session.scalars(
        sa.select(DeckVersionHistory).where(DeckVersionHistory.deck_id == deck.id)
        .order_by(DeckVersionHistory.id.desc())).all()
    with_cards = set(db.session.scalars(
        sa.select(DeckVersionCard.version_history_id).where(
            DeckVersionCard.version_history_id.in_([r.id for r in rows])).distinct())) if rows else set()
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

def set_played_version(deck: Deck, user, label: Optional[str]) -> bool:
    """Mark a version as currently played, or clear the mark (``None`` or ``''``). Returns True on a change.

    Only the owner may do this and only an existing version can be marked. Does not commit.
    """
    if not can_edit(deck, user):
        raise DeckEditError(_t('You are not allowed to edit this deck.'))
    label = (label or '').strip() or None
    if label is not None and label not in {v.label for v in list_versions(deck)}:
        raise DeckEditError(_t('This version does not exist.'))
    if deck.played_version == label:
        return False
    deck.played_version = label
    return True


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

def results_per_version(participants, games: dict) -> list[dict]:
    """Games, wins, win rate and first and last date per stored version of the deck's game rows.

    Same rules as the deck performance: one row per game, a win when the game's winner is the player
    who piloted the deck. Rows without a version are one group, "not recorded", shown last.
    """
    groups: dict[Optional[str], list] = {}
    for p in participants:
        game = games.get(p.game_id)
        if game is None:
            continue
        groups.setdefault(p.deck_version, []).append((p, game))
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

@dataclass
class Side:
    deck: Deck
    label: Optional[str]            # None: the deck as it is now
    lines: list[dict]

    @property
    def title(self) -> str:
        if self.label:
            return _t('%(deck)s, version %(version)s', deck=self.deck.name, version=self.label)
        return _t('%(deck)s, as it is now', deck=self.deck.name)


def resolve_side(deck_id: int, label: Optional[str], user) -> Side:
    """The card list of a deck now (``label`` None) or of one of its versions. Checks the privacy rule."""
    deck = db.session.get(Deck, deck_id)
    if deck is None:
        raise CompareError(_t('Deck not found.'))
    if not can_view_cards(deck, user):
        raise CompareForbidden(_t('You may not see the card list of this deck.'))
    label = (label or '').strip() or None
    if label is None:
        return Side(deck, None, snapshot_lines(deck.id))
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

