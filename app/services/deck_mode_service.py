"""Whether a deck is a cEDH deck, from its games (decoupling plan 10.1: the deck flag ``decks.cedh`` is gone).

A game is casual or cEDH by its own flag (``games.cedh``); every game statistic uses that flag. Where a *deck* has to
be placed on one side (deck counts per mode, the rating, the bracket of the analysis), the rule is: a deck is a cEDH
deck when more than half of its recorded games were cEDH games. A deck without games is casual.
"""
from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import Game, Participant


def cedh_deck_clause(deck_id_column):
    """SQL condition "this deck is a cEDH deck" for a column holding a deck id (a correlated subquery)."""
    cedh_games = (sa.select(sa.func.count()).select_from(Participant)
                  .join(Game, Game.id == Participant.game_id)
                  .where(Participant.deck_id == deck_id_column, Game.cedh.is_(True))
                  .scalar_subquery())
    all_games = (sa.select(sa.func.count()).select_from(Participant)
                 .where(Participant.deck_id == deck_id_column)
                 .scalar_subquery())
    return cedh_games * 2 > all_games


def is_cedh_deck(deck_id: int) -> bool:
    rows = db.session.execute(
        sa.select(Game.cedh, sa.func.count()).select_from(Participant)
        .join(Game, Game.id == Participant.game_id)
        .where(Participant.deck_id == deck_id).group_by(Game.cedh)).all()
    cedh = sum(n for flag, n in rows if flag)
    return cedh * 2 > sum(n for _flag, n in rows)


def cedh_deck_ids(games, participants_by_game) -> set[int]:
    """The cEDH decks among the given games (pure: for the rating, which gets its data passed in)."""
    tally: dict[int, list[int]] = {}
    for game in games:
        flag = bool(getattr(game, 'cedh', False))
        for p in participants_by_game.get(game.id, []):
            t = tally.setdefault(p.deck_id, [0, 0])          # [cEDH games, all games]
            t[1] += 1
            if flag:
                t[0] += 1
    return {deck_id for deck_id, (c, n) in tally.items() if c * 2 > n}
