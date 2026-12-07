"""Saved card-search presets (S7, F7): for all the user's decks or for one deck.

A new user has no presets and no filters (owner answer 3). When a deck has its own default
preset, it wins over the user's default (owner answer 4). Nothing here commits.
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import SearchPreset
from app.services.card_search_service import clean_filters
from app.services.deck_edit_service import DeckEditError, can_edit

MAX_PRESETS = 30
NAME_MAX = 60


def list_presets(user, deck=None) -> list[SearchPreset]:
    """The user's presets for all decks, plus those of ``deck`` when given."""
    scope = SearchPreset.deck_id.is_(None)
    if deck is not None:
        scope = sa.or_(scope, SearchPreset.deck_id == deck.id)
    return list(db.session.scalars(sa.select(SearchPreset).where(SearchPreset.user_id == user.id, scope)
                                   .order_by(SearchPreset.deck_id.is_(None), sa.func.lower(SearchPreset.name))))


def get_preset(user, preset_id) -> SearchPreset:
    from app.i18n import _
    preset = db.session.get(SearchPreset, preset_id) if preset_id is not None else None
    if preset is None or preset.user_id != user.id:
        raise DeckEditError(_('Preset not found.'))
    return preset


def default_filters(user, deck=None) -> dict:
    """The deck's default preset, else the user's default, else no filters."""
    for deck_id in ([deck.id] if deck is not None else []) + [None]:
        preset = db.session.scalar(sa.select(SearchPreset).where(
            SearchPreset.user_id == user.id, SearchPreset.is_default.is_(True),
            SearchPreset.deck_id.is_(None) if deck_id is None else SearchPreset.deck_id == deck_id))
        if preset is not None:
            return clean_filters(preset.filters)
    return {}


def save_preset(user, name, filters, *, deck=None, make_default=False) -> SearchPreset:
    """Save the filters under a name (a preset of the same name and scope is overwritten)."""
    from app.i18n import _
    if deck is not None and not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    name = ' '.join((name or '').split())
    if not name:
        raise DeckEditError(_('Name is required.'))
    if len(name) > NAME_MAX:
        raise DeckEditError(_('The name is too long.'))
    deck_id = deck.id if deck is not None else None
    preset = db.session.scalar(sa.select(SearchPreset).where(
        SearchPreset.user_id == user.id, sa.func.lower(SearchPreset.name) == name.lower(),
        SearchPreset.deck_id.is_(None) if deck_id is None else SearchPreset.deck_id == deck_id))
    if preset is None:
        count = db.session.scalar(sa.select(sa.func.count()).select_from(SearchPreset)
                                  .where(SearchPreset.user_id == user.id)) or 0
        if count >= MAX_PRESETS:
            raise DeckEditError(_('You can have at most %(max)s presets.', max=MAX_PRESETS))
        preset = SearchPreset(user_id=user.id, deck_id=deck_id, name=name)
        db.session.add(preset)
    preset.filters = clean_filters(filters)
    db.session.flush()
    if make_default:
        set_default(user, preset.id)
    return preset


def set_default(user, preset_id, on=True) -> SearchPreset:
    """Make a preset the default of its scope (or clear it). One default per scope."""
    preset = get_preset(user, preset_id)
    if on:
        db.session.execute(sa.update(SearchPreset).where(
            SearchPreset.user_id == user.id, SearchPreset.id != preset.id,
            SearchPreset.deck_id.is_(None) if preset.deck_id is None else SearchPreset.deck_id == preset.deck_id)
            .values(is_default=False))
    preset.is_default = bool(on)
    db.session.flush()
    return preset


def delete_preset(user, preset_id) -> str:
    preset = get_preset(user, preset_id)
    name = preset.name
    db.session.delete(preset)
    db.session.flush()
    return name
