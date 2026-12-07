"""Paper proxy, markers on every board and the printing optimizer (owner decisions of 7.12.2026)."""
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (Card, ColorIdentity, Deck, DeckBoard, DeckComponent, DeckEvent, Player,
                        PlayerCollectionCard, User)
from app.services.collection_service import (DECK_STATUS_AVAILABLE, DECK_STATUS_OWNED_NO_COPY,
                                             DECK_STATUS_PAPER_PROXY, compute_deck_collection_status)
from app.services.deck_edit_service import DeckEditError
from app.services.printing_optimizer_service import optimize_printings

MODELS = (DeckEvent, DeckComponent, DeckBoard, PlayerCollectionCard, Deck, Card, User, Player, ColorIdentity)


def _card(cid, oracle, name, set_code, released):
    return Card(id=cid, oracle_id=oracle, name=name, cmc=0, type_line="Artifact", layout="normal",
                set_code=set_code, set_name=set_code, rarity="common", released_at=released)


@pytest.fixture()
def base(app):
    """Alice owns decks 1 and 2. Sol Ring has three printings, oldest first: sol-a (1993), sol-b (2021),
    sol-c (2023). The One Ring has one printing."""
    with app.app_context():
        for model in MODELS:
            _db.session.query(model).delete()
        _db.session.commit()
        for uid, name in ((1, "alice"), (2, "bob")):
            user = User(id=uid, username=name, email=f"{name}@e.com", player_id=uid, active=True, role="user")
            user.set_password("pw")
            _db.session.add(user)
            _db.session.add(Player(id=uid, name=name.title()))
        _db.session.add(ColorIdentity(name="C", amount=0))
        _db.session.add_all([
            _card("sol-c", "SOL", "Sol Ring", "C23", date(2023, 1, 1)),
            _card("sol-a", "SOL", "Sol Ring", "LEA", date(1993, 8, 5)),
            _card("sol-b", "SOL", "Sol Ring", "C21", date(2021, 4, 23)),
            _card("ring", "RING", "The One Ring", "LTR", date(2023, 6, 23)),
        ])
        for did in (1, 2):
            _db.session.add(Deck(id=did, name=f"Deck {did}", commander="Cmd", player_id=1, active=True,
                                 color_identity="C"))
        _db.session.commit()
        yield
        _db.session.rollback()
        for model in MODELS:
            _db.session.query(model).delete()
        _db.session.commit()


def _coll(card_id, count=1, finish="Normal", language="EN"):
    _db.session.add(PlayerCollectionCard(player_id=1, card_id=card_id, scryfall_id=card_id, finish=finish,
                                         condition="NM", language=language, name="Sol Ring", count=count))


def _line(card_id, deck_id=1, status="unset", board_kind="main", count=1, name="Sol Ring"):
    board = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id,
                                                          DeckBoard.kind == board_kind))
    line = DeckComponent(deck_id=deck_id, card_id=card_id, name=name, count=count, board_id=board.id,
                         physical_status=status, physical_finish="Normal", physical_language="EN")
    _db.session.add(line)
    _db.session.flush()
    return line


def _deck(deck_id=1):
    return _db.session.get(Deck, deck_id)


def _user(uid=1):
    return _db.session.get(User, uid)


def _run():
    result = optimize_printings(_deck(), _user())
    _db.session.commit()
    return result


def _client(app, uid):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, uid))


# --- paper proxy and markers -----------------------------------------------------------------------------

def test_paper_proxy_is_its_own_status_and_claims_nothing(app, base):
    _coll("sol-a")
    proxy = _line("sol-a", status="paper_proxy")
    other = _line("sol-a", deck_id=2)
    _db.session.commit()
    assert compute_deck_collection_status(1, 1)[proxy.id]["status"] == DECK_STATUS_PAPER_PROXY
    assert compute_deck_collection_status(1, 2)[other.id]["status"] == DECK_STATUS_AVAILABLE   # copy still free


def test_marker_endpoint_accepts_paper_proxy(app, base):
    line = _line("sol-a")
    _db.session.commit()
    r = _client(app, 1).post(f"/decks/1/component/{line.id}/collection", json={"physical_status": "paper_proxy"})
    assert r.status_code == 200 and r.get_json()["status"] == "paper_proxy"


def test_sideboard_and_maybeboard_lines_get_a_status(app, base):
    _coll("sol-a")
    side = _line("sol-a", board_kind="side")
    maybe = _line("ring", board_kind="maybe", name="The One Ring")
    _db.session.commit()
    statuses = compute_deck_collection_status(1, 1)
    assert statuses[side.id]["status"] == DECK_STATUS_AVAILABLE
    assert statuses[maybe.id]["status"] == "not_owned"


# --- the optimizer -------------------------------------------------------------------------------------

def test_first_free_printing_in_popup_order_with_its_finish_and_language(app, base):
    _coll("sol-b", finish="Foil", language="DE")
    _coll("sol-a", finish="Normal", language="EN")
    line = _line("sol-c")
    _db.session.commit()
    result = _run()
    assert (line.card_id, line.physical_finish, line.physical_language) == ("sol-a", "Normal", "EN")
    assert result == {"changed": 1, "free": 1, "no_copy": 0, "not_owned": 0}


def test_keeps_a_line_whose_own_printing_has_a_free_copy(app, base):
    _coll("sol-a")
    _coll("sol-b")
    line = _line("sol-b")
    _db.session.commit()
    assert _run()["changed"] == 0 and line.card_id == "sol-b"


def test_copies_claimed_by_other_decks_are_not_free(app, base):
    _coll("sol-a")
    _coll("sol-b", finish="Foil")
    _line("sol-a", deck_id=2, status="in_deck")
    line = _line("sol-c")
    _db.session.commit()
    _run()
    assert (line.card_id, line.physical_finish) == ("sol-b", "Foil")
    assert compute_deck_collection_status(1, 1)[line.id]["status"] == DECK_STATUS_AVAILABLE


def test_without_a_free_copy_the_first_owned_printing_shows_no_free_copy(app, base):
    _coll("sol-b")
    _coll("sol-a")
    _line("sol-a", deck_id=2, status="in_deck")
    _line("sol-b", deck_id=2, status="in_deck")
    line = _line("sol-c")
    _db.session.commit()
    result = _run()
    assert line.card_id == "sol-a" and result["no_copy"] == 1
    assert compute_deck_collection_status(1, 1)[line.id]["status"] == DECK_STATUS_OWNED_NO_COPY


def test_free_copies_are_handed_out_one_line_at_a_time(app, base):
    _coll("sol-a")
    _coll("sol-b")
    first, second = _line("sol-c"), _line("sol-c", board_kind="side")
    _db.session.commit()
    _run()
    assert (first.card_id, second.card_id) == ("sol-a", "sol-b")      # the deck board first, then the sideboard


def test_marked_and_unowned_lines_stay(app, base):
    _coll("sol-a")
    proxy = _line("sol-c", status="proxy")
    ring = _line("ring", name="The One Ring")
    _db.session.commit()
    result = _run()
    assert (proxy.card_id, ring.card_id) == ("sol-c", "ring")
    assert result == {"changed": 0, "free": 0, "no_copy": 0, "not_owned": 1}


def test_one_undo_step_brings_every_printing_back(app, base):
    from app.services.deck_undo_service import undo
    _coll("sol-a", finish="Foil")
    _coll("sol-b")
    lines = [_line("sol-c"), _line("sol-c", board_kind="maybe")]
    _db.session.commit()
    _run()
    events = _db.session.scalars(sa.select(DeckEvent).where(DeckEvent.kind == "collection_mark")).all()
    assert len(events) == 1 and events[0].data["optimize"] is True
    undo(_deck(), _user())
    _db.session.commit()
    for line in lines:
        _db.session.refresh(line)
        assert (line.card_id, line.physical_finish) == ("sol-c", "Normal")


def test_only_the_owner_may_optimize(app, base):
    _line("sol-c")
    _db.session.commit()
    with pytest.raises(DeckEditError):
        optimize_printings(_deck(), _user(2))
    assert _client(app, 2).post("/decks/1/optimize-printings").status_code == 403


def test_route_works_on_a_linked_deck(app, base):
    _coll("sol-a")
    deck = _deck()
    deck.decksite, deck.archidekt_id = "archidekt", "1"
    line = _line("sol-c")
    _db.session.commit()
    r = _client(app, 1).post("/decks/1/optimize-printings")
    assert r.status_code == 302
    _db.session.refresh(line)
    assert line.card_id == "sol-a"


def test_button_sits_left_of_check_for_changes(app, base):
    deck = _deck()
    deck.decksite, deck.archidekt_id = "archidekt", "1"
    _db.session.commit()
    body = _client(app, 1).get("/decks/overview/1").get_data(as_text=True)
    assert body.index("Optimize printings") < body.index("Check for changes")


def test_other_users_do_not_see_the_button(app, base):
    assert "Optimize printings" not in _client(app, 2).get("/decks/overview/1").get_data(as_text=True)


def test_optimizer_route_needs_login(app, base):
    r = app.test_client().post("/decks/1/optimize-printings")
    assert r.status_code in (301, 302, 401) and "login" in (r.headers.get("Location") or "login")
