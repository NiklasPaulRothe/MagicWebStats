"""Data and pod suggestions for the Pod Builder tool.

Read-only: nothing here writes to the database. The balancing itself lives in
``app.services.pod_balancer``; this module loads the decks and turns the
result into plain dicts for the JSON endpoints.

Players are keyed by their database id (names are not guaranteed unique).
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import StatsDeck, Player
from app.services.deck_mode_service import cedh_deck_clause
from app.services.pod_balancer import (
    MAX_PLAYERS,
    MIN_PLAYERS,
    PREF_BALANCED,
    PREFERENCES,
    DeckOption,
    PodBalancerError,
    balance_pod,
)
from app.i18n import _

# A pod whose Elo spread is above this is outside the range we aim for.
MAX_SPREAD = 100
# Chosen (pinned) decks further apart than this get a heads-up in the UI.
WARN_SPREAD = 75
MAX_PODS = 6
# Same "rated" gate as the rest of the site (see get_deck_highlights).
MIN_RATED_GAMES = 5


def _eligible_decks_stmt():
    return (
        sa.select(StatsDeck)
        .where(
            StatsDeck.active.is_(True),
            sa.not_(cedh_deck_clause(StatsDeck.id)),          # cEDH decks by their games (decks.cedh is gone)
            StatsDeck.elo_rating.is_not(None),
            StatsDeck.elo_games >= MIN_RATED_GAMES,
        )
        .order_by(StatsDeck.name, StatsDeck.id)
    )


def _commander(deck: StatsDeck) -> str:
    return f"{deck.commander} / {deck.partner}" if deck.partner else deck.commander


def get_pod_builder_data() -> dict:
    """Players (with at least one active deck) and their eligible decks."""
    players = db.session.scalars(
        sa.select(Player)
        .where(
            Player.id.in_(
                sa.select(StatsDeck.player_id).where(StatsDeck.active.is_(True))
            )
        )
        .order_by(sa.func.lower(Player.name))
    ).all()

    decks_by_player: dict[int, list[dict]] = {p.id: [] for p in players}
    for deck in db.session.scalars(_eligible_decks_stmt()):
        if deck.player_id in decks_by_player:
            decks_by_player[deck.player_id].append(
                {
                    "id": deck.id,
                    "name": deck.name,
                    "commander": _commander(deck),
                    "rating": round(deck.elo_rating),
                }
            )

    return {
        "min_players": MIN_PLAYERS,
        "max_players": MAX_PLAYERS,
        "max_pods": MAX_PODS,
        "max_spread": MAX_SPREAD,
        "warn_spread": WARN_SPREAD,
        "players": [
            {"id": p.id, "name": p.name, "decks": decks_by_player[p.id]}
            for p in players
        ],
    }


def suggest_pods(
    player_ids: list[int],
    fixed: dict[int, int],
    top_n: int,
    preference: str = PREF_BALANCED,
) -> list[dict]:
    """Suggest up to ``top_n`` balanced pods.

    ``fixed`` maps a player id to the deck id that player must play (their own
    or borrowed). Every other player may bring any eligible deck from their own
    pool, except decks fixed for someone else.

    ``preference`` is ``"low"``, ``"balanced"`` or ``"high"``: within the
    ``MAX_SPREAD`` limit, favour weaker, the closest, or stronger pods.

    Raises ``PodBalancerError`` for invalid input.
    """
    if not 1 <= top_n <= MAX_PODS:
        raise PodBalancerError(_("Number of pods must be 1 to %(max)s.", max=MAX_PODS))
    if preference not in PREFERENCES:
        raise PodBalancerError(_("Unknown power preference."))
    if len(set(player_ids)) != len(player_ids):
        raise PodBalancerError(_("Each player may only be listed once."))
    if not MIN_PLAYERS <= len(player_ids) <= MAX_PLAYERS:
        raise PodBalancerError(
            _("A pod needs %(min)s to %(max)s players.", min=MIN_PLAYERS, max=MAX_PLAYERS)
        )
    if not set(fixed) <= set(player_ids):
        raise PodBalancerError(_("A chosen deck belongs to a player not in the pod."))
    fixed_ids = list(fixed.values())
    if len(set(fixed_ids)) != len(fixed_ids):
        raise PodBalancerError(_("The same deck is chosen for more than one player."))

    players = {
        p.id: p
        for p in db.session.scalars(sa.select(Player).where(Player.id.in_(player_ids)))
    }
    if len(players) != len(player_ids):
        raise PodBalancerError(_("Unknown player."))

    decks = {d.id: d for d in db.session.scalars(_eligible_decks_stmt())}
    for deck_id in fixed_ids:
        if deck_id not in decks:
            raise PodBalancerError(_("A chosen deck is not available."))

    def option(deck: StatsDeck) -> DeckOption:
        return DeckOption(deck.id, deck.name, float(deck.elo_rating), _commander(deck))

    by_player: dict[str, list[DeckOption]] = {}
    for pid in player_ids:
        if pid in fixed:
            pool = [decks[fixed[pid]]]
        else:
            pool = [
                d for d in decks.values()
                if d.player_id == pid and d.id not in fixed_ids
            ]
        if not pool:
            raise PodBalancerError(
                _("No rated decks available for %(name)s. Choose a deck for them.", name=players[pid].name)
            )
        by_player[str(pid)] = [option(d) for d in pool]

    pods = balance_pod(
        by_player, top_n=top_n, target_spread=MAX_SPREAD, preference=preference
    )
    owners = {d.id: d.player_id for d in decks.values()}
    names = {p.id: p.name for p in players.values()}

    result = []
    for pod in pods:
        picks = []
        for key, deck in pod.picks:
            pid = int(key)
            owner = owners[deck.deck_id]
            picks.append(
                {
                    "player_id": pid,
                    "player": names[pid],
                    "deck_id": deck.deck_id,
                    "deck": deck.name,
                    "commander": deck.commander,
                    "rating": round(deck.rating),
                    "pinned": pid in fixed,
                    "borrowed_from": (
                        None if owner == pid
                        else (names.get(owner) or db.session.get(Player, owner).name)
                    ),
                }
            )
        result.append(
            {
                "spread": round(pod.spread),
                "mean": round(pod.mean),
                "stdev": round(pod.stdev, 1),
                "out_of_range": pod.spread > MAX_SPREAD,
                "picks": picks,
            }
        )
    return result
