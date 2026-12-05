"""Spec S6e: tags per card line (global or one deck). Board templates were removed in the design pass."""
import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, BoardTemplate, Card, CardTag, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckComponentCategory, DeckComponentTag, DeckEvent, DeckSnapshot, DeckSnapshotBoard,
                        DeckSnapshotLine, DeckTag, Player, User)
from app.services import card_tag_service as tags
from app.services import deck_card_service as cards
from app.services import deck_snapshot_service as snaps
from app.services import deck_undo_service as undo_svc
from app.services.deck_edit_service import DeckEditError, clone_deck, create_deck
from app.services.deck_view_service import build_deck_entries

MODELS = (AuditLog, DeckSnapshotLine, DeckSnapshotBoard, DeckSnapshot, DeckEvent, DeckComponentTag, CardTag,
          DeckComponentCategory, DeckComponent, DeckTag, DeckBoard, BoardTemplate, Deck, Card, User, Player,
          ColorIdentity)


def _user(id, name, player_id, role="user"):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role=role)
    user.set_password("pw")
    return user


@pytest.fixture()
def base(app):
    """Alice owns decks 1 (active) and 2 (archived); Bob owns deck 3."""
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([_user(1, "alice", 1), _user(2, "bob", 2),
                             Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="G", amount=1)])
        for cid, name in (("f1", "Forest"), ("b1", "Lightning Bolt")):
            _db.session.add(Card(id=cid, oracle_id="o" + cid, name=name, type_line="Land", layout="normal",
                                 set_code="x", set_name="X", rarity="common"))
        _db.session.flush()
        _db.session.add_all([
            Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G"),
            Deck(id=2, name="Old", commander="Leader", player_id=1, active=False, color_identity="G"),
            Deck(id=3, name="Bobs", commander="B", player_id=2, active=True, color_identity="G")])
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


def _board(deck_id, name):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.name == name))


# --- board templates are gone (design pass) ----------------------------------------------------

def test_a_template_no_longer_goes_into_new_decks(app, base):
    _db.session.add(BoardTemplate(user_id=1, name="Upgrades", position=0, counts_price=True))
    _db.session.commit()
    deck = create_deck(_u(1), name="Fresh", commander="Forest", color_identity="G")
    _db.session.commit()
    assert _board(deck.id, "Upgrades") is None
    assert {b.kind for b in _db.session.scalars(sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id))} \
        == {"main", "commander", "companion", "side", "maybe"}


def test_the_template_pages_are_gone(app, base):
    client = _client(app, 1)
    assert client.get("/decks/board-templates").status_code == 404
    assert "Board templates" not in client.get("/decks/").get_data(as_text=True)


# --- card tags (Requirement 2) -----------------------------------------------------------------

def _line(deck_id=1, name="Forest", card_id="f1"):
    line = DeckComponent(deck_id=deck_id, name=name, count=1, card_id=card_id,
                         board_id=_board(deck_id, "Mainboard").id)
    _db.session.add(line)
    _db.session.commit()
    return line


def _tag_names(line):
    return tags.tag_names_by_line([line.id])[line.id]


def test_deck_tag_and_global_tag(app, base):
    a, b = _line(1), _line(2)
    assert tags.add_tag(_deck(1), _u(1), [a.id], "Ramp") == 1               # deck tag (default)
    assert tags.add_tag(_deck(2), _u(1), [b.id], "Ramp", global_scope=True) == 1
    _db.session.commit()
    ramp_deck = _db.session.scalar(sa.select(CardTag).where(CardTag.deck_id == 1))
    ramp_global = _db.session.scalar(sa.select(CardTag).where(CardTag.deck_id.is_(None)))
    assert ramp_deck.name == ramp_global.name == "Ramp" and ramp_deck.id != ramp_global.id
    # A global tag of that name now exists, so adding "ramp" in deck 1 uses the global one.
    c = _line(1, "Lightning Bolt", "b1")
    tags.add_tag(_deck(1), _u(1), [c.id], "ramp")
    _db.session.commit()
    assert _db.session.scalar(sa.select(DeckComponentTag.tag_id).where(
        DeckComponentTag.deck_component_id == c.id)) == ramp_global.id


def test_renaming_a_global_tag_renames_it_everywhere_a_deck_tag_only_here(app, base):
    a, b = _line(1), _line(2)
    tags.add_tag(_deck(1), _u(1), [a.id], "Combo", global_scope=True)
    tags.add_tag(_deck(2), _u(1), [b.id], "Combo")
    tags.add_tag(_deck(1), _u(1), [a.id], "Local")
    _db.session.commit()
    combo = _db.session.scalar(sa.select(CardTag).where(CardTag.deck_id.is_(None)))
    tags.rename_tag(_deck(1), _u(1), combo.id, "Wincon")
    local = _db.session.scalar(sa.select(CardTag).where(CardTag.name == "Local"))
    tags.rename_tag(_deck(1), _u(1), local.id, "Here")
    _db.session.commit()
    assert _tag_names(a) == ["Here", "Wincon"]
    assert _tag_names(b) == ["Wincon"]       # deck 2 used the global tag (it existed first)


def test_deck_tag_rename_stays_in_its_deck(app, base):
    a, b = _line(1), _line(2)
    tags.add_tag(_deck(1), _u(1), [a.id], "Draw")
    tags.add_tag(_deck(2), _u(1), [b.id], "Draw")
    _db.session.commit()
    draw1 = _db.session.scalar(sa.select(CardTag).where(CardTag.deck_id == 1))
    tags.rename_tag(_deck(1), _u(1), draw1.id, "Cards")
    _db.session.commit()
    assert _tag_names(a) == ["Cards"] and _tag_names(b) == ["Draw"]


def test_tag_rules(app, base, monkeypatch):
    a = _line(1)
    with pytest.raises(DeckEditError):
        tags.add_tag(_deck(1), _u(1), [a.id], "x" * 41)
    with pytest.raises(DeckEditError):
        tags.add_tag(_deck(1), _u(2), [a.id], "Mine")                     # not the owner
    other = _line(3)
    with pytest.raises(DeckEditError):
        tags.add_tag(_deck(1), _u(1), [a.id, other.id], "Mixed")          # all or nothing
    tags.add_tag(_deck(1), _u(1), [a.id], "One")
    tags.add_tag(_deck(1), _u(1), [a.id], "Two")
    _db.session.commit()
    two = _db.session.scalar(sa.select(CardTag).where(CardTag.name == "Two"))
    with pytest.raises(DeckEditError):
        tags.rename_tag(_deck(1), _u(1), two.id, "one")                   # name taken in that scope
    monkeypatch.setattr(tags, "MAX_TAGS_PER_LINE", 2)
    with pytest.raises(DeckEditError):
        tags.add_tag(_deck(1), _u(1), [a.id], "Three")
    bobs_tag = CardTag(user_id=2, deck_id=None, name="Bob")
    _db.session.add(bobs_tag)
    _db.session.commit()
    with pytest.raises(DeckEditError):
        tags.remove_tag(_deck(1), _u(1), [a.id], bobs_tag.id)             # another user's tag


def test_tags_are_locked_on_a_linked_deck(app, base):
    a = _line(1)
    deck = _deck(1)
    deck.decklist = "https://archidekt.com/decks/9"
    _db.session.commit()
    with pytest.raises(DeckEditError):
        tags.add_tag(deck, _u(1), [a.id], "Ramp")


def test_tag_add_remove_rename_are_undoable(app, base):
    a = _line(1)
    tags.add_tag(_deck(1), _u(1), [a.id], "Ramp")
    _db.session.commit()
    ramp = _db.session.scalar(sa.select(CardTag))
    tags.rename_tag(_deck(1), _u(1), ramp.id, "Mana")
    tags.remove_tag(_deck(1), _u(1), [a.id], ramp.id)
    _db.session.commit()
    assert _tag_names(a) == []
    undo_svc.undo(_deck(1), _u(1)); _db.session.commit()
    assert _tag_names(a) == ["Mana"]
    undo_svc.undo(_deck(1), _u(1)); _db.session.commit()
    assert _tag_names(a) == ["Ramp"]
    undo_svc.undo(_deck(1), _u(1)); _db.session.commit()
    assert _tag_names(a) == []
    undo_svc.redo(_deck(1), _u(1)); _db.session.commit()
    assert _tag_names(a) == ["Ramp"]


def test_removed_line_comes_back_with_its_tags(app, base):
    a = _line(1)
    tags.add_tag(_deck(1), _u(1), [a.id], "Ramp")
    _db.session.commit()
    line_id = a.id
    cards.remove_lines(_deck(1), _u(1), [line_id])
    _db.session.commit()
    undo_svc.undo(_deck(1), _u(1))
    _db.session.commit()
    assert tags.tag_names_by_line([line_id])[line_id] == ["Ramp"]


def test_snapshot_keeps_tags_and_clone_copies_them(app, base):
    a = _line(1)
    tags.add_tag(_deck(1), _u(1), [a.id], "Local")
    tags.add_tag(_deck(1), _u(1), [a.id], "Shared", global_scope=True)
    _db.session.commit()
    snap = snaps.create_snapshot(_deck(1), _u(1), "S")
    _db.session.commit()
    local = _db.session.scalar(sa.select(CardTag).where(CardTag.name == "Local"))
    tags.remove_tag(_deck(1), _u(1), [a.id], local.id)
    _db.session.commit()
    snaps.restore_snapshot(_deck(1), _u(1), snap.id)
    _db.session.commit()
    assert _tag_names(_db.session.get(DeckComponent, a.id)) == ["Local", "Shared"]

    copy = clone_deck(_deck(1), _u(1))
    _db.session.commit()
    new_line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.deck_id == copy.id))
    assert _tag_names(new_line) == ["Local", "Shared"]
    copied_local = _db.session.scalar(sa.select(CardTag).where(CardTag.deck_id == copy.id))
    assert copied_local.name == "Local" and copied_local.id != local.id       # a copy, not the same tag


def test_entries_and_view_settings_know_tags(app, base):
    from app.services.view_settings import clean_settings
    a = _line(1)
    tags.add_tag(_deck(1), _u(1), [a.id], "Ramp")
    _db.session.commit()
    assert build_deck_entries(_deck(1))[0]["tags"] == ["Ramp"]
    clean = clean_settings({"group": "tag", "filter": {"tag": "ra"}})
    assert clean["group"] == "tag" and clean["filter"] == {"tag": "ra"}


def test_tag_actions_through_the_card_edit_route(app, base):
    a = _line(1)
    client = _client(app, 1)
    client.post("/decks/1/cards/bulk", data={"action": "tag_add", "line_id": [str(a.id)], "tag": "Ramp",
                                             "tag_global": "on"})
    assert _tag_names(a) == ["Ramp"]
    tag = _db.session.scalar(sa.select(CardTag))
    assert tag.deck_id is None
    client.post("/decks/1/cards/bulk", data={"action": "tag_rename", "tag_id": str(tag.id), "new_tag": "Mana"})
    assert _tag_names(a) == ["Mana"]
    client.post("/decks/1/cards/bulk", data={"action": "tag_remove", "line_id": [str(a.id)], "tag_id": str(tag.id)})
    assert _tag_names(a) == []
    page = client.get("/decks/1/cards/edit").get_data(as_text=True)
    assert "Use in all my decks" in page and "Mana" in page
