"""Deck tag source (spec S4b, Requirement 15.2, migration 003).

Imports replace only tags with source 'import'; tags the owner added (source
'user') survive every import, and an imported name equal to a user tag stays
a single 'user' row.
"""
import pytest

from app import db as _db
from app.models import ColorIdentity, Deck, DeckTag, Player, TAG_SOURCE_IMPORT, TAG_SOURCE_USER
from app.third_party_data.deckbuilder import replace_import_tags


@pytest.fixture()
def deck(app):
    with app.app_context():
        for m in (DeckTag, Deck, Player, ColorIdentity):
            _db.session.query(m).delete()
        _db.session.add_all([Player(id=1, name="Alice"), ColorIdentity(name="G", amount=1)])
        _db.session.add(Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True,
                             color_identity="G"))
        _db.session.commit()
        yield 1
        _db.session.rollback()
        for m in (DeckTag, Deck, Player, ColorIdentity):
            _db.session.query(m).delete()
        _db.session.commit()


def _tags(deck_id):
    return sorted((t.tag, t.source) for t in _db.session.query(DeckTag).filter_by(deck_id=deck_id))


def test_existing_rows_default_to_import(deck):
    _db.session.add(DeckTag(deck_id=deck, tag="Old"))
    _db.session.commit()
    assert _tags(deck) == [("Old", TAG_SOURCE_IMPORT)]


def test_import_replaces_imported_tags_only(deck):
    _db.session.add_all([DeckTag(deck_id=deck, tag="Old import", source=TAG_SOURCE_IMPORT),
                         DeckTag(deck_id=deck, tag="My tag", source=TAG_SOURCE_USER)])
    _db.session.commit()

    written = replace_import_tags(deck, [" Tokens ", "Tokens", "", "Elves"])
    _db.session.commit()

    assert written == 2
    assert _tags(deck) == [("Elves", TAG_SOURCE_IMPORT), ("My tag", TAG_SOURCE_USER),
                           ("Tokens", TAG_SOURCE_IMPORT)]


def test_user_tag_with_same_text_stays_user(deck):
    _db.session.add(DeckTag(deck_id=deck, tag="Combo", source=TAG_SOURCE_USER))
    _db.session.commit()

    replace_import_tags(deck, ["Combo", "Ramp"])
    _db.session.commit()
    replace_import_tags(deck, ["Combo", "Ramp"])   # second import: no duplicates, no error
    _db.session.commit()

    assert _tags(deck) == [("Combo", TAG_SOURCE_USER), ("Ramp", TAG_SOURCE_IMPORT)]


def test_import_without_tags_keeps_user_tags(deck):
    _db.session.add_all([DeckTag(deck_id=deck, tag="Gone", source=TAG_SOURCE_IMPORT),
                         DeckTag(deck_id=deck, tag="Kept", source=TAG_SOURCE_USER)])
    _db.session.commit()

    replace_import_tags(deck, [])
    _db.session.commit()

    assert _tags(deck) == [("Kept", TAG_SOURCE_USER)]
