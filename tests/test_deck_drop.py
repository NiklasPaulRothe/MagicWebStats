"""Drag and drop on the cards page: cards between boards and category stacks, cards from the search panel,
Scryfall and EDHREC, and the saved arrangement of the category stacks."""
import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardFace, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckComponentCategory, DeckEvent, DeckViewSettings, Player, User)
from app.services.deck_drop_service import drop_line, drop_new_card, resolve_dropped, slugify
from app.services.deck_edit_service import DeckEditError
from app.services.deck_undo_service import describe_event, undo_single
from app.services.view_settings import clean_settings, load_settings, save_settings

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, DeckBoard, DeckViewSettings, Deck,
          CardFace, Card, User, Player, ColorIdentity)
BOLT = "0a1b2c3d-1111-2222-3333-444455556666"
BOLT_OLD = "0a1b2c3d-1111-2222-3333-444455550000"


def _user(id, name):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=id, active=True, role="user")
    user.set_password("pw")
    return user


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([_user(1, "alice"), _user(2, "bob"), Player(id=1, name="Alice"),
                             Player(id=2, name="Bob"), ColorIdentity(name="R", amount=1)])
        _db.session.add_all([
            Card(id=BOLT, oracle_id="o-bolt", name="Lightning Bolt", type_line="Instant", layout="normal",
                 set_code="m10", set_name="M10", collector_number="146", rarity="common",
                 released_at=None),
            Card(id=BOLT_OLD, oracle_id="o-bolt", name="Lightning Bolt", type_line="Instant", layout="normal",
                 set_code="lea", set_name="Alpha", collector_number="161", rarity="common"),
            Card(id="c-kiki", oracle_id="o-kiki", name="Kiki-Jiki, Mirror Breaker", type_line="Legendary Creature",
                 layout="normal", set_code="chk", set_name="CHK", collector_number="175", rarity="rare"),
            Card(id="c-dfc", oracle_id="o-dfc", name="Delver of Secrets // Insectile Aberration",
                 type_line="Creature // Creature", layout="transform", set_code="isd", set_name="ISD",
                 collector_number="51", rarity="common")])
        _db.session.flush()
        _db.session.add_all([
            Deck(id=1, name="Burn", commander="Kiki-Jiki, Mirror Breaker", player_id=1, active=True,
                 color_identity="R"),
            Deck(id=2, name="Linked", commander="Kiki-Jiki, Mirror Breaker", player_id=1, active=True,
                 color_identity="R", decklist="https://archidekt.com/decks/1")])
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _board(kind, deck_id=1):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))


def _line(name="Lightning Bolt", kind="main", card_id=BOLT, count=4, categories=(), deck_id=1):
    line = DeckComponent(deck_id=deck_id, name=name, count=count, board_id=_board(kind, deck_id).id,
                         card_id=card_id)
    line.categories = [DeckComponentCategory(category=c, position=i) for i, c in enumerate(categories)]
    _db.session.add(line)
    _db.session.commit()
    return line


def _cats(line_id):
    line = _db.session.get(DeckComponent, line_id)
    return [c.category for c in sorted(line.categories, key=lambda c: c.position)]


def _client(app, uid):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, uid))


def _deck():
    return _db.session.get(Deck, 1)


# --- what was dropped ----------------------------------------------------------------------

def test_slugify_matches_edhrec():
    assert slugify("Kiki-Jiki, Mirror Breaker") == "kiki-jiki-mirror-breaker"
    assert slugify("Urza's Saga") == "urzas-saga"


@pytest.mark.parametrize("text, expected", [
    (f"https://cards.scryfall.io/large/front/0/a/{BOLT}.jpg?1562", BOLT),
    (f"https://api.scryfall.com/cards/{BOLT_OLD}", BOLT_OLD),
    ("https://scryfall.com/card/lea/161/lightning-bolt", BOLT_OLD),
    ("https://scryfall.com/card/M10/146/lightning-bolt?utm=x", BOLT),
])
def test_a_link_to_a_printing_gives_that_printing(app, base, text, expected):
    assert resolve_dropped([text], None).id == expected


def test_an_edhrec_link_or_a_name_gives_a_card(app, base):
    assert resolve_dropped(["https://edhrec.com/cards/kiki-jiki-mirror-breaker"], None).id == "c-kiki"
    assert resolve_dropped(["https://edhrec.com/commanders/kiki-jiki-mirror-breaker"], None).id == "c-kiki"
    assert resolve_dropped(["https://edhrec.com/cards/delver-of-secrets"], None).id == "c-dfc"
    assert resolve_dropped(["lightning bolt"], None).name == "Lightning Bolt"
    assert resolve_dropped(["Delver of Secrets"], None).id == "c-dfc"


def test_the_first_usable_candidate_wins_and_junk_is_ignored(app, base):
    found = resolve_dropped(["#comment", "https://example.com/x.png", "<b>no</b>", 42,
                             "https://scryfall.com/card/lea/161/x"], None)
    assert found.id == BOLT_OLD
    assert resolve_dropped(["https://example.com/a.jpg", "Not A Card"], None) is None
    assert resolve_dropped([], None) is None


# --- moving a line -------------------------------------------------------------------------

def test_a_drop_moves_all_copies_and_changes_the_category_in_one_change(app, base):
    line = _line(categories=["Burn", "Removal"])
    assert drop_line(_deck(), _db.session.get(User, 1), line.id, board_id=_board("side").id,
                     categories=["Ramp", "Removal"])
    _db.session.commit()
    moved = _db.session.get(DeckComponent, line.id)
    assert moved.board_id == _board("side").id and moved.count == 4
    assert _cats(line.id) == ["Ramp", "Removal"]
    events = _db.session.scalars(sa.select(DeckEvent).where(DeckEvent.kind == "card_drop")).all()
    assert len(events) == 1 and "Lightning Bolt" in describe_event(events[0])

    undo_single(_deck(), _db.session.get(User, 1), events[0].id)
    _db.session.commit()
    back = _db.session.get(DeckComponent, line.id)
    assert back.board_id == _board("main").id and _cats(line.id) == ["Burn", "Removal"]


def test_a_drop_that_changes_nothing_records_nothing(app, base):
    line = _line(categories=["Burn"])
    assert drop_line(_deck(), _db.session.get(User, 1), line.id, board_id=_board("main").id,
                     categories=["Burn"]) is False
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent)) == 0


def test_the_commander_zone_and_the_companion_have_their_limits(app, base):
    _line(name="Kiki-Jiki, Mirror Breaker", card_id="c-kiki", kind="commander", count=1)
    _line(name="Delver of Secrets // Insectile Aberration", card_id="c-dfc", kind="commander", count=1)
    third = _line()
    with pytest.raises(DeckEditError):
        drop_line(_deck(), _db.session.get(User, 1), third.id, board_id=_board("commander").id)
    _db.session.rollback()
    drop_line(_deck(), _db.session.get(User, 1), third.id, board_id=_board("companion").id)
    _db.session.commit()
    other = _line(name="Lightning Bolt", card_id=BOLT_OLD)
    with pytest.raises(DeckEditError):
        drop_line(_deck(), _db.session.get(User, 1), other.id, board_id=_board("companion").id)
    _db.session.rollback()


def test_a_bad_category_list_is_refused(app, base):
    line = _line()
    with pytest.raises(DeckEditError):
        drop_line(_deck(), _db.session.get(User, 1), line.id, categories=["x" * 61])
    _db.session.rollback()


# --- adding a dropped card -----------------------------------------------------------------

def test_a_dropped_card_is_added_with_the_stack_category(app, base):
    line = drop_new_card(_deck(), _db.session.get(User, 1),
                         [f"https://cards.scryfall.io/normal/front/0/a/{BOLT_OLD}.jpg"],
                         board_id=_board("main").id, category="Burn")
    _db.session.commit()
    assert line.card_id == BOLT_OLD and line.count == 1 and _cats(line.id) == ["Burn"]
    # The same printing again: one more copy, the categories stay.
    again = drop_new_card(_deck(), _db.session.get(User, 1), [], card_id=BOLT_OLD, category="Other")
    _db.session.commit()
    assert again.id == line.id and again.count == 2 and _cats(line.id) == ["Burn"]


def test_an_unknown_drop_is_an_error(app, base):
    with pytest.raises(DeckEditError):
        drop_new_card(_deck(), _db.session.get(User, 1), ["https://example.com/nothing"])
    _db.session.rollback()


# --- the routes ----------------------------------------------------------------------------

def test_the_routes_need_a_login(app, base):
    client = app.test_client()
    for url in ("/decks/1/cards/drop", "/decks/1/cards/drop-new"):
        r = client.post(url, json={})
        assert r.status_code in (301, 302) and "/login" in r.headers["Location"]


def test_only_the_owner_of_a_deck_that_is_not_linked_may_drop(app, base):
    line = _line()
    _line(deck_id=2)
    assert _client(app, 2).post("/decks/1/cards/drop", json={"line_id": line.id,
                                                               "board_id": _board("side").id}).status_code == 403


def test_a_linked_deck_refuses_drops(app, base):
    line = _line(deck_id=2)
    r = _client(app, 1).post("/decks/2/cards/drop", json={"line_id": line.id, "board_id": _board("side", 2).id})
    assert r.status_code == 403 and r.get_json()["ok"] is False


def test_the_drop_route_moves_and_the_entries_follow(app, base):
    line = _line(categories=["Burn"])
    client = _client(app, 1)
    r = client.post("/decks/1/cards/drop", json={"line_id": line.id, "board_id": _board("side").id})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "changed": True}
    data = client.get("/decks/1/entries").get_json()
    assert data["entries"] == []
    side = [s for s in data["strips"] if s["id"] == _board("side").id][0]
    assert [e["component_id"] for e in side["entries"]] == [line.id] and side["count"] == 1
    assert data["tabs"][0]["key"] == "counted"


def test_the_drop_route_reports_errors_as_json(app, base):
    client = _client(app, 1)
    assert client.post("/decks/1/cards/drop", json=[1]).status_code == 400
    r = client.post("/decks/1/cards/drop", json={"line_id": 999999})
    assert r.status_code == 409 and r.get_json()["ok"] is False
    r = client.post("/decks/1/cards/drop", json={"line_id": _line().id, "categories": "Burn"})
    assert r.status_code == 409


def test_the_drop_new_route_adds_a_card(app, base):
    client = _client(app, 1)
    r = client.post("/decks/1/cards/drop-new", json={"candidates": ["https://scryfall.com/card/m10/146/x"],
                                                     "category": "Burn"})
    assert r.status_code == 200 and r.get_json()["name"] == "Lightning Bolt"
    r = client.post("/decks/1/cards/drop-new", json={"candidates": ["nothing here"]})
    assert r.status_code == 409


def test_the_page_tells_the_script_who_may_drop(app, base):
    _line()
    html = _client(app, 1).get("/decks/overview/1").get_data(as_text=True)
    assert '"can_drop": true' in html and '"boards": [' in html and 'data-board-key="counted"' in html
    assert 'id="dv-layout-reset"' in html


def test_the_owner_of_a_linked_deck_is_told_why_dropping_does_not_work(app, base):
    _line(deck_id=2)
    html = _client(app, 1).get("/decks/overview/2").get_data(as_text=True)
    assert '"can_drop": false' in html and '"drop_locked": true' in html
    # The text the script shows is in its translation catalog.
    assert "This deck is linked to its source. Detach it to edit its cards." in html


def test_a_viewer_of_someone_elses_deck_gets_no_warning(app, base):
    _line()
    html = _client(app, 2).get("/decks/overview/1").get_data(as_text=True)
    assert '"can_drop": false' in html and '"drop_locked": false' in html


# --- − / + on a card ------------------------------------------------------------------------

def test_plus_and_minus_change_the_copies_one_at_a_time(app, base):
    line = _line(count=4)
    client = _client(app, 1)
    r = client.post(f"/decks/1/cards/{line.id}/step", json={"delta": 1})
    assert r.status_code == 200 and r.get_json()["count"] == 5
    assert client.post(f"/decks/1/cards/{line.id}/step", json={"delta": -1}).get_json()["count"] == 4
    assert _db.session.get(DeckComponent, line.id).count == 4
    kinds = list(_db.session.scalars(sa.select(DeckEvent.kind).order_by(DeckEvent.id)))
    assert kinds == ["card_quantity", "card_quantity"]                     # each one its own change


def test_minus_on_the_last_copy_removes_the_card(app, base):
    line = _line(count=1)
    r = _client(app, 1).post(f"/decks/1/cards/{line.id}/step", json={"delta": -1})
    assert r.status_code == 200 and r.get_json()["removed"] is True
    assert _db.session.get(DeckComponent, line.id) is None
    assert _db.session.scalar(sa.select(DeckEvent.kind)) == "card_remove"


def test_the_step_route_checks_its_input(app, base):
    line = _line(count=999)
    client = _client(app, 1)
    assert client.post(f"/decks/1/cards/{line.id}/step", json={"delta": 2}).status_code == 409
    assert client.post(f"/decks/1/cards/{line.id}/step", json={"delta": 1}).status_code == 409   # at most 999
    assert client.post("/decks/1/cards/999999/step", json={"delta": 1}).status_code == 409


def test_the_step_route_is_for_the_owner_of_a_deck_that_is_not_linked(app, base):
    line = _line()
    assert _client(app, 2).post(f"/decks/1/cards/{line.id}/step", json={"delta": 1}).status_code == 403


def test_the_step_route_refuses_a_linked_deck(app, base):
    line = _line(deck_id=2)
    assert _client(app, 1).post(f"/decks/2/cards/{line.id}/step", json={"delta": 1}).status_code == 403


def test_the_step_route_needs_a_login(app, base):
    r = app.test_client().post("/decks/1/cards/1/step", json={"delta": 1})
    assert r.status_code in (301, 302) and "/login" in r.headers["Location"]


# --- the stack layout ----------------------------------------------------------------------

def test_the_layout_is_cleaned():
    raw = {"layout": [["c:Ramp", "c:Ramp", 5, "x" * 81, "\u0000cmd", "\uffff"], "nope", ["*uncategorized"], [], []]}
    assert clean_settings(raw)["layout"] == [["c:Ramp"], [], ["*uncategorized"]]
    assert clean_settings({"layout": "x"})["layout"] == []


def test_the_layout_is_saved_per_deck_and_never_as_default(app, base):
    save_settings(1, 1, {"group": "category", "layout": [["c:Burn"], [], ["*commander"]]})
    assert load_settings(1, 1)[0]["layout"] == [["c:Burn"], [], ["*commander"]]
    assert save_settings(1, None, {"mode": "stacks", "layout": [["c:Burn"]]})["layout"] == []


def test_a_viewer_may_save_a_layout_for_a_deck_of_someone_else(app, base):
    r = _client(app, 2).put("/decks/1/view-settings", json={"group": "category", "layout": [["c:Burn"]]})
    assert r.status_code == 200 and r.get_json()["settings"]["layout"] == [["c:Burn"]]
