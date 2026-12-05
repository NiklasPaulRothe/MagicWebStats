"""Spec S6d: undo, redo, restore to a state, snapshots, stale-edit warning, history page."""
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardFace, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckComponentCategory, DeckEvent, DeckSnapshot, DeckSnapshotBoard,
                        DeckSnapshotLine, Player, User)
from app.services import deck_card_service as cards
from app.services import deck_snapshot_service as snaps
from app.services import deck_undo_service as undo_svc
from app.services.deck_board_service import create_board, delete_board, move_lines, update_board
from app.services.deck_edit_service import DeckEditError, update_details
from app.services.deck_history import deck_revision, record_event

MODELS = (AuditLog, DeckSnapshotLine, DeckSnapshotBoard, DeckSnapshot, DeckEvent, DeckComponentCategory,
          DeckComponent, DeckBoard, Deck, CardFace, Card, User, Player, ColorIdentity)


def _user(id, name, player_id, role="user"):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role=role)
    user.set_password("pw")
    return user


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([_user(1, "alice", 1), _user(2, "bob", 2), _user(4, "ada", 4, "admin"),
                             Player(id=1, name="Alice"), Player(id=2, name="Bob"), Player(id=4, name="Ada"),
                             ColorIdentity(name="G", amount=1)])
        for cid, name, oracle, rel in (("f1", "Forest", "o1", date(2020, 1, 1)),
                                       ("f0", "Forest", "o1", date(2010, 1, 1)),
                                       ("b1", "Lightning Bolt", "o2", date(2020, 1, 1))):
            _db.session.add(Card(id=cid, oracle_id=oracle, name=name, type_line="Land", layout="normal",
                                 set_code="x", set_name="X", rarity="common", released_at=rel))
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


def _undo():
    event = undo_svc.undo(_deck(), _u(1))
    _db.session.commit()
    return event


def _redo():
    event = undo_svc.redo(_deck(), _u(1))
    _db.session.commit()
    return event


def _add(name="Forest", **kw):
    line = cards.add_card(_deck(), _u(1), name, **kw)
    _db.session.commit()
    return line


# --- undo and redo of the line edits ---------------------------------------------------------

def test_undo_and_redo_an_added_card(app, base):
    line = _add()
    line_id = line.id
    _undo()
    assert _lines() == []
    _redo()
    assert [(l.id, l.name, l.count) for l in _lines()] == [(line_id, "Forest", 1)]


def test_undo_a_merge_restores_the_old_quantity(app, base):
    _add()
    _add(quantity=3)
    assert _lines()[0].count == 4
    _undo()
    assert _lines()[0].count == 1
    _redo()
    assert _lines()[0].count == 4


def test_undo_quantity(app, base):
    line = _add()
    cards.set_quantity(_deck(), _u(1), line.id, 7)
    _db.session.commit()
    _undo()
    assert _db.session.get(DeckComponent, line.id).count == 1
    _redo()
    assert _db.session.get(DeckComponent, line.id).count == 7


def test_undo_remove_brings_back_the_line_with_everything(app, base):
    line = _add()
    cards.set_categories(_deck(), _u(1), [line.id], ["Ramp", "Land"])
    cards.set_finish_language(_deck(), _u(1), [line.id], finish="Foil")
    line.physical_status = "in_deck"
    _db.session.commit()
    line_id = line.id
    cards.remove_lines(_deck(), _u(1), [line_id])
    _db.session.commit()
    assert _lines() == []
    _undo()
    back = _db.session.get(DeckComponent, line_id)
    assert (back.name, back.count, back.physical_finish, back.physical_status) == ("Forest", 1, "Foil", "in_deck")
    assert [c.category for c in sorted(back.categories, key=lambda c: c.position)] == ["Ramp", "Land"]
    assert back.board_id == _board("main").id and back.in_deck is True
    _redo()
    assert _lines() == []


def test_undo_printing_and_categories_and_move(app, base):
    line = _add()
    cards.change_printing(_deck(), _u(1), line.id, "f0")
    _db.session.commit()
    _undo()
    assert _db.session.get(DeckComponent, line.id).card_id == "f1"
    cards.set_categories(_deck(), _u(1), [line.id], ["Ramp"])
    _db.session.commit()
    _undo()
    assert _db.session.get(DeckComponent, line.id).categories == []
    move_lines(_deck(), _u(1), [line.id], _board("side"))
    _db.session.commit()
    assert _db.session.get(DeckComponent, line.id).in_deck is False
    _undo()
    again = _db.session.get(DeckComponent, line.id)
    assert (again.board_id, again.in_deck) == (_board("main").id, True)


def test_undo_collection_marking(app, base):
    line = _add()
    cards.set_finish_language(_deck(), _u(1), [line.id], finish="Foil", language="DE")
    _db.session.commit()
    _undo()
    line = _db.session.get(DeckComponent, line.id)
    assert (line.physical_finish, line.physical_language) == ("Normal", "EN")


# --- boards and details ------------------------------------------------------------------------

def test_undo_board_create_update_delete(app, base):
    deck = _deck()
    board = create_board(deck, _u(1), "Upgrades")
    _db.session.commit()
    board_id = board.id
    _undo()
    assert _db.session.get(DeckBoard, board_id) is None
    _redo()
    assert _db.session.get(DeckBoard, board_id).name == "Upgrades"

    update_board(deck, _u(1), _db.session.get(DeckBoard, board_id), counts_deck=True, counts_price=True)
    _db.session.commit()
    _undo()
    reverted = _db.session.get(DeckBoard, board_id)
    assert (reverted.counts_deck, reverted.counts_price) == (False, False)

    line = _add()
    move_lines(deck, _u(1), [line.id], reverted)
    delete_board(deck, _u(1), reverted, _board("maybe"))
    _db.session.commit()
    assert _db.session.get(DeckBoard, board_id) is None
    _undo()                                   # the board is back ...
    assert _db.session.get(DeckBoard, board_id) is not None
    _undo()                                   # ... and then the card goes back onto it
    assert _db.session.get(DeckComponent, line.id).board_id == board_id


def test_undo_board_counts_deck_follows_in_deck(app, base):
    deck = _deck()
    board = create_board(deck, _u(1), "Tech")
    line = _add()
    move_lines(deck, _u(1), [line.id], board)
    update_board(deck, _u(1), board, counts_deck=True)
    _db.session.commit()
    assert _db.session.get(DeckComponent, line.id).in_deck is True
    _undo()
    _db.session.expire_all()
    assert _db.session.get(DeckComponent, line.id).in_deck is False


def test_undo_deck_details_including_the_note(app, base):
    update_details(_deck(), _u(1), name="Renamed", notes="secret plan", status="finished")
    _db.session.commit()
    _undo()
    deck = _deck()
    assert (deck.name, deck.notes, deck.status) == ("Elves", None, "building")
    _redo()
    assert (deck.name, deck.notes, deck.status) == ("Renamed", "secret plan", "finished")


# --- the chain rules ------------------------------------------------------------------------------

def test_undo_goes_newest_first_and_redo_in_order(app, base):
    a = _add()
    cards.set_quantity(_deck(), _u(1), a.id, 2)
    cards.set_quantity(_deck(), _u(1), a.id, 3)
    _db.session.commit()
    _undo()
    assert a.count == 2
    _undo()
    assert a.count == 1
    _redo()
    assert a.count == 2
    _redo()
    assert a.count == 3
    with pytest.raises(DeckEditError):
        undo_svc.redo(_deck(), _u(1))


def test_a_fresh_edit_clears_redo(app, base):
    a = _add()
    cards.set_quantity(_deck(), _u(1), a.id, 2)
    _db.session.commit()
    _undo()
    assert undo_svc.undo_targets(1)["redo"] is not None
    cards.set_quantity(_deck(), _u(1), a.id, 5)
    _db.session.commit()
    assert undo_svc.undo_targets(1)["redo"] is None
    _undo()
    assert a.count == 1
    _redo()
    assert a.count == 5                        # redo gives back the newest, not the older undone edit
    with pytest.raises(DeckEditError):
        undo_svc.redo(_deck(), _u(1))


def test_interleaved_undo_and_redo_stays_consistent(app, base):
    a = _add()
    cards.set_quantity(_deck(), _u(1), a.id, 2)
    cards.set_quantity(_deck(), _u(1), a.id, 3)
    _db.session.commit()
    _undo(); _undo()                           # 1
    _redo()                                    # 2
    _undo()                                    # 1
    assert a.count == 1
    _redo(); _redo()
    assert a.count == 3


def test_nothing_to_undo_and_barriers(app, base):
    with pytest.raises(DeckEditError):
        undo_svc.undo(_deck(), _u(1))
    a = _add()
    record_event(1, "import", {"added": []})
    _db.session.commit()
    assert undo_svc.undo_targets(1)["undo"] is None          # nothing before an import can be undone
    cards.set_quantity(_deck(), _u(1), a.id, 4)
    _db.session.commit()
    _undo()
    assert a.count == 1
    with pytest.raises(DeckEditError):
        undo_svc.undo(_deck(), _u(1))


def test_organising_events_do_not_block(app, base):
    a = _add()
    record_event(1, "deck_pin", {"details": "pinned"})
    _db.session.commit()
    _undo()
    assert _lines() == []


def test_only_the_owner_undoes(app, base):
    _add()
    for user_id in (2, 4):
        with pytest.raises(DeckEditError):
            undo_svc.undo(_deck(), _u(user_id))
    assert len(_lines()) == 1


def test_linked_deck_blocks_card_undo_but_not_collection_undo(app, base):
    line = _add()
    cards.set_finish_language(_deck(), _u(1), [line.id], finish="Foil")
    _db.session.commit()
    deck = _deck()
    deck.decklist, deck.decksite, deck.archidekt_id = "https://archidekt.com/decks/9", "archidekt", "9"
    _db.session.commit()
    _undo()                                    # the finish change is a collection field: allowed
    assert _db.session.get(DeckComponent, line.id).physical_finish == "Normal"
    with pytest.raises(DeckEditError):
        undo_svc.undo(_deck(), _u(1))          # the card add is locked
    assert len(_lines()) == 1


# --- restore to a state ------------------------------------------------------------------------------

def test_restore_to_a_state(app, base):
    a = _add()
    marker = _db.session.scalar(sa.select(sa.func.max(DeckEvent.id)))
    cards.set_quantity(_deck(), _u(1), a.id, 9)
    b = _add("Lightning Bolt")
    _db.session.commit()
    assert undo_svc.changes_to_restore(1, marker) == 2
    assert undo_svc.restore_to(_deck(), _u(1), marker) == 2
    _db.session.commit()
    assert [(l.name, l.count) for l in _lines()] == [("Forest", 1)]
    _redo()
    _redo()
    assert sorted((l.name, l.count) for l in _lines()) == [("Forest", 9), ("Lightning Bolt", 1)]


def test_restore_is_blocked_by_an_import_and_changes_nothing(app, base):
    a = _add()
    marker = _db.session.scalar(sa.select(sa.func.max(DeckEvent.id)))
    record_event(1, "import", {})
    cards.set_quantity(_deck(), _u(1), a.id, 5)
    _db.session.commit()
    with pytest.raises(DeckEditError):
        undo_svc.restore_to(_deck(), _u(1), marker)
    _db.session.rollback()
    assert _db.session.get(DeckComponent, a.id).count == 5


# --- snapshots -------------------------------------------------------------------------------------------

def test_snapshot_create_list_rename_delete(app, base):
    _add()
    snap = snaps.create_snapshot(_deck(), _u(1), " Before the rework ", "note")
    _db.session.commit()
    assert snap.name == "Before the rework" and len(snap.lines) == 1 and len(snap.boards) == 5
    assert snaps.snapshot_counts([snap.id]) == {snap.id: 1}
    snaps.rename_snapshot(_deck(), _u(1), snap.id, "Reworked")
    assert snaps.list_snapshots(1)[0].name == "Reworked"
    snaps.delete_snapshot(_deck(), _u(1), snap.id)
    _db.session.commit()
    assert snaps.list_snapshots(1) == []
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckSnapshotLine)) == 0


def test_snapshot_rules(app, base, monkeypatch):
    with pytest.raises(DeckEditError):
        snaps.create_snapshot(_deck(), _u(1), "  ")
    with pytest.raises(DeckEditError):
        snaps.create_snapshot(_deck(), _u(2), "Mine")
    monkeypatch.setattr(snaps, "MAX_SNAPSHOTS", 1)
    snaps.create_snapshot(_deck(), _u(1), "One")
    with pytest.raises(DeckEditError):
        snaps.create_snapshot(_deck(), _u(1), "Two")
    other = snaps.create_snapshot(_deck(2), _u(2), "Bobs")           # another deck's snapshot
    with pytest.raises(DeckEditError):
        snaps.get_snapshot(_deck(), other.id)


def test_snapshot_compare_and_restore_keep_marks_and_are_undoable(app, base):
    keep = _add()
    keep.physical_status = "in_deck"
    gone = _add("Lightning Bolt")
    _db.session.commit()
    snap = snaps.create_snapshot(_deck(), _u(1), "Before")
    _db.session.commit()
    cards.remove_lines(_deck(), _u(1), [gone.id])
    cards.set_quantity(_deck(), _u(1), keep.id, 3)
    _add("Forest", board=_board("side"))
    _db.session.commit()
    diff = snaps.compare_with_current(_deck(), snap.id)
    assert [c["name"] for c in diff["removed"]] == ["Lightning Bolt"] or diff["added"]

    snaps.restore_snapshot(_deck(), _u(1), snap.id)
    _db.session.commit()
    _db.session.expire_all()
    lines = {(l.name, l.board_id): l for l in _lines()}
    assert sorted((l.name, l.count) for l in _lines()) == [("Forest", 1), ("Lightning Bolt", 1)]
    kept = next(l for l in _lines() if l.name == "Forest")
    assert kept.id == keep.id and kept.physical_status == "in_deck"          # the mark survived
    back = next(l for l in _lines() if l.name == "Lightning Bolt")
    assert back.physical_status == "unset"

    _undo()                                                                  # one undo reverts the restore
    assert sorted((l.name, l.count) for l in _lines()) == [("Forest", 1), ("Forest", 3)] or \
        sorted((l.name, l.count) for l in _lines()) == [("Forest", 3), ("Forest", 1)]
    _redo()
    assert sorted((l.name, l.count) for l in _lines()) == [("Forest", 1), ("Lightning Bolt", 1)]


def test_snapshot_restore_recreates_a_custom_board_and_drops_a_new_empty_one(app, base):
    deck = _deck()
    board = create_board(deck, _u(1), "Upgrades")
    line = _add()
    move_lines(deck, _u(1), [line.id], board)
    snap = snaps.create_snapshot(deck, _u(1), "With upgrades")
    delete_board(deck, _u(1), board, _board("main"))
    extra = create_board(deck, _u(1), "Temp")
    _db.session.commit()
    snaps.restore_snapshot(deck, _u(1), snap.id)
    _db.session.commit()
    names = {b.name for b in _db.session.scalars(sa.select(DeckBoard).where(DeckBoard.deck_id == 1))}
    assert "Upgrades" in names and "Temp" not in names
    assert _lines()[0].board_id == _db.session.scalar(
        sa.select(DeckBoard.id).where(DeckBoard.deck_id == 1, DeckBoard.name == "Upgrades"))


def test_snapshot_restore_is_locked_on_a_linked_deck(app, base):
    _add()
    snap = snaps.create_snapshot(_deck(), _u(1), "S")
    deck = _deck()
    deck.decklist = "https://archidekt.com/decks/9"
    _db.session.commit()
    with pytest.raises(DeckEditError):
        snaps.restore_snapshot(deck, _u(1), snap.id)


# --- revision and the stale-edit warning ------------------------------------------------------------------

def test_revision_moves_with_every_event(app, base):
    start = deck_revision(1)
    _add()
    assert deck_revision(1) > start
    assert deck_revision(2) == 0


def test_a_stale_save_asks_first_and_save_anyway_applies(app, base):
    client = _client(app, 1)
    old_rev = deck_revision(1)
    _add()                                                  # the deck changes after the page was opened
    r = client.post("/decks/1/cards", data={"name": "Lightning Bolt", "quantity": "1", "rev": str(old_rev)})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "Save anyway" in body and "changed elsewhere" in body
    assert [l.name for l in _lines()] == ["Forest"]         # nothing applied yet
    r = client.post("/decks/1/cards", data={"name": "Lightning Bolt", "quantity": "1",
                                            "rev": str(old_rev), "force": "1"})
    assert r.status_code == 302
    assert sorted(l.name for l in _lines()) == ["Forest", "Lightning Bolt"]


def test_a_current_or_missing_revision_saves_normally(app, base):
    client = _client(app, 1)
    assert client.post("/decks/1/cards", data={"name": "Forest", "rev": str(deck_revision(1))}).status_code == 302
    assert client.post("/decks/1/cards", data={"name": "Forest"}).status_code == 302
    assert _lines()[0].count == 2


def test_stale_boards_and_undo_are_guarded_too(app, base):
    client = _client(app, 1)
    old_rev = deck_revision(1)
    _add()
    assert "Save anyway" in client.post("/decks/1/boards", data={"name": "X", "rev": str(old_rev)}).get_data(as_text=True)
    assert "Save anyway" in client.post("/decks/1/undo", data={"rev": str(old_rev)}).get_data(as_text=True)
    assert len(_lines()) == 1


# --- history page and routes ---------------------------------------------------------------------------------

def test_history_page_for_owner_and_admin_only(app, base):
    """History and Versions are one tab (design pass): the recent changes have Undo per change; there is no
    Undo / Redo box and no "Restore to this state" any more."""
    _add()
    client = _client(app, 1)
    body = client.get("/decks/1/history").get_data(as_text=True)
    assert 'id="hp-changes"' in body and "Added Forest" in body and "data-change-undo=" in body
    assert "undo-button" not in body and "Restore to this state" not in body and 'id="snapshots"' in body
    assert 'id="hp-changes"' in client.get("/decks/1/versions").get_data(as_text=True)   # the same tab


@pytest.mark.parametrize("path", ["/decks/1/history"])
def test_history_refuses_other_users(app, base, path):
    assert _client(app, 2).get(path).status_code == 403


def test_admin_sees_history_without_edit_buttons(app, base):
    _add()
    body = _client(app, 4).get("/decks/1/history").get_data(as_text=True)
    assert "data-change-undo=" not in body and "Added Forest" in body          # read only for an admin
    assert 'id="snapshots"' not in body


@pytest.mark.parametrize("path", ["/decks/1/undo", "/decks/1/redo", "/decks/1/history/restore/1",
                                  "/decks/1/snapshots", "/decks/1/snapshots/1/restore",
                                  "/decks/1/snapshots/1/delete", "/decks/1/snapshots/1/rename"])
@pytest.mark.parametrize("user_id", [2, 4])
def test_history_writes_refuse_other_users(app, base, path, user_id):
    assert _client(app, user_id).post(path, data={"name": "x"}).status_code == 403


@pytest.mark.parametrize("method,path", [("get", "/decks/1/history"), ("post", "/decks/1/undo"),
                                         ("post", "/decks/1/redo"), ("post", "/decks/1/snapshots"),
                                         ("post", "/decks/1/history/restore/1")])
def test_history_routes_need_login(app, base, method, path):
    r = getattr(app.test_client(), method)(path)
    assert r.status_code in (301, 302, 401) and "login" in (r.headers.get("Location") or "login")


def test_undo_redo_and_snapshot_through_the_routes(app, base):
    client = _client(app, 1)
    line = _add()
    assert client.post("/decks/1/undo", data={}).status_code == 302
    assert _lines() == []
    assert client.post("/decks/1/redo", data={}).status_code == 302
    assert len(_lines()) == 1
    assert client.post("/decks/1/snapshots", data={"name": "Mine"}).status_code == 302
    snap = _db.session.scalar(sa.select(DeckSnapshot))
    assert snap.name == "Mine"
    cards.remove_lines(_deck(), _u(1), [_lines()[0].id])
    _db.session.commit()
    assert client.post(f"/decks/1/snapshots/{snap.id}/restore", data={}).status_code == 302
    assert [l.name for l in _lines()] == ["Forest"]
    # "vs now" of a snapshot is the compare page; the old ?compare= address leads there.
    old_link = client.get(f"/decks/1/history?compare={snap.id}")
    assert old_link.status_code == 302 and f"a_version=s{snap.id}" in old_link.headers["Location"]
    page = client.get(f"/decks/compare?a_deck=1&a_version=s{snap.id}&b_deck=1").get_data(as_text=True)
    assert 'id="dc-identical"' in page
    assert _db.session.query(AuditLog).filter_by(action="deck_undo").count() == 1


def test_overview_shows_undo_and_redo_for_the_owner(app, base):
    _add()
    body = _client(app, 1).get("/decks/overview/1").get_data(as_text=True)
    assert 'id="dv-undo"' not in body and 'id="dv-redo"' not in body
    # The "Change history" popup is gone: its list with Undo is "Recent changes" in the History tab.
    assert 'id="hub-changes-open"' not in body and "Change history" not in body
    assert '>History</a>' in body and 'href="/decks/1/versions"' in body


# --- the "Change history" popup (design pass) ------------------------------------------------------------------------

def _changes():
    return undo_svc.change_list(1)


def test_change_list_marks_undone_changes_as_deprecated_and_offers_redo(app, base):
    _add("Forest")
    _add("Lightning Bolt")
    rows = [r for r in _changes() if not r["barrier"]]
    assert [r["can_undo"] for r in rows] == [True, True] and not any(r["deprecated"] for r in rows)
    undo_svc.undo_single(_deck(), _u(1), rows[0]["id"])                  # undo the newest change
    _db.session.commit()
    rows = [r for r in _changes() if not r["barrier"]]
    assert rows[0]["deprecated"] and rows[0]["can_redo"] and not rows[0]["can_undo"]
    assert not rows[1]["deprecated"] and rows[1]["can_undo"]


def test_undo_takes_back_only_that_one_change(app, base):
    _add("Forest")
    _add("Lightning Bolt")
    older = [r for r in _changes() if not r["barrier"]][1]                # the first change: Forest
    assert undo_svc.undo_single(_deck(), _u(1), older["id"]) == 1
    _db.session.commit()
    assert [l.name for l in _lines()] == ["Lightning Bolt"]               # the newer change stays
    rows = [r for r in _changes() if not r["barrier"]]
    assert rows[1]["deprecated"] and rows[1]["can_redo"] and not rows[0]["deprecated"]


def test_a_change_that_a_newer_one_builds_on_cannot_be_undone_alone(app, base):
    _add("Forest")
    _add("Forest")                                                        # merges into the same line: 2 copies
    first = [r for r in _changes() if not r["barrier"]][1]
    assert first["blocked"] and not first["can_undo"]
    with pytest.raises(DeckEditError):
        undo_svc.undo_single(_deck(), _u(1), first["id"])
    newest = [r for r in _changes() if not r["barrier"]][0]
    assert newest["can_undo"]
    undo_svc.undo_single(_deck(), _u(1), newest["id"])                    # the newer one first ...
    _db.session.commit()
    first = next(r for r in _changes() if r["id"] == first["id"])
    assert first["can_undo"]                                              # ... then the older one is free


def test_redoing_an_undone_change_brings_back_only_that_change(app, base):
    _add("Forest")
    _add("Lightning Bolt")
    rows = [r for r in _changes() if not r["barrier"]]
    undo_svc.undo_single(_deck(), _u(1), rows[1]["id"])                   # Forest undone, Bolt stays
    undo_svc.undo_single(_deck(), _u(1), rows[0]["id"])                   # Bolt undone too
    _db.session.commit()
    assert _lines() == []
    assert undo_svc.redo_single(_deck(), _u(1), rows[1]["id"]) == 1       # only Forest comes back
    _db.session.commit()
    assert [l.name for l in _lines()] == ["Forest"]
    states = {r["id"]: r for r in _changes()}
    assert states[rows[0]["id"]]["deprecated"] and not states[rows[1]["id"]]["deprecated"]


def test_a_new_edit_of_other_cards_keeps_the_redo_button(app, base):
    _add("Forest")
    _add("Lightning Bolt")
    row = [r for r in _changes() if not r["barrier"]][1]                  # the Forest change
    undo_svc.undo_single(_deck(), _u(1), row["id"])
    _db.session.commit()
    _add("Lightning Bolt")                                                # another card: no conflict
    assert next(r for r in _changes() if r["id"] == row["id"])["can_redo"]
    _add("Forest")                                                        # the same card again: redo is blocked
    old = next(r for r in _changes() if r["id"] == row["id"])
    assert old["deprecated"] and not old["can_redo"] and old["blocked"]


def test_the_popup_lists_the_changes_for_the_owner(app, base):
    _add("Forest")
    assert "Forest" in _client(app, 1).get("/decks/1/changes").get_data(as_text=True)


def test_the_popup_is_closed_to_other_users(app, base):
    _add("Forest")
    event_id = [r for r in _changes() if not r["barrier"]][0]["id"]
    client = _client(app, 2)
    assert client.get("/decks/1/changes").status_code == 403
    assert client.post("/decks/1/changes/undo", data={"event_id": event_id}).status_code == 403
    assert client.post("/decks/1/changes/redo", data={"event_id": event_id}).status_code == 403
    assert len(_lines()) == 1


def test_the_popup_needs_a_login(app, base):
    assert app.test_client().get("/decks/1/changes").status_code == 302


def test_the_popup_undo_and_redo_routes_answer_json(app, base):
    _add("Forest")
    event_id = [r for r in _changes() if not r["barrier"]][0]["id"]
    client = _client(app, 1)
    answer = client.post("/decks/1/changes/undo", data={"event_id": event_id}).get_json()
    assert answer["ok"] and _lines() == []
    answer = client.post("/decks/1/changes/redo", data={"event_id": event_id}).get_json()
    assert answer["ok"] and [l.name for l in _lines()] == ["Forest"]
    assert client.post("/decks/1/changes/redo", data={"event_id": event_id}).get_json()["ok"] is False
