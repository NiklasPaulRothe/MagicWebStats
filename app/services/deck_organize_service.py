"""Organizing decks on My Decks (spec S4b, Requirements 11, 14, 15, 17).

Folder rename and delete, deck tags, pins and bulk actions. Every function
works on objects the caller has already owner-checked, except ``load_owned_decks``
which does the check itself. Nothing here commits; the routes commit once, so
each request is one transaction.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from app import db
from app.models import Deck, DeckFolder, DeckTag, TAG_SOURCE_IMPORT, TAG_SOURCE_USER
from app.services.deck_link_service import copy_tags
from app.services.deck_service import archive_deck

NAME_MAX = 255
BULK_ACTIONS = ('move', 'archive', 'add_tag', 'remove_tag', 'pin', 'unpin')
BULK_MAX = 500


class OrganizeError(ValueError):
    """A request the user can fix (bad name, unknown tag ...). HTTP 400."""


class NotOwned(PermissionError):
    """A deck or folder that belongs to someone else. HTTP 403."""


class NotFound(LookupError):
    """A deck or folder id that does not exist. HTTP 404."""


def clean_name(raw, what: str = 'name') -> str:
    """Stripped name, 1 to 255 characters, else OrganizeError."""
    name = (raw or '').strip() if isinstance(raw, str) else ''
    if not name:
        raise OrganizeError(f'{what} is required')
    if len(name) > NAME_MAX:
        raise OrganizeError(f'{what} is too long')
    return name


def is_linked(deck: Deck) -> bool:
    """Linked to a source: the same test the reload button uses."""
    return bool(deck.decksite and deck.archidekt_id)


# --- tags (Requirement 15) -------------------------------------------------

def deck_tags(deck: Deck) -> list[dict]:
    """The deck's tags for the UI: name, source and whether it can be deleted."""
    linked = is_linked(deck)
    rows = db.session.scalars(
        sa.select(DeckTag).where(DeckTag.deck_id == deck.id).order_by(DeckTag.tag)
    ).all()
    return [{'tag': t.tag, 'source': t.source,
             'deletable': t.source == TAG_SOURCE_USER or not linked} for t in rows]


def add_user_tag(deck: Deck, raw) -> bool:
    """Add a user tag. Returns False when the deck already has that tag."""
    tag = clean_name(raw, 'tag')
    exists = db.session.scalar(
        sa.select(DeckTag.id).where(DeckTag.deck_id == deck.id, DeckTag.tag == tag))
    if exists:
        return False
    db.session.add(DeckTag(deck_id=deck.id, tag=tag, source=TAG_SOURCE_USER))
    db.session.flush()
    copy_tags(deck.id)
    return True


def remove_tag(deck: Deck, raw) -> None:
    """Delete a tag. Imported tags of a linked deck are refused (Requirement 15.3)."""
    tag = clean_name(raw, 'tag')
    row = db.session.scalar(
        sa.select(DeckTag).where(DeckTag.deck_id == deck.id, DeckTag.tag == tag))
    if row is None:
        raise NotFound('tag')
    if row.source == TAG_SOURCE_IMPORT and is_linked(deck):
        raise OrganizeError('imported tag of a linked deck')
    db.session.delete(row)
    db.session.flush()
    copy_tags(deck.id)


# --- folders (Requirement 11) ----------------------------------------------

def folder_contents(folder: DeckFolder) -> tuple[int, int]:
    """(decks, direct sub-folders) that a delete would move up. Archived decks count too."""
    decks = db.session.scalar(
        sa.select(sa.func.count()).select_from(Deck).where(Deck.folder_id == folder.id)) or 0
    subs = db.session.scalar(
        sa.select(sa.func.count()).select_from(DeckFolder).where(DeckFolder.parent_id == folder.id)) or 0
    return decks, subs


def delete_folder(folder: DeckFolder) -> tuple[int, int]:
    """Move the folder's decks and direct sub-folders to its parent, then delete it.

    Nothing inside is deleted. The moves run as UPDATEs before the DELETE, so
    the database cascade on deck_folders.parent_id has no children left to
    remove. Returns (decks moved, sub-folders moved).
    """
    parent_id = folder.parent_id
    moved_decks = db.session.execute(
        sa.update(Deck).where(Deck.folder_id == folder.id).values(folder_id=parent_id)
    ).rowcount or 0
    moved_subs = db.session.execute(
        sa.update(DeckFolder).where(DeckFolder.parent_id == folder.id).values(parent_id=parent_id)
    ).rowcount or 0
    db.session.flush()
    db.session.expire_all()      # relationships loaded before the UPDATEs are stale
    db.session.delete(db.session.get(DeckFolder, folder.id))
    db.session.flush()
    return moved_decks, moved_subs


# --- bulk (Requirement 14) -------------------------------------------------

def load_owned_decks(player_id: int, deck_ids: Iterable) -> list[Deck]:
    """All requested decks in one query; any missing id -> NotFound, any foreign -> NotOwned."""
    ids = []
    for raw in deck_ids or []:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise OrganizeError('deck ids must be integers')
        ids.append(raw)
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise OrganizeError('no decks selected')
    if len(ids) > BULK_MAX:
        raise OrganizeError('too many decks')
    decks = db.session.scalars(sa.select(Deck).where(Deck.id.in_(ids))).all()
    if len(decks) != len(ids):
        raise NotFound('deck')
    if any(d.player_id != player_id for d in decks):
        raise NotOwned('deck')
    return decks


def owned_folder(player_id: int, folder_id) -> Optional[DeckFolder]:
    """The target folder for a move (None = root); foreign or missing -> NotFound."""
    if folder_id is None:
        return None
    if isinstance(folder_id, bool) or not isinstance(folder_id, int):
        raise OrganizeError('invalid folder')
    folder = db.session.get(DeckFolder, folder_id)
    if folder is None or folder.player_id != player_id:
        raise NotFound('folder')
    return folder


def bulk_apply(player_id: int, action: str, deck_ids, folder_id=None, tag=None) -> dict:
    """Run one bulk action on owned decks. Returns {'changed': [ids], 'skipped': [ids]}.

    Everything is checked before the first change, so a bad id changes nothing.
    'skipped' lists decks the action did not apply to (tag already there, or an
    imported tag of a linked deck for remove_tag).
    """
    if action not in BULK_ACTIONS:
        raise OrganizeError('unknown action')
    decks = load_owned_decks(player_id, deck_ids)
    target = owned_folder(player_id, folder_id) if action == 'move' else None
    clean_tag = clean_name(tag, 'tag') if action in ('add_tag', 'remove_tag') else None

    changed, skipped = [], []
    for deck in decks:
        if action == 'move':
            deck.folder_id = target.id if target else None
            changed.append(deck.id)
        elif action == 'archive':
            archive_deck(deck)
            changed.append(deck.id)
        elif action in ('pin', 'unpin'):
            deck.pinned = action == 'pin'
            changed.append(deck.id)
        elif action == 'add_tag':
            (changed if add_user_tag(deck, clean_tag) else skipped).append(deck.id)
        elif action == 'remove_tag':
            try:
                remove_tag(deck, clean_tag)
                changed.append(deck.id)
            except (NotFound, OrganizeError):
                skipped.append(deck.id)
    db.session.flush()
    return {'changed': changed, 'skipped': skipped}
