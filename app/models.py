from datetime import datetime
from typing import Optional
import sqlalchemy as sa
import sqlalchemy.orm as so
from sqlalchemy.dialects.postgresql import JSONB
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

from app import db, login
from config import Config

DB_SCHEMA = Config.DB_SCHEMA


@login.user_loader
def load_user(id):
    return db.session.get(User, int(id))

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    __table_args__ = {'schema': DB_SCHEMA}
    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    username: so.Mapped[str] = so.mapped_column(sa.String(64), index=True,
                                                unique=True)
    email: so.Mapped[str] = so.mapped_column(sa.String(120), index=True,
                                             unique=True)
    password_hash: so.Mapped[Optional[str]] = so.mapped_column(sa.String(256))
    player_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='SET NULL'),
    )
    active: so.Mapped[bool] = so.mapped_column(sa.Boolean)
    # Role tier: 'user' < 'maintainer' < 'admin' (see app/auth). Production
    # enforces the allowed set via the ck_users_role CHECK constraint (see
    # scripts/schema.sql). The ORM column is intentionally left unconstrained so
    # authorization stays LEVEL-based and fail-closed: an unknown role resolves
    # to level -1 and is denied everywhere (app/auth.role_level), behavior the
    # test-suite exercises with arbitrary role strings.
    role: so.Mapped[str] = so.mapped_column(sa.String(64))
    bio: so.Mapped[Optional[str]] = so.mapped_column(sa.String(1000))
    # Comments on the user's decks up to this time count as read (S12b, migration 021).
    comments_seen_at: so.Mapped[Optional[datetime]] = so.mapped_column(sa.DateTime(timezone=True))
    # Every logged-in user may see this user's collection (S12c, migration 022). Default: only the owner.
    collection_visible: so.Mapped[bool] = so.mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false())
    # Every logged-in user may see this user's trade list and offered want list (S13, migration 023).
    trade_visible: so.Mapped[bool] = so.mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false())

    def __repr__(self):
        return '<User {}>'.format(self.username)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class ColorIdentity(db.Model):
    __tablename__ = 'color_identities'
    __table_args__ = {'schema': DB_SCHEMA}

    name: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)
    amount: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)

class Color(db.Model):
    __tablename__ = 'colors'
    __table_args__ = {'schema': DB_SCHEMA}

    name: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)
    abbreviation: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    img: so.Mapped[Optional[str]] = so.mapped_column(sa.String)

VISIBILITY_SITE = 'site'
VISIBILITY_PRIVATE = 'private'
VISIBILITIES = (VISIBILITY_SITE, VISIBILITY_PRIVATE)

DECK_STATUS_BUILDING = 'building'
DECK_STATUS_FINISHED = 'finished'
DECK_STATUS_RETIRED = 'retired'
DECK_STATUS_ON_SHELF = 'on_shelf'
DECK_STATUSES = (DECK_STATUS_BUILDING, DECK_STATUS_FINISHED, DECK_STATUS_RETIRED, DECK_STATUS_ON_SHELF)
DECK_FORMAT_COMMANDER = 'Commander'
DECK_FORMAT_EDH_LINGEN = 'EDH Lingen'        # Commander with the ban list of the Lingen playgroup
DECK_FORMATS = (DECK_FORMAT_COMMANDER, DECK_FORMAT_EDH_LINGEN, 'Brawl', 'Pauper', 'Modern', 'Standard',
                'Value Vintage', 'Canadian Highlander', 'Other')
# The formats the site offers for now (owner decision 7.12.2026): new decks, the deck settings and card packages
# list only these. The others stay valid and keep their rules code (a deck or package that has one keeps it), so they
# can be offered again later by adding them here.
OFFERED_DECK_FORMATS = (DECK_FORMAT_COMMANDER, DECK_FORMAT_EDH_LINGEN, 'Pauper', 'Value Vintage', 'Canadian Highlander')


def offered_formats(current=None) -> tuple:
    """The formats to offer in a choice: the offered ones, plus ``current`` when an existing deck or package already
    has another format (so editing it does not change its format)."""
    if current and current not in OFFERED_DECK_FORMATS:
        return OFFERED_DECK_FORMATS + (current,)
    return OFFERED_DECK_FORMATS
# Formats that play by the Commander rules (commander, colour identity, 100 cards, one copy).
COMMANDER_RULE_FORMATS = (DECK_FORMAT_COMMANDER, DECK_FORMAT_EDH_LINGEN)


class Deck(db.Model):
    """The deckbuilder's decklist (decoupling plan, docs/deckbuilder-stats-decoupling.md 11-12; migration 027).

    Boards, cards, tags, versions with card lists, snapshots, comments and the list's settings. It has no games: a
    decklist may be linked to one statistics deck (``StatsDeck.decklist_id``), and everything it shows about games
    comes through ``app/services/deck_link_service.py``. A new decklist takes its id from the ``decks`` sequence
    (PostgreSQL), so its id is never the id of an unrelated statistics deck.
    """
    __tablename__ = 'decklists'
    __table_args__ = (
        sa.CheckConstraint('version >= 0', name='ck_decklist_version'),
        sa.CheckConstraint('patch >= 0', name='ck_decklist_patch'),
        sa.CheckConstraint('change >= 0', name='ck_decklist_change'),
        # Deck names are unique per player, not site-wide (S5a, migration 005).
        sa.UniqueConstraint('player_id', 'name', name='uq_decklists_player_name'),
        sa.CheckConstraint("visibility IN ('private', 'site')", name='ck_decklists_visibility'),
        {'schema': DB_SCHEMA}
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    active: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=True)
    commander: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    player_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='RESTRICT'),
        nullable=False
    )
    color_identity: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.color_identities.name', ondelete='RESTRICT'),
        nullable=False
    )
    # Optional organizational folder (owner-defined). NULL means the deck lives
    # at the folder-tree root. Set NULL on folder deletion so decks are never
    # removed when a folder is deleted.
    folder_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.deck_folders.id', ondelete='SET NULL'),
    )
    partner: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    # The import source on Archidekt, Moxfield or ManaBox (a "linked deck"); NULL for a list built here.
    decklist: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    decksite: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    archidekt_id: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    image_uri: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    last_rework: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.Date, default=sa.func.current_date()
    )
    last_change: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.Date, default=sa.func.current_date()
    )
    last_patch: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.Date, default=sa.func.current_date()
    )
    version: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, default=0
    )
    patch: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer, default=0)
    change: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer, default=0)
    # Listed first on My Decks (S4b, migration 004).
    pinned: so.Mapped[bool] = so.mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false())
    # 'site' = every logged-in user, 'private' = owner and admins (S5a,
    # migration 007). Hiding private card lists from others comes with S6.
    visibility: so.Mapped[str] = so.mapped_column(
        sa.String, nullable=False, default=VISIBILITY_SITE, server_default=VISIBILITY_SITE)
    # Deck details (S6a, migration 010).
    status: so.Mapped[str] = so.mapped_column(
        sa.String, nullable=False, default=DECK_STATUS_BUILDING, server_default=DECK_STATUS_BUILDING)
    format: so.Mapped[str] = so.mapped_column(
        sa.String, nullable=False, default=DECK_FORMAT_COMMANDER, server_default=DECK_FORMAT_COMMANDER)
    notes: so.Mapped[Optional[str]] = so.mapped_column(sa.Text)
    # The deck's primer in a Markdown subset, shown to everyone who may see the cards (S12b, migration 021).
    primer: so.Mapped[Optional[str]] = so.mapped_column(sa.Text)
    # Optional budget in EUR (S11a, migration 018); NULL = none. A warning only, never a block.
    budget_eur: so.Mapped[Optional[float]] = so.mapped_column(sa.Numeric(10, 2))
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
    )

    # Relationships
    player_rel: so.Mapped['Player'] = so.relationship(back_populates='decklists')
    version_history: so.Mapped[list['DeckVersionHistory']] = so.relationship(back_populates='deck_rel')
    tags: so.Mapped[list['DeckTag']] = so.relationship(back_populates='deck_rel')
    components: so.Mapped[list['DeckComponent']] = so.relationship(back_populates='deck_rel')
    folder: so.Mapped[Optional['DeckFolder']] = so.relationship(back_populates='decks')


class StatsDeck(db.Model):
    """The statistics deck: what games are recorded with (decoupling plan 11-12, migration 027).

    Games (``participants.deck_id``, RESTRICT), Elo, the version numbers and dates with the played mark, the version
    history (``deck_version_history``, without card lists), achievements, and a read-only copy of the linked
    decklist's tags (``deck_tags``). ``decklist_id`` links at most one decklist (unique). Migration 028 dropped the
    old deckbuilder columns of ``decks`` (folder, visibility, format, ...); they live in ``decklists``.
    """
    __tablename__ = 'decks'
    __table_args__ = (
        sa.CheckConstraint('elo_rating >= 0 AND elo_rating <= 1000', name='ck_deck_elo_rating'),
        sa.CheckConstraint('elo_rd >= 0', name='ck_deck_elo_rd'),
        sa.CheckConstraint('elo_games >= 0', name='ck_deck_elo_games'),
        sa.CheckConstraint('version >= 0', name='ck_deck_version'),
        sa.CheckConstraint('patch >= 0', name='ck_deck_patch'),
        sa.CheckConstraint('change >= 0', name='ck_deck_change'),
        # Deck names are unique per player, not site-wide (S5a, migration 005).
        sa.UniqueConstraint('player_id', 'name', name='uq_decks_player_name'),
        {'schema': DB_SCHEMA}
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    active: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=True)
    commander: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    player_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='RESTRICT'), nullable=False)
    color_identity: so.Mapped[str] = so.mapped_column(
        sa.String, sa.ForeignKey(f'{DB_SCHEMA}.color_identities.name', ondelete='RESTRICT'), nullable=False)
    partner: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    # Deck strength rating on a fixed 0-1000 scale (centre 500). This is the
    # deck's mean strength estimate; NULL means "unrated" (fewer than 5 counted
    # games -- see elo_games). On this scale 0 is a legal rating, so NULL, not
    # 0, is the unrated sentinel. Computed by app/services/elo_service.py.
    elo_rating: so.Mapped[Optional[float]] = so.mapped_column(sa.Float, default=None)
    # Rating deviation: the confidence / internal range of elo_rating. A new
    # deck starts wide (heavy swings) and narrows as it plays. NULL when unrated.
    elo_rd: so.Mapped[Optional[float]] = so.mapped_column(sa.Float, default=None)
    # Number of valid games counted toward the rating. Drives the leaderboard
    # gate (>= 5) and replaces the old elo_rating == 0 sentinel.
    elo_games: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer, default=0)
    # "The list that was played" (owner answer 11.1.2): a link to Archidekt, Moxfield, ManaBox or this site.
    decklist: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    decksite: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    archidekt_id: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    image_uri: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    last_rework: so.Mapped[Optional[datetime]] = so.mapped_column(sa.Date, default=sa.func.current_date())
    last_change: so.Mapped[Optional[datetime]] = so.mapped_column(sa.Date, default=sa.func.current_date())
    last_patch: so.Mapped[Optional[datetime]] = so.mapped_column(sa.Date, default=sa.func.current_date())
    # No cEDH flag on the deck any more (decoupling plan 10.1): a game is casual or cEDH by games.cedh, and a deck is
    # a cEDH deck when most of its games are (app/services/deck_mode_service.py). Migration 028 dropped decks.cedh.
    version: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer, default=0)
    patch: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer, default=0)
    change: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer, default=0)
    # The version (text V.P.C) marked as "currently played" (S11b, migration 019); NULL = the current version.
    played_version: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    # The linked decklist (migration 027): at most one statistics deck per decklist at a time.
    decklist_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='SET NULL'), unique=True)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now())

    # Relationships
    player_rel: so.Mapped['Player'] = so.relationship(back_populates='decks')
    participations: so.Mapped[list['Participant']] = so.relationship(back_populates='deck')
    version_history: so.Mapped[list['StatsDeckVersion']] = so.relationship(back_populates='deck_rel')
    achievements: so.Mapped[list['Achievement']] = so.relationship(back_populates='deck_rel')
    tags: so.Mapped[list['StatsDeckTag']] = so.relationship(back_populates='deck_rel')
    decklist_rel: so.Mapped[Optional['Deck']] = so.relationship(foreign_keys=[decklist_id])

class Game(db.Model):
    __tablename__ = 'games'
    __table_args__ = (
        sa.CheckConstraint('turns >= 0', name='ck_game_turns'),
        {'schema': DB_SCHEMA}
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    date: so.Mapped[datetime] = so.mapped_column(sa.Date, nullable=False)
    first_player_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='RESTRICT'),
    )
    winner_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='RESTRICT'),
    )
    planechase: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    turns: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    final_blow: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    first_ko_turn: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    first_ko_by: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    cedh: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean, default=False)
    added_by_user_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='SET NULL')
    )
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
    )

    # Relationships
    participants: so.Mapped[list['Participant']] = so.relationship(back_populates='game')

class Participant(db.Model):
    __tablename__ = 'participants'
    __table_args__ = (
        sa.CheckConstraint('seat IS NULL OR seat >= 1', name='ck_participant_seat'),
        sa.CheckConstraint('mulligans >= 0', name='ck_participant_mulligans'),
        {'schema': DB_SCHEMA}
    )

    game_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.games.id', ondelete='RESTRICT'),
        primary_key=True
    )
    player_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='RESTRICT'),
        primary_key=True
    )
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.decks.id', ondelete='RESTRICT'),
        nullable=False
    )
    seat: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    early_sol_ring: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    mulligans: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    comments: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    landdrops: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    lands: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    enough_mana: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    enough_gas: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    deckplan: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    unanswered_threats: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    loss_without_answer: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    selfmade_win: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    fun_moments: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    removal_played: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    targeted_by_removal: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    protection_played: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    # Snapshot of the deck at game time (S5a, migration 006). Filled by the
    # hooks below on insert and whenever deck_id changes; statistics about past
    # games read these instead of the deck's current values. The deck NAME is
    # not snapshotted (owner decision: always the current name).
    commander: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    partner: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    color_identity: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    # The version (text V.P.C) of the deck that was played (S11b, migration 019); NULL = not recorded.
    deck_version: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    # For information (decoupling plan 11.2, 11.4 rule 4; migration 027): the decklist linked to the deck when the
    # row was written, and that list's version then. Nothing depends on them.
    decklist_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='SET NULL'))
    decklist_version: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
    )

    # Relationships
    game: so.Mapped['Game'] = so.relationship(back_populates='participants')
    player_rel: so.Mapped['Player'] = so.relationship(back_populates='participations')
    deck: so.Mapped['StatsDeck'] = so.relationship(back_populates='participations')

def _fill_participant_snapshot(connection, participant) -> None:
    """Copy commander, partner and color identity from the participant's (statistics) deck."""
    decks = StatsDeck.__table__
    row = connection.execute(
        sa.select(decks.c.commander, decks.c.partner, decks.c.color_identity)
        .where(decks.c.id == participant.deck_id)
    ).first()
    if row is not None:
        participant.commander = row.commander
        participant.partner = row.partner
        participant.color_identity = row.color_identity


@sa.event.listens_for(Participant, 'before_insert')
def _participant_snapshot_on_insert(mapper, connection, target):
    # A row that already carries a snapshot (update_game re-inserting a
    # participant who kept the same deck) keeps it (owner decision Q2).
    if target.commander is None or target.color_identity is None:
        _fill_participant_snapshot(connection, target)


@sa.event.listens_for(Participant, 'before_update')
def _participant_snapshot_on_deck_change(mapper, connection, target):
    # A changed deck means the participant played a different deck: take that
    # deck's current values. Any other edit keeps the stored snapshot.
    if sa.inspect(target).attrs.deck_id.history.has_changes():
        _fill_participant_snapshot(connection, target)


class Player(db.Model):
    __tablename__ = 'players'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
    )

    # Relationships (forward references to not-yet-migrated models)
    decks: so.Mapped[list['StatsDeck']] = so.relationship(back_populates='player_rel')
    decklists: so.Mapped[list['Deck']] = so.relationship(back_populates='player_rel')
    participations: so.Mapped[list['Participant']] = so.relationship(back_populates='player_rel')

class ColorComponent(db.Model):
    __tablename__ = 'color_components'
    __table_args__ = {'schema': DB_SCHEMA}

    color_identity: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.color_identities.name'),
        primary_key=True
    )
    color: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.colors.name'),
        primary_key=True
    )

class Card(db.Model):
    __tablename__ = 'cards'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)
    oracle_id: so.Mapped[str] = so.mapped_column(sa.String, nullable=False, index=True)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False, index=True)
    mana_cost: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    cmc: so.Mapped[float] = so.mapped_column(sa.Float, nullable=False, default=0)
    type_line: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    oracle_text: so.Mapped[Optional[str]] = so.mapped_column(sa.Text)
    layout: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    set_code: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    set_name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    rarity: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    released_at: so.Mapped[Optional[datetime]] = so.mapped_column(sa.Date)
    # Daily Cardmarket (EUR) prices from Scryfall's `prices` object. price_eur is
    # the non-foil price, price_eur_foil the foil price. Either may be NULL when
    # Scryfall has no price for that printing/finish. Refreshed by the nightly
    # fetch; used to show a current price on the collection page.
    price_eur: so.Mapped[Optional[float]] = so.mapped_column(sa.Numeric(10, 2))
    price_eur_foil: so.Mapped[Optional[float]] = so.mapped_column(sa.Numeric(10, 2))

    # --- Deckbuilder card data (spec S1, migration deckbuilder/001) ---------
    # Filled by the nightly import; NULL until a row has been imported since
    # the migration.
    collector_number: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    lang: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    set_type: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    border_color: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    frame: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    security_stamp: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    promo: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    full_art: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    oversized: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    # Scryfall's reprint flag: False for every printing of the original release.
    reprint: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    booster: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    # Finishes as three flags (portable; SQLite in tests has no array type).
    has_nonfoil: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    has_foil: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    has_etched: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    is_universes_beyond: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    # Exactly one printing per oracle_id is True (computed after each import).
    first_print: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    game_changer: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    edhrec_rank: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    # Text, because of values like '*' and '1+*'.
    power: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    toughness: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    # Set on token and emblem rows only: the "same token" key (name, colors,
    # power/toughness, abilities), independent of printing and art.
    token_identity: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    price_eur_etched: so.Mapped[Optional[float]] = so.mapped_column(sa.Numeric(10, 2))
    # TCGplayer market prices (USD), stored only for the Value Vintage budget.
    price_usd: so.Mapped[Optional[float]] = so.mapped_column(sa.Numeric(10, 2))
    price_usd_foil: so.Mapped[Optional[float]] = so.mapped_column(sa.Numeric(10, 2))
    price_usd_etched: so.Mapped[Optional[float]] = so.mapped_column(sa.Numeric(10, 2))

    # Relationships
    faces: so.Mapped[list['CardFace']] = so.relationship(back_populates='card', order_by='CardFace.face_index', cascade='all, delete-orphan')
    colors: so.Mapped[list['CardColor']] = so.relationship(back_populates='card', cascade='all, delete-orphan')
    color_identity: so.Mapped[list['CardColorIdentity']] = so.relationship(back_populates='card', cascade='all, delete-orphan')
    keywords: so.Mapped[list['CardKeyword']] = so.relationship(back_populates='card', cascade='all, delete-orphan')
    legalities: so.Mapped[list['CardLegality']] = so.relationship(back_populates='card', cascade='all, delete-orphan')
    promo_types: so.Mapped[list['CardPromoType']] = so.relationship(back_populates='card', cascade='all, delete-orphan')
    frame_effects: so.Mapped[list['CardFrameEffect']] = so.relationship(back_populates='card', cascade='all, delete-orphan')
    produced_mana: so.Mapped[list['CardProducedMana']] = so.relationship(back_populates='card', cascade='all, delete-orphan')
    token_links: so.Mapped[list['CardTokenLink']] = so.relationship(
        back_populates='source_card', cascade='all, delete-orphan',
        foreign_keys='CardTokenLink.source_card_id')

    @property
    def oracle_tags(self):
        return OracleTag.query.filter_by(oracle_id=self.oracle_id).all()


class CardFace(db.Model):
    __tablename__ = 'card_faces'
    __table_args__ = (
        sa.UniqueConstraint('card_id', 'face_index', name='uq_card_face'),
        {'schema': DB_SCHEMA}
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        nullable=False
    )
    face_index: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    mana_cost: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    type_line: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    oracle_text: so.Mapped[Optional[str]] = so.mapped_column(sa.Text)
    image_uri: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    power: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    toughness: so.Mapped[Optional[str]] = so.mapped_column(sa.String)

    # Relationship
    card: so.Mapped['Card'] = so.relationship(back_populates='faces')


class CardColor(db.Model):
    __tablename__ = 'card_colors'
    __table_args__ = {'schema': DB_SCHEMA}

    card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        primary_key=True
    )
    color: so.Mapped[str] = so.mapped_column(sa.String(1), primary_key=True)

    # Relationship
    card: so.Mapped['Card'] = so.relationship(back_populates='colors')


class CardColorIdentity(db.Model):
    __tablename__ = 'card_color_identity'
    __table_args__ = {'schema': DB_SCHEMA}

    card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        primary_key=True
    )
    color: so.Mapped[str] = so.mapped_column(sa.String(1), primary_key=True)

    # Relationship
    card: so.Mapped['Card'] = so.relationship(back_populates='color_identity')


class CardKeyword(db.Model):
    __tablename__ = 'card_keywords'
    __table_args__ = {'schema': DB_SCHEMA}

    card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        primary_key=True
    )
    keyword: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)

    # Relationship
    card: so.Mapped['Card'] = so.relationship(back_populates='keywords')


class CardLegality(db.Model):
    __tablename__ = 'card_legalities'
    __table_args__ = {'schema': DB_SCHEMA}

    card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        primary_key=True
    )
    format: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)
    status: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)

    # Relationship
    card: so.Mapped['Card'] = so.relationship(back_populates='legalities')


class CardPromoType(db.Model):
    __tablename__ = 'card_promo_types'
    __table_args__ = {'schema': DB_SCHEMA}

    card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        primary_key=True
    )
    promo_type: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)

    card: so.Mapped['Card'] = so.relationship(back_populates='promo_types')


class CardFrameEffect(db.Model):
    __tablename__ = 'card_frame_effects'
    __table_args__ = {'schema': DB_SCHEMA}

    card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        primary_key=True
    )
    frame_effect: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)

    card: so.Mapped['Card'] = so.relationship(back_populates='frame_effects')


class CardProducedMana(db.Model):
    """Mana colors a printing can produce (W, U, B, R, G, C)."""
    __tablename__ = 'card_produced_mana'
    __table_args__ = {'schema': DB_SCHEMA}

    card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        primary_key=True
    )
    color: so.Mapped[str] = so.mapped_column(sa.String(1), primary_key=True)

    card: so.Mapped['Card'] = so.relationship(back_populates='produced_mana')


class CardTokenLink(db.Model):
    """A card creates a token or emblem (from Scryfall all_parts).

    `token_card_id` is the id Scryfall gives; that exact token printing may not
    be stored, so it has no foreign key. `resolved_token_card_id` points at a
    stored token row (same id, else same name and type line) and is NULL when
    none was found.
    """
    __tablename__ = 'card_token_links'
    __table_args__ = {'schema': DB_SCHEMA}

    source_card_id: so.Mapped[str] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'),
        primary_key=True
    )
    token_card_id: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)
    token_name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    token_type_line: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    resolved_token_card_id: so.Mapped[Optional[str]] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='SET NULL'),
        index=True,
    )

    source_card: so.Mapped['Card'] = so.relationship(
        back_populates='token_links', foreign_keys=[source_card_id])
    resolved_token: so.Mapped[Optional['Card']] = so.relationship(
        foreign_keys=[resolved_token_card_id])


class CardSet(db.Model):
    """A Magic set from Scryfall's set list (table `sets`)."""
    __tablename__ = 'sets'
    __table_args__ = {'schema': DB_SCHEMA}

    code: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)
    scryfall_id: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    set_type: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    released_at: so.Mapped[Optional[datetime]] = so.mapped_column(sa.Date)
    parent_set_code: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    card_count: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    digital: so.Mapped[Optional[bool]] = so.mapped_column(sa.Boolean)
    icon_svg_uri: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())


class OracleTag(db.Model):
    __tablename__ = 'oracle_tags'
    __table_args__ = (
        sa.UniqueConstraint('oracle_id', 'tag', name='uq_oracle_tag'),
        {'schema': DB_SCHEMA}
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    oracle_id: so.Mapped[str] = so.mapped_column(sa.String, nullable=False, index=True)
    tag: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)


class Ruling(db.Model):
    __tablename__ = 'card_rulings'
    __table_args__ = {'schema': DB_SCHEMA}

    # Gatherer/Scryfall rulings, keyed by oracle_id so they apply to every
    # printing of a card (mirrors OracleTag). Populated by fetch_card_data.py
    # from Scryfall's separate "rulings" bulk file.
    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    oracle_id: so.Mapped[str] = so.mapped_column(sa.String, nullable=False, index=True)
    source: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    published_at: so.Mapped[Optional[datetime]] = so.mapped_column(sa.Date)
    comment: so.Mapped[str] = so.mapped_column(sa.Text, nullable=False)


BOARD_MAIN = 'main'
BOARD_COMMANDER = 'commander'
BOARD_COMPANION = 'companion'
BOARD_SIDE = 'side'
BOARD_MAYBE = 'maybe'
BOARD_CUSTOM = 'custom'
# (kind, name, position, counts toward deck and price) for every new deck.
DEFAULT_BOARDS = (
    (BOARD_MAIN, 'Mainboard', 0, True),
    (BOARD_COMMANDER, 'Commander', 1, True),
    (BOARD_COMPANION, 'Companion', 2, True),
    (BOARD_SIDE, 'Sideboard', 3, False),
    (BOARD_MAYBE, 'Maybeboard', 4, False),
)


class DeckBoard(db.Model):
    """A board of a deck (S5b, migration 008): mainboard, commander zone, ...

    ``counts_deck`` decides whether its lines are part of the deck; the lines'
    ``in_deck`` flag always equals it. Custom boards work like the maybeboard and
    count toward nothing (owner answer C3.1, design pass; migration 025). ``hidden``
    is no longer used (always false).
    """

    __tablename__ = 'deck_boards'
    __table_args__ = (
        sa.UniqueConstraint('deck_id', 'name', name='uq_deck_boards_name'),
        sa.CheckConstraint(
            "kind IN ('main', 'commander', 'companion', 'side', 'maybe', 'custom')",
            name='ck_deck_boards_kind'),
        {'schema': DB_SCHEMA},
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'), nullable=False)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    kind: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    position: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False, default=0)
    hidden: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    counts_deck: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    counts_price: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())
    # The account-wide template this board is a copy of (S6e, migration 012). Set only while the
    # board's name and values equal the template's; a change inside the deck removes the link.
    template_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.board_templates.id', ondelete='SET NULL'))


class BoardTemplate(db.Model):
    """A board the user wants in every deck (S6e, migration 012)."""

    __tablename__ = 'board_templates'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    user_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='CASCADE'), nullable=False)
    name: so.Mapped[str] = so.mapped_column(sa.String(100), nullable=False)
    position: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False, default=0)
    hidden: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    counts_deck: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    counts_price: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())


class CardTag(db.Model):
    """A tag for card lines (S6e). ``deck_id`` NULL = global (all the user's decks), else one deck."""

    __tablename__ = 'card_tags'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    user_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='CASCADE'), nullable=False)
    deck_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'))
    name: so.Mapped[str] = so.mapped_column(sa.String(40), nullable=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())


class AcquireItem(db.Model):
    """A card the owner wants to buy (S10c, migration 017). ``deck_id`` NULL = the general wishlist."""

    __tablename__ = 'acquire_items'
    __table_args__ = (
        sa.CheckConstraint('count > 0 AND count <= 99', name='ck_acquire_items_count'),
        # One item per owner, list, printing, finish and language; the wishlist (deck_id NULL) counts as list 0.
        sa.Index('uq_acquire_items', 'player_id', sa.text('COALESCE(deck_id, 0)'), 'card_id', 'finish',
                 'language', unique=True),
        {'schema': DB_SCHEMA},
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    player_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='CASCADE'), nullable=False)
    deck_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'))
    card_id: so.Mapped[str] = so.mapped_column(
        sa.String, sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='CASCADE'), nullable=False)
    finish: so.Mapped[str] = so.mapped_column(sa.String, nullable=False, default='Normal')
    language: so.Mapped[str] = so.mapped_column(sa.String, nullable=False, default='EN')
    count: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False, default=1)
    note: so.Mapped[Optional[str]] = so.mapped_column(sa.String(200))
    # Shown to other users when the owner's trade lists are visible (S13, migration 023).
    offered: so.Mapped[bool] = so.mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true())
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())


class CollectionTag(db.Model):
    """An owner's tag for collection entries (S10b, migration 016). Names are unique ignoring case."""

    __tablename__ = 'collection_tags'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    player_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='CASCADE'), nullable=False)
    name: so.Mapped[str] = so.mapped_column(sa.String(40), nullable=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())


class CollectionEntryTag(db.Model):
    __tablename__ = 'collection_entry_tags'
    __table_args__ = {'schema': DB_SCHEMA}

    entry_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.player_collection.id', ondelete='CASCADE'), primary_key=True)
    tag_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.collection_tags.id', ondelete='CASCADE'), primary_key=True)


class CollectionView(db.Model):
    """A saved view of the collection page: filters, sort and view (S10a, migration 015)."""

    __tablename__ = 'collection_views'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    user_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='CASCADE'), nullable=False)
    name: so.Mapped[str] = so.mapped_column(sa.String(60), nullable=False)
    settings: so.Mapped[dict] = so.mapped_column(sa.JSON().with_variant(JSONB(), 'postgresql'),
                                                 nullable=False, default=dict)
    is_default: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())


class FormatPoints(db.Model):
    """One pointed card of a format's points list (S9, migration 014), e.g. Canadian Highlander."""

    __tablename__ = 'format_points'
    __table_args__ = {'schema': DB_SCHEMA}

    format: so.Mapped[str] = so.mapped_column(sa.String(50), primary_key=True)
    card_name: so.Mapped[str] = so.mapped_column(sa.String(200), primary_key=True)
    points: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    fetched_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())


class FormatBan(db.Model):
    """A community ban of a format that Scryfall legality does not show (S9, migration 014)."""

    __tablename__ = 'format_bans'
    __table_args__ = {'schema': DB_SCHEMA}

    format: so.Mapped[str] = so.mapped_column(sa.String(50), primary_key=True)
    card_name: so.Mapped[str] = so.mapped_column(sa.String(200), primary_key=True)
    note: so.Mapped[Optional[str]] = so.mapped_column(sa.String(200))


class SearchPreset(db.Model):
    """Saved card-search filters (S7, migration 013). ``deck_id`` NULL = for all the user's decks."""

    __tablename__ = 'search_presets'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    user_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='CASCADE'), nullable=False)
    deck_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'))
    name: so.Mapped[str] = so.mapped_column(sa.String(60), nullable=False)
    filters: so.Mapped[dict] = so.mapped_column(sa.JSON().with_variant(JSONB(), 'postgresql'),
                                                nullable=False, default=dict)
    is_default: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())


class DeckComponentTag(db.Model):
    __tablename__ = 'deck_component_tags'
    __table_args__ = {'schema': DB_SCHEMA}

    deck_component_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.deck_component.id', ondelete='CASCADE'), primary_key=True)
    tag_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.card_tags.id', ondelete='CASCADE'), primary_key=True, index=True)


class DeckComponent(db.Model):
    __tablename__ = 'deck_component'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE')
    )
    card_id: so.Mapped[Optional[str]] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id')
    )
    count: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    name: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    # Whether this card counts as part of the actual deck (vs. imported-but-
    # excluded cards like Maybeboard / "Considered" / sideboard).
    in_deck: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=True)
    # The board this line sits on (S5b, migration 008). in_deck always equals
    # the board's counts_deck; the hooks below keep the two in step.
    board_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.deck_boards.id'), nullable=False)

    # --- Collection tracking (owner-managed) --------------------------------
    # physical_status records how the owner has marked this card for collection
    # tracking, independent of the card's deck membership:
    #   'unset'   — not marked (default). Availability is still derived (the
    #               card may show as "available" if an owned copy exists).
    #   'in_deck' — a physical copy is asserted to be in this deck. It claims
    #               one collection copy matching this card's printing
    #               (card_id) + physical_finish + physical_language.
    #   'proxy'   — this card is a proxy; it claims no collection copy.
    #   'paper_proxy' — a paper printout; like 'proxy' it claims no copy (migration deckbuilder/030).
    # Marking a card never changes its printing/finish/language — those are
    # edited separately. The physical_finish / physical_language the claim is
    # matched against are stored here (NULL until the owner sets them).
    physical_status: so.Mapped[str] = so.mapped_column(
        sa.String, nullable=False, default='unset', server_default='unset'
    )
    # Finish and language the physical copy is matched against. Default to the
    # most common case ('Normal' / 'EN', matching the collection's tokens) so a
    # card always has a concrete printing identity to match, even before the
    # owner edits it. Set from the deck source (Archidekt modifier / Moxfield
    # finish flags) on import.
    physical_finish: so.Mapped[str] = so.mapped_column(
        sa.String, nullable=False, default='Normal', server_default='Normal'
    )
    physical_language: so.Mapped[str] = so.mapped_column(
        sa.String, nullable=False, default='EN', server_default='EN'
    )

    # Relationships
    deck_rel: so.Mapped['Deck'] = so.relationship(back_populates='components')
    categories: so.Mapped[list['DeckComponentCategory']] = so.relationship(
        back_populates='component',
        order_by='DeckComponentCategory.position',
        cascade='all, delete-orphan',
    )

    @property
    def primary_category(self):
        """The main category (position 0), or None if unset (e.g. Moxfield)."""
        return next((c.category for c in self.categories if c.position == 0), None)


def _create_default_boards(connection, deck_id) -> None:
    boards = DeckBoard.__table__
    existing = {k for (k,) in connection.execute(
        sa.select(boards.c.kind).where(boards.c.deck_id == deck_id))}
    rows = [dict(deck_id=deck_id, name=name, kind=kind, position=pos, hidden=False,
                 counts_deck=counts, counts_price=counts)
            for kind, name, pos, counts in DEFAULT_BOARDS if kind not in existing]
    if rows:
        connection.execute(boards.insert(), rows)


@sa.event.listens_for(Deck, 'after_insert')
def _deck_default_boards(mapper, connection, target):
    # Board templates are gone (design pass): a new deck gets the default boards only. The
    # board_templates table and BoardTemplate stay, so backups of existing templates are not lost.
    _create_default_boards(connection, target.id)


def _board_row(connection, board_id):
    boards = DeckBoard.__table__
    return connection.execute(
        sa.select(boards.c.deck_id, boards.c.counts_deck).where(boards.c.id == board_id)).first()


@sa.event.listens_for(DeckComponent, 'before_insert')
def _component_board_on_insert(mapper, connection, target):
    if target.board_id is None:
        # No board given: the mainboard for a line that counts, else the
        # maybeboard (the same rule migration 008 used for old lines).
        _create_default_boards(connection, target.deck_id)
        kind = BOARD_MAIN if (target.in_deck is None or target.in_deck) else BOARD_MAYBE
        boards = DeckBoard.__table__
        target.board_id = connection.execute(
            sa.select(boards.c.id).where(boards.c.deck_id == target.deck_id, boards.c.kind == kind)
        ).scalar_one()
    row = _board_row(connection, target.board_id)
    if row is not None:
        target.in_deck = bool(row.counts_deck)


@sa.event.listens_for(DeckComponent, 'before_update')
def _component_board_on_update(mapper, connection, target):
    if sa.inspect(target).attrs.board_id.history.has_changes():
        row = _board_row(connection, target.board_id)
        if row is not None:
            target.in_deck = bool(row.counts_deck)


class DeckComponentCategory(db.Model):
    __tablename__ = 'deck_component_categories'
    __table_args__ = {'schema': DB_SCHEMA}

    # Normalized categories for a deck component. position 0 = primary/main
    # category; position >= 1 = secondary categories (stored for later use).
    deck_component_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.deck_component.id', ondelete='CASCADE'),
        primary_key=True,
    )
    category: so.Mapped[str] = so.mapped_column(sa.String, primary_key=True)
    position: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)

    # Relationship
    component: so.Mapped['DeckComponent'] = so.relationship(back_populates='categories')

class Achievement(db.Model):
    __tablename__ = 'achievements'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    title: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    description: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    amount: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)
    deck_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.decks.id', ondelete='CASCADE'),
    )
    achieved: so.Mapped[Optional[int]] = so.mapped_column(sa.Integer)

    # Relationship
    deck_rel: so.Mapped['StatsDeck'] = so.relationship(back_populates='achievements')

class DeckVersionHistory(db.Model):
    """A version of a decklist, with its card list (``cards``). Migration 027 copied today's history here; the
    statistics deck keeps its own rows in ``deck_version_history`` (``StatsDeckVersion``)."""
    __tablename__ = 'decklist_versions'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'),
        nullable=False
    )
    change_type: so.Mapped[str] = so.mapped_column(sa.String(20), nullable=False)
    previous_version: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    previous_patch: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    previous_change: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    new_version: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    new_patch: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    new_change: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    comment: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    timestamp: so.Mapped[datetime] = so.mapped_column(
        sa.DateTime, nullable=False, default=sa.func.current_timestamp()
    )

    # Who made the version (S5c, migration 009); NULL for old rows.
    user_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='SET NULL'))

    # Relationship
    deck_rel: so.Mapped['Deck'] = so.relationship(back_populates='version_history')
    cards: so.Mapped[list['DeckVersionCard']] = so.relationship(
        back_populates='version', cascade='all, delete-orphan', passive_deletes=True)


class StatsDeckVersion(db.Model):
    """A version of a statistics deck (decoupling plan 11.4): type, numbers, comment, time, author. No card list:
    the card lists belong to the decklist (``DeckVersionHistory``; migration 027 copied them, 028 dropped the old
    table ``deck_version_cards``)."""
    __tablename__ = 'deck_version_history'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decks.id', ondelete='CASCADE'), nullable=False)
    change_type: so.Mapped[str] = so.mapped_column(sa.String(20), nullable=False)
    previous_version: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    previous_patch: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    previous_change: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    new_version: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    new_patch: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    new_change: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False)
    comment: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    timestamp: so.Mapped[datetime] = so.mapped_column(
        sa.DateTime, nullable=False, default=sa.func.current_timestamp())
    user_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='SET NULL'))

    deck_rel: so.Mapped['StatsDeck'] = so.relationship(back_populates='version_history')


class DeckVersionCard(db.Model):
    """One card line stored with a decklist version (S5c, migration 009; table renamed by the copy of 027)."""

    __tablename__ = 'decklist_version_cards'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    version_history_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklist_versions.id', ondelete='CASCADE'),
        nullable=False, index=True)
    board_kind: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    board_name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    card_id: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    count: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False, default=1)
    finish: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    language: so.Mapped[Optional[str]] = so.mapped_column(sa.String)

    version: so.Mapped['DeckVersionHistory'] = so.relationship(back_populates='cards')


class DeckEvent(db.Model):
    """One change to a deck: who, when, what (S5c, migration 009)."""

    __tablename__ = 'deck_events'
    __table_args__ = (
        sa.Index('ix_deck_events_deck_created', 'deck_id', 'created_at'),
        {'schema': DB_SCHEMA},
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'), nullable=False)
    user_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='SET NULL'))
    created_at: so.Mapped[datetime] = so.mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
    kind: so.Mapped[str] = so.mapped_column(sa.String(40), nullable=False)
    data: so.Mapped[Optional[dict]] = so.mapped_column(sa.JSON().with_variant(
        JSONB(), 'postgresql'))
    # The 'undo' event that reverted this event (S6d, migration 011).
    reverted_by: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.deck_events.id', ondelete='SET NULL'))


class DeckSnapshot(db.Model):
    """A named snapshot of a deck's boards and card lines (S6d, migration 011)."""

    __tablename__ = 'deck_snapshots'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'), nullable=False)
    user_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='SET NULL'))
    name: so.Mapped[str] = so.mapped_column(sa.String(100), nullable=False)
    note: so.Mapped[Optional[str]] = so.mapped_column(sa.Text)
    created_at: so.Mapped[datetime] = so.mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())

    boards: so.Mapped[list['DeckSnapshotBoard']] = so.relationship(
        cascade='all, delete-orphan', passive_deletes=True)
    lines: so.Mapped[list['DeckSnapshotLine']] = so.relationship(
        cascade='all, delete-orphan', passive_deletes=True)


class DeckSnapshotBoard(db.Model):
    __tablename__ = 'deck_snapshot_boards'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    snapshot_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.deck_snapshots.id', ondelete='CASCADE'),
        nullable=False, index=True)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    kind: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    position: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False, default=0)
    hidden: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    counts_deck: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)
    counts_price: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False)


class DeckSnapshotLine(db.Model):
    __tablename__ = 'deck_snapshot_lines'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    snapshot_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.deck_snapshots.id', ondelete='CASCADE'),
        nullable=False, index=True)
    board_name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    card_id: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    count: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False, default=1)
    finish: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    language: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    categories: so.Mapped[Optional[list]] = so.mapped_column(sa.JSON().with_variant(
        JSONB(), 'postgresql'))
    # Card tag ids of the line (S6e, migration 012); tags deleted since are skipped on restore.
    tags: so.Mapped[Optional[list]] = so.mapped_column(sa.JSON().with_variant(
        JSONB(), 'postgresql'))

TAG_SOURCE_IMPORT = 'import'
TAG_SOURCE_USER = 'user'


class StatsDeckTag(db.Model):
    """A tag of a statistics deck (decoupling plan 11.3): a read-only copy of the linked decklist's tags, replaced
    whenever those change (``deck_link_service.copy_tags``); kept as it is when the link moves or goes."""
    __tablename__ = 'deck_tags'
    __table_args__ = (
        sa.UniqueConstraint('deck_id', 'tag', name='unique_deck_tag'),
        {'schema': DB_SCHEMA}
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decks.id', ondelete='CASCADE'), nullable=False)
    tag: so.Mapped[str] = so.mapped_column(sa.String(255), nullable=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime, default=sa.func.current_timestamp())
    source: so.Mapped[str] = so.mapped_column(
        sa.String, nullable=False, default=TAG_SOURCE_IMPORT, server_default=TAG_SOURCE_IMPORT)

    deck_rel: so.Mapped['StatsDeck'] = so.relationship(back_populates='tags')


class DeckTag(db.Model):
    """A tag of a decklist (migration 027). The decklist owns its tags; the linked statistics deck keeps a copy."""
    __tablename__ = 'decklist_tags'
    __table_args__ = (
        sa.UniqueConstraint('deck_id', 'tag', name='uq_decklist_tags_deck_tag'),
        {'schema': DB_SCHEMA}
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'),
        nullable=False
    )
    tag: so.Mapped[str] = so.mapped_column(sa.String(255), nullable=False)
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime, default=sa.func.current_timestamp()
    )
    # 'import' = written by an import and replaced by the next one; 'user' =
    # added by the owner, never touched by imports (S4b, migration 003).
    source: so.Mapped[str] = so.mapped_column(
        sa.String, nullable=False, default=TAG_SOURCE_IMPORT, server_default=TAG_SOURCE_IMPORT)

    # Relationship
    deck_rel: so.Mapped['Deck'] = so.relationship(back_populates='tags')


class DeckComment(db.Model):
    """A comment on a deck (S12b, migration 021). ``user_id`` NULL = deleted user; ``parent_id`` = the
    comment this one answers; ``deleted_at`` set = deleted but kept because it has replies."""

    __tablename__ = 'deck_comments'
    __table_args__ = (
        # length() counts characters in PostgreSQL and also exists in SQLite (the tests); migration 021 uses
        # char_length(), which is the same in PostgreSQL.
        sa.CheckConstraint('length(body) <= 2000', name='ck_deck_comments_body'),
        sa.Index('ix_deck_comments_deck', 'deck_id', 'created_at'),
        {'schema': DB_SCHEMA},
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    deck_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'), nullable=False)
    user_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='SET NULL'))
    parent_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.deck_comments.id', ondelete='CASCADE'), index=True)
    body: so.Mapped[str] = so.mapped_column(sa.Text, nullable=False, default='')
    created_at: so.Mapped[datetime] = so.mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
    edited_at: so.Mapped[Optional[datetime]] = so.mapped_column(sa.DateTime(timezone=True))
    deleted_at: so.Mapped[Optional[datetime]] = so.mapped_column(sa.DateTime(timezone=True))


class CardPackage(db.Model):
    """A named collection of cards a user can add to decks and share (S12c, migration 022)."""

    __tablename__ = 'card_packages'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    user_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='CASCADE'), nullable=False, index=True)
    name: so.Mapped[str] = so.mapped_column(sa.String(100), nullable=False)
    description: so.Mapped[Optional[str]] = so.mapped_column(sa.Text)
    format: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    public: so.Mapped[bool] = so.mapped_column(sa.Boolean, nullable=False, default=False, server_default=sa.false())
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now())
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now())

    lines: so.Mapped[list['CardPackageLine']] = so.relationship(
        back_populates='package', cascade='all, delete-orphan', passive_deletes=True,
        order_by='CardPackageLine.id')


class CardPackageLine(db.Model):
    """One card of a package: the card (oracle id and name, no printing), a count and a category."""

    __tablename__ = 'card_package_lines'
    __table_args__ = (
        sa.CheckConstraint('count > 0 AND count <= 99', name='ck_card_package_lines_count'),
        {'schema': DB_SCHEMA},
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    package_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.card_packages.id', ondelete='CASCADE'), nullable=False, index=True)
    oracle_id: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    count: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False, default=1)
    category: so.Mapped[Optional[str]] = so.mapped_column(sa.String(60))

    package: so.Mapped['CardPackage'] = so.relationship(back_populates='lines')


class DeckFolder(db.Model):
    """An owner-defined folder for organizing decks, supporting nesting.

    Folders belong to a player (``player_id``) and may nest arbitrarily via the
    self-referential ``parent_id`` (NULL = top-level folder). Deleting a folder
    cascades to its subfolders; decks inside a deleted folder are not removed —
    their ``folder_id`` is set NULL (see ``Deck.folder_id``), returning them to
    the root.
    """

    __tablename__ = 'deck_folders'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    player_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='CASCADE'),
        nullable=False,
    )
    name: so.Mapped[str] = so.mapped_column(sa.String(255), nullable=False)
    parent_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.deck_folders.id', ondelete='CASCADE'),
    )
    # Every logged-in user may open this folder read only (S12c, migration 022). Each folder has its own switch.
    shared: so.Mapped[bool] = so.mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false())
    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
    )

    # Relationships
    parent: so.Mapped[Optional['DeckFolder']] = so.relationship(
        back_populates='children', remote_side=[id]
    )
    # No delete cascade (S4b, Requirement 11.6): deleting a folder moves its
    # sub-folders up first (decks route), so the ORM never removes children.
    children: so.Mapped[list['DeckFolder']] = so.relationship(
        back_populates='parent', cascade='save-update, merge', passive_deletes=True
    )
    decks: so.Mapped[list['Deck']] = so.relationship(back_populates='folder')


class DeckViewSettings(db.Model):
    """Saved deck overview settings per user and deck (spec S4a, migration 002).

    ``deck_id`` NULL is the user's default for decks without saved settings.
    ``settings`` holds the validated choices (see app/services/view_settings.py).
    """

    __tablename__ = 'deck_view_settings'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    user_id: so.Mapped[int] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.users.id', ondelete='CASCADE'), nullable=False)
    deck_id: so.Mapped[Optional[int]] = so.mapped_column(
        sa.Integer, sa.ForeignKey(f'{DB_SCHEMA}.decklists.id', ondelete='CASCADE'))
    settings: so.Mapped[dict] = so.mapped_column(
        sa.JSON().with_variant(JSONB(), 'postgresql'), nullable=False)
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now())


class AuditLog(db.Model):
    __tablename__ = 'audit_log'
    __table_args__ = {'schema': DB_SCHEMA}

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    timestamp: so.Mapped[datetime] = so.mapped_column(
        sa.DateTime, nullable=False, default=sa.func.current_timestamp()
    )
    user_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.users.id'),
        nullable=False
    )
    username: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    action: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    entity_type: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    entity_id: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    details: so.Mapped[Optional[str]] = so.mapped_column(sa.String)


class PlayerCollectionCard(db.Model):
    """A player's owned cards, collapsed to a count per distinct physical card.

    Rows represent a *collapsed* collection: two source rows combine into one
    (their quantities summed) only when the printing, finish, condition and
    language are all identical. The dedup key is therefore
    (player_id, scryfall_id, finish, condition, language) and is enforced by a
    unique constraint.

    `card_id` links to a Card (printing) in our DB when one can be resolved
    (Scryfall id first, then by name — see resolve_card_id), and is NULL when no
    matching card is stored. `scryfall_id`, `name`, `set_code`, `set_name` and
    `collector_number` are kept from the import so the entry is still meaningful
    even when `card_id` is NULL.
    """

    __tablename__ = 'player_collection'
    __table_args__ = (
        # The location is part of the key (S10b, migration 016): one card can sit in two places.
        sa.UniqueConstraint(
            'player_id', 'scryfall_id', 'finish', 'condition', 'language', 'location',
            name='uq_player_collection_entry',
        ),
        sa.CheckConstraint('count > 0', name='ck_player_collection_count'),
        sa.CheckConstraint('for_trade_count >= 0', name='ck_player_collection_for_trade'),
        sa.CheckConstraint('purchase_price IS NULL OR purchase_price >= 0',
                           name='ck_player_collection_purchase_price'),
        {'schema': DB_SCHEMA},
    )

    id: so.Mapped[int] = so.mapped_column(primary_key=True)
    player_id: so.Mapped[int] = so.mapped_column(
        sa.Integer,
        sa.ForeignKey(f'{DB_SCHEMA}.players.id', ondelete='CASCADE'),
        nullable=False,
    )
    # Resolved printing in our cards table; NULL when no match is stored.
    card_id: so.Mapped[Optional[str]] = so.mapped_column(
        sa.String,
        sa.ForeignKey(f'{DB_SCHEMA}.cards.id', ondelete='SET NULL'),
    )

    # Identity columns (the dedup key, alongside player_id).
    scryfall_id: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    finish: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    condition: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    language: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)

    # Human-readable / descriptive fields carried from the source CSV.
    name: so.Mapped[str] = so.mapped_column(sa.String, nullable=False)
    set_code: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    set_name: so.Mapped[Optional[str]] = so.mapped_column(sa.String)
    collector_number: so.Mapped[Optional[str]] = so.mapped_column(sa.String)

    # Summed quantity of this distinct physical card.
    count: so.Mapped[int] = so.mapped_column(sa.Integer, nullable=False, default=1)

    # S10b: where the copies are (free text, empty = none), a note, and what was paid per copy (EUR).
    location: so.Mapped[str] = so.mapped_column(sa.String(60), nullable=False, default='', server_default='')
    notes: so.Mapped[Optional[str]] = so.mapped_column(sa.Text)
    purchase_price: so.Mapped[Optional[float]] = so.mapped_column(sa.Numeric(10, 2))
    # S13 (migration 023): copies offered for trade. Read as min(for_trade_count, count): other code lowers count.
    for_trade_count: so.Mapped[int] = so.mapped_column(
        sa.Integer, nullable=False, default=0, server_default='0')

    created_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: so.Mapped[Optional[datetime]] = so.mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), onupdate=sa.func.now()
    )
