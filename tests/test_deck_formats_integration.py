"""Spec S9: the commander lock, the new deck with another commander, the points list parser."""
from datetime import date
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardFace, ColorIdentity, Deck, DeckBoard,
                        DeckComponent, DeckComponentCategory, DeckEvent, Game, Participant, Player, User)
from app.services import deck_card_service as svc
from app.services.deck_board_service import move_lines
from app.services.deck_commander_service import new_deck_with_commander
from app.services.deck_edit_service import DeckCommanderLocked, DeckEditError
from scripts.format_lists import parse_points_page, plausible, run_formats_phase

from tests.split_helpers import STATS_MODELS

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, Participant, Game, *STATS_MODELS, DeckBoard, Deck,
          CardColorIdentity, CardFace, Card, User, Player, ColorIdentity)


def _card(id, name, type_line="Land"):
    _db.session.add(Card(id=id, oracle_id="o-" + id, name=name, type_line=type_line, layout="normal",
                         set_code="x", set_name="X", rarity="common", released_at=date(2020, 1, 1), lang="en"))


@pytest.fixture()
def base(app):
    """Alice's Commander deck 1 (commander Leader on the commander board, a Forest in the main deck)."""
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        user = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="user")
        user.set_password("pw")
        bob = User(id=2, username="bob", email="b@e.com", player_id=2, active=True, role="user")
        bob.set_password("pw")
        _db.session.add_all([user, bob, Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="G", amount=1), ColorIdentity(name="R", amount=1)])
        _card("forest", "Forest", "Basic Land — Forest")
        _card("leader", "Leader", "Legendary Creature — Elf")
        _card("boss", "Other Boss", "Legendary Creature — Goblin")
        _db.session.add_all([
            Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G"),
            Deck(id=2, name="Bobs", commander="B", player_id=2, active=True, color_identity="G")])
        _db.session.commit()
        deck = _db.session.get(Deck, 1)
        user = _db.session.get(User, 1)
        svc.add_card(deck, user, "Forest", quantity=3)
        svc.add_card(deck, user, "Leader", board=_board(1, "commander"))
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _board(deck_id, kind):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))


def _deck(id=1):
    return _db.session.get(Deck, id)


def _alice():
    return _db.session.get(User, 1)


def _add_game():
    """A game of decks 1 and 2: it is recorded with their linked statistics decks (decoupling plan 12)."""
    from tests.split_helpers import link_stats_decks
    link_stats_decks(1, 2, commit=False)
    _db.session.add(Game(id=1, date=date(2026, 1, 1), winner_id=1, cedh=False))
    _db.session.flush()
    _db.session.add_all([Participant(game_id=1, player_id=1, deck_id=1),
                         Participant(game_id=1, player_id=2, deck_id=2)])
    _db.session.commit()


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, user_id))


# --- commander lock --------------------------------------------------------------------------------

def test_a_deck_without_games_may_change_its_commander_board(app, base):
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))   # no lock yet
    _db.session.commit()
    on_board = [l.name for l in _db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.board_id == _board(1, "commander").id))]
    assert "Other Boss" in on_board


def test_a_locked_deck_refuses_another_commander_on_the_board(app, base):
    _add_game()
    with pytest.raises(DeckCommanderLocked):
        svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.rollback()


def test_a_locked_deck_refuses_moving_a_card_to_the_commander_board(app, base):
    _add_game()
    forest = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Forest",
                                                               DeckComponent.deck_id == 1))
    with pytest.raises(DeckCommanderLocked):
        move_lines(_deck(), _alice(), [forest.id], _board(1, "commander"))
    _db.session.rollback()


def test_a_locked_deck_still_allows_other_edits_and_the_right_commander(app, base):
    _add_game()
    svc.add_card(_deck(), _alice(), "Forest", quantity=2)
    svc.add_card(_deck(), _alice(), "Leader", board=_board(1, "commander"))   # the same commander
    _db.session.commit()
    names = [l.name for l in _db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == 1))]
    assert "Other Boss" not in names


def test_removing_the_commander_from_a_locked_deck_is_not_a_change_of_commander(app, base):
    _add_game()
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Leader"))
    svc.remove_lines(_deck(), _alice(), [line.id])
    _db.session.commit()


def test_the_lock_follows_the_route_with_a_message(app, base):
    _add_game()
    board_id = _board(1, "commander").id
    r = _client(app, 1).post("/decks/1/cards", data={"name": "Other Boss", "board_id": board_id},
                             follow_redirects=True)
    assert r.status_code == 200
    assert b"cannot be changed" in r.data
    names = [l.name for l in _db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == 1))]
    assert "Other Boss" not in names


def test_other_formats_are_not_locked(app, base):
    _add_game()
    deck = _deck()
    deck.format = "Pauper"
    _db.session.commit()
    svc.add_card(deck, _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()


# --- a new deck with another commander -------------------------------------------------------------------

def test_new_deck_with_another_commander(app, base):
    _add_game()
    copy = new_deck_with_commander(_deck(), _alice(), commander="Other Boss", partner=None, color_identity="R")
    _db.session.commit()
    assert copy.id != 1 and copy.name == "Elves (Other Boss)"
    assert copy.commander == "Other Boss" and copy.color_identity == "R" and copy.status == "building"
    on_board = [l.name for l in _db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.board_id == _board(copy.id, "commander").id))]
    assert on_board == ["Other Boss"]
    assert "Forest" in [l.name for l in _db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.deck_id == copy.id))]
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(Participant)
                              .where(Participant.deck_id == copy.id)) == 0
    # The old deck is untouched
    old = _deck()
    assert old.commander == "Leader" and old.name == "Elves"
    assert [l.name for l in _db.session.scalars(
        sa.select(DeckComponent).where(DeckComponent.board_id == _board(1, "commander").id))] == ["Leader"]


def test_new_deck_name_is_made_free_and_unknown_commander_is_refused(app, base):
    first = new_deck_with_commander(_deck(), _alice(), commander="Other Boss", partner=None, color_identity="R")
    _db.session.commit()
    second = new_deck_with_commander(_deck(), _alice(), commander="Other Boss", partner=None, color_identity="R")
    assert second.name != first.name
    with pytest.raises(DeckEditError):
        new_deck_with_commander(_deck(), _alice(), commander="No Such Card", partner=None, color_identity="R")
    _db.session.rollback()


def test_only_the_owner_can_make_a_new_commander_deck(app, base):
    with pytest.raises(DeckEditError):
        new_deck_with_commander(_deck(), _db.session.get(User, 2), commander="Other Boss", partner=None,
                                color_identity="R")
    _db.session.rollback()


def test_new_commander_page_warns_and_needs_the_confirmation(app, base):
    _add_game()
    client = _client(app, 1)
    page = client.get("/decks/1/new-commander")
    assert page.status_code == 200 and b"new-commander-warning" in page.data
    before = _db.session.scalar(sa.select(sa.func.count()).select_from(Deck))
    client.post("/decks/1/new-commander", data={"commander": "Other Boss", "color_identity": "R"})
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(Deck)) == before
    r = client.post("/decks/1/new-commander", data={"commander": "Other Boss", "color_identity": "R",
                                                    "confirm": "y"})
    assert r.status_code == 302
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(Deck)) == before + 1


def test_new_commander_page_needs_login(app, base):
    assert app.test_client().get("/decks/1/new-commander").status_code == 302


def test_new_commander_page_is_for_the_owner_only(app, base):
    assert _client(app, 2).get("/decks/1/new-commander").status_code == 403


def test_overview_and_card_edit_page_show_the_rules_summary(app, base):
    client = _client(app, 1)
    page = client.get("/decks/overview/1")
    assert page.status_code == 200 and b'id="dv-rules"' in page.data
    assert b'id="dv-rules"' in client.get("/decks/1/cards/edit").data


# --- the points list ------------------------------------------------------------------------------------

SAMPLE = """<table><thead><tr><th>Card Name</th><th>Points</th><th>Colors</th></tr></thead><tbody>
<tr><td>Sol Ring</td><td>3</td><td>Colourless</td></tr>
<tr><td>Thassa&#8217;s Oracle</td><td>4</td><td>Blue</td></tr>
<tr><td>Not a number</td><td>x</td><td>-</td></tr>
<tr><td>  Mana   Crypt </td><td>5</td><td>Colourless</td></tr>
</tbody></table>"""


def test_points_page_is_parsed():
    assert parse_points_page(SAMPLE) == {"Sol Ring": 3, "Thassa's Oracle": 4, "Mana Crypt": 5}
    assert parse_points_page("<p>no table</p>") == {}
    assert parse_points_page("") == {}


def test_points_list_is_trusted_only_when_plausible():
    assert not plausible(0, 40)
    assert not plausible(9, 0)
    assert plausible(45, 0)
    assert plausible(45, 46)
    assert not plausible(20, 46)


def test_a_failed_fetch_keeps_the_stored_list():
    conn = MagicMock()

    def broken():
        raise RuntimeError("site down")

    run_formats_phase(conn, fetch=broken)      # must not raise
    conn.rollback.assert_called()
    conn.commit.assert_not_called()


def test_an_implausible_list_replaces_nothing():
    conn = MagicMock()
    conn.cursor.return_value.fetchone.return_value = (46,)
    run_formats_phase(conn, fetch=lambda: SAMPLE)    # 3 rows read against 46 stored
    conn.commit.assert_not_called()
    executed = " ".join(str(c) for c in conn.cursor.return_value.execute.call_args_list)
    assert "DELETE" not in executed
