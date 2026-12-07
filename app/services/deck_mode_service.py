"""Which mode a deck belongs to, from its games (decoupling plan 10.1: the deck flag ``decks.cedh`` is gone).

A game is casual or cEDH by its own flag (``games.cedh``; NULL counts as casual); every game statistic uses that flag.
A *deck* is placed in a mode by its games, and may be in both (owner decision):

- casual mode: a deck with no games at all, or with at least one casual game;
- cEDH mode: a deck with at least one cEDH game.

In a mode only the games of that mode count. ``is_cedh_deck`` (more than half of the games are cEDH games) is kept
for the one place that needs a single answer, the bracket of the deck analysis.
"""
from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import Game, Participant


def _games_of(deck_id_column):
    """A SELECT of the deck's participant rows joined to their games (correlated on ``deck_id_column``)."""
    return (sa.select(Participant.game_id).select_from(Participant)
            .join(Game, Game.id == Participant.game_id)
            .where(Participant.deck_id == deck_id_column))


def in_mode_clause(deck_id_column, cedh: bool):
    """SQL condition "this deck is shown in this mode" for a column holding a deck id (correlated subqueries)."""
    if cedh:
        return _games_of(deck_id_column).where(Game.cedh.is_(True)).exists()
    casual = _games_of(deck_id_column).where(Game.cedh.is_not(True)).exists()
    any_game = (sa.select(Participant.game_id).where(Participant.deck_id == deck_id_column)).exists()
    return sa.or_(casual, sa.not_(any_game))


def cedh_deck_clause(deck_id_column):
    """SQL condition "the deck is in cEDH mode" (at least one cEDH game)."""
    return in_mode_clause(deck_id_column, True)


def is_cedh_deck(deck_id: int) -> bool:
    """Whether more than half of the deck's games are cEDH games (the bracket estimate of the analysis)."""
    rows = db.session.execute(
        sa.select(Game.cedh, sa.func.count()).select_from(Participant)
        .join(Game, Game.id == Participant.game_id)
        .where(Participant.deck_id == deck_id).group_by(Game.cedh)).all()
    cedh = sum(n for flag, n in rows if flag)
    return cedh * 2 > sum(n for _flag, n in rows)
