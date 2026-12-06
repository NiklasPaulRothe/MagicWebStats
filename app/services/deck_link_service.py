"""The link between a decklist (deckbuilder, class ``Deck``, table ``decklists``) and its statistics deck (class
``StatsDeck``, table ``decks``).

Decoupling plan, docs/deckbuilder-stats-decoupling.md 11 and 12: every place where the deckbuilder reads statistics
data (games, wins, Elo, the played version, cEDH) or changes it (a new version, the tag copy, a rename) goes through
this module. A statistics deck links at most one decklist (``decks.decklist_id``, unique), and a decklist may have no
statistics deck at all.

Step 3a (12.8): the split without new behaviour. A deck made in the deckbuilder still gets its linked statistics
deck (``create_stats_deck``), and the list's name, picture, source link and archive flag still reach it
(``_sync_linked``). Step 3b replaces those parts by the questions the owner asked for.

No function here commits.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa
import sqlalchemy.orm as so

from app import db
from app.models import Deck, DeckTag, Game, Participant, StatsDeck, StatsDeckTag, StatsDeckVersion

ELO_MIN_GAMES = 5         # a deck is rated once it has this many counted games

# Fields of the decklist that its statistics deck follows (owner, round 7: name and picture; in 3a also the source
# link and the archive flag, as before the split).
SYNC_FIELDS = ('name', 'image_uri', 'decklist', 'decksite', 'archidekt_id', 'active')
# Followed only while the statistics deck has no games (3a, as before the split: with games the commander lock holds).
IDENTITY_FIELDS = ('commander', 'partner', 'color_identity')


# --- which deck is linked -------------------------------------------------------------------------

def stats_deck_of(decklist: Optional[Deck]) -> Optional[StatsDeck]:
    """The statistics deck linked to a decklist, or None."""
    if decklist is None or decklist.id is None:
        return None
    with db.session.no_autoflush:
        return db.session.scalar(sa.select(StatsDeck).where(StatsDeck.decklist_id == decklist.id))


def stats_deck_ids_of(decklist_ids: Iterable[int]) -> dict[int, int]:
    """``{decklist id: linked statistics deck id}`` for the decklists that have a link."""
    ids = list(decklist_ids)
    if not ids:
        return {}
    return dict(db.session.execute(
        sa.select(StatsDeck.decklist_id, StatsDeck.id).where(StatsDeck.decklist_id.in_(ids))).all())


def decklist_of(stats_deck: Optional[StatsDeck]) -> Optional[Deck]:
    """The decklist linked to a statistics deck, or None."""
    if stats_deck is None or stats_deck.decklist_id is None:
        return None
    return db.session.get(Deck, stats_deck.decklist_id)


def decklist_id_of(stats_deck_id: int) -> Optional[int]:
    return db.session.scalar(sa.select(StatsDeck.decklist_id).where(StatsDeck.id == stats_deck_id))


def stats_name_taken(player_id: int, name: str, decklist_id: Optional[int] = None) -> bool:
    """Whether another statistics deck of the player (not the one linked to ``decklist_id``) has this name."""
    query = sa.select(StatsDeck.id).where(StatsDeck.player_id == player_id, StatsDeck.name == name)
    if decklist_id is not None:
        query = query.where(sa.or_(StatsDeck.decklist_id.is_(None), StatsDeck.decklist_id != decklist_id))
    with db.session.no_autoflush:
        return db.session.scalar(query.limit(1)) is not None


# --- creating and linking -------------------------------------------------------------------------

def create_stats_deck(decklist: Deck) -> Optional[StatsDeck]:
    """A statistics deck for a decklist that has none, linked to it (QOL action, and step 3a for every new deck).

    It takes the decklist's id when that id is free (always in PostgreSQL, where both share the ``decks``
    sequence), its name, commander, partner, colour identity, picture, source link, version numbers and dates, and a
    copy of its tags. An unlinked statistics deck of the same owner with the same name and commander is linked
    instead of making a second one (a restored backup finds its old games again). Returns None when another
    statistics deck already uses the name. Does not commit.
    """
    existing = stats_deck_of(decklist)
    if existing is not None:
        return existing
    with db.session.no_autoflush:
        twin = db.session.scalar(sa.select(StatsDeck).where(
            StatsDeck.player_id == decklist.player_id, StatsDeck.name == decklist.name))
    if twin is not None:
        if twin.decklist_id is None and twin.commander == decklist.commander:
            twin.decklist_id = decklist.id
            db.session.flush()
            copy_tags(decklist.id)
            return twin
        return None
    free = db.session.get(StatsDeck, decklist.id) is None
    stats = StatsDeck(
        id=decklist.id if free else None, name=decklist.name, commander=decklist.commander,
        partner=decklist.partner, color_identity=decklist.color_identity, player_id=decklist.player_id,
        image_uri=decklist.image_uri, decklist=decklist.decklist, decksite=decklist.decksite,
        archidekt_id=decklist.archidekt_id, active=decklist.active if decklist.active is not None else True,
        version=decklist.version or 0, patch=decklist.patch or 0, change=decklist.change or 0,
        last_rework=decklist.last_rework or sa.func.current_date(),
        last_patch=decklist.last_patch or sa.func.current_date(),
        last_change=decklist.last_change or sa.func.current_date(),
        decklist_id=decklist.id)
    db.session.add(stats)
    db.session.flush()
    copy_tags(decklist.id)
    return stats


def copy_tags(decklist_id: int) -> None:
    """Replace the linked statistics deck's tags with the decklist's (plan 11.3). Nothing happens without a link.

    Every flush that changes a decklist's tags does this by itself (``_copy_changed_tags``); call it after writes
    that bypass the session (bulk ``DELETE``)."""
    db.session.flush()
    _copy_tags_sql(db.session.connection(), [decklist_id])
    for row in db.session.identity_map.values():
        if isinstance(row, StatsDeckTag):
            db.session.expire(row)


def _copy_tags_sql(connection, decklist_ids) -> None:
    """The tag copy in plain SQL (usable inside a flush): the linked statistics decks' tags become the lists'."""
    stats, tags, copies = StatsDeck.__table__, DeckTag.__table__, StatsDeckTag.__table__
    for decklist_id in set(decklist_ids):
        stats_id = connection.execute(sa.select(stats.c.id).where(stats.c.decklist_id == decklist_id)).scalar()
        if stats_id is None:
            continue
        wanted = dict(connection.execute(
            sa.select(tags.c.tag, tags.c.source).where(tags.c.deck_id == decklist_id)).all())
        have = dict(connection.execute(
            sa.select(copies.c.tag, copies.c.source).where(copies.c.deck_id == stats_id)).all())
        gone = [t for t in have if t not in wanted or have[t] != wanted[t]]
        if gone:
            connection.execute(copies.delete().where(copies.c.deck_id == stats_id, copies.c.tag.in_(gone)))
        new = [{'deck_id': stats_id, 'tag': t, 'source': s} for t, s in wanted.items()
               if t not in have or have[t] != s]
        if new:
            connection.execute(copies.insert(), new)


@sa.event.listens_for(so.Session, 'after_flush')
def _copy_changed_tags(session, flush_context):
    """A flush that added, changed or deleted decklist tags copies them to the linked statistics deck (11.3)."""
    ids = {obj.deck_id for obj in list(session.new) + list(session.dirty) + list(session.deleted)
           if isinstance(obj, DeckTag) and obj.deck_id is not None}
    if ids:
        _copy_tags_sql(session.connection(), ids)


def delete_unplayed_stats_deck(decklist: Deck) -> None:
    """Before a decklist without games is deleted: its linked statistics deck goes too (3a, as before the split)."""
    stats = stats_deck_of(decklist)
    if stats is None or game_count(decklist.id) > 0:
        return
    from app.models import Achievement
    for model in (StatsDeckTag, StatsDeckVersion, Achievement):
        db.session.execute(sa.delete(model).where(model.deck_id == stats.id))
    db.session.delete(stats)
    db.session.flush()


# --- the decklist's fields reach its statistics deck ----------------------------------------------

def _changed(obj, field) -> bool:
    attr = sa.inspect(obj).attrs.get(field)
    return attr is not None and attr.history.has_changes()


@sa.event.listens_for(so.Session, 'before_flush')
def _sync_linked(session, flush_context, instances):
    """A changed name, picture, source link or archive flag of a decklist goes to its statistics deck; so does a
    changed commander, partner or colour identity while that deck has no games (step 3a, 12.8)."""
    dirty = [obj for obj in session.dirty if isinstance(obj, Deck) and obj.id is not None]
    if not dirty:
        return
    with session.no_autoflush:
        for decklist in dirty:
            fields = [f for f in SYNC_FIELDS if _changed(decklist, f)]
            identity = [f for f in IDENTITY_FIELDS if _changed(decklist, f)]
            if not fields and not identity:
                continue
            stats = session.scalar(sa.select(StatsDeck).where(StatsDeck.decklist_id == decklist.id))
            if stats is None:
                continue
            if identity and session.scalar(sa.select(sa.func.count()).select_from(Participant)
                                           .where(Participant.deck_id == stats.id)):
                identity = []
            for field in fields + identity:
                setattr(stats, field, getattr(decklist, field))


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
    return stats_games_and_wins(stats_deck_of(decklist))


def stats_games_and_wins(stats: Optional[StatsDeck]) -> tuple[int, int]:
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


def elos_of(decklist_ids: Iterable[int]) -> dict[int, Optional[int]]:
    """``{decklist id: shown rating}`` in one query (My Decks)."""
    ids = list(decklist_ids)
    if not ids:
        return {}
    rows = db.session.scalars(sa.select(StatsDeck).where(StatsDeck.decklist_id.in_(ids))).all()
    return {s.decklist_id: rated_elo(s) for s in rows}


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


def bump_stats_deck(stats: StatsDeck, kind: str, comment: Optional[str]) -> str:
    """Raise a statistics deck's version by ``kind`` with a history row (no card list). Does not commit."""
    from app.services.deck_history import current_user_id
    v, p, c = stats.version or 0, stats.patch or 0, stats.change or 0
    new = {'change': (v, p, c + 1), 'patch': (v, p + 1, 0), 'rework': (v + 1, 0, 0)}[kind]
    db.session.add(StatsDeckVersion(
        deck_id=stats.id, change_type=kind, previous_version=v, previous_patch=p, previous_change=c,
        new_version=new[0], new_patch=new[1], new_change=new[2], comment=comment, user_id=current_user_id()))
    stats.version, stats.patch, stats.change = new
    date_field = {'change': 'last_change', 'patch': 'last_patch', 'rework': 'last_rework'}[kind]
    setattr(stats, date_field, sa.func.current_date())
    return f'{new[0]}.{new[1]}.{new[2]}'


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
    label = bump(decklist, comment)
    if stats is not None:
        bump_stats_deck(stats, kind, comment)
        played_after_new_version(stats, played_before, keep=keep_played)
    return label, played_before


def game_row_link(stats_deck_id: int) -> tuple[Optional[int], Optional[str]]:
    """``(decklist id, decklist version)`` a new game row of this statistics deck records (plan 11.4 rule 4)."""
    from app.services.deck_version_service import current_label
    decklist_id = decklist_id_of(stats_deck_id)
    if decklist_id is None:
        return None, None
    decklist = db.session.get(Deck, decklist_id)
    return decklist_id, current_label(decklist) if decklist is not None else None
