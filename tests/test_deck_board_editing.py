"""Spec S6b: boards - create, switches, hide, delete, move cards; readers follow the board flags."""
import re
from pathlib import Path

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardFace, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckEvent, Player, User)
from app.services.deck_board_service import (COMMANDER_ZONE_LIMIT, MAX_BOARDS, MAX_MOVE_LINES,
                                             create_board, delete_board, move_lines, update_board)
from app.services.deck_edit_service import DeckEditError
from app.services.deck_view_service import build_deck_entries, deck_price_total, price_summary
from app.services.my_decks_service import deck_prices

ROOT = Path(__file__).resolve().parent.parent
MODELS = (AuditLog, DeckEvent, DeckComponent, DeckBoard, Deck, CardFace, Card, User, Player, ColorIdentity)


def _user(id, name, player_id, role="user"):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role=role)
    user.set_password("pw")
    return user


@pytest.fixture()
def base(app):
    """Alice (owner of deck 1, a Commander deck), Bob, Ada (admin)."""
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([
            _user(1, "alice", 1), _user(2, "bob", 2), _user(4, "ada", 4, "admin"),
            Player(id=1, name="Alice"), Player(id=2, name="Bob"), Player(id=4, name="Ada"),
            ColorIdentity(name="G", amount=1)])
        _db.session.add(Card(id="c1", oracle_id="o1", name="Forest", type_line="Land", layout="normal",
                             set_code="x", set_name="X", rarity="common", price_eur=1.5))
        _db.session.flush()
        _db.session.add_all([
            Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G"),
            Deck(id=2, name="Bobs", commander="B", player_id=2, active=True, color_identity="G")])
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _u(id):
    return _db.session.get(User, id)


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_u(user_id))


def _board(deck_id, kind, name=None):
    query = sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == kind)
    if name:
        query = query.where(DeckBoard.name == name)
    return _db.session.scalar(query)


def _line(name="Forest", kind="main", deck_id=1, count=1, **kw):
    line = DeckComponent(deck_id=deck_id, name=name, count=count, board_id=_board(deck_id, kind).id,
                         card_id=kw.pop("card_id", None), **kw)
    _db.session.add(line)
    _db.session.commit()
    return line


# --- create (Requirement 3) -------------------------------------------------------

def test_create_board_counts_toward_nothing(app, base):
    board = create_board(_db.session.get(Deck, 1), _u(1), "  Upgrades ")
    _db.session.commit()
    assert (board.name, board.kind, board.counts_deck, board.counts_price, board.hidden) \
        == ("Upgrades", "custom", False, False, False)
    assert _db.session.scalar(sa.select(DeckEvent.kind).where(DeckEvent.kind == "board_create"))


@pytest.mark.parametrize("name", ["", "   ", "x" * 101, "mainboard", "MAINBOARD"])
def test_create_board_rejects_bad_names(app, base, name):
    with pytest.raises(DeckEditError):
        create_board(_db.session.get(Deck, 1), _u(1), name)


def test_board_limit(app, base):
    deck = _db.session.get(Deck, 1)
    for i in range(MAX_BOARDS - 5):                         # five default boards exist
        create_board(deck, _u(1), f"B{i}")
    with pytest.raises(DeckEditError):
        create_board(deck, _u(1), "one too many")


@pytest.mark.parametrize("user_id", [2, 4])                  # another user, even an admin
def test_only_the_owner_changes_boards(app, base, user_id):
    deck = _db.session.get(Deck, 1)
    with pytest.raises(DeckEditError):
        create_board(deck, _u(user_id), "Mine")
    with pytest.raises(DeckEditError):
        update_board(deck, _u(user_id), _board(1, "main"), hidden=True)


# --- switches, hide, rename (Requirement 3, Q1) -------------------------------------

def test_counts_deck_on_a_custom_board_moves_in_deck_with_it(app, base):
    deck = _db.session.get(Deck, 1)
    board = create_board(deck, _u(1), "Tech")
    line = _line()
    move_lines(deck, _u(1), [line.id], board)
    _db.session.commit()
    assert line.in_deck is False
    changed = update_board(deck, _u(1), board, counts_deck=True)
    _db.session.commit()
    _db.session.refresh(line)
    assert changed == {"counts_deck": [False, True]} and line.in_deck is True


def test_default_boards_keep_name_and_counts_deck_but_may_change_price_and_hide(app, base):
    deck = _db.session.get(Deck, 1)
    side = _board(1, "side")
    with pytest.raises(DeckEditError):
        update_board(deck, _u(1), side, name="Other")
    with pytest.raises(DeckEditError):
        update_board(deck, _u(1), side, counts_deck=True)
    changed = update_board(deck, _u(1), side, counts_price=True, hidden=True)
    assert changed == {"counts_price": [False, True], "hidden": [False, True]}


def test_rename_custom_board_and_name_clash(app, base):
    deck = _db.session.get(Deck, 1)
    a, b = create_board(deck, _u(1), "A"), create_board(deck, _u(1), "B")
    update_board(deck, _u(1), a, name="A2")
    assert a.name == "A2"
    with pytest.raises(DeckEditError):
        update_board(deck, _u(1), b, name="a2")


def test_a_board_of_another_deck_is_not_found(app, base):
    other = _board(2, "main")
    with pytest.raises(DeckEditError):
        update_board(_db.session.get(Deck, 1), _u(1), other, hidden=True)


# --- move (Requirement 2) ------------------------------------------------------------

def test_move_keeps_everything_but_the_board(app, base):
    deck = _db.session.get(Deck, 1)
    line = _line(card_id="c1", physical_status="in_deck", physical_finish="Foil")
    moved = move_lines(deck, _u(1), [line.id], _board(1, "side"))
    _db.session.commit()
    assert moved == 1
    assert (line.board_id, line.in_deck) == (_board(1, "side").id, False)
    assert (line.card_id, line.physical_status, line.physical_finish) == ("c1", "in_deck", "Foil")
    event = _db.session.scalar(sa.select(DeckEvent).where(DeckEvent.kind == "board_move"))
    assert event.data["to"] == "Sideboard" and event.data["cards"] == ["Forest"]


def test_move_to_the_same_board_does_nothing(app, base):
    line = _line()
    assert move_lines(_db.session.get(Deck, 1), _u(1), [line.id], _board(1, "main")) == 0
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent)) == 0


def test_cannot_move_a_foreign_line_or_nothing(app, base):
    deck = _db.session.get(Deck, 1)
    foreign = _line(deck_id=2)
    with pytest.raises(DeckEditError):
        move_lines(deck, _u(1), [foreign.id], _board(1, "side"))
    with pytest.raises(DeckEditError):
        move_lines(deck, _u(1), [], _board(1, "side"))
    assert foreign.board_id == _board(2, "main").id


def test_move_request_limit(app, base):
    with pytest.raises(DeckEditError):
        move_lines(_db.session.get(Deck, 1), _u(1), list(range(1, MAX_MOVE_LINES + 2)), _board(1, "side"))


def test_commander_zone_holds_two_lines_in_a_commander_deck(app, base):
    deck = _db.session.get(Deck, 1)
    lines = [_line(name=f"C{i}") for i in range(COMMANDER_ZONE_LIMIT + 1)]
    move_lines(deck, _u(1), [l.id for l in lines[:2]], _board(1, "commander"))
    with pytest.raises(DeckEditError):
        move_lines(deck, _u(1), [lines[2].id], _board(1, "commander"))


def test_no_commander_zone_in_other_formats(app, base):
    deck = _db.session.get(Deck, 1)
    deck.format = "Pauper"
    line = _line()
    with pytest.raises(DeckEditError):
        move_lines(deck, _u(1), [line.id], _board(1, "commander"))


# --- delete (Requirement 3.3) ---------------------------------------------------------

def test_delete_board_moves_cards_first(app, base):
    deck = _db.session.get(Deck, 1)
    board = create_board(deck, _u(1), "Temp")
    line = _line()
    move_lines(deck, _u(1), [line.id], board)
    with pytest.raises(DeckEditError):
        delete_board(deck, _u(1), board, None)               # cards need a target
    assert delete_board(deck, _u(1), board, _board(1, "maybe")) == 1
    _db.session.commit()
    assert _db.session.get(DeckBoard, board.id) is None
    assert _db.session.get(DeckComponent, line.id).board_id == _board(1, "maybe").id


def test_delete_empty_board_and_default_boards_stay(app, base):
    deck = _db.session.get(Deck, 1)
    board = create_board(deck, _u(1), "Empty")
    assert delete_board(deck, _u(1), board, None) == 0
    with pytest.raises(DeckEditError):
        delete_board(deck, _u(1), _board(1, "side"), _board(1, "main"))


# --- readers follow the flags (Requirement 4) -----------------------------------------

def test_entries_by_tab_and_prices_follow_the_flags(app, base):
    deck = _db.session.get(Deck, 1)
    _line(card_id="c1", count=2)                              # main: 2 x 1.50
    _line(name="Spare", card_id="c1", kind="side")
    assert [e["name"] for e in build_deck_entries(deck)] == ["Forest"]      # counted
    side = _board(1, "side")
    assert [e["name"] for e in build_deck_entries(deck, board=side.id)] == ["Spare"]
    assert deck_prices([1])[1]["total"] == 3.0
    update_board(deck, _u(1), side, counts_price=True)
    _db.session.commit()
    assert deck_prices([1])[1]["total"] == 4.5
    total = deck_price_total(1)
    assert total["total"] == 4.5 and "Sideboard" in total["boards"]
    entries = build_deck_entries(deck, board=side.id)
    assert price_summary(entries)["total"] == 1.5
    update_board(deck, _u(1), side, counts_price=False)
    assert price_summary(build_deck_entries(deck, board=side.id))["total"] == 0


def test_a_board_that_counts_toward_deck_shows_in_the_counted_tab(app, base):
    deck = _db.session.get(Deck, 1)
    board = create_board(deck, _u(1), "Extra")
    move_lines(deck, _u(1), [_line(name="X").id], board)
    assert build_deck_entries(deck) == []
    update_board(deck, _u(1), board, counts_deck=True)
    assert [e["name"] for e in build_deck_entries(deck)] == ["X"]


def test_no_code_reads_deck_component_in_deck():
    """in_deck is only written (hooks, importers, board service) until a later migration drops it."""
    pattern = re.compile(r"DeckComponent\.in_deck|\.in_deck\.is_|\.in_deck\b(?!\s*=)")
    offenders = []
    for path in (ROOT / "app").rglob("*.py"):
        if path.name == "models.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line) and not line.lstrip().startswith("#"):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert offenders == []


# --- routes (owner only, login) --------------------------------------------------------

def test_boards_page_for_the_owner(app, base):
    body = _client(app, 1).get("/decks/1/boards").get_data(as_text=True)
    assert "Mainboard" in body and "Sideboard" in body


@pytest.mark.parametrize("user_id", [2, 4])
def test_boards_routes_refuse_other_users(app, base, user_id):
    client = _client(app, user_id)
    assert client.get("/decks/1/boards").status_code == 403
    assert client.post("/decks/1/boards", data={"name": "X"}).status_code == 403
    assert client.post(f"/decks/1/boards/{_board(1, 'main').id}/update", data={"hidden": "on"}).status_code == 403
    assert client.post("/decks/1/boards/move", data={"target_board_id": 1}).status_code == 403
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckBoard)
                              .where(DeckBoard.deck_id == 1)) == 5


@pytest.mark.parametrize("method,path", [("get", "/decks/1/boards"), ("post", "/decks/1/boards"),
                                         ("post", "/decks/1/boards/1/update"),
                                         ("post", "/decks/1/boards/1/delete"),
                                         ("post", "/decks/1/boards/move")])
def test_boards_routes_need_login(app, base, method, path):
    r = getattr(app.test_client(), method)(path)
    assert r.status_code in (301, 302, 401) and "login" in (r.headers.get("Location") or "login")


def test_create_update_and_move_through_the_routes(app, base):
    client = _client(app, 1)
    assert client.post("/decks/1/boards", data={"name": "Upgrades"}).status_code == 302
    board = _board(1, "custom", "Upgrades")
    assert board is not None
    line = _line()
    r = client.post("/decks/1/boards/move", data={"target_board_id": board.id, "line_id": [str(line.id)]})
    assert r.status_code == 302
    _db.session.expire_all()
    assert _db.session.get(DeckComponent, line.id).board_id == board.id
    client.post(f"/decks/1/boards/{board.id}/update",
                data={"name": "Upgrades", "counts_deck": "on", "counts_price": "on"})
    _db.session.expire_all()
    board = _db.session.get(DeckBoard, board.id)
    assert (board.counts_deck, board.counts_price) == (True, True)
    assert _db.session.get(DeckComponent, line.id).in_deck is True
    assert _db.session.query(AuditLog).filter_by(action="deck_board_move").count() == 1


def test_overview_tabs_and_unknown_board(app, base):
    client = _client(app, 1)
    body = client.get("/decks/overview/1").get_data(as_text=True)
    assert "Counted" not in body and ">Main <" in body
    # sideboard and maybeboard are lists above the stacks (buttons), not tabs; main/commander/companion are in Main
    assert 'data-strip="%s"' % _board(1, "side").id in body and 'data-strip="%s"' % _board(1, "maybe").id in body
    assert 'href="/decks/overview/1?board=%s"' % _board(1, "main").id not in body
    assert 'href="/decks/overview/1?board=%s"' % _board(1, "side").id not in body
    assert client.get(f"/decks/overview/1?board={_board(1, 'side').id}").status_code == 200
    assert client.get(f"/decks/overview/1?board={_board(2, 'main').id}").status_code == 404
    assert client.get("/decks/1/entries?board=abc").status_code == 404


def test_companion_lines_are_marked_so_the_page_can_show_them_apart(app, base):
    deck = _db.session.get(Deck, 1)
    _line("Forest")
    _line("Keruga", kind="companion")
    _line("Spare", kind="side")
    shown = {e["name"]: e for e in build_deck_entries(deck)}
    assert "Spare" not in shown                                          # the sideboard is a strip, not in Main
    assert shown["Keruga"]["is_companion"] and not shown["Forest"]["is_companion"]


def test_the_page_data_holds_the_sideboard_and_maybeboard_as_strips(app, base):
    _line("Forest")
    _line("Spare", kind="side")
    _line("Maybe", kind="maybe")
    body = _client(app, 1).get("/decks/overview/1").get_data(as_text=True)
    assert 'id="dv-strips"' in body and "Spare" in body and "Maybe" in body
