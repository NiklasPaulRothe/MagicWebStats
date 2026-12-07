"""Card name suggestions for the "add a card" box, forgiving about typos.

The distinct card names (about 35,000) are kept in memory with a trigram index; it is built on first use and
again when the number of names in the database changes or after ``TTL_SECONDS``. Matching, best first:

Within each step the more popular card (lower EDHREC rank) comes first.

1. the name starts with what was typed,
2. a word of the name starts with it,
3. the name contains it,
4. fuzzy: names that share trigrams with it, ranked by similarity (so "lightnig blot" finds Lightning Bolt).

Accents, case and punctuation are ignored. Read only; Postgres needs no extension for this.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

import sqlalchemy as sa

from app import db
from app.models import Card

TTL_SECONDS = 6 * 3600
CHECK_SECONDS = 300
QUERY_MAX = 100
LIMIT_MAX = 20
FUZZY_CANDIDATES = 300
FUZZY_MIN_RATIO = 0.6
# Layouts that are not cards one puts into a deck.
SKIPPED_LAYOUTS = ('token', 'double_faced_token', 'emblem', 'art_series')

_lock = threading.Lock()
_cache: dict = {'built': 0.0, 'size': -1, 'names': [], 'norm': [], 'front': [], 'ranks': [], 'grams': {}}
UNRANKED = 10 ** 9


def normalize(text: str) -> str:
    """Lower case, no accents, letters/digits/spaces only, single spaces."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = text.replace("'", '').replace('’', '')
    return re.sub(r'[^a-z0-9]+', ' ', text).strip()


def trigrams(text: str) -> set[str]:
    padded = f'  {text} '
    return {padded[i:i + 3] for i in range(len(padded) - 2)}


def _name_count() -> int:
    return db.session.scalar(sa.select(sa.func.count(sa.distinct(Card.name)))
                             .where(Card.layout.notin_(SKIPPED_LAYOUTS))) or 0


def _same_faces(name: str) -> bool:
    """A reversible printing named "Sol Ring // Sol Ring" (both faces the same card)."""
    parts = [p.strip() for p in name.split('//')]
    return len(parts) == 2 and parts[0] == parts[1]


def _build() -> None:
    rows = db.session.execute(
        sa.select(Card.name, sa.func.min(Card.edhrec_rank))
        .where(Card.layout.notin_(SKIPPED_LAYOUTS)).group_by(Card.name)).all()
    rank_of = {name: rank for name, rank in rows if name}
    # "Sol Ring // Sol Ring" is the reversible printing of Sol Ring: only the plain name is offered.
    for name in [n for n in rank_of if _same_faces(n)]:
        plain = name.split('//')[0].strip()
        if plain in rank_of:
            if rank_of[name] is not None and (rank_of[plain] is None or rank_of[name] < rank_of[plain]):
                rank_of[plain] = rank_of[name]
            del rank_of[name]
    names = sorted(rank_of, key=str.lower)
    # Popular cards (low EDHREC rank) first when the match is equally good; unranked cards last.
    ranks = [rank_of[n] if rank_of[n] is not None else UNRANKED for n in names]
    norm = [normalize(n) for n in names]
    front = [normalize(n.split('//')[0]) for n in names]
    grams: dict[str, list[int]] = {}
    for i, text in enumerate(norm):
        for g in trigrams(text):
            grams.setdefault(g, []).append(i)
    _cache.update(built=time.time(), checked=time.time(), size=len(rows), names=names, norm=norm, front=front,
                  ranks=ranks, grams=grams)


def reset_cache() -> None:
    """Forget the index (tests, or after a card import)."""
    with _lock:
        _cache.update(built=0.0, size=-1, names=[], norm=[], front=[], ranks=[], grams={})


def _index() -> dict:
    with _lock:
        now = time.time()
        if now - _cache['built'] > TTL_SECONDS or _cache['size'] < 0:
            _build()
        elif now - _cache.get('checked', 0.0) > CHECK_SECONDS:
            # New cards (nightly fetch): look at the number of names now and then, not on every key press.
            _cache['checked'] = now
            if _cache['size'] != _name_count():
                _build()
        return _cache


def suggest(query: str, limit: int = 10) -> list[str]:
    """Up to ``limit`` card names for what was typed (at least 2 letters), best first."""
    q = normalize((query or '')[:QUERY_MAX])
    limit = max(1, min(int(limit), LIMIT_MAX))
    if len(q) < 2:
        return []
    idx = _index()
    names, norm, front, ranks = idx['names'], idx['norm'], idx['front'], idx['ranks']

    tiers: list[list[int]] = [[], [], []]
    word_start = ' ' + q
    for i, text in enumerate(norm):
        if text.startswith(q) or front[i].startswith(q):
            tiers[0].append(i)
        elif (' ' + text).find(word_start) != -1:
            tiers[1].append(i)
        elif q in text:
            tiers[2].append(i)
    out: list[int] = []
    for tier in tiers:
        tier.sort(key=lambda i: (ranks[i], len(norm[i]), norm[i]))
        out.extend(tier[:limit - len(out)])
        if len(out) >= limit:
            return [names[i] for i in out]

    # Fuzzy: names that share the most trigrams, then the closest by similarity.
    counts: Counter = Counter()
    for g in trigrams(q):
        for i in idx['grams'].get(g, ()):
            counts[i] += 1
    taken = set(out)
    scored = []
    for i, _shared in counts.most_common(FUZZY_CANDIDATES):
        if i in taken:
            continue
        text = norm[i]
        ratio = max(SequenceMatcher(None, q, text).ratio(),
                    SequenceMatcher(None, q, front[i]).ratio(),
                    SequenceMatcher(None, q, text[:len(q) + 2]).ratio())
        if ratio >= FUZZY_MIN_RATIO:
            # About equally close (within 0.05): the more popular card first.
            scored.append((-round(ratio * 20), ranks[i], len(text), text, i))
    scored.sort()
    out.extend(i for *_rest, i in scored[:limit - len(out)])
    return [names[i] for i in out]
