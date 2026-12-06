"""Test helpers for the split of decklists and statistics decks (decoupling plan 11-12, migration 027).

``link_stats_decks(*ids)`` gives each decklist a linked statistics deck with the same id, as migration 027 does for
the existing decks. ``STATS_MODELS`` are the statistics-side models a fixture deletes before ``Deck``.
"""
from app import db as _db
from app.models import Achievement, Deck, StatsDeck, StatsDeckTag, StatsDeckVersion

STATS_MODELS = (Achievement, StatsDeckTag, StatsDeckVersion, StatsDeck)


def link_stats_decks(*deck_ids, commit=True):
    """A linked statistics deck for each decklist id (same id, the list's name, commander and tags)."""
    from app.services.deck_link_service import create_stats_deck
    out = [create_stats_deck(_db.session.get(Deck, i)) for i in deck_ids]
    if commit:
        _db.session.commit()
    return out


def clear_stats_decks():
    """Delete the statistics-side rows (call before deleting the decklists)."""
    for model in STATS_MODELS:
        _db.session.query(model).delete()
