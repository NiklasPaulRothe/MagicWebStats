"""The link between a decklist (deckbuilder, class ``Deck``) and its statistics deck (class ``StatsDeck``).

Decoupling plan, docs/deckbuilder-stats-decoupling.md 11 and 12.3: every place where the deckbuilder reads statistics
data (games, wins, Elo, the played version, cEDH) or changes it (a new version) goes through this module, so the split
of the two tables (step 3) only changes this file.

Step 2b: both sides are still the same row of ``decks``, so a decklist's statistics deck is the deck itself. After the
split a decklist has at most one linked statistics deck (``decks.decklist_id``, unique) and may have none.

No function here commits.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from app import db
from app.models import Deck, Game, Participant, StatsDeck

ELO_MIN_GAMES = 5         # a deck is rated once it has this many counted games


# --- which deck is linked -------------------------------------------------------------------------

def stats_deck_of(decklist: Deck) -> Optional[StatsDeck]:
    """The statistics deck linked to a decklist, or None."""
    return decklist           # step 2b: the same row


def stats_deck_ids_of(decklist_ids: Iterable[int]) -> dict[int, int]:
    """``{decklist id: linked statistics deck id}`` for the decklists that have a link."""
    return {i: i for i in decklist_ids}


def decklist_of(stats_deck: StatsDeck) -> Optional[Deck]:
    """The decklist linked to a statistics deck, or None."""
    return stats_deck


# --- statistics read by the deckbuilder -----------------------------------------------------------

def game_count(decklist_id: int) -> int:
    """Recorded games of the decklist's statistics deck (any pilot); 0 without a link."""
    return game_counts([decklist_id]).get(decklist_id, 0)


def game_counts(decklist_ids: Iterable[int]) -> dict[int, int]:
    """``{decklist id: games}`` in one query, for the decklists with at least one game."""
    links = stats_deck_ids_of(decklist_ids)
    if not links:
        return {}
    per_stats = dict(db.session.execute(
        sa.select(Participant.deck_id, sa.func.count())
        .where(Participant.deck_id.in_(set(links.values()))).group_by(Participant.deck_id)).all())
    return {d: int(per_stats[s]) for d, s in links.items() if s in per_stats}


def games_and_wins(decklist: Deck) -> tuple[int, int]:
    """Games of the linked statistics deck with its owner as the pilot, and the games that pilot won."""
    stats = stats_deck_of(decklist)
    if stats is None:
        return 0, 0
    rows = db.session.execute(
        sa.select(Participant.player_id, Game.winner_id)
        .join(Game, Game.id == Participant.game_id)
        .where(Participant.deck_id == stats.id, Participant.player_id == stats.player_id)).all()
    return len(rows), sum(1 for pilot, winner in rows if winner == pilot)


def rated_elo(stats_deck: Optional[StatsDeck]) -> Optional[int]:
    """The shown rating of a statistics deck: None while it has fewer than ``ELO_MIN_GAMES`` counted games."""
    if stats_deck is None or stats_deck.elo_rating is None or (stats_deck.elo_games or 0) < ELO_MIN_GAMES:
        return None
    return round(stats_deck.elo_rating)


def elo_of(decklist: Deck) -> Optional[int]:
    """The shown rating of the decklist's statistics deck (None without a link or while unrated)."""
    return rated_elo(stats_deck_of(decklist))


def is_cedh(decklist: Deck) -> bool:
    """Whether the decklist counts as a cEDH deck: its statistics deck mostly played cEDH games (plan 10.1)."""
    from app.services.deck_mode_service import is_cedh_deck
    stats = stats_deck_of(decklist)
    return is_cedh_deck(stats.id) if stats is not None else False


# --- versions across the link (plan 11.4) ---------------------------------------------------------

def played_label_of(decklist: Deck) -> Optional[str]:
    """The version a new game of the linked statistics deck records, or None without a link."""
    from app.services.deck_version_service import played_label
    stats = stats_deck_of(decklist)
    return played_label(stats) if stats is not None else None


def new_version(decklist: Deck, kind: str, comment: Optional[str], *, keep_played: bool) -> tuple[str, Optional[str]]:
    """Make a new version of a decklist of type ``kind`` (``'change'``, ``'patch'`` or ``'rework'``).

    The linked statistics deck gets the same type of version (rule 11.4.1). The new version becomes its played
    version unless ``keep_played``: then the version played before stays the played one. Returns the decklist's new
    version label and the played version before (None without a link). Does not commit; the caller checked that the
    user owns the decklist.
    """
    from app.services.deck_service import version_change, version_patch, version_rework
    from app.services.deck_version_service import played_after_new_version
    bump = {'change': version_change, 'patch': version_patch, 'rework': version_rework}[kind]
    stats = stats_deck_of(decklist)
    played_before = played_label_of(decklist)
    label = bump(decklist, comment)          # step 2b: this also raises the statistics deck (the same row)
    if stats is not None:
        played_after_new_version(stats, played_before, keep=keep_played)
    return label, played_before
