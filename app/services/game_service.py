"""Game service module for atomic game creation, update, and deletion.

Provides functions for managing games and their participants with proper
transaction handling — single commit per operation, full rollback on failure.
Also provides thin DB-accessor helpers for participant resolution.
"""

from dataclasses import dataclass
from datetime import date as date_type

import sqlalchemy as sa
from sqlalchemy import literal

from app import db
from app.models import StatsDeck, Game, Participant, Player
from app.services.audit import write_audit_log
from app.i18n import _


@dataclass
class ParticipantInput:
    """Input data for a single game participant.

    Captures all per-participant fields from the game creation/edit form.
    """

    player_id: int
    deck_id: int
    seat: int | None = None
    early_sol_ring: bool = False
    mulligans: int | None = None
    comments: str | None = None
    landdrops: int | None = None
    lands: int | None = None
    enough_mana: bool | None = None
    enough_gas: bool | None = None
    deckplan: bool | None = None
    unanswered_threats: bool | None = None
    loss_without_answer: bool | None = None
    selfmade_win: bool | None = None
    fun_moments: bool | None = None
    removal_played: int | None = None
    targeted_by_removal: int | None = None
    protection_played: int | None = None
    # Version of the deck that was played (S11b). Not set: a new row takes the deck's played version,
    # an edited row keeps its stored version when the deck stays the same. Set: the value is used
    # (None = not recorded).
    deck_version: str | None = None
    deck_version_set: bool = False


def game_row_link(deck_id: int) -> tuple[int | None, str | None]:
    """The linked decklist and its version for a new game row (decoupling plan 11.4 rule 4), for information."""
    from app.services.deck_link_service import game_row_link as link
    return link(deck_id)


def same_commander_decks(player_id: int, commander: str | None, partner: str | None = None) -> list[StatsDeck]:
    """The player's statistics decks (active and archived) with exactly this commander, or this commander pair.

    A pair matches in either order (commander and partner swapped); a deck without a partner only matches decks
    without one. Upper and lower case and surrounding spaces do not matter. Archived decks come after active ones.
    """
    def key(name):
        return (name or '').strip().lower()

    wanted = sorted(k for k in (key(commander), key(partner)) if k)
    if player_id is None or not wanted:
        return []
    candidates = db.session.scalars(
        sa.select(StatsDeck).where(StatsDeck.player_id == player_id,
                                   sa.func.lower(sa.func.trim(StatsDeck.commander)).in_(wanted))
        .order_by(StatsDeck.active.desc(), StatsDeck.name)).all()
    return [d for d in candidates
            if sorted(k for k in (key(d.commander), key(d.partner)) if k) == wanted]


def same_commander_message(matches: list[StatsDeck]) -> str:
    """The warning for ``same_commander_decks``: one line per deck, archived ones marked."""
    lines = [(_('%(name)s (archived)', name=d.name) if not d.active else d.name) for d in matches]
    return _('This player already has a deck with exactly this commander: %(decks)s. Create the deck anyway?',
             decks=', '.join(lines))


def played_version_of(deck_id: int) -> str | None:
    """The version a new game row of this deck records: the marked version, else the current one."""
    from app.services.deck_version_service import played_label
    deck = db.session.get(StatsDeck, deck_id)
    return played_label(deck) if deck is not None else None


def resolve_player_id(name: str) -> int:
    """Resolve a player name to its database ID.

    Looks up the player by exact name match and returns the primary key.

    Args:
        name: The player's display name.

    Returns:
        The player's integer ID.

    Raises:
        ValueError: If no player with the given name exists.
    """
    player_id = db.session.scalar(
        sa.select(Player.id).where(Player.name == name)
    )
    if player_id is None:
        raise ValueError(_("Player '%(name)s' not found", name=name))
    return player_id


def resolve_deck_id(deck_display_name: str, owner_name: str) -> int:
    """Resolve a deck from its display name and owner name.

    The display name from the form may contain additional information
    (e.g. the commander), so the lookup checks that the display name
    contains the deck's stored name. The owner is matched by exact
    player name.

    Args:
        deck_display_name: The deck display string (may contain deck name
            plus commander or other info).
        owner_name: The name of the deck's owner (player).

    Returns:
        The deck's integer ID.

    Raises:
        ValueError: If the owner player or matching deck cannot be found.
    """
    owner_id = resolve_player_id(owner_name)

    candidates = db.session.scalars(
        sa.select(StatsDeck).where(
            literal(deck_display_name).contains(StatsDeck.name),
            StatsDeck.player_id == owner_id,
        )
    ).all()
    if not candidates:
        raise ValueError(
            _("Deck not found for display name '%(deck)s' with owner '%(owner)s'",
              deck=deck_display_name, owner=owner_name)
        )
    # The forms submit "Name (Commander)". Prefer that exact match; otherwise
    # take the LONGEST contained name, so a deck whose name is part of another
    # deck's name (e.g. "Odric" vs "Odric Voltron") can't win by accident.
    display = (deck_display_name or "").strip()
    for d in candidates:
        if display in (f"{d.name} ({d.commander})", d.name):
            return d.id
    return max(candidates, key=lambda d: len(d.name or "")).id


def create_game(
    date: date_type,
    first_player_id: int,
    winner_id: int,
    participants: list[ParticipantInput],
    turns: int | None = None,
    final_blow: str | None = None,
    first_ko_turn: int | None = None,
    first_ko_by: str | None = None,
    cedh: bool = False,
    added_by_user_id: int | None = None,
) -> Game:
    """Create a game with all participants in a single atomic transaction.

    Flushes after inserting the Game row to obtain game.id, then inserts
    all participant rows and an audit log entry before issuing a single
    commit. On any failure the entire transaction is rolled back — no
    partial game or participant rows will remain in the database.

    Args:
        date: Date the game was played.
        first_player_id: Player ID of the first player.
        winner_id: Player ID of the winner.
        participants: List of ParticipantInput dataclass instances.
        turns: Total number of turns in the game.
        final_blow: Description of how the game ended.
        first_ko_turn: Turn number of the first player elimination.
        first_ko_by: Description of how the first KO happened.
        cedh: Whether this was a cEDH game.
        added_by_user_id: User ID of the person who recorded the game.

    Returns:
        The newly created Game instance with its assigned ID.

    Raises:
        Exception: Re-raises any exception after rolling back the session.
    """
    game = Game(
        date=date,
        first_player_id=first_player_id,
        winner_id=winner_id,
        planechase=False,
        turns=turns,
        final_blow=final_blow,
        first_ko_turn=first_ko_turn,
        first_ko_by=first_ko_by,
        cedh=cedh,
        added_by_user_id=added_by_user_id,
    )
    db.session.add(game)
    db.session.flush()  # Get game.id without committing

    try:
        for p in participants:
            participant = Participant(
                game_id=game.id,
                player_id=p.player_id,
                deck_id=p.deck_id,
                deck_version=(p.deck_version or None) if p.deck_version_set else played_version_of(p.deck_id),
                decklist_id=game_row_link(p.deck_id)[0],
                decklist_version=game_row_link(p.deck_id)[1],
                seat=p.seat,
                early_sol_ring=p.early_sol_ring,
                mulligans=p.mulligans,
                comments=p.comments,
                landdrops=p.landdrops,
                lands=p.lands,
                enough_mana=p.enough_mana,
                enough_gas=p.enough_gas,
                deckplan=p.deckplan,
                unanswered_threats=p.unanswered_threats,
                loss_without_answer=p.loss_without_answer,
                selfmade_win=p.selfmade_win,
                fun_moments=p.fun_moments,
                removal_played=p.removal_played,
                targeted_by_removal=p.targeted_by_removal,
                protection_played=p.protection_played,
            )
            db.session.add(participant)

        write_audit_log("game_add", "Game", game.id, f"Added game on {game.date}")
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return game


def update_game(game: Game, **kwargs) -> None:
    """Update game fields and optionally its participants in a single commit.

    Accepts arbitrary game field updates via kwargs. If a 'participants' key
    is provided, it should be a list of ParticipantInput instances that will
    replace the existing participants for the game.

    Args:
        game: The Game instance to update.
        **kwargs: Game field names and their new values. Special keys:
            - participants: list[ParticipantInput] to replace all participants.

    Raises:
        Exception: Re-raises any exception after rolling back the session.
    """
    participants_input: list[ParticipantInput] | None = kwargs.pop("participants", None)

    try:
        # Update game-level fields
        for field, value in kwargs.items():
            if hasattr(game, field):
                setattr(game, field, value)

        # Replace participants if provided
        if participants_input is not None:
            # Keep each participant's deck snapshot when they keep the same
            # deck (S5a, owner decision Q2); a changed deck takes the new
            # deck's current values (filled by the Participant insert hook).
            old_snapshots = {
                row.player_id: row
                for row in db.session.execute(
                    sa.select(Participant.player_id, Participant.deck_id, Participant.commander,
                              Participant.partner, Participant.color_identity, Participant.deck_version,
                              Participant.decklist_id, Participant.decklist_version)
                    .where(Participant.game_id == game.id)
                ).all()
            }

            # Remove existing participants
            db.session.execute(
                sa.delete(Participant).where(Participant.game_id == game.id)
            )

            # Insert new participants
            for p in participants_input:
                old = old_snapshots.get(p.player_id)
                keep = old is not None and old.deck_id == p.deck_id
                participant = Participant(
                    game_id=game.id,
                    player_id=p.player_id,
                    deck_id=p.deck_id,
                    commander=old.commander if keep else None,
                    partner=old.partner if keep else None,
                    color_identity=old.color_identity if keep else None,
                    deck_version=((p.deck_version or None) if p.deck_version_set
                                  else old.deck_version if keep else played_version_of(p.deck_id)),
                    decklist_id=old.decklist_id if keep else game_row_link(p.deck_id)[0],
                    decklist_version=old.decklist_version if keep else game_row_link(p.deck_id)[1],
                    seat=p.seat,
                    early_sol_ring=p.early_sol_ring,
                    mulligans=p.mulligans,
                    comments=p.comments,
                    landdrops=p.landdrops,
                    lands=p.lands,
                    enough_mana=p.enough_mana,
                    enough_gas=p.enough_gas,
                    deckplan=p.deckplan,
                    unanswered_threats=p.unanswered_threats,
                    loss_without_answer=p.loss_without_answer,
                    selfmade_win=p.selfmade_win,
                    fun_moments=p.fun_moments,
                    removal_played=p.removal_played,
                    targeted_by_removal=p.targeted_by_removal,
                    protection_played=p.protection_played,
                )
                db.session.add(participant)

        write_audit_log("game_edit", "Game", game.id, f"Edited game on {game.date}")
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def delete_game(game_id: int) -> None:
    """Delete a game and all its participants atomically.

    Removes all participant rows for the given game, then the game itself,
    and logs the deletion — all within a single commit. On failure the
    entire operation is rolled back.

    Args:
        game_id: Primary key of the game to delete.

    Raises:
        Exception: Re-raises any exception after rolling back the session.
    """
    try:
        game = db.session.get(Game, game_id)
        if game is None:
            raise ValueError(f"Game with id {game_id} not found")

        game_date = game.date

        # Delete all participants for this game
        db.session.execute(
            sa.delete(Participant).where(Participant.game_id == game_id)
        )

        # Delete the game itself
        db.session.delete(game)

        write_audit_log("game_delete", "Game", game_id, f"Deleted game on {game_date}")
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
