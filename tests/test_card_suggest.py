"""The "add a card" box: name suggestions that forgive typos, and adding a picked card with a count."""
import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, ColorIdentity, Deck, DeckBoard, DeckComponent, DeckComponentCategory,
                        DeckEvent, Player, User)
from app.services import card_name_index
from app.services.card_name_index import normalize, suggest

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, DeckBoard, Deck, Card, User, Player,
          ColorIdentity)
NAMES = [("lb", "Lightning Bolt", "normal"), ("lh", "Lightning Helix", "normal"),
         ("cl", "Chain Lightning", "normal"), ("ld", "Lim-Dûl's Vault", "normal"),
         ("dv", "Delver of Secrets // Insectile Aberration", "transform"), ("sr", "Sol Ring", "normal"),
         ("tk", "Goblin", "token"), ("bl", "Ball Lightning", "normal")]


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
        _db.session.add_all([Card(id=cid, oracle_id="o-" + cid, name=name, type_line="Instant", layout=layout,
                                  set_code="x", set_name="X", rarity="common") for cid, name, layout in NAMES])
        _db.session.flush()
        _db.session.add_all([
            Deck(id=1, name="Burn", commander="Sol Ring", player_id=1, active=True, color_identity="R"),
            Deck(id=2, name="Linked", commander="Sol Ring", player_id=1, active=True, color_identity="R",
                 decklist="https://archidekt.com/decks/1")])
        _db.session.commit()
        card_name_index.reset_cache()
        yield
        card_name_index.reset_cache()
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _client(app, uid):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, uid))


def test_normalize_ignores_case_accents_and_punctuation():
    assert normalize("Lim-Dûl's  Vault") == "lim duls vault"
    assert normalize("  ") == ""


def test_prefix_then_word_then_contains(app, base):
    assert suggest("lightning")[:4] == ["Lightning Bolt", "Lightning Helix", "Ball Lightning", "Chain Lightning"]
    assert suggest("ring")[0] == "Sol Ring"
    assert set(suggest("ghtni")[:4]) == {"Ball Lightning", "Chain Lightning", "Lightning Bolt", "Lightning Helix"}


def test_typos_still_find_the_card(app, base):
    assert suggest("lightnig bolt")[0] == "Lightning Bolt"
    assert suggest("ligthning helx")[0] == "Lightning Helix"
    assert suggest("sol rnig")[0] == "Sol Ring"


def test_accents_double_faces_and_tokens(app, base):
    assert suggest("lim dul")[0] == "Lim-Dûl's Vault"
    assert suggest("delver")[0] == "Delver of Secrets // Insectile Aberration"
    assert "Goblin" not in suggest("goblin")


def test_short_or_empty_input_gives_nothing(app, base):
    assert suggest("l") == [] and suggest("") == [] and suggest(None) == []
    assert len(suggest("li", limit=2)) == 2


def test_popular_cards_first_and_no_doubled_reversible_names(app, base):
    _db.session.add_all([
        Card(id="t1", oracle_id="o-t1", name="Teferi's Imp", type_line="Creature", layout="normal",
             set_code="x", set_name="X", rarity="rare", edhrec_rank=20000),
        Card(id="t2", oracle_id="o-t2", name="Teferi's Protection", type_line="Instant", layout="normal",
             set_code="x", set_name="X", rarity="rare", edhrec_rank=150),
        Card(id="sr2", oracle_id="o-sr", name="Sol Ring // Sol Ring", type_line="Artifact // Artifact",
             layout="reversible_card", set_code="sld", set_name="SLD", rarity="rare", edhrec_rank=1)])
    _db.session.commit()
    card_name_index.reset_cache()
    assert suggest("teferi")[:2] == ["Teferi's Protection", "Teferi's Imp"]
    assert "Sol Ring // Sol Ring" not in suggest("sol ring") and suggest("sol ring")[0] == "Sol Ring"


def test_new_cards_are_found_after_a_reset(app, base):
    _db.session.add(Card(id="new", oracle_id="o-new", name="Lightning Greaves", type_line="Artifact",
                         layout="normal", set_code="x", set_name="X", rarity="common"))
    _db.session.commit()
    card_name_index.reset_cache()
    assert "Lightning Greaves" in suggest("greaves")


def test_the_suggest_route_needs_a_login(app, base):
    r = app.test_client().get("/decks/1/cards/suggest?q=bolt")
    assert r.status_code in (301, 302) and "/login" in r.headers["Location"]


def test_the_suggest_route_is_for_the_owner(app, base):
    assert _client(app, 2).get("/decks/1/cards/suggest?q=bolt").status_code == 403


def test_the_owner_gets_names(app, base):
    r = _client(app, 1).get("/decks/1/cards/suggest?q=lightnig")
    assert r.status_code == 200 and r.get_json()["names"][0].startswith("Lightning")


def test_a_picked_card_is_added_with_its_count(app, base):
    client = _client(app, 1)
    r = client.post("/decks/1/cards/drop-new", json={"candidates": ["Lightning Bolt"], "quantity": "3"})
    assert r.status_code == 200 and r.get_json()["name"] == "Lightning Bolt"
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.deck_id == 1))
    assert line.count == 3
    assert client.post("/decks/1/cards/drop-new",
                       json={"candidates": ["Lightning Bolt"], "quantity": "0"}).status_code == 409


def test_the_rules_summary_follows_a_card_added_in_place(app, base):
    _db.session.add(Card(id="pp", oracle_id="o-pp", name="Persistent Petitioners", type_line="Creature",
                         layout="normal", set_code="x", set_name="X", rarity="common",
                         oracle_text="A deck can have any number of cards named Persistent Petitioners."))
    _db.session.commit()
    client = _client(app, 1)
    client.post("/decks/1/cards/drop-new", json={"candidates": ["Lightning Bolt"], "quantity": "2"})
    client.post("/decks/1/cards/drop-new", json={"candidates": ["Persistent Petitioners"], "quantity": "12"})
    rules = client.get("/decks/1/entries").get_json()["rules_html"]
    assert 'id="dv-rules"' in rules
    assert "Lightning Bolt: 2 copies, at most 1 allowed." in rules
    assert "Persistent Petitioners:" not in rules


def test_the_box_is_in_the_board_bar_only_for_a_deck_that_is_not_linked(app, base):
    client = _client(app, 1)
    html = client.get("/decks/overview/1").get_data(as_text=True)
    bar = html[html.index('id="dv-boards"'):html.index('</nav>', html.index('id="dv-boards"'))]
    assert 'id="dv-add-card"' in bar and 'id="dv-add-qty"' in bar and "deck_add_card.js" in html
    linked = client.get("/decks/overview/2").get_data(as_text=True)
    assert 'id="dv-add-card"' not in linked and "deck_add_card.js" not in linked
