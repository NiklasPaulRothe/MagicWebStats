"""My Decks organizing routes (spec S4b, Requirements 11, 14, 15, 17).

Folder rename and delete (content moves up, nothing is deleted), deck tags with
source rules, pins, and bulk actions with all-or-nothing owner checks.
"""
import pytest
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, ColorIdentity, Deck, DeckFolder, DeckTag, Player, User,
                        TAG_SOURCE_IMPORT, TAG_SOURCE_USER)

MODELS = (AuditLog, DeckTag, Deck, DeckFolder, User, Player, ColorIdentity)


@pytest.fixture()
def setup(app):
    """Alice (user/player 1) with decks 1-3, Bob (2) with deck 4."""
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        alice = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="admin")
        alice.set_password("pw")
        bob = User(id=2, username="bob", email="b@e.com", player_id=2, active=True, role="admin")
        bob.set_password("pw")
        _db.session.add_all([alice, bob, Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="G", amount=1)])
        _db.session.flush()
        _db.session.add_all([
            Deck(id=1, name="Alpha", commander="A", player_id=1, active=True, color_identity="G",
                 decksite="archidekt", archidekt_id="123"),          # linked
            Deck(id=2, name="Beta", commander="B", player_id=1, active=True, color_identity="G"),
            Deck(id=3, name="Gamma", commander="C", player_id=1, active=True, color_identity="G"),
            Deck(id=4, name="BobDeck", commander="D", player_id=2, active=True, color_identity="G"),
        ])
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _client(app, user_id=1):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, user_id))


def _folder(name, parent_id=None, player_id=1):
    f = DeckFolder(player_id=player_id, name=name, parent_id=parent_id)
    _db.session.add(f)
    _db.session.commit()
    return f.id


# --- folder rename (Requirement 11.1, 11.5) --------------------------------

def test_rename_folder(app, setup):
    fid = _folder("Old")
    r = _client(app).post(f"/decks/folders/{fid}/name", json={"name": "  New  "})
    assert r.status_code == 200 and r.get_json()["folder"]["name"] == "New"
    assert _db.session.get(DeckFolder, fid).name == "New"
    assert _db.session.query(AuditLog).filter_by(action="folder_rename").count() == 1


@pytest.mark.parametrize("name", ["", "   ", "x" * 256, None, 5])
def test_rename_folder_rejects_bad_names(app, setup, name):
    fid = _folder("Keep")
    assert _client(app).post(f"/decks/folders/{fid}/name", json={"name": name}).status_code == 400
    assert _db.session.get(DeckFolder, fid).name == "Keep"


def test_rename_foreign_folder_is_403(app, setup):
    fid = _folder("Bob's", player_id=2)
    assert _client(app).post(f"/decks/folders/{fid}/name", json={"name": "Mine"}).status_code == 403


# --- folder delete (Requirement 11.2, 11.6) --------------------------------

def test_delete_folder_moves_decks_and_subfolders_up(app, setup):
    top = _folder("Top")
    mid = _folder("Mid", parent_id=top)
    sub1 = _folder("Sub 1", parent_id=mid)
    sub2 = _folder("Sub 2", parent_id=mid)
    deep = _folder("Deep", parent_id=sub1)
    for deck_id, folder_id in ((1, mid), (2, mid), (3, sub1)):
        _db.session.get(Deck, deck_id).folder_id = folder_id
    _db.session.get(Deck, 2).active = False          # archived decks move too
    _db.session.commit()

    c = _client(app)
    info = c.get(f"/decks/folders/{mid}/contents").get_json()
    assert (info["name"], info["decks"], info["folders"]) == ("Mid", 2, 2)

    r = c.post(f"/decks/folders/{mid}/delete")
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "parent_id": top, "decks": 2, "folders": 2}

    _db.session.expire_all()
    assert _db.session.get(DeckFolder, mid) is None
    # Sub-folders survive (with their own content) under the deleted folder's parent.
    assert {_db.session.get(DeckFolder, s).parent_id for s in (sub1, sub2)} == {top}
    assert _db.session.get(DeckFolder, deep).parent_id == sub1
    assert [_db.session.get(Deck, i).folder_id for i in (1, 2, 3)] == [top, top, sub1]
    assert _db.session.query(Deck).count() == 4


def test_delete_top_level_folder_moves_content_to_root(app, setup):
    top = _folder("Top")
    child = _folder("Child", parent_id=top)
    _db.session.get(Deck, 1).folder_id = top
    _db.session.commit()
    assert _client(app).post(f"/decks/folders/{top}/delete").status_code == 200
    _db.session.expire_all()
    assert _db.session.get(DeckFolder, child).parent_id is None
    assert _db.session.get(Deck, 1).folder_id is None


def test_delete_foreign_folder_is_403(app, setup):
    fid = _folder("Bob's", player_id=2)
    assert _client(app).post(f"/decks/folders/{fid}/delete").status_code == 403
    assert _db.session.get(DeckFolder, fid) is not None


# --- tags (Requirement 15) -------------------------------------------------

def test_add_user_tag_and_list(app, setup):
    c = _client(app)
    r = c.post("/decks/2/tags", json={"tag": " Combo "})
    assert r.status_code == 200 and r.get_json()["added"] is True
    again = c.post("/decks/2/tags", json={"tag": "Combo"}).get_json()
    assert again["added"] is False
    tags = c.get("/decks/2/tags").get_json()["tags"]
    assert tags == [{"tag": "Combo", "source": TAG_SOURCE_USER, "deletable": True}]


def test_imported_tag_of_linked_deck_cannot_be_deleted(app, setup):
    _db.session.add_all([DeckTag(deck_id=1, tag="FromSource", source=TAG_SOURCE_IMPORT),
                         DeckTag(deck_id=1, tag="Mine", source=TAG_SOURCE_USER)])
    _db.session.commit()
    c = _client(app)
    listed = {t["tag"]: t["deletable"] for t in c.get("/decks/1/tags").get_json()["tags"]}
    assert listed == {"FromSource": False, "Mine": True}
    assert c.post("/decks/1/tags/delete", json={"tag": "FromSource"}).status_code == 400
    assert c.post("/decks/1/tags/delete", json={"tag": "Mine"}).status_code == 200
    assert [t.tag for t in _db.session.query(DeckTag).filter_by(deck_id=1)] == ["FromSource"]


def test_imported_tag_of_unlinked_deck_can_be_deleted(app, setup):
    _db.session.add(DeckTag(deck_id=2, tag="Leftover", source=TAG_SOURCE_IMPORT))
    _db.session.commit()
    assert _client(app).post("/decks/2/tags/delete", json={"tag": "Leftover"}).status_code == 200
    assert _db.session.query(DeckTag).filter_by(deck_id=2).count() == 0


def test_tags_of_foreign_deck_are_403(app, setup):
    c = _client(app)
    assert c.get("/decks/4/tags").status_code == 403
    assert c.post("/decks/4/tags", json={"tag": "x"}).status_code == 403
    assert c.post("/decks/4/tags/delete", json={"tag": "x"}).status_code == 403


# --- pin (Requirement 17) --------------------------------------------------

def test_pin_and_unpin(app, setup):
    c = _client(app)
    assert c.post("/decks/2/pin", json={"pinned": True}).get_json()["pinned"] is True
    assert _db.session.get(Deck, 2).pinned is True
    assert c.post("/decks/2/pin", json={"pinned": "yes"}).status_code == 400
    assert c.post("/decks/2/pin", json={"pinned": False}).status_code == 200
    _db.session.expire_all()
    assert _db.session.get(Deck, 2).pinned is False
    assert c.post("/decks/4/pin", json={"pinned": True}).status_code == 403


# --- bulk (Requirement 14) -------------------------------------------------

def test_bulk_move_pin_and_tag(app, setup):
    fid = _folder("Target")
    c = _client(app)
    assert c.post("/decks/bulk", json={"action": "move", "deck_ids": [1, 2], "folder_id": fid}).status_code == 200
    assert c.post("/decks/bulk", json={"action": "pin", "deck_ids": [2, 3]}).status_code == 200
    r = c.post("/decks/bulk", json={"action": "add_tag", "deck_ids": [1, 2], "tag": "Casual"}).get_json()
    assert r["changed"] == [1, 2]
    _db.session.expire_all()
    assert [_db.session.get(Deck, i).folder_id for i in (1, 2, 3)] == [fid, fid, None]
    assert [_db.session.get(Deck, i).pinned for i in (1, 2, 3)] == [False, True, True]
    assert _db.session.query(AuditLog).filter_by(action="deck_bulk_add_tag").count() == 2


def test_bulk_remove_tag_skips_imported_tags_of_linked_decks(app, setup):
    _db.session.add_all([DeckTag(deck_id=1, tag="T", source=TAG_SOURCE_IMPORT),
                         DeckTag(deck_id=2, tag="T", source=TAG_SOURCE_IMPORT)])
    _db.session.commit()
    r = _client(app).post("/decks/bulk", json={"action": "remove_tag", "deck_ids": [1, 2, 3], "tag": "T"})
    assert r.get_json()["changed"] == [2] and r.get_json()["skipped"] == [1, 3]


def test_bulk_archive(app, setup):
    assert _client(app).post("/decks/bulk", json={"action": "archive", "deck_ids": [2, 3]}).status_code == 200
    _db.session.expire_all()
    assert [_db.session.get(Deck, i).active for i in (1, 2, 3)] == [True, False, False]


def test_bulk_with_a_foreign_deck_changes_nothing(app, setup):
    r = _client(app).post("/decks/bulk", json={"action": "pin", "deck_ids": [2, 4]})
    assert r.status_code == 403
    _db.session.expire_all()
    assert _db.session.get(Deck, 2).pinned is False and _db.session.get(Deck, 4).pinned is False
    assert _db.session.query(AuditLog).count() == 0


@pytest.mark.parametrize("body,status", [
    ({"action": "explode", "deck_ids": [1]}, 400),
    ({"action": "pin", "deck_ids": []}, 400),
    ({"action": "pin", "deck_ids": ["1"]}, 400),
    ({"action": "pin", "deck_ids": [999]}, 404),
    ({"action": "add_tag", "deck_ids": [1], "tag": ""}, 400),
    ({"action": "move", "deck_ids": [1], "folder_id": 999}, 404),
])
def test_bulk_rejects_bad_requests(app, setup, body, status):
    assert _client(app).post("/decks/bulk", json=body).status_code == status


def test_bulk_move_to_foreign_folder_is_404(app, setup):
    fid = _folder("Bob's", player_id=2)
    r = _client(app).post("/decks/bulk", json={"action": "move", "deck_ids": [1], "folder_id": fid})
    assert r.status_code == 404
    _db.session.expire_all()
    assert _db.session.get(Deck, 1).folder_id is None


# --- My Decks page, settings and summary (Requirements 13, 16, 17) ----------

def test_my_decks_page_has_sort_values_and_pinned_strip(app, setup):
    fid = _folder("Box")
    d2 = _db.session.get(Deck, 2)
    d2.pinned = True
    d2.folder_id = fid
    _db.session.add(DeckTag(deck_id=1, tag="Mine", source=TAG_SOURCE_USER))
    _db.session.commit()
    body = _client(app).get("/decks/mine").data.decode("utf-8")
    assert 'id="md-sort"' in body and 'id="md-all-folders"' in body and 'id="md-bulk"' in body
    assert 'data-price="0.0"' in body and 'data-games="0"' in body
    assert "&#34;Mine&#34;" in body                       # tags as escaped JSON in data-tags
    assert 'class="md-pinned"' in body and "Box" in body   # pinned deck from a folder, shown at root
    assert "BobDeck" not in body
    # Inside a folder there is no pinned strip.
    inner = _client(app).get(f"/decks/mine/folder/{fid}").data.decode("utf-8")
    assert 'class="md-pinned"' not in inner


def test_my_decks_settings_saved_per_user(app, setup):
    c = _client(app)
    r = c.put("/decks/mine/settings", json={"sort": "elo", "dir": "desc", "filter": {"tag": "Combo"}})
    assert r.status_code == 200 and r.get_json()["settings"]["sort"] == "elo"
    body = c.get("/decks/mine").data.decode("utf-8")
    assert '"sort": "elo"' in body and '"tag": "Combo"' in body
    assert c.put("/decks/mine/settings", data="x", content_type="application/json").status_code == 400


def test_my_decks_summary_route(app, setup):
    fid = _folder("Box")
    other = _folder("Bob's", player_id=2)
    _db.session.get(Deck, 1).folder_id = fid
    _db.session.commit()
    c = _client(app)
    root = c.get("/decks/mine/summary").get_json()
    assert root["deck_count"] == 3 and root["tokens"] == []
    assert c.get(f"/decks/mine/summary?folder_id={fid}").get_json()["deck_count"] == 1
    assert c.get("/decks/mine/summary?sub=0").get_json()["deck_count"] == 2
    assert c.get(f"/decks/mine/summary?folder_id={other}").status_code == 404
