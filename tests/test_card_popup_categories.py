"""Design pass: the categories of one card line in the card popup (remove, rename, add; undoable)."""
import os

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, ColorIdentity, Deck, DeckBoard, DeckComponent, DeckComponentCategory,
                        DeckEvent, Player, User)
from app.services import deck_undo_service as undo_svc
from app.services.deck_card_service import set_line_categories
from app.services.deck_edit_service import DeckEditError

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, DeckBoard, Deck, Card, User, Player,
          ColorIdentity)


def _user(id, name, player_id):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role="user")
    user.set_password("pw")
    return user


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([_user(1, "alice", 1), _user(2, "bob", 2), Player(id=1, name="Alice"),
                             Player(id=2, name="Bob"), ColorIdentity(name="G", amount=1)])
        _db.session.add(Card(id="c1", oracle_id="o1", name="Sol Ring", type_line="Artifact", layout="normal",
                             set_code="x", set_name="X", rarity="uncommon"))
        _db.session.flush()
        _db.session.add(Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G",
                             visibility="site"))
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _u(id):
    return _db.session.get(User, id)


def _deck():
    return _db.session.get(Deck, 1)


def _line(categories=("Ramp", "Artifacts", "Staples")):
    board = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == 1, DeckBoard.kind == "main"))
    line = DeckComponent(deck_id=1, name="Sol Ring", count=1, card_id="c1", board_id=board.id)
    line.categories = [DeckComponentCategory(category=c, position=i) for i, c in enumerate(categories)]
    _db.session.add(line)
    _db.session.commit()
    return line


def _cats(line_id):
    _db.session.expire_all()
    line = _db.session.get(DeckComponent, line_id)
    return [c.category for c in sorted(line.categories, key=lambda c: c.position)]


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_u(user_id))


def test_removing_the_main_category_makes_the_next_one_the_main(app, base):
    line = _line()
    assert set_line_categories(_deck(), _u(1), line.id, ["Artifacts", "Staples"]) is True
    _db.session.commit()
    assert _cats(line.id) == ["Artifacts", "Staples"]


def test_removing_a_side_category_keeps_the_main(app, base):
    line = _line()
    set_line_categories(_deck(), _u(1), line.id, ["Ramp", "Staples"])
    _db.session.commit()
    assert _cats(line.id) == ["Ramp", "Staples"]


def test_rename_and_add_on_one_card_only(app, base):
    line = _line()
    other = _line(("Ramp",))
    set_line_categories(_deck(), _u(1), line.id, ["Mana rocks", "Artifacts", "Staples", "Combo"])
    _db.session.commit()
    assert _cats(line.id) == ["Mana rocks", "Artifacts", "Staples", "Combo"]
    assert _cats(other.id) == ["Ramp"]                       # not a deck-wide rename


def test_no_change_records_nothing_and_rules_apply(app, base):
    line = _line()
    assert set_line_categories(_deck(), _u(1), line.id, ["Ramp", "Artifacts", "Staples"]) is False
    with pytest.raises(DeckEditError):
        set_line_categories(_deck(), _u(1), line.id, ["x" * 61])
    with pytest.raises(DeckEditError):
        set_line_categories(_deck(), _u(2), line.id, ["Mine"])          # not the owner


def test_a_change_is_one_undoable_step_named_after_the_card(app, base):
    line = _line()
    set_line_categories(_deck(), _u(1), line.id, ["Artifacts", "Staples"])
    _db.session.commit()
    event = _db.session.scalar(sa.select(DeckEvent).where(DeckEvent.kind == "category_set"))
    assert undo_svc.describe_event(event) == "Categories of Sol Ring: Artifacts, Staples"
    undo_svc.undo(_deck(), _u(1))
    _db.session.commit()
    assert _cats(line.id) == ["Ramp", "Artifacts", "Staples"]


# Flask-Login keeps the first logged-in user for a whole test, so each route test uses one user only.

def test_the_route_for_the_owner(app, base):
    line = _line()
    url = f"/decks/1/cards/{line.id}/categories"
    client = _client(app, 1)
    r = client.post(url, json={"categories": ["Staples"]})
    assert r.status_code == 200 and r.get_json() == {"ok": True, "changed": True}
    assert _cats(line.id) == ["Staples"]
    assert client.post(url, json={"categories": "Ramp"}).status_code == 409


def test_the_route_refuses_another_user(app, base):
    line = _line()
    r = _client(app, 2).post(f"/decks/1/cards/{line.id}/categories", json={"categories": []})
    assert r.status_code == 403
    assert _cats(line.id) == ["Ramp", "Artifacts", "Staples"]


def test_the_route_refuses_a_linked_deck(app, base):
    line = _line()
    _deck().decklist = "https://archidekt.com/decks/9"
    _db.session.commit()
    r = _client(app, 1).post(f"/decks/1/cards/{line.id}/categories", json={"categories": []})
    assert r.status_code == 403
    assert _cats(line.id) == ["Ramp", "Artifacts", "Staples"]


def test_the_route_needs_login(app, base):
    line = _line()
    r = app.test_client().post(f"/decks/1/cards/{line.id}/categories", json={"categories": []})
    assert r.status_code in (301, 302, 401)


def test_the_popup_has_the_category_section_for_the_owner(app, base):
    _line()
    owner = _client(app, 1).get("/decks/overview/1").get_data(as_text=True)
    assert 'id="card-modal-cats"' in owner and 'id="card-modal-cat-tpl"' in owner and 'data-can-edit="1"' in owner


def test_a_reader_sees_the_categories_but_cannot_edit(app, base):
    _line()
    reader = _client(app, 2).get("/decks/overview/1").get_data(as_text=True)
    assert 'id="card-modal-cats"' in reader and 'data-can-edit="0"' in reader


def test_the_popup_script_saves_through_the_route():
    root = os.path.join(os.path.dirname(__file__), '..', 'app', 'static', 'js')
    js = open(os.path.join(root, 'card_modal.js'), encoding='utf-8').read()
    assert "'/categories'" in js and 'renderCategories' in js
