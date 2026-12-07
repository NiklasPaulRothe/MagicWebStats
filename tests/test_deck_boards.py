"""Spec S5b: boards replace the in_deck flag (which stays, following the board)."""
import pytest
import sqlalchemy as sa

from app import db as _db
from app.models import (BOARD_COMMANDER, BOARD_CUSTOM, BOARD_MAIN, BOARD_MAYBE, BOARD_SIDE, ColorIdentity,
                        Deck, DeckBoard, DeckComponent, Player)
from app.third_party_data.deckbuilder import (MOXFIELD_BOARDS, archidekt_board, board_for,
                                              manabox_board)

MODELS = (DeckComponent, DeckBoard, Deck, Player, ColorIdentity)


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
        yield 1
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _boards(deck_id):
    return {b.kind: b for b in _db.session.scalars(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id))}


def test_new_deck_gets_default_boards(deck):
    boards = _boards(deck)
    assert set(boards) == {"main", "commander", "companion", "side", "maybe"}
    assert [k for k, b in sorted(boards.items(), key=lambda kv: kv[1].position)] == \
        ["main", "commander", "companion", "side", "maybe"]
    counting = {k for k, b in boards.items() if b.counts_deck}
    assert counting == {"main", "commander", "companion"}
    assert all(b.counts_price == b.counts_deck for b in boards.values())


def test_line_without_board_gets_main_or_maybe(deck):
    _db.session.add_all([DeckComponent(deck_id=deck, name="A", count=1, in_deck=True),
                         DeckComponent(deck_id=deck, name="B", count=1, in_deck=False)])
    _db.session.commit()
    boards = _boards(deck)
    a = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "A"))
    b = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "B"))
    assert a.board_id == boards["main"].id and a.in_deck is True
    assert b.board_id == boards["maybe"].id and b.in_deck is False


def test_in_deck_follows_the_board(deck):
    boards = _boards(deck)
    line = DeckComponent(deck_id=deck, name="C", count=1, board_id=boards["side"].id, in_deck=True)
    _db.session.add(line)
    _db.session.commit()
    assert line.in_deck is False                     # sideboard does not count
    line.board_id = boards["commander"].id
    _db.session.commit()
    _db.session.expire_all()
    assert _db.session.get(DeckComponent, line.id).in_deck is True


def test_board_for_creates_custom_boards_once(deck):
    first = board_for(deck, BOARD_CUSTOM, "Tokens")
    again = board_for(deck, BOARD_CUSTOM, "Tokens")
    _db.session.commit()
    assert first.id == again.id
    assert first.counts_deck is False and first.counts_price is False
    assert first.position > max(b.position for b in _boards(deck).values() if b.kind != BOARD_CUSTOM)
    assert board_for(deck, BOARD_SIDE).kind == BOARD_SIDE


def test_board_for_creates_missing_defaults_for_old_decks(deck):
    _db.session.query(DeckBoard).delete()
    _db.session.commit()
    assert board_for(deck, BOARD_MAIN).kind == BOARD_MAIN
    assert len(_boards(deck)) == 5


@pytest.mark.parametrize("category,included,expected", [
    ("Commander", True, BOARD_COMMANDER),
    ("commander", False, BOARD_COMMANDER),
    ("Sideboard", True, BOARD_SIDE),            # imported now, never counted
    ("Ramp", True, BOARD_MAIN),
    ("Maybeboard", False, BOARD_MAYBE),
    (None, False, BOARD_MAYBE),
])
def test_archidekt_mapping(category, included, expected):
    assert archidekt_board(category, included) == (expected, None)


def test_moxfield_mapping_covers_every_board():
    assert MOXFIELD_BOARDS["commanders"] == ("commander", None)
    assert MOXFIELD_BOARDS["companions"] == ("companion", None)
    assert MOXFIELD_BOARDS["signatureSpells"] == ("main", None)
    assert MOXFIELD_BOARDS["sideboard"] == ("side", None)
    assert MOXFIELD_BOARDS["maybeboard"] == ("maybe", None)
    assert {MOXFIELD_BOARDS[b] for b in ("attractions", "stickers", "tokens")} == \
        {("custom", "Attractions"), ("custom", "Stickers"), ("custom", "Tokens")}


@pytest.mark.parametrize("code,expected", [
    (0, ("commander", None)), (1, ("commander", None)), (2, ("main", None)), (3, ("main", None)),
    (4, ("side", None)), (5, ("maybe", None)), (9, None)])
def test_manabox_mapping(code, expected):
    assert manabox_board(code) == expected
