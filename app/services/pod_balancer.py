"""Pick one deck per player so the pod's Elo ratings are as close as possible.

Pure logic: no Flask or database imports. Callers load the decks
(``Deck.elo_rating`` already holds the rating) and pass them in as
``DeckOption`` objects. ``app.services.pod_builder_service`` does that for the
website.

"Balanced" means a small *balance score*: the Elo spread
(``max(rating) - min(rating)``) plus the largest gap between two neighbouring
decks when the ratings are sorted. The gap term favours evenly spaced pods
over "three close decks and one outlier": 400/433/467/500 (gap 33) beats
400/490/495/500 (gap 90) at the same spread, and an evenly spaced pod may
win with a somewhat larger spread (80 + 27 = 107 beats 60 + 55 = 115). The
``target_spread`` limit itself still applies to the spread alone. Ties are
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
the smallest total cost. This is an exact search, not a greedy pick.

Power preference
----------------
The cost of an in-range pod is its balance score ("balanced", the default).
With "high" or "low" it is ``POWER_SPREAD_WEIGHT * balance - mean`` (or
``+ mean``), so stronger (weaker) pods win while a poor balance still counts
against them. Out-of-range pods always cost their balance score. The
preference never lets an out-of-range pod replace an in-range one.
"""

from __future__ import annotations

import heapq
import itertools
import math
from collections import Counter
from dataclasses import dataclass

MIN_PLAYERS = 3
MAX_PLAYERS = 5

PREF_BALANCED = "balanced"
PREF_HIGH = "high"
PREF_LOW = "low"
PREFERENCES = (PREF_LOW, PREF_BALANCED, PREF_HIGH)
# With a power preference, 1 point of balance score costs this much mean Elo:
# at 0.5 a pod 10 Elo stronger (or weaker) on average wins only if its balance
# score is less than 20 worse.
POWER_SPREAD_WEIGHT = 0.5

# The search looks at the best WINDOW pods (by rank). It widens the window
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


def _balance(decks: tuple[DeckOption, ...], spread: float) -> float:
    """Spread plus the largest gap between neighbouring ratings (sorted).

    The gap is smallest when the decks are evenly spaced between the weakest
    and the strongest, so this penalises a lone outlier.
    """
    ratings = sorted(d.rating for d in decks)
    max_gap = max(b - a for a, b in zip(ratings, ratings[1:]))
    return spread + max_gap


def _pod_cost(decks: tuple[DeckOption, ...], balance: float, preference: str) -> float:
    """Cost of an in-range pod under ``preference`` (lower is better)."""
    if preference == PREF_BALANCED:
        return balance
    mean = sum(d.rating for d in decks) / len(decks)
    power = mean if preference == PREF_HIGH else -mean
    return POWER_SPREAD_WEIGHT * balance - power


def _best_set(cands, k, in_range, exempt, max_deck_uses, need):
    """Exact search for the best ``k`` compatible candidates.

    ``cands`` is sorted by (out_of_range, cost, stdev, ids), so the first
    ``in_range`` of them are inside the target spread. A set's score is
    (pods in range, -total cost). Returns ``(indices, complete)`` where
    ``complete`` is False only if the node budget ran out. ``indices`` is None
    when no valid set of size ``k`` exists (or none was found in budget).
    """
    costs = [c[0][1] for c in cands]
    ids = [c[0][3] for c in cands]
    n = len(cands)
    # Smallest cost from i onward: a lower bound for any remaining pick. Costs
    # restart at the in-range/out-of-range boundary, hence a running minimum.
    suffix_min = costs[:] + [math.inf]
    for i in range(n - 2, -1, -1):
        suffix_min[i] = min(costs[i], suffix_min[i + 1])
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
            # Both parts of the bound only get worse as i grows, so the first
            # failure ends the loop.
            ub = (inr + min(r, max(0, in_range - i)), -(cost + r * suffix_min[i]))
            if best[0] is not None and ub <= best[0]:
                break
            nodes[0] += 1
            if nodes[0] > _NODE_BUDGET:
                return
            if not compatible(i):
                continue
            chosen.append(i)
            uses.update(d for d in ids[i] if d not in exempt)
            rec(i + 1, inr + (1 if i < in_range else 0), cost + costs[i])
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
    preference: str = PREF_BALANCED,
) -> list[Pod]:
    """Return up to ``top_n`` balanced pods, best first.

    ``decks_by_player`` maps each of 3-5 players to the decks that player may
    bring. Insertion order of the dict is kept in the result.

    The returned pods obey the two rules in the module docstring and form the
    best valid set: ``top_n`` pods if any valid set that large exists, with as
    many pods as possible within ``target_spread`` (``None`` means no target),
    and the smallest total cost. The result is sorted best first.

    ``preference`` sets the cost of an in-range pod (see ``_pod_cost``):
    ``"balanced"`` uses the balance score (spread + largest neighbour gap),
    ``"high"`` / ``"low"`` favour a higher / lower mean rating with the
    balance score as a lighter penalty. Out-of-range pods always cost their
    balance score, so they stay as even as possible.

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
    if preference not in PREFERENCES:
        raise PodBalancerError(
            "preference must be one of: " + ", ".join(PREFERENCES)
        )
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
        out = target_spread is not None and spread > target_spread
        balance = _balance(combo, spread)
        cost = balance if out else _pod_cost(combo, balance, preference)
        # In-range pods first (the limit is on the spread alone), each group
        # ordered by cost.
        key = (out, cost, stdev, tuple(d.deck_id for d in combo))
        return key, combo, stdev, spread

    def best_pods(limit: int):
        window = heapq.nsmallest(
            limit, (keyed(c) for c in itertools.product(*pools)),
            key=lambda item: item[0],
        )
        in_range = sum(1 for w in window if not w[0][0])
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
        # Candidates outside the window rank behind every candidate inside it.
        # If the window holds an out-of-range pod, every in-range pod is in the
        # window, so the in-range count is already optimal. Only the tie-break
        # on total cost is limited to the window. Widen when the rules left
        # too few pods.
        if len(chosen) >= top_n or limit >= total or limit >= _MAX_WINDOW:
            break
        limit = min(limit * 4, _MAX_WINDOW)

    chosen.sort(key=lambda item: item[0])
    return [
        Pod(tuple(zip(players, combo)), spread, stdev)
        for _, combo, stdev, spread in chosen
    ]
