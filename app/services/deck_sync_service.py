"""Sync of a linked deck (S8, I7 and B14): check the source, show the difference, then apply.

Owner answer Q1: linked decks are a first-class way to use the site; the source stays the editor
and the site adds collection, history, search and statistics. Since S6c a linked deck is locked
for card edits, so a sync never meets local card edits; the owner's collection marks (status,
finish, language) are kept for every line whose printing comes back.

``check`` fetches the source and builds the difference in memory (nothing is saved). ``apply``
fetches again and replaces the card list. Both raise ``DeckEditError`` with a message the user
can read when the source cannot be reached.
"""

from __future__ import annotations

from collections import deque

import sqlalchemy as sa

from app import db
from app.models import DEFAULT_BOARDS, DeckBoard, DeckComponent
from app.services.deck_edit_service import DeckEditError, can_edit, commander_guarded
from app.services.deck_history import diff_lines, record_event, snapshot_lines

DEFAULT_BOARD_NAMES = {kind: name for kind, name, _pos, _counts in DEFAULT_BOARDS}


def _check(deck, user):
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    if not deck.decksite or not deck.archidekt_id:
        raise DeckEditError(_('This deck has no source link to reload from.'))


def _fetch(deck):
    from app.i18n import _
    from app.third_party_data.deckbuilder import fetch_source
    try:
        return fetch_source(deck.decksite, deck.archidekt_id)
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Fetching the source of deck %s failed', deck.id)
        raise DeckEditError(_('Could not load the deck from its link. Nothing was changed.'))


def source_lines(deck, source) -> list[dict]:
    """The source's lines in the shape of ``snapshot_lines`` (board names as this deck names them)."""
    from app.third_party_data.deckbuilder import resolve_card_id
    names = {b.kind: b.name for b in db.session.scalars(
        sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id, DeckBoard.kind != 'custom'))}
    out = []
    for line in source['lines']:
        board = line['board_name'] if line['kind'] == 'custom' else \
            names.get(line['kind'], DEFAULT_BOARD_NAMES.get(line['kind'], line['kind']))
        out.append({'board_kind': line['kind'], 'board_name': board, 'name': line['name'] or '',
                    'count': line['quantity'] or 1, 'card_id': resolve_card_id(line['uid'], line['name']),
                    'finish': line['finish'], 'language': None})
    return out


def check(deck, user) -> dict:
    """The difference between the deck and its source. Saves nothing."""
    _check(deck, user)
    source = _fetch(deck)
    current = snapshot_lines(deck.id)
    incoming = source_lines(deck, source)
    diff = diff_lines(current, incoming)
    printings_now = {(l['board_name'], l['name']): l['card_id'] for l in current}
    printing_changes = sorted({l['name'] for l in incoming
                               if (l['board_name'], l['name']) in printings_now
                               and printings_now[(l['board_name'], l['name'])] != l['card_id']})
    return {'diff': diff, 'printing_changes': printing_changes, 'source_name': source.get('name') or '',
            'unchanged': not (diff['added'] or diff['removed'] or diff['changed'] or printing_changes)}


@commander_guarded
def apply(deck, user) -> dict:
    """Replace the card list with the source's, keeping the marks. Writes one ``import`` event.

    The writer commits (it is the same code the loaders use), so this is committed when it returns.
    """
    _check(deck, user)
    return reload_keeping_marks(deck)


def reload_keeping_marks(deck) -> dict:
    """Fetch the source and replace the card list, keeping the owner's collection marks.

    Used by "apply" after the preview and by the nightly run (owner decision: linked decks are
    refreshed every night, they cannot be changed on the site). No ownership check: the caller
    decides who may run it. Raises ``DeckEditError`` when the source cannot be reached.
    """
    from app.third_party_data.deckbuilder import write_source
    source = _fetch(deck)
    before = snapshot_lines(deck.id)
    # The owner's marks, keyed by printing; re-applied in order after the cards are rewritten.
    marks: dict[str, deque] = {}
    for comp in db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == deck.id)):
        if comp.card_id and comp.physical_status != 'unset':
            marks.setdefault(comp.card_id, deque()).append(
                (comp.physical_status, comp.physical_finish, comp.physical_language))
    write_source(deck.id, source)
    restored = 0
    if marks:
        for comp in db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == deck.id)
                                       .order_by(DeckComponent.id)):
            bucket = marks.get(comp.card_id)
            if bucket:
                status, finish, language = bucket.popleft()
                comp.physical_status = status
                if finish:
                    comp.physical_finish = finish
                if language:
                    comp.physical_language = language
                restored += 1
    diff = diff_lines(before, snapshot_lines(deck.id))
    record_event(deck.id, 'import', {'source': deck.decksite, 'mode': 'sync',
                                     'added': diff['added'][:200], 'removed': diff['removed'][:200],
                                     'changed': diff['changed'][:200], 'added_total': len(diff['added']),
                                     'removed_total': len(diff['removed']),
                                     'changed_total': len(diff['changed'])})
    return {'diff': diff, 'marks_restored': restored}
