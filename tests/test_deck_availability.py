"""Spec S10c: missing cards of a deck, the acquire list, the wishlist and "bought"."""
from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AcquireItem, AuditLog, Card, CardFace, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckEvent, Player, PlayerCollectionCard as E, User)
from app.services import deck_availability_service as svc

MODELS = (AuditLog, AcquireItem, DeckEvent, DeckComponent, DeckBoard, Deck, E, CardFace, Card, User, Player,
          ColorIdentity)


def _card(id, name, oracle=None, *, set_code="aaa", set_name="Alpha", number="1", price=1.0, foil=2.0, etched=None):
    card = Card(id=id, oracle_id=oracle or "o-" + id, name=name, type_line="Creature — Elf", layout="normal",
                set_code=set_code, set_name=set_name, collector_number=number, rarity="common",
                released_at=date(2020, 1, 1), price_eur=price, price_eur_foil=foil, price_eur_etched=etched)
    card.faces = [CardFace(face_index=0, name=name, image_uri=f"https://img/{id}.jpg")]
    _db.session.add(card)


def _own(card_id, count, finish="Normal", language="EN", condition="NM", player_id=1):
    _db.session.add(E(player_id=player_id, card_id=card_id, scryfall_id=card_id, finish=finish, condition=condition,
                      language=language, name=card_id, count=count))


def _line(deck_id, card_id, count=1, status="unset", finish="Normal", language="EN", board="main"):
    board_row = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == board))
    line = DeckComponent(deck_id=deck_id, card_id=card_id, name=card_id, count=count, board_id=board_row.id,
                         in_deck=board_row.counts_deck, physical_status=status, physical_finish=finish,
                         physical_language=language)
    _db.session.add(line)
    _db.session.flush()
    return line


@pytest.fixture()
def base(app):
    app.config['ENABLE_ACQUIRE'] = True       # the acquire lists are parked in the app; these tests test them
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        alice = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="user")
        alice.set_password("pw")
        bob = User(id=2, username="bob", email="b@e.com", player_id=2, active=True, role="user")
        bob.set_password("pw")
        _db.session.add_all([alice, bob, Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="G", amount=1)])
        _card("elf", "Llanowar Elves", oracle="o-elf", price=0.5, foil=2.0)
        _card("elf2", "Llanowar Elves", oracle="o-elf", set_code="ccc", set_name="Gamma", number="20", price=0.2)
        _card("bolt", "Lightning Bolt", set_code="bbb", set_name="Beta", number="5", price=2.0)
        _card("ring", "The One Ring", set_code="bbb", set_name="Beta", number="6", price=50)
        _card("free", "No Price", set_code="ddd", set_name="Delta", number="1", price=None, foil=None)
        _db.session.add_all([
            Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G"),
            Deck(id=2, name="Other", commander="Boss", player_id=1, active=True, color_identity="G"),
            Deck(id=3, name="Old", commander="Dusty", player_id=1, active=False, color_identity="G"),
            Deck(id=4, name="Bobs", commander="B", player_id=2, active=True, color_identity="G")])
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _deck(id=1):
    return _db.session.get(Deck, id)


def _missing(deck_id=1):
    return svc.missing_cards(1, _deck(deck_id))


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, user_id))


# --- what is missing ----------------------------------------------------------------------------------------

def test_a_card_that_is_not_owned_is_missing_with_its_price(app, base):
    _line(1, "bolt", 3)
    _db.session.commit()
    result = _missing()
    assert result["missing_copies"] == 3 and result["total"] == 6.0 and result["unpriced"] == 0
    row = result["missing"][0]
    assert (row["name"], row["missing"], row["unit_price"], row["line_price"]) == ("Lightning Bolt", 3, 2.0, 6.0)


def test_a_free_copy_covers_a_line_and_only_the_rest_is_missing(app, base):
    _line(1, "bolt", 3)
    _own("bolt", 2)
    _db.session.commit()
    result = _missing()
    assert result["missing_copies"] == 1
    assert result["missing"][0]["missing"] == 1 and result["lines"][0]["state"] == "missing"


def test_a_fully_covered_line_is_owned_not_in_the_deck_yet(app, base):
    _line(1, "bolt", 2)
    _own("bolt", 2)
    _db.session.commit()
    result = _missing()
    assert result["missing"] == [] and result["lines"][0]["state"] == "free_copy"


def test_marked_in_deck_and_proxy_lines_are_covered_without_a_free_copy(app, base):
    _line(1, "bolt", 2, status="in_deck")
    _line(1, "ring", 1, status="proxy")
    _db.session.commit()
    result = _missing()
    assert result["missing"] == []
    assert {l["state"] for l in result["lines"]} == {"in_deck", "proxy"}


def test_copies_marked_in_another_active_deck_are_not_free(app, base):
    _own("bolt", 2)
    _line(2, "bolt", 2, status="in_deck")          # the other active deck uses both copies
    _line(1, "bolt", 2)
    _db.session.commit()
    assert _missing()["missing_copies"] == 2


def test_an_inactive_deck_does_not_hold_copies(app, base):
    _own("bolt", 2)
    _line(3, "bolt", 2, status="in_deck")
    _line(1, "bolt", 2)
    _db.session.commit()
    assert _missing()["missing_copies"] == 0


def test_two_unmarked_lines_of_one_pool_share_the_free_copies(app, base):
    _own("bolt", 2)
    _line(1, "bolt", 2)
    _line(1, "bolt", 1, board="maybe")             # not a counted board: ignored
    _line(1, "bolt", 1)                            # a second line of the same card
    _db.session.commit()
    assert _missing()["missing_copies"] == 1


def test_finish_and_language_are_part_of_the_match_and_another_printing_is_only_a_note(app, base):
    _own("elf", 1)                                  # a Normal English copy of the Alpha printing
    _own("elf2", 1)                                 # and one of the Gamma printing
    _line(1, "elf", 1, finish="Foil")               # the deck wants a foil
    _line(1, "elf", 1, language="DE")
    _db.session.commit()
    result = _missing()
    assert result["missing_copies"] == 2
    assert all(r["other_free"] >= 1 for r in result["missing"])      # the note: you own it in another form
    assert result["missing"][0]["unit_price"] == 2.0                  # the foil price


def test_lines_without_a_price_are_counted(app, base):
    _line(1, "free", 2)
    _db.session.commit()
    result = _missing()
    assert result["missing_copies"] == 2 and result["total"] == 0 and result["unpriced"] == 1


def test_the_summary_needs_a_collection_and_something_missing(app, base):
    _line(1, "bolt", 2)
    _db.session.commit()
    assert svc.missing_summary(1, _deck()) is None                    # no collection at all
    _own("ring", 1)
    _db.session.commit()
    assert svc.missing_summary(1, _deck()) == {"copies": 2, "total": 4.0, "unpriced": 0}
    _own("bolt", 2)
    _db.session.commit()
    assert svc.missing_summary(1, _deck()) is None                    # nothing missing now


# --- the acquire list ---------------------------------------------------------------------------------------------

def test_add_all_missing_does_not_duplicate_and_raises_the_count(app, base):
    _line(1, "bolt", 2)
    _line(1, "ring", 1)
    _db.session.commit()
    assert svc.add_missing(1, _deck()) == {"items": 2, "copies": 3}
    assert svc.add_missing(1, _deck())["items"] == 0                  # nothing new
    _line(1, "bolt", 1)                                               # another line of the same card
    _db.session.commit()
    assert svc.add_missing(1, _deck())["items"] == 1
    items = {r["name"]: r["count"] for r in svc.list_items(1, 1)}
    assert items == {"Lightning Bolt": 3, "The One Ring": 1}


def test_manual_add_validates_and_merges(app, base):
    item = svc.add_item(1, None, "bolt", "foil", "de", 2, " a   note ")
    assert (item.finish, item.language, item.count, item.note, item.deck_id) == ("Foil", "DE", 2, "a note", None)
    again = svc.add_item(1, None, "bolt", "Foil", "DE", 3)
    assert again.id == item.id and again.count == 5
    for bad in (dict(finish="chrome"), dict(language="xx"), dict(count=0), dict(count=100), dict(count="x"),
                dict(note="x" * 201)):
        with pytest.raises(svc.AcquireError):
            svc.add_item(1, None, "ring", **{"finish": "Normal", "language": "EN", "count": 1, **bad})
    with pytest.raises(svc.AcquireError):
        svc.add_item(1, None, "nope")
    with pytest.raises(svc.AcquireError):
        svc.add_item(1, 4, "ring")                                    # a deck of somebody else
    _db.session.rollback()


def test_update_and_remove_items(app, base):
    item = svc.add_item(1, 1, "bolt", count=2)
    svc.update_item(1, item.id, 4, "cheap one")
    assert (item.count, item.note) == (4, "cheap one")
    assert svc.remove_items(1, [item.id]) == 1
    with pytest.raises(svc.AcquireError):
        svc.get_item(1, item.id)
    other = svc.add_item(2, None, "bolt")
    with pytest.raises(svc.AcquireError):
        svc.get_item(1, other.id)
    _db.session.rollback()


def test_lists_show_what_is_covered_now_and_the_totals(app, base):
    svc.add_item(1, 1, "bolt", count=2)
    svc.add_item(1, None, "ring")
    svc.add_item(1, 1, "free", count=1)
    _own("bolt", 2)
    _db.session.commit()
    rows = {r["name"]: r for r in svc.list_items(1, 1)}
    assert rows["Lightning Bolt"]["covered"] is True and rows["No Price"]["covered"] is False
    assert svc.totals(list(rows.values())) == {"copies": 3, "total": 4.0, "unpriced": 1}
    assert [r["name"] for r in svc.list_items(1, None)] == ["The One Ring"]
    summary = svc.list_summary(1)
    assert [s["deck_id"] for s in summary] == [None, 1] and summary[1]["copies"] == 3


# --- bought ---------------------------------------------------------------------------------------------------------

def test_bought_items_move_into_the_collection(app, base):
    a = svc.add_item(1, 1, "bolt", count=2)
    b = svc.add_item(1, None, "ring", "Foil", "DE", 1)
    result = svc.mark_bought(1, [a.id, b.id], "lp", " Box ", "2.50")
    _db.session.commit()
    assert result == {"items": 2, "created": 2, "merged": 0, "copies": 3}
    entries = sorted((e.scryfall_id, e.finish, e.condition, e.language, e.location, e.count, e.purchase_price)
                     for e in _db.session.scalars(sa.select(E)))
    assert entries == [("bolt", "Normal", "LP", "EN", "Box", 2, Decimal("2.50")),
                       ("ring", "Foil", "LP", "DE", "Box", 1, Decimal("2.50"))]
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(AcquireItem)) == 0


def test_bought_merges_into_an_entry_and_averages_the_price(app, base):
    _db.session.add(E(player_id=1, card_id="bolt", scryfall_id="bolt", finish="Normal", condition="NM",
                      language="EN", name="bolt", count=2, purchase_price=Decimal("1.00")))
    item = svc.add_item(1, 1, "bolt", count=2)
    result = svc.mark_bought(1, [item.id], "NM", "", "3.00")
    _db.session.commit()
    entry = _db.session.scalar(sa.select(E))
    assert result["merged"] == 1 and entry.count == 4 and entry.purchase_price == Decimal("2.00")


def test_bought_never_marks_a_deck_line_in_deck(app, base):
    line = _line(1, "bolt", 1)
    item = svc.add_item(1, 1, "bolt")
    svc.mark_bought(1, [item.id])
    _db.session.commit()
    assert _db.session.get(DeckComponent, line.id).physical_status == "unset"
    assert _missing()["missing_copies"] == 0 and _missing()["lines"][0]["state"] == "free_copy"


def test_bought_is_all_or_nothing(app, base):
    mine = svc.add_item(1, 1, "bolt")
    theirs = svc.add_item(2, None, "ring")
    _db.session.commit()
    with pytest.raises(svc.AcquireError):
        svc.mark_bought(1, [mine.id, theirs.id])
    with pytest.raises(svc.AcquireError):
        svc.mark_bought(1, [mine.id], condition="pristine")
    with pytest.raises(svc.AcquireError):
        svc.mark_bought(1, [])
    _db.session.rollback()
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(E)) == 0
    assert _db.session.get(AcquireItem, mine.id) is not None


# --- export ---------------------------------------------------------------------------------------------------------------

def test_wants_list_and_csv(app, base):
    svc.add_item(1, 1, "elf", count=2)
    svc.add_item(1, 1, "elf2", count=1)
    svc.add_item(1, 1, "bolt", "Foil", note="=cmd")
    rows = svc.list_items(1, 1)
    assert svc.wants_list(rows) == "1 Lightning Bolt\n3 Llanowar Elves\n"
    text = svc.csv_text(rows)
    assert text.splitlines()[0] == "Quantity,Name,Edition Code,Collector Number,Finish,Language,Price,Note"
    assert "'=cmd" in text and "Llanowar Elves" in text


# --- routes ----------------------------------------------------------------------------------------------------------------

def test_missing_page_and_the_header_link_are_for_the_owner(app, base):
    _line(1, "bolt", 2)
    _own("ring", 1)
    _db.session.commit()
    client = _client(app, 1)
    page = client.get("/decks/1/missing")
    assert page.status_code == 200 and b"missing-cards" in page.data and b"missing-total" in page.data
    overview = client.get("/decks/overview/1")
    assert overview.status_code == 200 and b'id="dv-missing"' in overview.data
    assert b"decks/1/missing/export" in page.data


def test_nobody_else_sees_the_missing_cards(app, base):
    _line(1, "bolt", 2)
    _db.session.commit()
    other = _client(app, 2)
    assert other.get("/decks/1/missing").status_code == 403
    assert other.post("/decks/1/missing/add").status_code == 403
    assert other.get("/decks/1/missing/export").status_code == 403
    assert b'id="dv-missing"' not in other.get("/decks/overview/1").data


def test_the_header_link_is_not_shown_without_a_collection(app, base):
    _line(1, "bolt", 2)
    _db.session.commit()
    assert b'id="dv-missing"' not in _client(app, 1).get("/decks/overview/1").data


def test_add_missing_route_and_the_list_page(app, base):
    _line(1, "bolt", 2)
    _own("ring", 1)
    _db.session.commit()
    client = _client(app, 1)
    r = client.post("/decks/1/missing/add")
    assert r.status_code == 302 and "/collection/acquire?deck_id=1" in r.headers["Location"]
    page = client.get("/collection/acquire?deck_id=1")
    assert page.status_code == 200 and b"acquire-items" in page.data and b"acquire-total" in page.data
    assert [i.count for i in _db.session.scalars(sa.select(AcquireItem))] == [2]


def test_add_by_name_and_from_a_search_result_and_edit_the_item(app, base):
    client = _client(app, 1)
    assert client.post("/collection/acquire/add", data={"name": "Lightning Bolt", "count": "2"}).status_code == 302
    assert client.post("/collection/acquire/add", data={"card_id": "ring", "finish": "Foil", "language": "DE",
                                                        "back": "/decks/1/cards/edit?s=1"}).headers["Location"] \
        == "/decks/1/cards/edit?s=1"
    items = {i.card_id: i for i in _db.session.scalars(sa.select(AcquireItem))}
    assert items["bolt"].count == 2 and items["ring"].finish == "Foil" and items["ring"].deck_id is None
    r = client.post(f"/collection/acquire/{items['bolt'].id}", data={"action": "update", "count": "5", "note": "n"})
    assert r.status_code == 302 and _db.session.get(AcquireItem, items["bolt"].id).count == 5
    client.post("/collection/acquire/add", data={"name": "Nobody"})
    assert len(list(_db.session.scalars(sa.select(AcquireItem)))) == 2
    client.post(f"/collection/acquire/{items['ring'].id}", data={"action": "remove"})
    assert len(list(_db.session.scalars(sa.select(AcquireItem)))) == 1


def test_selected_items_route_bought_and_remove(app, base):
    a = svc.add_item(1, None, "bolt", count=2)
    b = svc.add_item(1, None, "ring")
    _db.session.commit()
    client = _client(app, 1)
    r = client.post("/collection/acquire/selected", data={"action": "bought", "item_id": [str(a.id)],
                                                          "condition": "NM", "price_each": "1.5"})
    assert r.status_code == 302
    entry = _db.session.scalar(sa.select(E))
    assert entry.scryfall_id == "bolt" and entry.count == 2 and entry.purchase_price == Decimal("1.50")
    client.post("/collection/acquire/selected", data={"action": "remove", "item_id": [str(b.id)]})
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(AcquireItem)) == 0
    assert _db.session.scalar(sa.select(AuditLog).where(AuditLog.action == "acquire_bought")) is not None


def test_export_routes(app, base):
    _line(1, "bolt", 2)
    _db.session.commit()
    svc.add_item(1, 1, "bolt", count=2)
    _db.session.commit()
    client = _client(app, 1)
    assert client.get("/collection/acquire/export?deck_id=1").data == b"2 Lightning Bolt\n"
    assert client.get("/collection/acquire/export?deck_id=1&format=csv").mimetype == "text/csv"
    assert client.get("/decks/1/missing/export").data == b"2 Lightning Bolt\n"
    assert client.get("/decks/1/missing/export?format=csv").mimetype == "text/csv"
    assert client.get("/collection/acquire/export?deck_id=4").status_code == 404


def test_the_lists_of_other_players_are_closed(app, base):
    item = svc.add_item(2, None, "bolt")
    _db.session.commit()
    client = _client(app, 1)
    assert client.get("/collection/acquire?deck_id=4").status_code == 404
    client.post(f"/collection/acquire/{item.id}", data={"action": "remove"})
    assert _db.session.get(AcquireItem, item.id) is not None


def test_the_search_in_a_deck_offers_the_wishlist(app, base):
    body = _client(app, 1).get("/decks/1/cards/edit?s=1&name=bolt").data.decode()
    assert "Add to wishlist" in body and "/collection/acquire/add" in body


def test_parked_acquire_lists_leave_no_wishlist_button_and_no_link(app, base):
    app.config['ENABLE_ACQUIRE'] = False
    try:
        client = _client(app, 1)
        body = client.get("/decks/1/cards/edit?s=1&name=bolt").data.decode()
        assert "Add to wishlist" not in body and "/collection/acquire" not in body
        missing = client.get("/decks/1/missing").data.decode()
        assert "/collection/acquire" not in missing and "missing/add" not in missing
        assert client.post("/decks/1/missing/add").status_code == 404
    finally:
        app.config['ENABLE_ACQUIRE'] = True


def test_every_new_route_needs_login(app, base):
    anonymous = app.test_client()
    for url in ("/decks/1/missing", "/decks/1/missing/export", "/collection/acquire", "/collection/acquire/export"):
        assert anonymous.get(url).status_code == 302, url
    for url in ("/decks/1/missing/add", "/collection/acquire/add", "/collection/acquire/1",
                "/collection/acquire/selected"):
        assert anonymous.post(url, data={}).status_code == 302, url
