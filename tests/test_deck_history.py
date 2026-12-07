"""Spec S5c: deck events, card lists stored with versions, diffs."""
import pytest
import sqlalchemy as sa

from app import db as _db
from app.models import (ColorIdentity, Deck, DeckBoard, DeckComponent, DeckEvent, DeckVersionCard,
                        DeckVersionHistory, Player)
from app.services.deck_history import (diff_is_empty, diff_lines, record_event, records_import,
                                       snapshot_lines, version_changes)
from app.services.deck_service import version_change, version_patch

MODELS = (DeckVersionCard, DeckVersionHistory, DeckEvent, DeckComponent, DeckBoard, Deck, Player,
          ColorIdentity)


@pytest.fixture()
def deck(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.add_all([Player(id=1, name="Alice"), ColorIdentity(name="G", amount=1)])
        _db.session.flush()
        _db.session.add(Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True,
                             color_identity="G"))
        _db.session.commit()
        yield _db.session.get(Deck, 1)
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _add(deck_id, name, count=1):
    _db.session.add(DeckComponent(deck_id=deck_id, name=name, count=count, in_deck=True))
    _db.session.flush()


def _line(board, name, count):
    return {'board_kind': 'main', 'board_name': board, 'card_id': None, 'name': name,
            'count': count, 'finish': None, 'language': None}


def test_diff_lines():
    old = [_line('Mainboard', 'A', 1), _line('Mainboard', 'B', 2), _line('Mainboard', 'C', 1)]
    new = [_line('Mainboard', 'A', 1), _line('Mainboard', 'B', 3), _line('Mainboard', 'D', 1)]
    diff = diff_lines(old, new)
    assert [c['name'] for c in diff['added']] == ['D']
    assert [c['name'] for c in diff['removed']] == ['C']
    assert diff['changed'] == [{'board': 'Mainboard', 'name': 'B', 'old': 2, 'new': 3}]
    assert diff_is_empty(diff_lines(old, old))


def test_record_event_without_user(deck):
    event = record_event(deck.id, 'deck_pin', {'details': 'x'})
    _db.session.commit()
    assert event.user_id is None
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent)) == 1
    assert record_event(None, 'deck_pin') is None


def test_version_stores_card_list(deck):
    _add(deck.id, 'A')
    _add(deck.id, 'B', 2)
    version_change(deck, 'first')
    _db.session.commit()
    entry = _db.session.scalar(sa.select(DeckVersionHistory))
    assert sorted((c.name, c.count) for c in entry.cards) == [('A', 1), ('B', 2)]


def test_version_changes_against_previous_list(deck):
    _add(deck.id, 'A')
    version_change(deck, 'one')
    _db.session.commit()
    _add(deck.id, 'B')
    version_patch(deck, 'two')
    _db.session.commit()
    older = DeckVersionHistory(deck_id=deck.id, change_type='change', previous_version=1,
                               previous_patch=0, previous_change=0, new_version=1, new_patch=0,
                               new_change=0)
    _db.session.add(older)
    _db.session.commit()
    history = list(_db.session.scalars(
        sa.select(DeckVersionHistory).order_by(DeckVersionHistory.id.desc())))
    changes = version_changes(history)
    assert changes[older.id] is None                         # old row: no list recorded
    by_comment = {h.comment: h for h in history}
    assert [c['name'] for c in changes[by_comment['one'].id]['added']] == ['A']
    assert [c['name'] for c in changes[by_comment['two'].id]['added']] == ['B']


def test_import_records_event_with_diff(deck):
    _add(deck.id, 'Old')
    board = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id,
                                                            DeckBoard.kind == 'main'))

    @records_import
    def loader(site_id, deck_id):
        _db.session.query(DeckComponent).filter_by(deck_id=deck_id).delete()
        _db.session.add(DeckComponent(deck_id=deck_id, name='New', count=1, in_deck=True,
                                      board_id=board.id))
        _db.session.flush()

    loader('abc', deck.id)
    _db.session.commit()
    event = _db.session.scalar(sa.select(DeckEvent))
    assert event.kind == 'import'
    assert event.data['added_total'] == 1 and event.data['removed_total'] == 1
    assert [c['name'] for c in snapshot_lines(deck.id)] == ['New']


def test_import_without_change_records_nothing(deck):
    _add(deck.id, 'Same')

    @records_import
    def loader(site_id, deck_id):
        return None

    loader('abc', deck.id)
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent)) == 0
