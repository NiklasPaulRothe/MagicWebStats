"""Edit history of a deck (S5c): events, stored card lists and diffs.

Nothing here commits. The caller owns the transaction, like ``write_audit_log``.
"""

from __future__ import annotations

import functools
from collections import defaultdict

import sqlalchemy as sa
from flask_login import current_user

from app import db
from app.models import DeckBoard, DeckComponent, DeckEvent, DeckVersionCard

# At most this many names per list are kept in an event's data; the totals stay exact.
EVENT_LIST_LIMIT = 200


def current_user_id() -> int | None:
    """Id of the logged-in user, or None outside a request (nightly job, tests)."""
    try:
        if current_user and current_user.is_authenticated:
            return current_user.id
    except RuntimeError:  # no application/request context
        pass
    return None


def deck_revision(deck_id: int) -> int:
    """The newest event id of the deck (0 when it has none). Forms carry it to notice a stale save."""
    db.session.flush()
    return db.session.scalar(sa.select(sa.func.max(DeckEvent.id)).where(DeckEvent.deck_id == deck_id)) or 0


def record_event(deck_id: int, kind: str, data: dict | None = None) -> DeckEvent | None:
    """Add one DeckEvent for the deck. Does not commit. Ignores a missing deck id."""
    if deck_id is None:
        return None
    event = DeckEvent(deck_id=deck_id, user_id=current_user_id(), kind=kind, data=data)
    db.session.add(event)
    return event


def snapshot_lines(deck_id: int) -> list[dict]:
    """The deck's card lines (all boards) as plain dicts, one per component row."""
    db.session.flush()
    rows = db.session.execute(
        sa.select(
            DeckBoard.kind, DeckBoard.name, DeckComponent.card_id, DeckComponent.name,
            DeckComponent.count, DeckComponent.physical_finish, DeckComponent.physical_language,
        )
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(DeckComponent.deck_id == deck_id)
        .order_by(DeckBoard.position, DeckComponent.name)
    ).all()
    return [
        {'board_kind': r[0], 'board_name': r[1], 'card_id': r[2], 'name': r[3] or '',
         'count': r[4] or 1, 'finish': r[5], 'language': r[6]}
        for r in rows
    ]


def store_version_cards(version_history_id: int, lines: list[dict]) -> None:
    """Save the card lines with a version."""
    db.session.add_all(DeckVersionCard(version_history_id=version_history_id, **line) for line in lines)


def _totals(lines) -> dict[tuple[str, str], int]:
    totals: dict[tuple[str, str], int] = defaultdict(int)
    for line in lines:
        totals[(line['board_name'], line['name'])] += line['count']
    return totals


def diff_lines(old: list[dict], new: list[dict]) -> dict:
    """Compare two card lists by (board name, card name).

    Returns ``{'added': [...], 'removed': [...], 'changed': [...]}``. An entry is
    ``{'board', 'name', 'count'}``; a changed entry has ``'old'`` and ``'new'``.
    """
    before, after = _totals(old), _totals(new)
    added = [{'board': b, 'name': n, 'count': c}
             for (b, n), c in sorted(after.items()) if (b, n) not in before]
    removed = [{'board': b, 'name': n, 'count': c}
               for (b, n), c in sorted(before.items()) if (b, n) not in after]
    changed = [{'board': b, 'name': n, 'old': before[(b, n)], 'new': c}
               for (b, n), c in sorted(after.items())
               if (b, n) in before and before[(b, n)] != c]
    return {'added': added, 'removed': removed, 'changed': changed}


def diff_is_empty(diff: dict) -> bool:
    return not (diff['added'] or diff['removed'] or diff['changed'])


def version_cards_as_lines(version) -> list[dict]:
    return [{'board_kind': c.board_kind, 'board_name': c.board_name, 'card_id': c.card_id,
             'name': c.name, 'count': c.count, 'finish': c.finish, 'language': c.language}
            for c in version.cards]


def version_changes(history_newest_first) -> dict[int, dict | None]:
    """Card changes of each version against the previous version with a card list.

    Returns ``{version id: diff}``. The value is None when the version has no
    stored card list (old rows), and an empty diff when nothing changed. The
    oldest version with a list has no predecessor: all its cards count as added.
    """
    ordered = list(history_newest_first)
    result: dict[int, dict | None] = {}
    for index, version in enumerate(ordered):
        if not version.cards:
            result[version.id] = None
            continue
        previous = next((v for v in ordered[index + 1:] if v.cards), None)
        old = version_cards_as_lines(previous) if previous else []
        result[version.id] = diff_lines(old, version_cards_as_lines(version))
    return result


def _trim(diff: dict) -> dict:
    out = {}
    for key, items in diff.items():
        out[key] = items[:EVENT_LIST_LIMIT]
        out[f'{key}_total'] = len(items)
    return out


def records_import(loader):
    """Decorator for the card loaders ``loader(site_id, deck_id)``.

    Records one 'import' event with the card diff when the import changed the
    card list. A failing loader records nothing (the exception propagates).
    """
    @functools.wraps(loader)
    def wrapper(*args, **kwargs):
        deck_id = kwargs['deck_id'] if 'deck_id' in kwargs else args[1]
        before = snapshot_lines(deck_id)
        result = loader(*args, **kwargs)
        diff = diff_lines(before, snapshot_lines(deck_id))
        if not diff_is_empty(diff):
            record_event(deck_id, 'import', _trim(diff))
        return result
    return wrapper
