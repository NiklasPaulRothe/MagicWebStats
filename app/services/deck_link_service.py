"""The link between a decklist (deckbuilder, class ``Deck``, table ``decklists``) and its statistics deck (class
``StatsDeck``, table ``decks``).

Decoupling plan, docs/deckbuilder-stats-decoupling.md 11 and 12: every place where the deckbuilder reads statistics
data (games, wins, Elo, the played version, cEDH) or changes it (a new version, the tag copy, a rename) goes through
this module. A statistics deck links at most one decklist (``decks.decklist_id``, unique), and a decklist may have no
statistics deck at all.

Step 3b (12.8, 12.9): the page asks whether a new list gets a statistics deck, and whether deleting or archiving a
list archives its statistics deck too. The list's name, picture and source link reach its statistics deck
(``_sync_linked``); a new commander breaks the link and spawns a new statistics deck (``commander_changed``).

No function here commits.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa
import sqlalchemy.orm as so

from app import db
from app.models import Deck, DeckTag, Game, Participant, StatsDeck, StatsDeckTag, StatsDeckVersion

ELO_MIN_GAMES = 5         # a deck is rated once it has this many counted games

# Fields of the decklist that its statistics deck follows (owner, round 7): name and picture, and the source link
# ("the list that was played"; without a source it is the list on this site, 12.5).
SYNC_FIELDS = ('name', 'image_uri')
SOURCE_FIELDS = ('decklist', 'decksite', 'archidekt_id')


def site_link(decklist_id: int) -> str:
    """The address of a decklist on this site: the statistics deck's link when the list has no other source."""
    return f'/decks/overview/{decklist_id}'


def notify(message: str) -> None:
    """Tell the user on the next page (a flash message); nothing outside a request (scripts, tests)."""
    from flask import flash, has_request_context
    if has_request_context():
        flash(message)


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

def stats_name_clash(decklist: Deck) -> Optional[StatsDeck]:
    """The unlinked statistics deck of the owner that has the list's name (it blocks a new statistics deck), or None."""
    with db.session.no_autoflush:
        return db.session.scalar(sa.select(StatsDeck).where(
            StatsDeck.player_id == decklist.player_id, StatsDeck.name == decklist.name,
            StatsDeck.decklist_id.is_(None)))


def make_name_free(stats: StatsDeck, archive: bool) -> None:
    """Rename an unlinked statistics deck to "Name (Commander)" (a free variant) so a new one may take its name, and
    archive it when asked. Its games stay; past games show the new name. Does not commit."""
    label = stats.commander + (f' + {stats.partner}' if stats.partner else '')
    stats.name = _free_stats_name(stats.player_id, f'{stats.name} ({label})')
    if archive:
        stats.active = False
    db.session.flush()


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
        image_uri=decklist.image_uri, decklist=decklist.decklist or site_link(decklist.id),
        decksite=decklist.decksite, archidekt_id=decklist.archidekt_id,
        active=decklist.active if decklist.active is not None else True,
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


# --- the decklist's fields reach its statistics deck ----------------------------------------------

def _changed(obj, field) -> bool:
    attr = sa.inspect(obj).attrs.get(field)
    return attr is not None and attr.history.has_changes()


@sa.event.listens_for(so.Session, 'before_flush')
def _sync_linked(session, flush_context, instances):
    """A changed name or picture of a decklist goes to its statistics deck, and so does a changed source link. A
    list without a source (detached) gives its statistics deck the address of the list on this site (12.5). The
    commander never goes over: a new commander breaks the link (``commander_changed``)."""
    dirty = [obj for obj in session.dirty if isinstance(obj, Deck) and obj.id is not None]
    if not dirty:
        return
    with session.no_autoflush:
        for decklist in dirty:
            fields = [f for f in SYNC_FIELDS if _changed(decklist, f)]
            source = any(_changed(decklist, f) for f in SOURCE_FIELDS)
            if not fields and not source:
                continue
            stats = session.scalar(sa.select(StatsDeck).where(StatsDeck.decklist_id == decklist.id))
            if stats is None:
                continue
            for field in fields:
                setattr(stats, field, getattr(decklist, field))
            if source:
                _copy_source(decklist, stats)


def _copy_source(decklist: Deck, stats: StatsDeck) -> None:
    if decklist.decklist or decklist.archidekt_id:
        stats.decklist, stats.decksite, stats.archidekt_id = (
            decklist.decklist, decklist.decksite, decklist.archidekt_id)
    else:
        stats.decklist, stats.decksite, stats.archidekt_id = site_link(decklist.id), None, None


# --- the deckbuilder's actions that reach the statistics deck (12.8, 12.9) -------------------------

def _free_stats_name(player_id: int, base: str) -> str:
    """``base``, else ``base 2``, ``base 3`` ... until no statistics deck of the player has it."""
    candidate, number = base, 1
    while db.session.scalar(sa.select(StatsDeck.id).where(
            StatsDeck.player_id == player_id, StatsDeck.name == candidate)) is not None:
        number += 1
        candidate = f'{base} {number}'
    return candidate


def commander_changed(decklist: Deck, automatic: bool = False) -> Optional[StatsDeck]:
    """The decklist's commander changed (it follows the Commander board). Returns its statistics deck afterwards
    (None when the link broke).

    The statistics deck is never changed to another commander with games (owner, round 7). With games, or when
    ``automatic`` (a reload from the source site, which nobody watches), the link only breaks; the user decides what
    happens next (link another statistics deck with this commander, create a new one, archive the old one). A
    statistics deck without games, changed by the user, simply takes the new commander. Does not commit.
    """
    from app.i18n import _
    stats = stats_deck_of(decklist)
    if stats is None:
        return None
    if (stats.commander, stats.partner) == (decklist.commander, decklist.partner):
        return stats
    games = game_count(decklist.id)
    if not games and not automatic:
        stats.commander, stats.partner, stats.color_identity = (
            decklist.commander, decklist.partner, decklist.color_identity)
        return stats
    # The link breaks and nothing else happens: the old statistics deck keeps its name, its games and its active
    # state, and no new one is made. The owner decides on the list's Settings tab (link a statistics deck with
    # this commander, or create a new one, and what happens to the old one).
    stats.decklist_id = None
    if stats.decklist == site_link(decklist.id):
        stats.decklist = None
    db.session.flush()
    notify(_('The commander changed, so this list is no longer linked to its statistics deck "%(name)s" (%(games)s '
             'games). Open the list\'s Settings to link another statistics deck or create a new one.',
             name=stats.name, games=games))
    return None


def release_stats_deck(decklist: Deck, action: str) -> None:
    """Before a decklist is deleted: unlink its statistics deck and keep it, archive it, or (``'delete'``, only
    without games) delete it. The games always stay. Does not commit."""
    stats = stats_deck_of(decklist)
    if stats is None:
        return
    stats.decklist_id = None
    if stats.decklist == site_link(decklist.id):
        stats.decklist = None                              # the list on this site is gone
    if action == 'archive':
        stats.active = False
    elif action == 'delete' and not db.session.scalar(
            sa.select(sa.func.count()).select_from(Participant).where(Participant.deck_id == stats.id)):
        from app.models import Achievement
        db.session.flush()
        for model in (StatsDeckTag, StatsDeckVersion, Achievement):
            db.session.execute(sa.delete(model).where(model.deck_id == stats.id))
        db.session.delete(stats)
    db.session.flush()


def _same_commander(decklist: Deck, stats: StatsDeck) -> bool:
    return (decklist.commander, decklist.partner or None) == (stats.commander, stats.partner or None)


def stats_link_candidates(decklist: Deck) -> list[StatsDeck]:
    """The owner's statistics decks without a list that the decklist may link to: same commander (and partner)."""
    rows = db.session.scalars(sa.select(StatsDeck).where(
        StatsDeck.player_id == decklist.player_id, StatsDeck.decklist_id.is_(None),
        StatsDeck.commander == decklist.commander).order_by(StatsDeck.name)).all()
    return [s for s in rows if _same_commander(decklist, s)]


def decklist_link_candidates(stats: StatsDeck) -> list[Deck]:
    """The owner's decklists without a statistics deck that the statistics deck may link to: same commander."""
    linked = sa.select(StatsDeck.decklist_id).where(StatsDeck.decklist_id.is_not(None))
    rows = db.session.scalars(sa.select(Deck).where(
        Deck.player_id == stats.player_id, Deck.id.not_in(linked),
        Deck.commander == stats.commander).order_by(Deck.name)).all()
    return [d for d in rows if _same_commander(d, stats)]


def unlink(decklist: Deck) -> Optional[StatsDeck]:
    """Remove the link of a decklist. The statistics deck keeps its games, name and tags; a link to the list on this
    site is cleared. Returns the statistics deck that was linked, or None. Does not commit."""
    stats = stats_deck_of(decklist)
    if stats is None:
        return None
    stats.decklist_id = None
    if stats.decklist == site_link(decklist.id):
        stats.decklist = None
    db.session.flush()
    return stats


def link(decklist: Deck, stats: StatsDeck) -> Optional[StatsDeck]:
    """Link a decklist to a statistics deck without a list (decoupling plan 11.2: the link may move over time).

    Both belong to the same owner and have the same commander and partner (round 7). A statistics deck linked to the
    list before is unlinked and keeps its games; it gets a free name ("Name 2") because the newly linked one takes the
    list's name. The newly linked one takes the list's picture, source link and tags. Returns the statistics deck
    unlinked by this, or None. Does not commit.
    """
    from app.i18n import _
    from app.services.deck_edit_service import DeckEditError
    if stats.player_id != decklist.player_id:
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    if stats.decklist_id is not None and stats.decklist_id != decklist.id:
        raise DeckEditError(_('This statistics deck already has a decklist.'))
    if not _same_commander(decklist, stats):
        raise DeckEditError(_('A decklist can only be linked to a statistics deck with the same commander.'))
    old = stats_deck_of(decklist)
    if old is not None and old.id == stats.id:
        return None
    if old is not None:
        unlink(decklist)
        if old.name == decklist.name:
            old.name = _free_stats_name(old.player_id, decklist.name)
        db.session.flush()
    if stats.name != decklist.name:
        clash = db.session.scalar(sa.select(StatsDeck.id).where(
            StatsDeck.player_id == stats.player_id, StatsDeck.name == decklist.name, StatsDeck.id != stats.id))
        if clash is None:
            stats.name = decklist.name
    stats.decklist_id = decklist.id
    stats.active = bool(decklist.active)        # an archived statistics deck comes back with its active list
    stats.image_uri = decklist.image_uri or stats.image_uri
    if decklist.decklist or decklist.archidekt_id or not stats.decklist:
        _copy_source(decklist, stats)       # its own external link stays when the list was built here (11.1.2)
    db.session.flush()
    copy_tags(decklist.id)
    return old


def set_archived(decklist: Deck, archived: bool, *, with_stats: bool) -> None:
    """Archive (or reactivate) a decklist; ``with_stats`` does the same to its linked statistics deck (round 7).
    Does not commit."""
    from app.services.deck_service import archive_deck, dearchive_deck
    (archive_deck if archived else dearchive_deck)(decklist)
    stats = stats_deck_of(decklist)
    if with_stats and stats is not None:
        stats.active = not archived


def create_decklist_for(stats: StatsDeck, user) -> Deck:
    """QOL: a decklist for a statistics deck without one: its name, commander (on the Commander board), partner,
    picture and tags, linked to it. Does not commit."""
    from app.i18n import _
    from app.services.deck_edit_service import DeckEditError, create_deck
    if stats.decklist_id is not None:
        raise DeckEditError(_('This statistics deck already has a decklist.'))
    deck = create_deck(user, name=stats.name, commander=stats.commander, partner=stats.partner,
                       color_identity=stats.color_identity, stats_deck=False, name_of_stats_deck=stats.id)
    if stats.image_uri:
        deck.image_uri = stats.image_uri
    for tag in db.session.scalars(sa.select(StatsDeckTag).where(StatsDeckTag.deck_id == stats.id)):
        db.session.add(DeckTag(deck_id=deck.id, tag=tag.tag, source=tag.source))
    stats.decklist_id = deck.id
    db.session.flush()
    if not stats.decklist:              # an external link stays "the list that was played" (11.1.2)
        _copy_source(deck, stats)
    return deck


# --- statistics read by the deckbuilder -----------------------------------------------------------

def game_count(decklist_id: int) -> int:
    """Recorded games of the decklist's statistics deck (any pilot); 0 without a link."""
    return game_counts([decklist_id]).get(decklist_id, 0)


def game_count_of_stats(stats_deck_id: int) -> int:
    """Recorded games of a statistics deck (any pilot)."""
    return db.session.scalar(sa.select(sa.func.count()).select_from(Participant)
                             .where(Participant.deck_id == stats_deck_id)) or 0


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
