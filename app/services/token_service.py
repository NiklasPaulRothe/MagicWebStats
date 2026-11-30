"""Which tokens do these cards make? (spec S1 deckbuilder-card-data, Requirement 5)

`get_tokens_for_cards` turns a set of card ids (the cards of a deck, or of all
decks in a folder) into a list of distinct tokens. Each token appears once,
identified by `cards.token_identity` (name, colors, power/toughness, ability
text), together with the source cards that make it and one representative
image. Printing and art never split a token into two entries.

Only portable ORM queries are used, so this runs on SQLite in tests and on
Postgres in the app.
"""
from __future__ import annotations

from datetime import date
from typing import Iterable, TypedDict

import sqlalchemy as sa
from sqlalchemy.orm import aliased, selectinload

from app import db
from app.models import Card, CardTokenLink


class TokenSource(TypedDict):
    card_id: str
    name: str


class TokenSummary(TypedDict):
    identity: str
    name: str
    type_line: str
    power: str | None
    toughness: str | None
    colors: str                  # canonical subset of "WUBRG", "" for colorless
    is_emblem: bool
    image_front: str | None
    image_back: str | None       # second face of a double-faced token
    representative_card_id: str
    sources: list[TokenSource]   # distinct by oracle, sorted by name


def _representative_key(token: Card) -> tuple:
    """Newest release first, then the lowest id."""
    released = token.released_at or date.min
    return (-released.toordinal() if hasattr(released, 'toordinal') else 0, token.id)


def get_tokens_for_cards(card_ids: Iterable[str], include_emblems: bool = False) -> list[TokenSummary]:
    """Distinct tokens (and optionally emblems) created by the given cards.

    Links without a resolved token are ignored. Sources are de-duplicated by
    oracle id, so two printings of the same card show once. The result is
    sorted by token name, then identity. An empty input gives an empty list.
    """
    ids = list(dict.fromkeys(cid for cid in card_ids if cid))
    if not ids:
        return []

    source = aliased(Card)
    token = aliased(Card)
    rows = db.session.execute(
        sa.select(source.id, source.oracle_id, source.name, token)
        .select_from(CardTokenLink)
        .join(source, source.id == CardTokenLink.source_card_id)
        .join(token, token.id == CardTokenLink.resolved_token_card_id)
        .where(CardTokenLink.source_card_id.in_(ids))
        # Faces and colors in bulk, so the query count does not grow with the
        # number of tokens (spec S4a, Requirement 19).
        .options(selectinload(token.faces), selectinload(token.colors))
    ).all()

    groups: dict[str, dict] = {}
    for source_id, source_oracle, source_name, tok in rows:
        is_emblem = tok.layout == 'emblem'
        if is_emblem and not include_emblems:
            continue
        identity = tok.token_identity or f'id:{tok.id}'
        group = groups.setdefault(identity, {'tokens': {}, 'sources': {}})
        group['tokens'][tok.id] = tok
        group['sources'].setdefault(source_oracle or source_id, (source_name, source_id))

    result: list[TokenSummary] = []
    for identity, group in groups.items():
        rep = min(group['tokens'].values(), key=_representative_key)
        faces = sorted(rep.faces, key=lambda f: f.face_index)
        colors = {c.color for c in rep.colors}
        result.append(TokenSummary(
            identity=identity,
            name=rep.name,
            type_line=rep.type_line,
            power=rep.power if rep.power is not None else (faces[0].power if faces else None),
            toughness=rep.toughness if rep.toughness is not None else (faces[0].toughness if faces else None),
            colors=''.join(c for c in 'WUBRG' if c in colors),
            is_emblem=rep.layout == 'emblem',
            image_front=faces[0].image_uri if faces else None,
            image_back=faces[1].image_uri if len(faces) > 1 else None,
            representative_card_id=rep.id,
            sources=sorted(
                (TokenSource(card_id=cid, name=name) for name, cid in group['sources'].values()),
                key=lambda s: (s['name'].casefold(), s['card_id'])),
        ))
    result.sort(key=lambda t: (t['name'].casefold(), t['identity']))
    return result
