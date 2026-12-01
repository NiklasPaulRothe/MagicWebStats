"""Data for the deck hub header and tabs (design pass after the mockups, branch deckbuilder-design).

One small read-only function, ``hub(deck_id, user)``, feeds ``decks/_hub.html``, which every deck page includes.
It never changes data and never fails a page: when the deck does not exist it returns None.
"""
from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import Deck, DeckComment, Game, Participant

# Scryfall image sizes that can be swapped for the art crop (same rule as the My Decks cards).
_SIZES = ('/large/', '/normal/', '/small/', '/png/', '/border_crop/')


def art_crop(image_uri: str | None) -> str | None:
    if not image_uri:
        return None
    for size in _SIZES:
        if size in image_uri:
            return image_uri.replace(size, '/art_crop/', 1)
    return image_uri


def _games_and_wins(deck: Deck) -> tuple[int, int]:
    """Games of the deck with its owner as the pilot, and the games that pilot won."""
    rows = db.session.execute(
        sa.select(Participant.player_id, Game.winner_id)
        .join(Game, Game.id == Participant.game_id)
        .where(Participant.deck_id == deck.id, Participant.player_id == deck.player_id)).all()
    return len(rows), sum(1 for pilot, winner in rows if winner == pilot)


def hub(deck_id: int, user) -> dict | None:
    from app.services.deck_edit_service import can_edit, can_view_cards
    from app.services.deck_version_service import current_label, played_label
    deck = db.session.get(Deck, deck_id)
    if deck is None:
        return None
    games, wins = _games_and_wins(deck)
    comments = db.session.scalar(
        sa.select(sa.func.count()).select_from(DeckComment)
        .where(DeckComment.deck_id == deck.id, DeckComment.deleted_at.is_(None))) or 0
    owner = can_edit(deck, user)
    from app.services.deck_version_service import changes_since_version
    changed = changes_since_version(deck) if can_view_cards(deck, user) else None
    return {
        'changed_since_version': changed,
        'id': deck.id, 'name': deck.name, 'commander': deck.commander, 'partner': getattr(deck, 'partner', None),
        'color_identity': deck.color_identity, 'format': deck.format, 'visibility': deck.visibility,
        'private': deck.visibility != 'site', 'archived': not deck.active,
        'art': art_crop(deck.image_uri), 'owner': owner, 'cards_visible': can_view_cards(deck, user),
        'version': current_label(deck), 'played_version': played_label(deck),
        'games': games, 'wins': wins,
        'elo': round(deck.elo_rating) if deck.elo_rating is not None and (deck.elo_games or 0) >= 5 else None,
        'linked': bool(deck.decklist or deck.archidekt_id), 'comments': int(comments),
        'folder': deck.folder.name if deck.folder is not None else None,
    }
