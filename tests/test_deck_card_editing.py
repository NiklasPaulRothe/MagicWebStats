"""Spec S6c: add, quantity, remove, printing per line, categories, bulk edits, linked-deck lock."""
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardFace, ColorIdentity, Deck, DeckBoard,
                        DeckComponent, DeckComponentCategory, DeckEvent, Player, User)
from app.services import deck_card_service as svc
from app.services.deck_board_service import move_lines
from app.services.deck_edit_service import DeckEditError
from app.services.deck_view_service import build_deck_entries

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, DeckBoard, Deck, CardColorIdentity,
          CardFace, Card, User, Player, ColorIdentity)


def _user(id, name, player_id, role="user"):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role=role)
    user.set_password("pw")
    return user


def _card(id, name="Forest", oracle="o1", released=date(2020, 1, 1), promo=False, lang="en"):
    _db.session.add(Card(id=id, oracle_id=oracle, name=name, type_line="Land", layout="normal",
                         set_code="x" + id, set_name="X", rarity="common", released_at=released,
                         promo=promo, lang=lang))
    _db.session.flush()


@pytest.fixture()
def base(app):
    """Alice owns deck 1 (not linked); Bob owns deck 2; Forest has three printings."""
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([_user(1, "alice", 1), _user(2, "bob", 2),
                             Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="G", amount=1)])
        _card("old", released=date(2015, 1, 1))
        _card("mid", released=date(2019, 1, 1), promo=True)
        _card("new", released=date(2023, 1, 1))
        _card("bolt", name="Lightning Bolt", oracle="o2")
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


def _deck(id=1):
    return _db.session.get(Deck, id)


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_u(user_id))


def _board(deck_id, kind):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id,
                                                          DeckBoard.kind == kind))


def _lines(deck_id=1):
    return list(_db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == deck_id)
                                    .order_by(DeckComponent.id)))


def _link(deck):
    deck.decklist, deck.decksite, deck.archidekt_id = "https://archidekt.com/decks/9", "archidekt", "9"
    _db.session.commit()


# --- default printing: owned first (C5) -------------------------------------------------

def _pick(monkeypatch, owned, claimed, names=("old", "mid", "new")):
    monkeypatch.setattr("app.services.collection_service._player_owned_pools",
                        lambda pid: {(c, "normal", "en"): n for c, n in owned.items()})
    monkeypatch.setattr("app.services.collection_service._player_claimed_pools",
                        lambda pid: {(c, "normal", "en"): n for c, n in claimed.items()})
    printings = [_db.session.get(Card, n) for n in names]
    return svc.choose_default_printing(1, printings).id


def test_owned_free_copy_wins_and_the_oldest_of_them(app, base, monkeypatch):
    assert _pick(monkeypatch, {"new": 1, "mid": 1}, {}) == "mid"
    assert _pick(monkeypatch, {"old": 1, "new": 1}, {"old": 1}) == "new"      # old is assigned elsewhere


def test_owned_but_all_assigned_uses_the_oldest_owned(app, base, monkeypatch):
    assert _pick(monkeypatch, {"mid": 1, "new": 1}, {"mid": 1, "new": 1}) == "mid"


def test_nothing_owned_uses_newest_non_promo(app, base, monkeypatch):
    assert _pick(monkeypatch, {}, {}) == "new"
    assert _pick(monkeypatch, {}, {}, names=("old", "mid")) == "old"          # mid is a promo


def test_no_player_means_nothing_owned(app, base):
    printings = [_db.session.get(Card, n) for n in ("old", "new")]
    assert svc.choose_default_printing(None, printings).id == "new"


# --- add (Requirement 1) ----------------------------------------------------------------

def test_add_creates_a_line_with_defaults(app, base):
    line = svc.add_card(_deck(), _u(1), "forest", quantity=2)
    _db.session.commit()
    assert (line.name, line.count, line.card_id) == ("Forest", 2, "new")
    assert (line.board_id, line.in_deck) == (_board(1, "main").id, True)
    assert (line.physical_status, line.physical_finish, line.physical_language) == ("unset", "Normal", "EN")
    event = _db.session.scalar(sa.select(DeckEvent).where(DeckEvent.kind == "card_add"))
    assert event.data["merged"] is False and event.data["quantity"] == 2


def test_adding_the_same_printing_again_merges(app, base):
    svc.add_card(_deck(), _u(1), "Forest")
    svc.add_card(_deck(), _u(1), "Forest", quantity=3)
    _db.session.commit()
    assert [(l.count) for l in _lines()] == [4]


def test_add_to_another_board_makes_a_new_line(app, base):
    svc.add_card(_deck(), _u(1), "Forest")
    svc.add_card(_deck(), _u(1), "Forest", board=_board(1, "side"))
    _db.session.commit()
    assert len(_lines()) == 2 and _lines()[1].in_deck is False


@pytest.mark.parametrize("kwargs", [{"name": ""}, {"name": "Nothing"}, {"quantity": 0}, {"quantity": 1000},
                                    {"quantity": "x"}])
def test_add_rejects_bad_input(app, base, kwargs):
    args = {"name": "Forest", "quantity": 1}
    args.update(kwargs)
    name = args.pop("name")
    with pytest.raises(DeckEditError):
        svc.add_card(_deck(), _u(1), name, **args)
    assert _lines() == []


def test_add_refuses_another_decks_board_and_other_users(app, base):
    with pytest.raises(DeckEditError):
        svc.add_card(_deck(), _u(1), "Forest", board=_board(2, "main"))
    with pytest.raises(DeckEditError):
        svc.add_card(_deck(), _u(2), "Forest")
    assert _lines() == []


def test_line_limit(app, base, monkeypatch):
    monkeypatch.setattr(svc, "MAX_LINES_PER_DECK", 1)
    svc.add_card(_deck(), _u(1), "Forest")
    with pytest.raises(DeckEditError):
        svc.add_card(_deck(), _u(1), "Lightning Bolt")


# --- quantity and remove (Requirement 2) -----------------------------------------------

def test_quantity_and_remove_keep_the_state_for_undo(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    _db.session.commit()
    svc.set_quantity(_deck(), _u(1), line.id, 5)
    svc.set_categories(_deck(), _u(1), [line.id], ["Ramp"])
    assert svc.remove_lines(_deck(), _u(1), [line.id]) == 1
    _db.session.commit()
    assert _lines() == []
    events = {e.kind: e.data for e in _db.session.scalars(sa.select(DeckEvent))}
    assert events["card_quantity"]["old"] == 1 and events["card_quantity"]["new"] == 5
    removed = events["card_remove"]["before"]["lines"][0]
    assert (removed["name"], removed["count"], removed["categories"], removed["board"]) \
        == ("Forest", 5, ["Ramp"], "Mainboard")


def test_unchanged_quantity_writes_no_event(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    _db.session.commit()
    before = _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent))
    svc.set_quantity(_deck(), _u(1), line.id, 1)
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent)) == before


# --- printing per line (Requirement 3) -------------------------------------------------

def test_printing_changes_one_line_only(app, base):
    first = svc.add_card(_deck(), _u(1), "Forest")
    _db.session.commit()
    second = svc.add_printing(_deck(), _u(1), first.id, "old")
    svc.set_categories(_deck(), _u(1), [first.id], ["Land"])
    _db.session.commit()
    assert (second.card_id, second.count, second.board_id) == ("old", 1, first.board_id)
    svc.change_printing(_deck(), _u(1), first.id, "mid")
    _db.session.commit()
    assert [l.card_id for l in _lines()] == ["mid", "old"]
    assert first.count == 1 and first.physical_status == "unset"


def test_printing_must_be_the_same_card(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    with pytest.raises(DeckEditError):
        svc.change_printing(_deck(), _u(1), line.id, "bolt")
    with pytest.raises(DeckEditError):
        svc.change_printing(_deck(), _u(1), line.id, "missing")
    assert line.card_id == "new"


def test_another_printing_copies_the_categories(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    svc.set_categories(_deck(), _u(1), [line.id], ["Land", "Ramp"])
    copy = svc.add_printing(_deck(), _u(1), line.id, "old")
    _db.session.commit()
    assert [c.category for c in sorted(copy.categories, key=lambda c: c.position)] == ["Land", "Ramp"]


# --- categories (Requirement 4) --------------------------------------------------------

def test_categories_are_cleaned_and_limited(app, base):
    assert svc.clean_categories([" Ramp ", "ramp", "", "Draw"]) == ["Ramp", "Draw"]
    with pytest.raises(DeckEditError):
        svc.clean_categories(["x" * 61])
    with pytest.raises(DeckEditError):
        svc.clean_categories([f"c{i}" for i in range(11)])


def test_rename_and_remove_a_category_across_the_deck(app, base):
    a = svc.add_card(_deck(), _u(1), "Forest")
    b = svc.add_card(_deck(), _u(1), "Lightning Bolt")
    svc.set_categories(_deck(), _u(1), [a.id], ["Ramp", "Land"])
    svc.set_categories(_deck(), _u(1), [b.id], ["Burn", "Ramp"])
    _db.session.commit()
    assert svc.rename_category(_deck(), _u(1), "Ramp", "Mana") == 2
    _db.session.commit()
    _db.session.expire_all()
    assert [c.category for c in sorted(a.categories, key=lambda c: c.position)] == ["Mana", "Land"]
    assert svc.remove_category(_deck(), _u(1), "Mana") == 2
    _db.session.commit()
    _db.session.expire_all()
    assert a.primary_category == "Land" and b.primary_category == "Burn"     # the next one moves up


def test_renaming_into_an_existing_category_does_not_duplicate(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    svc.set_categories(_deck(), _u(1), [line.id], ["A", "B"])
    svc.rename_category(_deck(), _u(1), "A", "B")
    _db.session.commit()
    _db.session.expire_all()
    assert [c.category for c in line.categories] == ["B"]


# --- bulk edits are all or nothing (Requirement 6) ---------------------------------------

def test_bulk_edit_with_a_foreign_line_changes_nothing(app, base):
    mine = svc.add_card(_deck(), _u(1), "Forest")
    other = DeckComponent(deck_id=2, name="Forest", count=1, board_id=_board(2, "main").id, card_id="old")
    _db.session.add(other)
    _db.session.commit()
    for call in (lambda: svc.remove_lines(_deck(), _u(1), [mine.id, other.id]),
                 lambda: svc.set_categories(_deck(), _u(1), [mine.id, other.id], ["X"]),
                 lambda: svc.set_finish_language(_deck(), _u(1), [mine.id, other.id], finish="Foil")):
        with pytest.raises(DeckEditError):
            call()
    _db.session.rollback()
    assert mine.physical_finish == "Normal" and len(_lines()) == 1 and len(_lines(2)) == 1


def test_bulk_limit(app, base):
    with pytest.raises(DeckEditError):
        svc.remove_lines(_deck(), _u(1), list(range(1, svc.MAX_BULK_LINES + 2)))


def test_finish_and_language(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    assert svc.set_finish_language(_deck(), _u(1), [line.id], finish="Foil", language="DE") == 1
    assert (line.physical_finish, line.physical_language) == ("Foil", "DE")
    with pytest.raises(DeckEditError):
        svc.set_finish_language(_deck(), _u(1), [line.id])


# --- linked decks are locked (owner answer Q3) ------------------------------------------

def test_linked_deck_locks_card_edits_but_not_collection_fields(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    _db.session.commit()
    deck = _deck()
    _link(deck)
    locked = [
        lambda: svc.add_card(deck, _u(1), "Forest"),
        lambda: svc.set_quantity(deck, _u(1), line.id, 2),
        lambda: svc.remove_lines(deck, _u(1), [line.id]),
        lambda: svc.change_printing(deck, _u(1), line.id, "old"),
        lambda: svc.add_printing(deck, _u(1), line.id, "old"),
        lambda: svc.set_categories(deck, _u(1), [line.id], ["X"]),
        lambda: svc.rename_category(deck, _u(1), "X", "Y"),
        lambda: move_lines(deck, _u(1), [line.id], _board(1, "side")),
    ]
    for call in locked:
        with pytest.raises(DeckEditError):
            call()
    assert svc.set_finish_language(deck, _u(1), [line.id], finish="Foil") == 1
    assert (line.count, line.card_id, line.board_id) == (1, "new", _board(1, "main").id)


def test_detaching_unlocks(app, base):
    from app.services.deck_edit_service import detach_deck
    deck = _deck()
    _link(deck)
    detach_deck(deck, _u(1))
    assert svc.add_card(deck, _u(1), "Forest").count == 1


# --- colour warning (Requirement 5) -----------------------------------------------------

def test_outside_identity_is_a_warning_flag(app, base, monkeypatch):
    monkeypatch.setattr("app.services.my_decks_service._color_lookup",
                        lambda: {"G": {"letters": "G", "imgs": [], "count": 1}})
    _db.session.add_all([CardColorIdentity(card_id="new", color="G"),
                         CardColorIdentity(card_id="bolt", color="R")])
    svc.add_card(_deck(), _u(1), "Forest")
    svc.add_card(_deck(), _u(1), "Lightning Bolt")
    _db.session.commit()
    flags = {e["name"]: e["outside_identity"] for e in build_deck_entries(_deck())}
    assert flags == {"Forest": False, "Lightning Bolt": True}


def test_unknown_deck_identity_flags_nothing(app, base, monkeypatch):
    monkeypatch.setattr("app.services.my_decks_service._color_lookup", lambda: {})
    _db.session.add(CardColorIdentity(card_id="bolt", color="R"))
    svc.add_card(_deck(), _u(1), "Lightning Bolt")
    _db.session.commit()
    assert [e["outside_identity"] for e in build_deck_entries(_deck())] == [False]


# --- routes -----------------------------------------------------------------------------

def test_edit_page_and_add_through_the_route(app, base):
    client = _client(app, 1)
    assert client.get("/decks/1/cards/edit").status_code == 200
    r = client.post("/decks/1/cards", data={"name": "Forest", "quantity": "2",
                                            "board_id": str(_board(1, "main").id)})
    assert r.status_code == 302
    assert [(l.name, l.count) for l in _lines()] == [("Forest", 2)]
    assert _db.session.query(AuditLog).filter_by(action="deck_card_add").count() == 1
    assert _db.session.query(DeckEvent).filter_by(kind="card_add").count() == 1   # audit adds no duplicate


def test_bulk_route_quantities_and_remove(app, base):
    a = svc.add_card(_deck(), _u(1), "Forest")
    b = svc.add_card(_deck(), _u(1), "Lightning Bolt")
    _db.session.commit()
    client = _client(app, 1)
    client.post("/decks/1/cards/bulk", data={"action": "quantity", f"qty_{a.id}": "4", f"qty_{b.id}": "1"})
    _db.session.expire_all()
    assert (a.count, b.count) == (4, 1)
    client.post("/decks/1/cards/bulk", data={"action": "remove", "line_id": [str(b.id)]})
    _db.session.expire_all()
    assert [l.name for l in _lines()] == ["Forest"]


def test_bulk_route_error_changes_nothing(app, base):
    a = svc.add_card(_deck(), _u(1), "Forest")
    _db.session.commit()
    _client(app, 1).post("/decks/1/cards/bulk", data={"action": "quantity", f"qty_{a.id}": "5000"})
    _db.session.expire_all()
    assert a.count == 1


@pytest.mark.parametrize("path", ["/decks/1/cards/edit", "/decks/1/lines/1/printing"])
def test_edit_pages_refuse_other_users(app, base, path):
    assert _client(app, 2).get(path).status_code == 403


@pytest.mark.parametrize("path", ["/decks/1/cards", "/decks/1/cards/bulk", "/decks/1/lines/1/printing"])
def test_edit_posts_refuse_other_users(app, base, path):
    assert _client(app, 2).post(path, data={"name": "Forest", "action": "remove"}).status_code == 403


@pytest.mark.parametrize("method,path", [("get", "/decks/1/cards/edit"), ("post", "/decks/1/cards"),
                                         ("post", "/decks/1/cards/bulk"), ("get", "/decks/1/lines/1/printing"),
                                         ("post", "/decks/1/lines/1/printing")])
def test_edit_routes_need_login(app, base, method, path):
    r = getattr(app.test_client(), method)(path)
    assert r.status_code in (301, 302, 401) and "login" in (r.headers.get("Location") or "login")


def test_printing_page_and_change_through_the_route(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    _db.session.commit()
    client = _client(app, 1)
    body = client.get(f"/decks/1/lines/{line.id}/printing").get_data(as_text=True)
    assert "Use this printing" in body
    client.post(f"/decks/1/lines/{line.id}/printing", data={"card_id": "old", "mode": "change"})
    _db.session.expire_all()
    assert line.card_id == "old"
    client.post(f"/decks/1/lines/{line.id}/printing", data={"card_id": "mid", "mode": "add"})
    assert sorted(l.card_id for l in _lines()) == ["mid", "old"]


def test_linked_deck_routes(app, base):
    line = svc.add_card(_deck(), _u(1), "Forest")
    _db.session.commit()
    _link(_deck())
    client = _client(app, 1)
    page = client.get("/decks/1/cards/edit").get_data(as_text=True)
    assert "locked" in page and "add-card-form" not in page
    client.post("/decks/1/cards/bulk", data={"action": "remove", "line_id": [str(line.id)]})
    client.post("/decks/1/cards", data={"name": "Forest"})
    assert [(l.name, l.count) for l in _lines()] == [("Forest", 1)]
    r = client.post("/decks/1/card/new/printing", json={"printing_id": "old"})
    assert r.status_code == 403 and line.card_id == "new"
    client.post("/decks/1/cards/bulk", data={"action": "finish_language", "line_id": [str(line.id)],
                                             "finish": "Foil"})
    _db.session.expire_all()
    assert line.physical_finish == "Foil"
