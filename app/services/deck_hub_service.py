"""Data for the deck hub header and tabs (design pass after the mockups, branch deckbuilder-design).

One small read-only function, ``hub(deck_id, user)``, feeds ``decks/_hub.html``, which every deck page includes.
It never changes data and never fails a page: when the deck does not exist it returns None.
"""
from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import Deck, DeckComment, StatsDeck

# Scryfall image sizes that can be swapped for the art crop (same rule as the My Decks cards).
_SIZES = ('/large/', '/normal/', '/small/', '/png/', '/border_crop/')


def art_crop(image_uri: str | None) -> str | None:
    if not image_uri:
        return None
    for size in _SIZES:
        if size in image_uri:
            return image_uri.replace(size, '/art_crop/', 1)
    return image_uri


def hub(deck_id: int, user, stats: bool = False) -> dict | None:
    """Header and tabs of a deck page. ``deck_id`` is a decklist id, or with ``stats`` a statistics deck id (the
    Statistics page). ``id`` is the decklist's id (None for a statistics deck without a list: then only the
    Statistics tab shows), ``stats_id`` the statistics deck's (None for a list without one: no Statistics tab)."""
    from app.services import deck_link_service as link
    from app.services.deck_edit_service import can_edit, can_view_cards
    from app.services.deck_version_service import current_label, played_label
    if stats:
        stats_deck = db.session.get(StatsDeck, deck_id)
        if stats_deck is None:
            return None
        deck = link.decklist_of(stats_deck)
    else:
        deck = db.session.get(Deck, deck_id)
        if deck is None:
            return None
        stats_deck = link.stats_deck_of(deck)
    games, wins = link.stats_games_and_wins(stats_deck)
    base = {
        'stats_id': stats_deck.id if stats_deck is not None else None,
        'games': games, 'wins': wins, 'elo': link.rated_elo(stats_deck),
        'played_version': played_label(stats_deck) if stats_deck is not None else None,
    }
    if deck is None:
        # A statistics deck without a decklist (plan 12.6): its own header, the Statistics tab only.
        return {**base, 'changed_since_version': None, 'id': None, 'name': stats_deck.name,
                'commander': stats_deck.commander, 'partner': stats_deck.partner,
                'color_identity': stats_deck.color_identity, 'format': None, 'visibility': 'site',
                'private': False, 'archived': not stats_deck.active, 'art': art_crop(stats_deck.image_uri),
                'owner': can_edit(stats_deck, user), 'cards_visible': False, 'version': current_label(stats_deck),
                'linked': bool(stats_deck.decklist or stats_deck.archidekt_id), 'comments': 0, 'folder': None}
    comments = db.session.scalar(
        sa.select(sa.func.count()).select_from(DeckComment)
        .where(DeckComment.deck_id == deck.id, DeckComment.deleted_at.is_(None))) or 0
    owner = can_edit(deck, user)
    from app.services.deck_version_service import changes_since_version
    changed = changes_since_version(deck) if can_view_cards(deck, user) else None
    return {
        **base,
        'changed_since_version': changed,
        'id': deck.id, 'name': deck.name, 'commander': deck.commander, 'partner': getattr(deck, 'partner', None),
        'color_identity': deck.color_identity, 'format': deck.format, 'visibility': deck.visibility,
        'private': deck.visibility != 'site', 'archived': not deck.active,
        'art': art_crop(deck.image_uri), 'owner': owner, 'cards_visible': can_view_cards(deck, user),
        'version': current_label(deck),
        'linked': bool(deck.decklist or deck.archidekt_id), 'comments': int(comments),
        'folder': deck.folder.name if deck.folder is not None else None,
    }
