"""Data for the My Decks page (spec S4b, Requirements 13, 16, 17, 19.2).

`load_my_decks` returns every active deck of a player with what the list needs
for sorting and filtering in the browser (folder path, tags with source,
pinned, last update, color identity, games, Elo, price), plus all folders with
their direct deck counts. The number of queries is fixed: it does not grow with
the number of decks or folders.

`folder_summary` covers one folder (or the root) with or without sub-folders
and archived decks: deck count, total price and the tokens needed.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from app import db
from app.formatting import format_date
from app.models import (Color, ColorComponent, ColorIdentity, Deck, DeckBoard, DeckComponent, DeckFolder,
                        DeckTag, Participant, Card, TAG_SOURCE_USER)

WUBRG = 'WUBRG'
ELO_MIN_GAMES = 5


def _art_crop(image_uri: Optional[str]) -> Optional[str]:
    if not image_uri:
        return None
    for size in ('/large/', '/normal/', '/small/', '/png/', '/border_crop/'):
        if size in image_uri:
            return image_uri.replace(size, '/art_crop/', 1)
    return image_uri


def _price_expr():
    """Display_Price × count of one deck line, NULL when the finish has no price.

    Same rule as deck_view_service.display_price: Normal -> price_eur, Foil ->
    price_eur_foil, Etched -> price_eur_etched, anything else -> no price.
    """
    finish = sa.func.lower(sa.func.coalesce(DeckComponent.physical_finish, 'normal'))
    each = sa.case(
        (finish == 'normal', Card.price_eur),
        (finish == 'foil', Card.price_eur_foil),
        (finish == 'etched', Card.price_eur_etched),
        else_=None,
    )
    return each * sa.func.coalesce(DeckComponent.count, 1)


def deck_prices(deck_ids: Iterable[int]) -> dict[int, dict]:
    """{deck_id: {'total': float, 'missing': int}} for lines on boards that count toward price."""
    ids = list(deck_ids)
    if not ids:
        return {}
    line = _price_expr()
    rows = db.session.execute(
        sa.select(DeckComponent.deck_id,
                  sa.func.sum(line),
                  sa.func.sum(sa.case((line.is_(None), 1), else_=0)))
        .select_from(DeckComponent)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .outerjoin(Card, Card.id == DeckComponent.card_id)
        .where(DeckComponent.deck_id.in_(ids), DeckBoard.counts_price.is_(True))
        .group_by(DeckComponent.deck_id)
    ).all()
    return {d: {'total': round(float(total), 2) if total is not None else 0.0, 'missing': int(missing or 0)}
            for d, total, missing in rows}


def _color_lookup() -> dict[str, dict]:
    """{identity name: {'imgs': [...], 'count': n, 'letters': 'WU'}} from two queries."""
    colors = {c.name: c for c in db.session.scalars(sa.select(Color)).all()}
    comps: dict[str, list[Color]] = {}
    for comp in db.session.scalars(sa.select(ColorComponent)).all():
        color = colors.get(comp.color)
        if color is not None:
            comps.setdefault(comp.color_identity, []).append(color)
    colorless = colors.get('Colorless')
    out = {}
    for name, cols in comps.items():
        cols.sort(key=lambda c: WUBRG.find(c.abbreviation) if c.abbreviation in WUBRG else 9)
        imgs = [c.img for c in cols if c.img]
        letters = ''.join(c.abbreviation for c in cols if c.abbreviation in WUBRG)
        out[name] = {'imgs': imgs or ([colorless.img] if colorless and colorless.img else []),
                     'count': len(letters), 'letters': letters}
    out['\x00colorless'] = {'imgs': [colorless.img] if colorless and colorless.img else [],
                            'count': 0, 'letters': ''}
    return out


def _paths(folders: list[DeckFolder]) -> dict[int, list[dict]]:
    """{folder id: [{id, name}, ...] from the root down to the folder}."""
    by_id = {f.id: f for f in folders}
    out: dict[int, list[dict]] = {}
    for f in folders:
        path, node, seen = [], f, set()
        while node is not None and node.id not in seen:
            seen.add(node.id)
            path.append({'id': node.id, 'name': node.name})
            node = by_id.get(node.parent_id) if node.parent_id else None
        out[f.id] = list(reversed(path))
    return out


def load_my_decks(player_id: int) -> dict:
    """Everything My Decks needs for one player, in a fixed number of queries."""
    folders = db.session.scalars(
        sa.select(DeckFolder).where(DeckFolder.player_id == player_id).order_by(DeckFolder.name)
    ).all()
    decks = db.session.scalars(
        sa.select(Deck).where(Deck.player_id == player_id, Deck.active.is_(True)).order_by(Deck.name)
    ).all()
    ids = [d.id for d in decks]

    tags: dict[int, list[dict]] = {}
    games: dict[int, int] = {}
    if ids:
        for deck_id, tag, source in db.session.execute(
                sa.select(DeckTag.deck_id, DeckTag.tag, DeckTag.source)
                .where(DeckTag.deck_id.in_(ids)).order_by(DeckTag.tag)):
            tags.setdefault(deck_id, []).append({'tag': tag, 'user': source == TAG_SOURCE_USER})
        games = dict(db.session.execute(
            sa.select(Participant.deck_id, sa.func.count())
            .where(Participant.deck_id.in_(ids)).group_by(Participant.deck_id)).all())
    prices = deck_prices(ids)
    colors = _color_lookup()
    paths = _paths(folders)

    deck_rows = []
    for d in decks:
        c = colors.get(d.color_identity) or colors['\x00colorless']
        price = prices.get(d.id, {'total': 0.0, 'missing': 0})
        rated = d.elo_rating is not None and (d.elo_games or 0) >= ELO_MIN_GAMES
        deck_rows.append({
            'id': d.id,
            'name': d.name,
            'commander': d.commander,
            'image': _art_crop(d.image_uri),
            'color_identity': d.color_identity,
            'color_imgs': c['imgs'],
            'color_count': c['count'],
            'folder_id': d.folder_id,
            'folder_path': [p['name'] for p in paths.get(d.folder_id, [])] if d.folder_id else [],
            'tags': tags.get(d.id, []),
            'pinned': bool(d.pinned),
            'private': d.visibility != 'site',
            'version': f'{d.version}.{d.patch}.{d.change}',
            'linked': bool(d.decksite and d.archidekt_id),
            'updated': d.updated_at.isoformat() if d.updated_at else None,
            'updated_label': format_date(d.updated_at) if d.updated_at else None,
            'games': int(games.get(d.id, 0)),
            'elo': round(d.elo_rating) if rated else None,
            'price': price['total'],
            'price_missing': price['missing'],
        })

    direct_counts: dict[int, int] = {}
    for d in decks:
        if d.folder_id:
            direct_counts[d.folder_id] = direct_counts.get(d.folder_id, 0) + 1
    folder_rows = [{'id': f.id, 'name': f.name, 'parent_id': f.parent_id, 'shared': bool(f.shared),
                    'deck_count': direct_counts.get(f.id, 0), 'path': paths[f.id]} for f in folders]

    identities = sorted({d.color_identity for d in decks if d.color_identity},
                        key=lambda n: ((colors.get(n) or colors['\x00colorless'])['count'], n))
    all_tags = sorted({t['tag'] for ts in tags.values() for t in ts}, key=str.casefold)
    return {'decks': deck_rows, 'folders': folder_rows, 'identities': identities, 'tags': all_tags}


def subtree_ids(folders: list[dict], root_id: Optional[int]) -> set:
    """Ids of ``root_id`` and every folder below it (root_id None = all folders)."""
    if root_id is None:
        return {f['id'] for f in folders}
    children: dict = {}
    for f in folders:
        children.setdefault(f['parent_id'], []).append(f['id'])
    out, stack = set(), [root_id]
    while stack:
        fid = stack.pop()
        if fid in out:
            continue
        out.add(fid)
        stack.extend(children.get(fid, []))
    return out


def folder_summary(player_id: int, folder_id: Optional[int], include_sub: bool = True,
                   include_archived: bool = False) -> dict:
    """Deck count, total price and tokens for a folder (None = root, all decks).

    Sub-folders are included by default; archived decks are left out by default.
    At the root with include_sub False, only decks outside any folder count.
    """
    from app.services.token_service import get_tokens_for_cards

    folders = [{'id': f.id, 'parent_id': f.parent_id} for f in db.session.scalars(
        sa.select(DeckFolder).where(DeckFolder.player_id == player_id)).all()]
    cond = [Deck.player_id == player_id]
    if not include_archived:
        cond.append(Deck.active.is_(True))
    if include_sub:
        if folder_id is not None:
            cond.append(Deck.folder_id.in_(subtree_ids(folders, folder_id)))
    else:
        cond.append(Deck.folder_id.is_(None) if folder_id is None else Deck.folder_id == folder_id)
    decks = db.session.execute(sa.select(Deck.id, Deck.name).where(*cond).order_by(Deck.name)).all()
    ids = [d.id for d in decks]
    names = {d.id: d.name for d in decks}

    prices = deck_prices(ids)
    tokens = []
    if ids:
        line_rows = db.session.execute(
            sa.select(DeckComponent.deck_id, DeckComponent.card_id)
            .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
            .where(DeckComponent.deck_id.in_(ids), DeckBoard.counts_deck.is_(True),
                   DeckComponent.card_id.is_not(None))).all()
        decks_by_card: dict[str, set] = {}
        for deck_id, card_id in line_rows:
            decks_by_card.setdefault(card_id, set()).add(deck_id)
        # get_tokens_for_cards keeps one source printing per oracle id, so the
        # decks that need a token are found by oracle: every printing of a
        # source card counts.
        oracle_of = dict(db.session.execute(
            sa.select(Card.id, Card.oracle_id).where(Card.id.in_(list(decks_by_card)))).all())
        decks_by_oracle: dict[str, set] = {}
        for cid, deck_set in decks_by_card.items():
            decks_by_oracle.setdefault(oracle_of.get(cid) or cid, set()).update(deck_set)
        for tok in get_tokens_for_cards(decks_by_card.keys(), include_emblems=True):
            deck_ids = set()
            for src in tok['sources']:
                deck_ids |= decks_by_oracle.get(oracle_of.get(src['card_id']) or src['card_id'], set())
            tokens.append({**tok, 'decks': sorted((names[i] for i in deck_ids), key=str.casefold)})

    total = round(sum(p['total'] for p in prices.values()), 2)
    missing = sum(p['missing'] for p in prices.values())
    return {
        'deck_count': len(ids),
        'price': total,
        'price_missing': missing,
        'tokens': [t for t in tokens if not t['is_emblem']],
        'emblems': [t for t in tokens if t['is_emblem']],
    }
