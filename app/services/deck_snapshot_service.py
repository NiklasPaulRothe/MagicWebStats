"""Named snapshots of a deck (S6d, B8): create, list, rename, delete, compare, restore.

A snapshot keeps the boards and the card lines at the moment the owner names it. There are no
automatic snapshots: the owner decides where and when. Nothing here commits.
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import (DeckBoard, DeckComponent, DeckSnapshot, DeckSnapshotBoard, DeckSnapshotLine)
from app.services.deck_card_service import check_cards_editable
from app.services.deck_edit_service import DeckEditError, can_edit, commander_guarded
from app.services.deck_history import diff_lines, record_event, snapshot_lines
from app.services.deck_undo_service import _h_deck_state, deck_state

MAX_SNAPSHOTS = 50
NAME_MAX = 100
NOTE_MAX = 2000


def _check_owner(deck, user) -> None:
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))


def list_snapshots(deck_id: int) -> list[DeckSnapshot]:
    return list(db.session.scalars(
        sa.select(DeckSnapshot).where(DeckSnapshot.deck_id == deck_id)
        .order_by(DeckSnapshot.created_at.desc(), DeckSnapshot.id.desc())))


def snapshot_counts(snapshot_ids) -> dict[int, int]:
    """Number of cards (sum of quantities) per snapshot."""
    ids = list(snapshot_ids)
    if not ids:
        return {}
    rows = db.session.execute(
        sa.select(DeckSnapshotLine.snapshot_id, sa.func.coalesce(sa.func.sum(DeckSnapshotLine.count), 0))
        .where(DeckSnapshotLine.snapshot_id.in_(ids)).group_by(DeckSnapshotLine.snapshot_id))
    return {sid: int(total) for sid, total in rows}


def get_snapshot(deck, snapshot_id) -> DeckSnapshot:
    from app.i18n import _
    snapshot = db.session.get(DeckSnapshot, snapshot_id) if snapshot_id is not None else None
    if snapshot is None or snapshot.deck_id != deck.id:
        raise DeckEditError(_('Snapshot not found.'))
    return snapshot


def _clean_name(name) -> str:
    from app.i18n import _
    name = (name or '').strip()
    if not name:
        raise DeckEditError(_('Name is required.'))
    if len(name) > NAME_MAX:
        raise DeckEditError(_('The name is too long.'))
    return name


def create_snapshot(deck, user, name, note=None) -> DeckSnapshot:
    """Name the deck's current boards and lines. Does not commit."""
    from app.i18n import _
    _check_owner(deck, user)
    name = _clean_name(name)
    note = (note or '').strip() or None
    if note and len(note) > NOTE_MAX:
        raise DeckEditError(_('The note is too long.'))
    if len(list_snapshots(deck.id)) >= MAX_SNAPSHOTS:
        raise DeckEditError(_('A deck can have at most %(max)s snapshots.', max=MAX_SNAPSHOTS))
    from app.services.deck_history import current_user_id
    snapshot = DeckSnapshot(deck_id=deck.id, user_id=current_user_id(), name=name, note=note)
    state = deck_state(deck)
    snapshot.boards = [DeckSnapshotBoard(
        name=b['name'], kind=b['kind'], position=b['position'], hidden=b['hidden'],
        counts_deck=b['counts_deck'], counts_price=b['counts_price']) for b in state['boards']]
    snapshot.lines = [DeckSnapshotLine(
        board_name=line['board'] or '', card_id=line['card_id'], name=line['name'] or '',
        count=line['count'] or 1, finish=line['finish'], language=line['language'],
        categories=line['categories'], tags=line.get('tags') or []) for line in state['lines']]
    db.session.add(snapshot)
    db.session.flush()
    record_event(deck.id, 'snapshot_create', {'snapshot': name, 'snapshot_id': snapshot.id,
                                              'lines': len(snapshot.lines)})
    return snapshot


def rename_snapshot(deck, user, snapshot_id, name, note=None) -> DeckSnapshot:
    _check_owner(deck, user)
    snapshot = get_snapshot(deck, snapshot_id)
    snapshot.name = _clean_name(name)
    if note is not None:
        snapshot.note = note.strip() or None
    return snapshot


def delete_snapshot(deck, user, snapshot_id) -> str:
    _check_owner(deck, user)
    snapshot = get_snapshot(deck, snapshot_id)
    name = snapshot.name
    db.session.delete(snapshot)
    db.session.flush()
    record_event(deck.id, 'snapshot_delete', {'snapshot': name})
    return name


def compare_with_current(deck, snapshot_id) -> dict:
    """Added/removed/changed cards when going from the snapshot to the deck as it is now."""
    snapshot = get_snapshot(deck, snapshot_id)
    old = [{'board_name': line.board_name, 'name': line.name, 'count': line.count} for line in snapshot.lines]
    return diff_lines(old, snapshot_lines(deck.id))


def _target_state(deck, snapshot: DeckSnapshot) -> dict:
    """Boards and lines to restore. Lines that match a current line (card, finish, language,
    board) keep its id and its collection mark; the rest are new."""
    current = deck_state(deck)
    free: dict[tuple, list[dict]] = {}
    for line in current['lines']:
        key = (line['card_id'], (line['finish'] or '').lower(), (line['language'] or '').lower(), line['board'])
        free.setdefault(key, []).append(line)
    boards = [{'board_id': None, 'name': b.name, 'kind': b.kind, 'position': b.position,
               'hidden': b.hidden, 'counts_deck': b.counts_deck, 'counts_price': b.counts_price}
              for b in snapshot.boards]
    lines = []
    for sl in snapshot.lines:
        key = (sl.card_id, (sl.finish or '').lower(), (sl.language or '').lower(), sl.board_name)
        match = free.get(key, []).pop(0) if free.get(key) else None
        lines.append({
            'line_id': match['line_id'] if match else None, 'card_id': sl.card_id, 'name': sl.name,
            'count': sl.count, 'board_id': None, 'board': sl.board_name,
            'finish': sl.finish, 'language': sl.language,
            'status': match['status'] if match else 'unset',
            'categories': list(sl.categories or []), 'tags': list(sl.tags or [])})
    return {'boards': boards, 'lines': lines}


@commander_guarded
def restore_snapshot(deck, user, snapshot_id) -> int:
    """Replace the deck's boards and lines with the snapshot's. One undoable event. Returns the
    number of lines now in the deck. A linked deck is locked. Does not commit."""
    check_cards_editable(deck, user)
    snapshot = get_snapshot(deck, snapshot_id)
    target = _target_state(deck, snapshot)
    _handler, before = _h_deck_state(deck, target)
    record_event(deck.id, 'snapshot_restore', {'snapshot': snapshot.name, 'snapshot_id': snapshot.id,
                                               'before': before})
    return len(target['lines'])
