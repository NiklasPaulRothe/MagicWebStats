"""Spec S8: text import (preview, add, replace), export formats, sync of linked decks, new decks from links."""
import csv
import io
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardTag, Color, ColorComponent, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckComponentCategory, DeckComponentTag, DeckEvent, DeckSnapshot, DeckSnapshotBoard,
                        DeckSnapshotLine, DeckTag, Player, User)
from app.services import decklist_export_service as ex
from app.services import decklist_import_service as im
from app.services import deck_sync_service as sync
from app.services.deck_edit_service import DeckEditError
from app.third_party_data import deckbuilder

MODELS = (AuditLog, DeckSnapshotLine, DeckSnapshotBoard, DeckSnapshot, DeckEvent, DeckComponentTag, CardTag,
          DeckComponentCategory, DeckComponent, DeckTag, DeckBoard, Deck, CardColorIdentity, Card, User, Player,
          ColorComponent, Color, ColorIdentity)


def _green_commander():
    """The colour identity of a new deck is computed from its commander: make Elf Leader green."""
    _db.session.add(Color(name="Green", abbreviation="G"))
    _db.session.flush()
    _db.session.add_all([ColorComponent(color_identity="G", color="Green"),
                         CardColorIdentity(card_id="leader", color="G")])
    _db.session.commit()


def _user(id, name, player_id, role="user"):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role=role)
    user.set_password("pw")
    return user


def _card(id, name, set_code, number, released, oracle):
    _db.session.add(Card(id=id, oracle_id=oracle, name=name, type_line="Instant", layout="normal",
                         set_code=set_code, set_name=set_code.upper(), collector_number=number,
                         rarity="common", released_at=released))


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([_user(1, "alice", 1), _user(2, "bob", 2), Player(id=1, name="Alice"),
                             Player(id=2, name="Bob"), ColorIdentity(name="G", amount=1)])
        _card("bolt-m10", "Lightning Bolt", "m10", "146", date(2009, 7, 17), "o-bolt")
        _card("bolt-2x2", "Lightning Bolt", "2x2", "117", date(2022, 7, 8), "o-bolt")
        _card("sol", "Sol Ring", "c21", "263", date(2021, 4, 23), "o-sol")
        _card("fire", "Fire // Ice", "mh2", "290", date(2021, 6, 18), "o-fire")
        _card("leader", "Elf Leader", "abc", "1", date(2020, 1, 1), "o-leader")
        _db.session.flush()
        _db.session.add_all([
            Deck(id=1, name="Elves", commander="Elf Leader", player_id=1, active=True, color_identity="G"),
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


def _board(kind, deck_id=1):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))


def _lines(deck_id=1):
    return list(_db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == deck_id)
                                    .order_by(DeckComponent.id)))


def _link(deck, site="archidekt", site_id="9"):
    deck.decklist, deck.decksite, deck.archidekt_id = f"https://{site}.com/decks/{site_id}", site, site_id
    _db.session.commit()


# --- parsing (Requirement 1) ------------------------------------------------------------------------

def test_parse_common_formats():
    text = """Commander
1 Elf Leader
Deck
4 Lightning Bolt (M10) 146
2x Sol Ring
1 Fire // Ice (MH2) 290 *F*
SB: 1 Lightning Bolt
// Maybeboard
1 Sol Ring #ramp #artifact
1x Lightning Bolt (2x2) 117 [Removal,Burn{top}] ^Have,#37d67a^
Sideboard:
3 Sol Ring
Not a card line at 0 qty: 0 Bolt
"""
    lines, unknown = im.parse_text(text)
    got = [(l.quantity, l.name, l.set_code, l.number, l.finish, l.kind) for l in lines]
    assert got[:5] == [(1, "Elf Leader", None, None, "Normal", "commander"),
                       (4, "Lightning Bolt", "m10", "146", "Normal", "main"),
                       (2, "Sol Ring", None, None, "Normal", "main"),
                       (1, "Fire // Ice", "mh2", "290", "Foil", "main"),
                       (1, "Lightning Bolt", None, None, "Normal", "side")]
    assert (lines[5].kind, lines[5].tags) == ("maybe", ["ramp", "artifact"])
    assert (lines[6].set_code, lines[6].number, lines[6].categories) == ("2x2", "117", ["Removal", "Burn"])
    assert (lines[7].quantity, lines[7].kind) == (3, "side")
    assert len(lines) == 9 and lines[8].name.startswith("Not a card line")   # an unknown card, not a parse error


def test_archidekt_board_categories():
    lines, _ = im.parse_text("1x Elf Leader (abc) 1 [Commander{top}]\n1x Sol Ring [Maybeboard{noDeck}{noPrice},Ramp]")
    assert [(l.kind, l.categories) for l in lines] == [("commander", []), ("maybe", ["Ramp"])]


def test_parse_limits():
    with pytest.raises(DeckEditError):
        im.parse_text("1 Sol Ring\n" * (im.MAX_TEXT_LINES + 1))
    with pytest.raises(DeckEditError):
        im.parse_text("x" * (im.MAX_TEXT_BYTES + 1))


# --- preview (Requirement 1) ------------------------------------------------------------------------

def test_preview_resolves_printings_and_lists_unknown(app, base):
    preview = im.build_preview(_deck(), _u(1), "4 Lightning Bolt (M10) 146\n1 Lightning Bolt (2X2)\n"
                                                "1 Lightning Bolt\n1 Fire\n2 Nonexistent Card")
    ids = [r["card_id"] for r in preview["rows"]]
    assert ids == ["bolt-m10", "bolt-2x2", "bolt-2x2", "fire"]       # exact, newest in set, newest, front face
    assert [u["raw"] for u in preview["unknown"]] == ["2 Nonexistent Card"]
    assert _lines() == []                                              # nothing saved


def test_preview_flags_cards_already_in_the_deck(app, base):
    _db.session.add(DeckComponent(deck_id=1, name="Lightning Bolt", count=1, card_id="bolt-m10",
                                  board_id=_board("main").id))
    _db.session.commit()
    preview = im.build_preview(_deck(), _u(1), "2 Lightning Bolt (2X2) 117\n1 Sol Ring")
    assert [(r["name"], r["status"], r["in_deck"]) for r in preview["rows"]] == \
        [("Lightning Bolt", "existing", 1), ("Sol Ring", "new", 0)]


def test_preview_refused_for_linked_or_foreign_decks(app, base):
    with pytest.raises(DeckEditError):
        im.build_preview(_deck(), _u(2), "1 Sol Ring")
    _link(_deck())
    with pytest.raises(DeckEditError):
        im.build_preview(_deck(), _u(1), "1 Sol Ring")


# --- apply (Requirement 1, Q4) ------------------------------------------------------------------------

def test_apply_add_with_conflict_choices(app, base):
    _db.session.add_all([
        DeckComponent(deck_id=1, name="Lightning Bolt", count=1, card_id="bolt-m10", board_id=_board("main").id),
        DeckComponent(deck_id=1, name="Sol Ring", count=1, card_id="sol", board_id=_board("main").id)])
    _db.session.commit()
    text = "2 Lightning Bolt (M10) 146\n3 Sol Ring\n1 Elf Leader [Ramp] #new\n1 Missing Card"
    result = im.apply_import(_deck(), _u(1), text, "add", {1: "set"})
    _db.session.commit()
    assert result == {"added": 1, "merged": 2, "kept": 0, "unknown": 1}
    counts = {l.name: l.count for l in _lines()}
    assert counts == {"Lightning Bolt": 3, "Sol Ring": 3, "Elf Leader": 1}
    leader = next(l for l in _lines() if l.name == "Elf Leader")
    assert leader.primary_category == "Ramp"
    assert _db.session.scalar(sa.select(CardTag.name)) == "new"
    event = _db.session.scalar(sa.select(DeckEvent).where(DeckEvent.kind == "import"))
    assert event.data["source"] == "text" and event.data["unknown"] == 1


def test_apply_keep(app, base):
    _db.session.add(DeckComponent(deck_id=1, name="Sol Ring", count=1, card_id="sol", board_id=_board("main").id))
    _db.session.commit()
    assert im.apply_import(_deck(), _u(1), "5 Sol Ring", "add", {0: "keep"})["kept"] == 1
    assert _lines()[0].count == 1


def test_apply_replace_keeps_marks_of_lines_that_come_back(app, base):
    keep = DeckComponent(deck_id=1, name="Sol Ring", count=1, card_id="sol", board_id=_board("main").id,
                         physical_status="in_deck")
    gone = DeckComponent(deck_id=1, name="Lightning Bolt", count=4, card_id="bolt-m10", board_id=_board("main").id)
    _db.session.add_all([keep, gone])
    _db.session.commit()
    im.apply_import(_deck(), _u(1), "2 Sol Ring (C21) 263\nSideboard\n1 Fire // Ice", "replace",
                    snapshot_name="Before")
    _db.session.commit()
    lines = {l.name: l for l in _lines()}
    assert set(lines) == {"Sol Ring", "Fire // Ice"}
    assert lines["Sol Ring"].id == keep.id and lines["Sol Ring"].physical_status == "in_deck"
    assert lines["Sol Ring"].count == 2 and lines["Fire // Ice"].board_id == _board("side").id
    assert _db.session.scalar(sa.select(DeckSnapshot.name)) == "Before"


def test_import_routes(app, base):
    client = _client(app, 1)
    page = client.post("/decks/1/import/preview", data={"decklist": "2 Sol Ring\n1 Unknown Thing", "mode": "add"})
    body = page.get_data(as_text=True)
    assert page.status_code == 200 and "Sol Ring" in body and "Unknown Thing" in body and _lines() == []
    r = client.post("/decks/1/import/apply", data={"decklist": "2 Sol Ring", "mode": "add"})
    assert r.status_code == 302 and [(l.name, l.count) for l in _lines()] == [("Sol Ring", 2)]
    upload = client.post("/decks/1/import/preview", data={"mode": "add", "file": (io.BytesIO(b"1 Fire"), "list.txt")},
                         content_type="multipart/form-data")
    assert "Fire // Ice" in upload.get_data(as_text=True)


def test_import_routes_refuse_others(app, base):
    assert _client(app, 2).post("/decks/1/import/preview", data={"decklist": "1 Sol Ring"}).status_code == 403
    assert _client(app, 2).post("/decks/1/import/apply", data={"decklist": "1 Sol Ring"}).status_code == 403


# --- export (Requirement 3, Q2, Q3) -----------------------------------------------------------------------

@pytest.fixture()
def filled(base):
    leader = DeckComponent(deck_id=1, name="Elf Leader", count=1, card_id="leader", board_id=_board("commander").id)
    bolt = DeckComponent(deck_id=1, name="Lightning Bolt", count=4, card_id="bolt-m10", board_id=_board("main").id,
                         physical_finish="Foil", physical_status="in_deck")
    side = DeckComponent(deck_id=1, name="Sol Ring", count=1, card_id="sol", board_id=_board("side").id)
    maybe = DeckComponent(deck_id=1, name="Fire // Ice", count=1, card_id="fire", board_id=_board("maybe").id)
    _db.session.add_all([leader, bolt, side, maybe])
    _db.session.flush()
    _db.session.add(DeckComponentCategory(deck_component_id=bolt.id, category="Removal", position=0))
    tag = CardTag(user_id=1, deck_id=1, name="burn")
    _db.session.add(tag)
    _db.session.flush()
    _db.session.add(DeckComponentTag(deck_component_id=bolt.id, tag_id=tag.id))
    _db.session.commit()


def _export(fmt, boards="counted", owner=True):
    return ex.export_deck(_deck(), fmt, boards, owner)[0]


def test_text_and_arena_exports(app, filled):
    assert _export("text") == "Commander\n1 Elf Leader (ABC) 1\n\nMainboard\n4 Lightning Bolt (M10) 146 *F*\n"
    assert "*F*" not in _export("text", owner=False)
    assert _export("arena", "all") == ("Commander\n1 Elf Leader (ABC) 1\n\nDeck\n4 Lightning Bolt (M10) 146\n\n"
                                       "Sideboard\n1 Sol Ring (C21) 263\n")


def test_mtgo_moxfield_archidekt_cardmarket(app, filled):
    assert _export("mtgo", "all") == "4 Lightning Bolt\n\n1 Elf Leader\n1 Sol Ring\n"
    mox = _export("moxfield", "all")
    assert "COMMANDER:" in mox and "4 Lightning Bolt (M10) 146 *F* #burn" in mox and "MAYBEBOARD:" in mox
    assert "#burn" not in _export("moxfield", "all", owner=False)
    arch = _export("archidekt", "all")
    assert "1x Elf Leader (abc) 1 [Commander]" in arch and "4x Lightning Bolt (m10) 146 *F* [Removal]" in arch
    assert "[Maybeboard{noDeck}{noPrice}]" in arch
    assert sorted(_export("cardmarket").splitlines()) == ["1 Elf Leader", "4 Lightning Bolt"]


def test_csv_export_columns_by_role(app, filled):
    rows = list(csv.reader(io.StringIO(_export("csv", "all"))))
    assert rows[0][-4:] == ["tags", "finish", "language", "collection_status"]
    bolt = next(r for r in rows if r[1] == "Lightning Bolt")
    assert bolt[4] == "bolt-m10" and bolt[-4:] == ["burn", "Foil", "EN", "in_deck"]
    public = list(csv.reader(io.StringIO(_export("csv", "all", owner=False))))
    assert public[0][-1] == "categories"


def test_csv_guards_against_formulas():
    assert ex._csv_safe("=1+1") == "'=1+1" and ex._csv_safe("Sol Ring") == "Sol Ring"


def test_export_route_and_privacy(app, filled):
    r = _client(app, 1).get("/decks/1/export?format=csv&boards=all")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    assert "collection_status" in r.get_data(as_text=True)


def test_export_for_others_has_no_marks_and_private_is_refused(app, filled):
    body = _client(app, 2).get("/decks/1/export?format=csv").get_data(as_text=True)
    assert "collection_status" not in body and "Lightning Bolt" in body


def test_private_deck_export_is_refused(app, filled):
    _deck().visibility = "private"
    _db.session.commit()
    assert _client(app, 2).get("/decks/1/export").status_code == 403


# --- sync (Requirement 4) -------------------------------------------------------------------------------

SOURCE = {"name": "Elves", "tags": ["Combo"], "lines": [
    {"name": "Lightning Bolt", "uid": "bolt-2x2", "quantity": 4, "kind": "main", "board_name": None,
     "categories": ["Removal"], "finish": "Normal"},
    {"name": "Sol Ring", "uid": "sol", "quantity": 2, "kind": "main", "board_name": None,
     "categories": [], "finish": "Normal"},
    {"name": "Fire // Ice", "uid": "fire", "quantity": 1, "kind": "custom", "board_name": "Tokens",
     "categories": [], "finish": "Foil"}]}


@pytest.fixture()
def linked(base, monkeypatch):
    deck = _deck()
    _link(deck)
    _db.session.add_all([
        DeckComponent(deck_id=1, name="Sol Ring", count=1, card_id="sol", board_id=_board("main").id,
                      physical_status="in_deck", physical_language="DE"),
        DeckComponent(deck_id=1, name="Elf Leader", count=1, card_id="leader", board_id=_board("commander").id)])
    _db.session.commit()
    monkeypatch.setattr(deckbuilder, "fetch_source", lambda site, site_id: SOURCE)


def test_sync_check_shows_the_difference_and_saves_nothing(app, linked):
    result = sync.check(_deck(), _u(1))
    diff = result["diff"]
    assert [c["name"] for c in diff["added"]] == ["Lightning Bolt", "Fire // Ice"]     # by board, then name
    assert [c["name"] for c in diff["removed"]] == ["Elf Leader"]
    assert diff["changed"] == [{"board": "Mainboard", "name": "Sol Ring", "old": 1, "new": 2}]
    assert len(_lines()) == 2


def test_sync_apply_keeps_marks(app, linked):
    result = sync.apply(_deck(), _u(1))
    _db.session.commit()
    lines = {l.name: l for l in _lines()}
    assert set(lines) == {"Lightning Bolt", "Sol Ring", "Fire // Ice"}
    assert (lines["Sol Ring"].physical_status, lines["Sol Ring"].physical_language) == ("in_deck", "DE")
    assert result["marks_restored"] == 1
    assert lines["Lightning Bolt"].primary_category == "Removal"
    assert _db.session.scalar(sa.select(DeckTag.tag)) == "Combo"
    event = _db.session.scalar(sa.select(DeckEvent).where(DeckEvent.kind == "import"))
    assert event.data["mode"] == "sync"


def test_sync_failure_changes_nothing(app, base, monkeypatch):
    _link(_deck())
    def boom(site, site_id):
        raise RuntimeError("down")
    monkeypatch.setattr(deckbuilder, "fetch_source", boom)
    with pytest.raises(DeckEditError):
        sync.check(_deck(), _u(1))
    with pytest.raises(DeckEditError):
        sync.apply(_deck(), _u(1))


def test_sync_needs_a_link_and_the_owner(app, linked):
    with pytest.raises(DeckEditError):
        sync.check(_deck(), _u(2))
    with pytest.raises(DeckEditError):
        sync.check(_deck(2), _u(2))


def test_sync_routes(app, linked):
    client = _client(app, 1)
    page = client.get("/decks/1/sync").get_data(as_text=True)
    assert "Apply these changes" in page and "Elf Leader" in page
    assert len(_lines()) == 2
    assert client.post("/decks/1/sync").status_code == 302
    assert len(_lines()) == 3


def test_old_reload_endpoint_points_to_the_sync(app, linked):
    r = _client(app, 1).post("/decks/1/reload")
    assert r.status_code == 410 and r.get_json()["sync_url"].endswith("/decks/1/sync")
    assert len(_lines()) == 2


@pytest.mark.parametrize("method,path", [("get", "/decks/1/export"), ("post", "/decks/1/import/preview"),
                                         ("post", "/decks/1/import/apply"), ("get", "/decks/1/sync"),
                                         ("post", "/decks/1/sync")])
def test_s8_routes_need_login(app, base, method, path):
    r = getattr(app.test_client(), method)(path)
    assert r.status_code in (301, 302, 401) and "login" in (r.headers.get("Location") or "login")


# --- the loaders after the split into fetch and write -----------------------------------------------------

def test_write_source_and_loader(app, base, monkeypatch):
    monkeypatch.setattr(deckbuilder, "fetch_archidekt_source", lambda site_id: SOURCE)
    deckbuilder.load_cards_from_archidekt("9", 1)
    lines = {l.name: l for l in _lines()}
    assert {n: l.count for n, l in lines.items()} == {"Lightning Bolt": 4, "Sol Ring": 2, "Fire // Ice": 1}
    assert lines["Fire // Ice"].board_id == _db.session.scalar(
        sa.select(DeckBoard.id).where(DeckBoard.deck_id == 1, DeckBoard.name == "Tokens"))
    assert lines["Fire // Ice"].in_deck is False and lines["Fire // Ice"].physical_finish == "Foil"
    assert _db.session.scalar(sa.select(DeckEvent.kind).where(DeckEvent.kind == "import")) == "import"


def test_loader_failure_leaves_the_deck(app, base, monkeypatch):
    _db.session.add(DeckComponent(deck_id=1, name="Sol Ring", count=1, card_id="sol", board_id=_board("main").id))
    _db.session.commit()
    def boom(site_id):
        raise RuntimeError("down")
    monkeypatch.setattr(deckbuilder, "fetch_moxfield_source", boom)
    deckbuilder.load_cards_from_moxfield("x", 1)
    assert [l.name for l in _lines()] == ["Sol Ring"]


# --- new decks from a link (Q1) or a list (Q5) --------------------------------------------------------------

def test_new_deck_linked_or_copied(app, base, monkeypatch):
    monkeypatch.setattr(deckbuilder, "fetch_moxfield_source", lambda site_id: SOURCE)
    _green_commander()
    client = _client(app, 1)
    client.post("/decks/new", data={"name": "Linked", "commander": "Elf Leader", "color_identity": "G",
                                    "format": "Commander", "visibility": "site",
                                    "link": "https://moxfield.com/decks/abc", "link_mode": "link"})
    linked = _db.session.scalar(sa.select(Deck).where(Deck.name == "Linked"))
    assert linked.decksite == "moxfield" and linked.archidekt_id == "abc" and len(_lines(linked.id)) == 3
    client.post("/decks/new", data={"name": "Copy", "commander": "Elf Leader", "color_identity": "G",
                                    "format": "Commander", "visibility": "site",
                                    "link": "https://moxfield.com/decks/abc", "link_mode": "copy"})
    copy = _db.session.scalar(sa.select(Deck).where(Deck.name == "Copy"))
    assert copy.decklist is None and copy.archidekt_id is None and len(_lines(copy.id)) == 3


def test_new_deck_from_a_pasted_list_shows_the_preview(app, base):
    _green_commander()
    r = _client(app, 1).post("/decks/new", data={"name": "Pasted", "commander": "Elf Leader", "color_identity": "G",
                                                 "format": "Commander", "visibility": "site",
                                                 "decklist": "4 Lightning Bolt"})
    deck = _db.session.scalar(sa.select(Deck).where(Deck.name == "Pasted"))
    assert r.status_code == 200 and "Import preview" in r.get_data(as_text=True)
    # Nothing of the pasted list is added before the preview is confirmed; only the chosen commander is there.
    assert [l.name for l in _lines(deck.id)] == ["Elf Leader"]


# --- the nightly reload (owner answer Q6: it stays, and keeps the marks) -----------------------------------

def test_reload_keeping_marks_without_a_user(app, linked):
    """The nightly run has no logged-in user; it refreshes the list and keeps the marks."""
    result = sync.reload_keeping_marks(_deck())
    _db.session.commit()
    sol = next(l for l in _lines() if l.name == "Sol Ring")
    assert (sol.count, sol.physical_status, sol.physical_language) == (2, "in_deck", "DE")
    assert result["marks_restored"] == 1
    event = _db.session.scalar(sa.select(DeckEvent).where(DeckEvent.kind == "import"))
    assert event.user_id is None


def test_reload_keeps_the_printing_of_cards_already_in_the_deck(app, linked):
    """Owner decision 7.12.2026: a card already in the deck keeps its printing, finish and language on this
    site (the source says bolt-2x2); only new cards take the source's printing."""
    _db.session.add(DeckComponent(deck_id=1, name="Lightning Bolt", count=4, card_id="bolt-m10",
                                  board_id=_board("main").id, physical_finish="Foil", physical_language="JA"))
    _db.session.commit()
    result = sync.check(_deck(), _u(1))
    assert "printing_changes" not in result
    sync.reload_keeping_marks(_deck())
    _db.session.commit()
    lines = {l.name: l for l in _lines()}
    bolt = lines["Lightning Bolt"]
    assert (bolt.card_id, bolt.physical_finish, bolt.physical_language) == ("bolt-m10", "Foil", "JA")
    assert bolt.primary_category == "Removal"                       # the rest of the line follows the source
    assert lines["Fire // Ice"].card_id == "fire" and lines["Fire // Ice"].physical_finish == "Foil"


def test_nightly_job_uses_the_mark_keeping_reload():
    from pathlib import Path
    source = (Path(__file__).resolve().parent.parent / "scripts" / "fetch_card_data.py").read_text(encoding="utf-8")
    body = source.split("def reload_all_decks", 1)[1].split("\ndef ", 1)[0]
    assert "reload_keeping_marks(deck)" in body and "load_cards_from_" not in body
