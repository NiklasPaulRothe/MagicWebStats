"""Undo, redo and "restore to this state" for a deck (S6d).

Every edit writes a ``deck_events`` row that holds the state of the touched things *before* the
change. Reverting an event applies that state and records an ``undo`` event holding the state
the deck had just before the revert. Reverting that ``undo`` event is a redo: the same
mechanism, no extra data.

Rules:
* only the newest still-effective change can be undone (newest first), so a revert never meets
  a later change to the same lines;
* ``import``, ``detach``, ``clone`` and ``create`` are barriers: nothing older can be undone;
  organising actions (pin, folder moves, tags) are not part of the chain;
* a fresh edit after an undo clears what could be redone;
* a linked deck is locked for card edits (S6c), so card changes cannot be undone there either.

Nothing here commits; the caller owns the transaction.
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import Deck, DeckBoard, DeckComponent, DeckComponentTag, DeckEvent
from app.services.deck_board_service import board_state
from app.services.deck_card_service import (_states, _write_categories, check_cards_editable, is_linked,
                                            line_state, write_line_tags)
from app.services.deck_edit_service import DeckEditError, can_edit, commander_guarded
from app.services.deck_history import record_event

UNDO = 'undo'
LINE_KINDS = frozenset({'card_add', 'card_quantity', 'card_remove', 'printing_change', 'category_set',
                        'category_rename', 'category_remove', 'board_move', 'collection_mark',
                        'card_drop'})
BOARD_KINDS = frozenset({'board_create', 'board_update', 'board_delete'})
DECK_KINDS = frozenset({'details', 'cover_image'})
RESTORE_KINDS = frozenset({'snapshot_restore'})
LINE_KINDS = LINE_KINDS | frozenset({'tag_add', 'tag_remove'})      # card tags (S6e)
TAG_KINDS = frozenset({'tag_rename'})
UNDOABLE_KINDS = LINE_KINDS | BOARD_KINDS | DECK_KINDS | RESTORE_KINDS | TAG_KINDS
BARRIER_KINDS = frozenset({'import', 'detach', 'clone', 'create', 'new_commander'})
# Kinds that only touch collection fields or deck details stay undoable on a linked deck.
LINKED_OK_KINDS = frozenset({'collection_mark', 'details', 'cover_image', 'board_create', 'board_update',
                             'board_delete'})
HISTORY_DEPTH = 100          # how many newest events are searched for an undo target
# 'active' moves together with the status "archived" (stored as 'retired'), so an undo restores both.
DECK_FIELDS = ('name', 'status', 'format', 'visibility', 'notes', 'image_uri', 'active')


# --- current state of things -------------------------------------------------------------

def _board_names(deck_id: int) -> dict[int, str]:
    return {b.id: b.name for b in db.session.scalars(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id))}


def _lines_now(deck, states: list[dict]) -> list[dict]:
    """Current state of the lines named in ``states`` ('absent' when a line does not exist)."""
    names = _board_names(deck.id)
    out = []
    for st in states:
        line = db.session.get(DeckComponent, st['line_id']) if st.get('line_id') else None
        if line is None or line.deck_id != deck.id:
            out.append({'line_id': st.get('line_id'), 'absent': True})
        else:
            out.append(line_state(line, names.get(line.board_id)))
    return out


def deck_state(deck) -> dict:
    """The whole deck as boards and lines (what a snapshot restore replaces)."""
    boards = list(db.session.scalars(
        sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id).order_by(DeckBoard.position, DeckBoard.id)))
    lines = list(db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.deck_id == deck.id).order_by(DeckComponent.id)))
    return {'boards': [board_state(b) for b in boards], 'lines': _states(lines)}


# --- handlers: apply a payload, return (handler name, payload that reverses it) ---------------

def _apply_line_state(deck, st: dict, boards_by_id: dict, boards_by_name: dict) -> None:
    from app.i18n import _
    line = db.session.get(DeckComponent, st['line_id']) if st.get('line_id') else None
    if line is not None and line.deck_id != deck.id:
        raise DeckEditError(_('This change can no longer be undone.'))
    if st.get('absent'):
        if line is not None:
            db.session.execute(sa.delete(DeckComponentTag).where(DeckComponentTag.deck_component_id == line.id))
            db.session.delete(line)
        return
    board = boards_by_id.get(st.get('board_id')) or boards_by_name.get(st.get('board'))
    if board is None:
        raise DeckEditError(_('A board of this change no longer exists. Undo the newer changes first.'))
    if line is None:
        line = DeckComponent(deck_id=deck.id)
        if st.get('line_id'):
            line.id = st['line_id']
        db.session.add(line)
    line.card_id = st.get('card_id')
    line.name = st.get('name')
    line.count = st.get('count')
    line.board_id = board.id
    line.physical_finish = st.get('finish') or 'Normal'
    line.physical_language = st.get('language') or 'EN'
    line.physical_status = st.get('status') or 'unset'
    _write_categories(line, list(st.get('categories') or []))
    if 'tags' in st:                           # events written before S6e carry no tags: leave them
        db.session.flush()
        write_line_tags(line, st['tags'])


def _boards_lookup(deck) -> tuple[dict, dict]:
    boards = list(db.session.scalars(sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id)))
    return {b.id: b for b in boards}, {b.name: b for b in boards}


def _h_lines(deck, payload):
    states = payload.get('lines') or []
    current = _lines_now(deck, states)
    by_id, by_name = _boards_lookup(deck)
    for st in states:
        _apply_line_state(deck, st, by_id, by_name)
    db.session.flush()
    return 'lines', {'lines': current}


def _h_board_absent(deck, payload):
    """Remove a board that the reverted change had created.

    ``with_lines`` (the redo of a board deletion): its cards go with it, and the reverse brings both back.
    Otherwise the board must be empty by now.
    """
    from app.i18n import _
    board = db.session.get(DeckBoard, payload['board_id'])
    if board is None or board.deck_id != deck.id:
        raise DeckEditError(_('This change can no longer be undone.'))
    lines = list(db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.board_id == board.id).order_by(DeckComponent.id)))
    if lines and not payload.get('with_lines'):
        raise DeckEditError(_('The board has cards again. Undo the newer changes first.'))
    states = _states(lines)
    if lines:
        db.session.execute(sa.delete(DeckComponentTag).where(
            DeckComponentTag.deck_component_id.in_([line.id for line in lines])))
        for line in lines:
            db.session.delete(line)
        db.session.flush()
    state = board_state(board)
    db.session.delete(board)
    db.session.flush()
    reverse = {'board': state}
    if payload.get('with_lines'):
        reverse['lines'] = states
    return 'board_present', reverse


def _h_board_present(deck, payload):
    """Recreate a board with its old id and values, and its cards when the payload has them."""
    from app.i18n import _
    st = payload['board']
    if db.session.get(DeckBoard, st['board_id']) is not None:
        raise DeckEditError(_('This change can no longer be undone.'))
    clash = db.session.scalar(sa.select(DeckBoard.id).where(
        DeckBoard.deck_id == deck.id, sa.func.lower(DeckBoard.name) == st['name'].lower()))
    if clash is not None:
        raise DeckEditError(_('This deck already has a board with this name.'))
    board = DeckBoard(id=st['board_id'], deck_id=deck.id, name=st['name'], kind=st['kind'],
                      position=st['position'], hidden=st['hidden'], counts_deck=st['counts_deck'],
                      counts_price=st['counts_price'])
    db.session.add(board)
    db.session.flush()
    if 'lines' not in payload:
        return 'board_absent', {'board_id': board.id}
    by_id, by_name = _boards_lookup(deck)
    for line_st in payload['lines']:
        _apply_line_state(deck, line_st, by_id, by_name)
    db.session.flush()
    return 'board_absent', {'board_id': board.id, 'with_lines': True}


def _h_board_fields(deck, payload):
    from app.i18n import _
    board = db.session.get(DeckBoard, payload['board_id'])
    if board is None or board.deck_id != deck.id:
        raise DeckEditError(_('This change can no longer be undone.'))
    values = payload['values']
    current = {field: getattr(board, field) for field in values}
    if 'name' in values and values['name'] != board.name:
        clash = db.session.scalar(sa.select(DeckBoard.id).where(
            DeckBoard.deck_id == deck.id, DeckBoard.id != board.id,
            sa.func.lower(DeckBoard.name) == values['name'].lower()))
        if clash is not None:
            raise DeckEditError(_('This deck already has a board with this name.'))
    for field, value in values.items():
        if field == 'template_id':
            value = None                       # board templates are gone (design pass): no link comes back
        setattr(board, field, value)
    if 'counts_deck' in values:
        db.session.execute(sa.update(DeckComponent).where(DeckComponent.board_id == board.id)
                           .values(in_deck=board.counts_deck))
    db.session.flush()
    return 'board_fields', {'board_id': board.id, 'values': current}


def _h_deck_fields(deck, payload):
    values = payload['values']
    current = {field: getattr(deck, field) for field in values}
    for field, value in values.items():
        setattr(deck, field, value)
    db.session.flush()
    return 'deck_fields', {'values': current}


def _h_deck_state(deck, payload):
    """Replace all boards and lines of the deck with ``payload`` (snapshot restore and its undo)."""
    from app.i18n import _
    current = deck_state(deck)
    by_id, by_name = _boards_lookup(deck)
    for st in payload['boards']:
        board = by_id.get(st.get('board_id')) or by_name.get(st['name'])
        if board is None:
            board = DeckBoard(deck_id=deck.id, name=st['name'], kind=st['kind'])
            if st.get('board_id'):
                board.id = st['board_id']
            db.session.add(board)
        board.position, board.hidden = st['position'], st['hidden']
        board.counts_deck, board.counts_price = st['counts_deck'], st['counts_price']
        board.template_id = None
    db.session.flush()
    by_id, by_name = _boards_lookup(deck)

    keep_ids = {st['line_id'] for st in payload['lines'] if st.get('line_id') and not st.get('absent')}
    for line in list(db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == deck.id))):
        if line.id not in keep_ids:
            db.session.execute(sa.delete(DeckComponentTag).where(DeckComponentTag.deck_component_id == line.id))
            db.session.delete(line)
    db.session.flush()
    for st in payload['lines']:
        if not st.get('absent'):
            _apply_line_state(deck, st, by_id, by_name)
    db.session.flush()
    # in_deck follows each line's board
    for board in by_id.values():
        db.session.execute(sa.update(DeckComponent).where(DeckComponent.board_id == board.id)
                           .values(in_deck=board.counts_deck))
    # Boards the payload does not name (a restore may have created them) go once empty.
    wanted_ids = {b.id for b in by_id.values() if b.name in {s['name'] for s in payload['boards']}}
    for board in by_id.values():
        if board.id not in wanted_ids:
            if db.session.scalar(sa.select(sa.func.count()).select_from(DeckComponent)
                                 .where(DeckComponent.board_id == board.id)):
                raise DeckEditError(_('This change can no longer be undone.'))
            db.session.delete(board)
    db.session.flush()
    return 'deck_state', current


def _h_tag_fields(deck, payload):
    """Rename a card tag back (S6e)."""
    from app.i18n import _
    from app.models import CardTag
    tag = db.session.get(CardTag, payload['tag_id'])
    if tag is None or not (tag.deck_id in (None, deck.id)):
        raise DeckEditError(_('This change can no longer be undone.'))
    clash = db.session.scalar(sa.select(CardTag.id).where(
        CardTag.id != tag.id, sa.func.lower(CardTag.name) == payload['name'].lower(),
        (CardTag.deck_id.is_(None) & (CardTag.user_id == tag.user_id)) if tag.deck_id is None
        else (CardTag.deck_id == tag.deck_id)))
    if clash is not None:
        raise DeckEditError(_('A tag with this name already exists.'))
    current = tag.name
    tag.name = payload['name']
    db.session.flush()
    return 'tag_fields', {'tag_id': tag.id, 'name': current}


HANDLERS = {
    'tag_fields': _h_tag_fields,
    'lines': _h_lines, 'board_absent': _h_board_absent, 'board_present': _h_board_present,
    'board_fields': _h_board_fields, 'deck_fields': _h_deck_fields, 'deck_state': _h_deck_state,
}


def _event_action(event: DeckEvent) -> tuple[str, dict]:
    """(handler name, payload) that reverts this event."""
    from app.i18n import _
    data = event.data or {}
    kind = event.kind
    if kind == UNDO:
        return data['handler'], data['payload']
    if kind in LINE_KINDS:
        before = data.get('before')
        if not before or before.get('total', 0) > len(before.get('lines', [])):
            raise DeckEditError(_('This change cannot be undone.'))
        return 'lines', {'lines': before['lines']}
    if kind == 'board_create':
        return 'board_absent', {'board_id': data['board_id']}
    if kind == 'board_update':
        return 'board_fields', {'board_id': data['board_id'],
                                'values': {f: v[0] for f, v in data['changes'].items()}}
    if kind == 'board_delete':
        # Deletions since the design pass carry the board's lines; older ones moved the cards away first.
        payload = {'board': data['board_state']}
        if 'lines' in data:
            payload['lines'] = data['lines']
        return 'board_present', payload
    if kind == 'details':
        return 'deck_fields', {'values': {f: v[0] for f, v in data.items() if f in DECK_FIELDS}}
    if kind == 'cover_image':
        return 'deck_fields', {'values': {'image_uri': data.get('before_image_uri')}}
    if kind == 'snapshot_restore':
        return 'deck_state', data['before']
    if kind == 'tag_rename':
        return 'tag_fields', {'tag_id': data['tag_id'], 'name': data['old']}
    raise DeckEditError(_('This change cannot be undone.'))


# --- which event can be undone or redone ---------------------------------------------------

def _effective(events) -> dict[int, bool]:
    """{event id: True if the event is currently reverted}. An event is reverted when its reverting
    event exists and has not been reverted itself."""
    by_id = {e.id: e for e in events}
    memo: dict[int, bool] = {}
    return {e.id: _reverted_cached(e, by_id, memo) for e in events}


def _reverted_cached(event, by_id, memo) -> bool:
    if event.id in memo:
        return memo[event.id]
    reverter = by_id.get(event.reverted_by) if event.reverted_by else None
    result = reverter is not None and not _reverted_cached(reverter, by_id, memo)
    memo[event.id] = result
    return result


def is_redo_event(event: DeckEvent) -> bool:
    """An 'undo' event that re-applied a change (it reverted a plain undo)."""
    return event.kind == UNDO and bool((event.data or {}).get('is_redo'))


def _recent(deck_id: int) -> list[DeckEvent]:
    return list(db.session.scalars(
        sa.select(DeckEvent).where(DeckEvent.deck_id == deck_id)
        .order_by(DeckEvent.id.desc()).limit(HISTORY_DEPTH)))


def undo_targets(deck_id: int) -> dict:
    """``{'undo': event or None, 'redo': event or None}`` for the deck."""
    events = _recent(deck_id)
    reverted = _effective(events)
    undo = redo = None
    fresh_edit_seen = False
    for event in events:
        if event.kind in BARRIER_KINDS:
            break
        if event.kind == UNDO:
            if is_redo_event(event):
                if undo is None and not reverted[event.id]:
                    undo = event
            elif redo is None and not fresh_edit_seen and not reverted[event.id]:
                redo = event
            continue
        if event.kind in UNDOABLE_KINDS and not reverted[event.id]:
            # A change that is in effect. Anything redoable that lies BELOW it in the history
            # is no longer redoable (a fresh edit clears the redo chain).
            fresh_edit_seen = True
            if undo is None:
                undo = event
    return {'undo': undo, 'redo': redo}


# --- describing events ----------------------------------------------------------------------

def describe_event(event: DeckEvent) -> str:
    """A short readable description (translated)."""
    from app.i18n import _
    d = event.data or {}
    k = event.kind
    name = d.get('name') or d.get('board') or ''
    if k == 'card_add':
        return _('Added %(name)s', name=name)
    if k == 'card_quantity':
        return _('Quantity of %(name)s: %(old)s to %(new)s', name=name, old=d.get('old'), new=d.get('new'))
    if k == 'card_remove':
        return _('Removed %(count)s cards', count=d.get('count', 0))
    if k == 'printing_change':
        return _('Printing of %(name)s changed', name=name)
    if k == 'category_set':
        if d.get('name') and d.get('count') == 1:          # one card, from the card popup
            return _('Categories of %(name)s: %(categories)s', name=d['name'],
                     categories=', '.join(d.get('categories') or []) or _('none'))
        return _('Category set on %(count)s cards', count=d.get('count', 0))
    if k == 'category_rename':
        return _('Category %(old)s renamed to %(new)s', old=d.get('old'), new=d.get('new'))
    if k == 'category_remove':
        return _('Category %(name)s removed', name=d.get('name'))
    if k == 'board_move':
        return _('Moved %(count)s cards to %(board)s', count=d.get('count', 0), board=d.get('to'))
    if k == 'card_drop':
        if d.get('to') and d.get('categories') is not None:
            return _('Moved %(name)s to %(board)s, category %(category)s', name=name, board=d.get('to'),
                     category=(d.get('categories') or [_('none')])[0])
        if d.get('to'):
            return _('Moved %(name)s to %(board)s', name=name, board=d.get('to'))
        return _('Categories of %(name)s: %(categories)s', name=name,
                 categories=', '.join(d.get('categories') or []) or _('none'))
    if k == 'board_create':
        return _('Board %(name)s created', name=name)
    if k == 'board_update':
        return _('Board %(name)s changed', name=name)
    if k == 'board_delete':
        return _('Board %(name)s deleted', name=name)
    if k == 'collection_mark':
        if d.get('optimize'):
            return _('Printings optimized (%(count)s cards)', count=d.get('count', 0))
        return _('Collection marking changed')
    if k == 'details':
        return _('Deck details changed: %(fields)s', fields=', '.join(f for f in d if f in DECK_FIELDS))
    if k == 'cover_image':
        return _('Cover image changed')
    if k == 'commander':
        new = (d.get('commander') or [None, None])[1]
        return _('Commander changed to %(name)s', name=new) if new else _('Partner changed')
    if k == 'snapshot_restore':
        return _('Snapshot %(name)s restored', name=d.get('snapshot') or '')
    if k == UNDO:
        return (_('Redone: %(what)s', what=d.get('label', '')) if d.get('is_redo')
                else _('Undone: %(what)s', what=d.get('label', '')))
    if k == 'tag_add':
        return _('Tag %(tag)s added to %(count)s cards', tag=d.get('tag'), count=d.get('count', 0))
    if k == 'tag_remove':
        return _('Tag %(tag)s removed from %(count)s cards', tag=d.get('tag'), count=d.get('count', 0))
    if k == 'tag_rename':
        return _('Tag %(old)s renamed to %(new)s', old=d.get('old'), new=d.get('new'))
    if k == 'template_board':
        return _('Board %(name)s changed by a board template', name=d.get('board') or '')
    if k == 'import':
        return _('Card list imported')
    if k == 'create':
        return _('Deck created')
    if k == 'new_commander':
        return _('Deck created with a new commander')
    if k == 'clone':
        return _('Deck copied from another deck')
    if k == 'detach':
        return _('Deck detached from its source')
    return d.get('details') or k


# --- revert, undo, redo, restore ---------------------------------------------------------------

def revert_event(deck, user, event: DeckEvent) -> DeckEvent:
    """Revert one event and record the 'undo' event. Does not commit."""
    from app.i18n import _
    if not can_edit(deck, user):
        raise DeckEditError(_('You are not allowed to edit this deck.'))
    if event.deck_id != deck.id:
        raise DeckEditError(_('This change can no longer be undone.'))
    if is_linked(deck) and event.kind not in LINKED_OK_KINDS and not (
            event.kind == UNDO and (event.data or {}).get('handler') in ('deck_fields', 'board_fields',
                                                                          'board_present', 'board_absent')):
        raise DeckEditError(_('This deck is linked to its source. Detach it to edit its cards.'))
    handler_name, payload = _event_action(event)
    next_handler, next_payload = HANDLERS[handler_name](deck, payload)
    is_redo = event.kind == UNDO and not (event.data or {}).get('is_redo')
    undo_event = record_event(deck.id, UNDO, {
        'of': event.id, 'of_kind': event.kind, 'is_redo': is_redo, 'label': describe_event(event),
        'handler': next_handler, 'payload': next_payload})
    db.session.flush()
    event.reverted_by = undo_event.id
    db.session.flush()
    return undo_event


@commander_guarded
def undo(deck, user) -> DeckEvent:
    from app.i18n import _
    target = undo_targets(deck.id)['undo']
    if target is None:
        raise DeckEditError(_('There is nothing to undo.'))
    return revert_event(deck, user, target)


@commander_guarded
def redo(deck, user) -> DeckEvent:
    from app.i18n import _
    target = undo_targets(deck.id)['redo']
    if target is None:
        raise DeckEditError(_('There is nothing to redo.'))
    return revert_event(deck, user, target)


CHANGE_LIST_LIMIT = 30         # how many changes the "Change history" popup lists
_ALL = ('all',)                # a change that may touch anything (an import, a snapshot restore, ...)


def _touched(event: DeckEvent) -> set:
    """What a change touched: card lines, boards, deck fields or tags. Used to see whether two changes meet."""
    d = event.data or {}
    kind = event.kind
    if kind in LINE_KINDS:
        states = (d.get('before') or {}).get('lines', [])
        keys = {('line', st['line_id']) for st in states if st.get('line_id')}
        # The same card on the same board also counts, so redoing an old "add" cannot make a second line of a
        # card that was added again meanwhile.
        keys |= {('card', st.get('board'), st['name'].lower()) for st in states if st.get('name')}
        if kind == 'card_add' and d.get('name') and d.get('board'):
            keys.add(('card', d['board'], d['name'].lower()))
        return keys or {_ALL}
    if kind in ('board_create', 'board_update'):
        return {('board', d['board_id'])} if d.get('board_id') else {_ALL}
    if kind == 'details':
        return {('deck', f) for f in d if f in DECK_FIELDS} or {_ALL}
    if kind == 'cover_image':
        return {('deck', 'image_uri')}
    if kind == 'tag_rename':
        return {('tag', d['tag_id'])} if d.get('tag_id') else {_ALL}
    return {_ALL}              # board_delete moves lines, snapshot_restore replaces everything, imports, ...


def _meet(a: set, b: set) -> bool:
    return bool(a & b) or _ALL in a or _ALL in b


def _change_states(deck_id: int) -> list[dict]:
    """Every change in the recent history, newest first, with whether it can be undone or redone on its own.

    A change is undone by itself, not as a rollback: it can be undone when no newer change that is still in
    effect touches the same cards, boards or deck fields (that one would have to be undone first). An undone
    change can be redone under the same condition, looking at what happened after its undo.
    """
    events = _recent(deck_id)
    reverted = _effective(events)
    by_id = {e.id: e for e in events}
    in_effect: list[tuple[int, set]] = []       # newer changes that are in effect: (event id, what they touched)
    rows: list[dict] = []
    for event in events:                         # newest first
        if event.kind == UNDO:
            continue
        barrier = event.kind in BARRIER_KINDS
        if not barrier and event.kind not in UNDOABLE_KINDS:
            continue
        touched = _touched(event) if not barrier else {_ALL}
        gone = (not barrier) and bool(reverted[event.id])
        row = {'id': event.id, 'event': event, 'text': describe_event(event), 'at': event.created_at,
               'user_id': event.user_id, 'barrier': barrier, 'deprecated': gone, 'touched': touched,
               'can_undo': False, 'can_redo': False, 'blocked': False}
        if gone:
            undo_event = by_id.get(event.reverted_by)
            since = undo_event.id if undo_event is not None else event.id
            row['redo_event_id'] = since
            row['blocked'] = any(i > since and _meet(touched, t) for i, t in in_effect)
            row['can_redo'] = undo_event is not None and not row['blocked']
        elif not barrier:
            row['blocked'] = any(_meet(touched, t) for _i, t in in_effect)
            row['can_undo'] = not row['blocked']
        if not gone:
            in_effect.append((event.id, touched))
        rows.append(row)
    return rows


def change_list(deck_id: int) -> list[dict]:
    """The latest changes of a deck for the "Change history" popup, newest first.

    ``deprecated`` marks a change that is currently undone. ``can_undo`` / ``can_redo`` say whether that one
    change can be undone or redone by itself; ``blocked`` that a newer change touching the same cards stands in
    the way. Imports and the like are listed as ``barrier``.
    """
    return [{k: v for k, v in row.items() if k not in ('event', 'touched', 'redo_event_id')}
            for row in _change_states(deck_id)[:CHANGE_LIST_LIMIT]]


@commander_guarded
def undo_single(deck, user, event_id: int) -> int:
    """Undo exactly one change, leaving every other change as it is. Returns 1."""
    from app.i18n import _
    row = next((r for r in _change_states(deck.id) if r['id'] == event_id), None)
    if row is None or row['barrier']:
        raise DeckEditError(_('This change can no longer be undone.'))
    if row['deprecated']:
        raise DeckEditError(_('This change is already undone.'))
    if row['blocked']:
        raise DeckEditError(_('A newer change touches the same cards. Undo that one first.'))
    revert_event(deck, user, row['event'])
    return 1


@commander_guarded
def redo_single(deck, user, event_id: int) -> int:
    """Redo exactly one undone change. Returns 1."""
    from app.i18n import _
    row = next((r for r in _change_states(deck.id) if r['id'] == event_id), None)
    if row is None or row['barrier']:
        raise DeckEditError(_('This change can no longer be redone.'))
    if not row['deprecated']:
        raise DeckEditError(_('This change is not undone.'))
    if row['blocked'] or not row['can_redo']:
        raise DeckEditError(_('A newer change touches the same cards, so this cannot be redone.'))
    revert_event(deck, user, db.session.get(DeckEvent, row['event'].reverted_by))
    return 1


def changes_to_restore(deck_id: int, event_id: int) -> int:
    """How many undo steps "restore to this state" at ``event_id`` needs; raises when blocked."""
    from app.i18n import _
    events = _recent(deck_id)
    if not any(e.id == event_id for e in events):
        raise DeckEditError(_('This state is too old to restore.'))
    reverted = _effective(events)
    steps = 0
    for event in events:
        if event.id <= event_id:
            break
        if event.kind in BARRIER_KINDS:
            raise DeckEditError(_('An import or a change that cannot be undone lies in between.'))
        if event.kind in UNDOABLE_KINDS and not reverted[event.id]:
            steps += 1
        elif event.kind == UNDO and is_redo_event(event) and not reverted[event.id]:
            steps += 1
    return steps


@commander_guarded
def restore_to(deck, user, event_id: int) -> int:
    """Undo every change newer than ``event_id``, newest first. All or nothing. Returns the steps."""
    from app.i18n import _
    changes_to_restore(deck.id, event_id)
    steps = 0
    for _step in range(HISTORY_DEPTH):
        target = undo_targets(deck.id)['undo']
        if target is None or target.id <= event_id:
            break
        revert_event(deck, user, target)
        steps += 1
    else:
        raise DeckEditError(_('This state is too old to restore.'))
    return steps
