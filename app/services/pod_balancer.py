"""Pick one deck per player so the pod's Elo ratings are as close as possible.

Pure logic: no Flask or database imports. Callers load the decks
(``Deck.elo_rating`` already holds the rating) and pass them in as
``DeckOption`` objects. ``app.services.pod_builder_service`` does that for the
website.

"Balanced" means a small Elo spread, ``max(rating) - min(rating)``. Ties are
broken by the standard deviation of the ratings, then by deck ids so the
result is deterministic.

Choosing a *set* of pods
------------------------
Several pods are suggested at once, under two rules:

* a deck is used in at most ``max_deck_uses`` pods (default 2), and
* every two pods differ in at least ``min_seat_diff`` seats (default 2), i.e.
  at least two players bring a different deck.

Among all sets that satisfy the rules, the best set is the one with, in this
order: the requested number of pods, the most pods inside ``target_spread``
(so out-of-range pods only appear when no valid set has more in-range ones),
the smallest total spread. This is an exact search, not a greedy pick.
"""

from __future__ import annotations

import bisect
import heapq
import itertools
import math
from collections import Counter
from dataclasses import dataclass

MIN_PLAYERS = 3
MAX_PLAYERS = 5

# The search looks at the best WINDOW pods (by spread). It widens the window
# when that cannot give the requested number of pods or in-range pods.
_WINDOW = 5000
_MAX_WINDOW = 80000
# Safety net for the exact search; hitting it is very unlikely in practice.
_NODE_BUDGET = 400_000


class PodBalancerError(ValueError):
    """Raised when a pod cannot be built from the given input."""


@dataclass(frozen=True)
class DeckOption:
    """A deck a player could bring to the pod."""

    deck_id: int
    name: str
    rating: float
    commander: str = ""


@dataclass(frozen=True)
class Pod:
    """One deck per player, with its balance figures."""

    picks: tuple[tuple[str, DeckOption], ...]  # (player, deck), in input order
    spread: float
    stdev: float

    @property
    def mean(self) -> float:
        return sum(d.rating for _, d in self.picks) / len(self.picks)


def _score(decks: tuple[DeckOption, ...]) -> tuple[float, float]:
    ratings = [d.rating for d in decks]
    mean = sum(ratings) / len(ratings)
    variance = sum((r - mean) ** 2 for r in ratings) / len(ratings)
    return max(ratings) - min(ratings), math.sqrt(variance)


def _best_set(cands, k, in_range, exempt, max_deck_uses, need):
    """Exact search for the best ``k`` compatible candidates.

    ``cands`` is sorted by (spread, stdev, ids); the first ``in_range`` of them
    are inside the target spread. Returns ``(indices, complete)`` where
    ``complete`` is False only if the node budget ran out. ``indices`` is None
    when no valid set of size ``k`` exists (or none was found in budget).
    """
    spreads = [c[0][0] for c in cands]
    ids = [c[0][2] for c in cands]
    n = len(cands)
    uses: Counter[int] = Counter()
    chosen: list[int] = []
    best: list = [None, None]  # [score, indices]
    nodes = [0]

    def compatible(i: int) -> bool:
        if any(uses[d] >= max_deck_uses for d in ids[i] if d not in exempt):
            return False
        for j in chosen:
            diff = sum(1 for a, b in zip(ids[i], ids[j]) if a != b)
            if diff < need:
                return False
        return True

    def rec(start: int, inr: int, cost: float) -> None:
        r = k - len(chosen)
        if r == 0:
            score = (inr, -cost)
            if best[0] is None or score > best[0]:
                best[0], best[1] = score, list(chosen)
            return
        for i in range(start, n - r + 1):
            # Bounds only get worse as i grows, so the first failure ends it.
            ub = (inr + min(r, max(0, in_range - i)), -(cost + r * spreads[i]))
            if best[0] is not None and ub <= best[0]:
                break
            nodes[0] += 1
            if nodes[0] > _NODE_BUDGET:
                return
            if not compatible(i):
                continue
            chosen.append(i)
            uses.update(d for d in ids[i] if d not in exempt)
            rec(i + 1, inr + (1 if i < in_range else 0), cost + spreads[i])
            uses.subtract(d for d in ids[i] if d not in exempt)
            chosen.pop()

    rec(0, 0, 0.0)
    return best[1], nodes[0] <= _NODE_BUDGET


def balance_pod(
    decks_by_player: dict[str, list[DeckOption]],
    top_n: int = 3,
    max_deck_uses: int = 2,
    min_seat_diff: int = 2,
    target_spread: float | None = None,
) -> list[Pod]:
    """Return up to ``top_n`` balanced pods, best first.

    ``decks_by_player`` maps each of 3-5 players to the decks that player may
    bring. Insertion order of the dict is kept in the result.

    The returned pods obey the two rules in the module docstring and form the
    best valid set: ``top_n`` pods if any valid set that large exists, with as
    many pods as possible within ``target_spread`` (``None`` means no target),
    and the smallest total spread. The result is sorted by spread.

    A player with only one eligible deck cannot rotate, so that player is
    exempt from ``max_deck_uses`` and does not count as a seat that can differ.
    ``min_seat_diff`` is lowered to the number of players who can rotate.
    Fewer than ``top_n`` pods are returned if the rules allow no more.

    Raises ``PodBalancerError`` for fewer than 3 or more than 5 players,
    ``top_n < 1``, a player without any deck, or invalid limits.
    """
    if max_deck_uses < 1 or min_seat_diff < 0:
        raise PodBalancerError(
            "max_deck_uses must be >= 1 and min_seat_diff >= 0."
        )
    if top_n < 1:
        raise PodBalancerError("top_n must be at least 1.")
    if not MIN_PLAYERS <= len(decks_by_player) <= MAX_PLAYERS:
        raise PodBalancerError(
            f"A pod needs {MIN_PLAYERS} to {MAX_PLAYERS} players, "
            f"got {len(decks_by_player)}."
        )
    empty = [p for p, decks in decks_by_player.items() if not decks]
    if empty:
        raise PodBalancerError(
            "No rated decks available for: " + ", ".join(empty)
        )

    players = list(decks_by_player)
    pools = [decks_by_player[p] for p in players]
    total = math.prod(len(pool) for pool in pools)

    # Decks of players who have no alternative cannot be rotated out.
    exempt = {pool[0].deck_id for pool in pools if len(pool) == 1}
    rotating = sum(1 for pool in pools if len(pool) > 1)
    need = min(min_seat_diff, rotating)

    def keyed(combo):
        spread, stdev = _score(combo)
        return (spread, stdev, tuple(d.deck_id for d in combo)), combo, stdev

    def best_pods(limit: int):
        window = heapq.nsmallest(
            limit, (keyed(c) for c in itertools.product(*pools)),
            key=lambda item: item[0],
        )
        in_range = (
            len(window) if target_spread is None
            else bisect.bisect_right([w[0][0] for w in window], target_spread)
        )
        for k in range(min(top_n, len(window)), 0, -1):
            picked, complete = _best_set(
                window, k, in_range, exempt, max_deck_uses, need
            )
            if picked is not None:
                return window, in_range, [window[i] for i in picked], complete
        return window, in_range, [], True

    limit = _WINDOW
    while True:
        _, _, chosen, _ = best_pods(limit)
        # Candidates outside the window have a larger spread than any inside
        # it. If the window holds an out-of-range pod, nothing outside it is in
        # range, so the in-range count is already optimal. Only the tie-break
        # on total spread is limited to the window. Widen when the rules left
        # too few pods.
        if len(chosen) >= top_n or limit >= total or limit >= _MAX_WINDOW:
            break
        limit = min(limit * 4, _MAX_WINDOW)

    chosen.sort(key=lambda item: item[0])
    return [
        Pod(tuple(zip(players, combo)), key[0], stdev)
        for key, combo, stdev in chosen
    ]
