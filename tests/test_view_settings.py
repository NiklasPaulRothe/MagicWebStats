"""Saved deck overview settings (spec S4a, Requirement 7)."""
import pytest
from flask_login import FlaskLoginClient
from hypothesis import given, strategies as st

from app import db as _db
from app.models import ColorIdentity, Deck, DeckViewSettings, Player, User
from app.services.view_settings import DEFAULT_SETTINGS, clean_settings


@pytest.fixture()
def setup(app):
    with app.app_context():
        for m in (DeckViewSettings, Deck, User, Player, ColorIdentity):
            _db.session.query(m).delete()
        alice = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="user")
        alice.set_password("pw")
        bob = User(id=2, username="bob", email="b@e.com", player_id=2, active=True, role="user")
        bob.set_password("pw")
        _db.session.add_all([alice, bob, Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="C", amount=0)])
        _db.session.add_all([
            Deck(id=1, name="A", commander="Cmd", player_id=1, active=True, color_identity="C"),
            Deck(id=2, name="B", commander="Cmd", player_id=1, active=True, color_identity="C"),
        ])
        _db.session.commit()
        yield
        for m in (DeckViewSettings, Deck, User, Player, ColorIdentity):
            _db.session.query(m).delete()
        _db.session.commit()


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, user_id))


# --- validation ------------------------------------------------------------

def test_empty_input_gives_defaults():
    assert clean_settings({}) == clean_settings(None) == clean_settings("x") == {
        **DEFAULT_SETTINGS, 'columns': list(DEFAULT_SETTINGS['columns'])}


def test_unknown_keys_dropped_and_bad_values_replaced():
    s = clean_settings({'mode': 'grid', 'group': 'color', 'evil': '<script>',
                        'sort': [{'key': 'price', 'dir': 'desc'}, {'key': 'price'}, {'key': 'nope'}, {'key': 'cmc'}],
                        'columns': ['name', 'bogus'], 'tokens_open': 'yes',
                        'filter': {'name': '  elf  ', 'colors': ['G', 'X'], 'cmc_min': 'a', 'price_max': 5,
                                   'collection': ['available', 'hacked'], 'junk': 1}})
    assert 'evil' not in s
    assert s['mode'] == 'stacks' and s['group'] == 'color'
    assert s['sort'] == [{'key': 'price', 'dir': 'desc'}]  # duplicate dropped, max two, unknown dropped
    assert s['columns'] == ['name'] and s['tokens_open'] is False
    assert s['filter'] == {'name': 'elf', 'colors': ['G'], 'price_max': 5.0, 'collection': ['available']}


def test_two_sort_keys_kept():
    s = clean_settings({'sort': [{'key': 'cmc'}, {'key': 'name', 'dir': 'desc'}, {'key': 'price'}]})
    assert s['sort'] == [{'key': 'cmc', 'dir': 'asc'}, {'key': 'name', 'dir': 'desc'}]


@given(st.recursive(st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=20),
                    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=12), c, max_size=6),
                    max_leaves=30))
def test_property_cleaning_is_total_and_idempotent(raw):
    """Any input gives a valid dict, and cleaning a clean dict changes nothing."""
    s = clean_settings(raw)
    assert set(s) == set(DEFAULT_SETTINGS)
    assert clean_settings(s) == s


# --- routes ----------------------------------------------------------------

def test_builtin_default_when_nothing_saved(app, setup):
    data = _client(app, 1).get("/decks/1/view-settings").get_json()
    assert data["source"] == "builtin" and data["settings"]["mode"] == "stacks"


def test_save_and_load_per_deck(app, setup):
    c = _client(app, 1)
    resp = c.put("/decks/1/view-settings", json={"mode": "table", "group": "cmc"})
    assert resp.status_code == 200 and resp.get_json()["settings"]["mode"] == "table"
    data = c.get("/decks/1/view-settings").get_json()
    assert data["source"] == "deck" and data["settings"]["group"] == "cmc"
    # The other deck is untouched.
    assert c.get("/decks/2/view-settings").get_json()["source"] == "builtin"
    # Saving again updates the same row.
    c.put("/decks/1/view-settings", json={"mode": "list"})
    assert _db.session.query(DeckViewSettings).filter_by(user_id=1, deck_id=1).count() == 1


def test_user_default_applies_to_unsaved_decks(app, setup):
    c = _client(app, 1)
    c.put("/decks/view-settings/default", json={"group": "color"})
    data = c.get("/decks/2/view-settings").get_json()
    assert data["source"] == "default" and data["settings"]["group"] == "color"


def test_settings_are_per_user(app, setup):
    # Seed Alice's row directly: one authenticated client per test (a second
    # FlaskLoginClient in the same test keeps the first user logged in).
    _db.session.add(DeckViewSettings(user_id=1, deck_id=1, settings=clean_settings({"mode": "table"})))
    _db.session.commit()
    data = _client(app, 2).get("/decks/1/view-settings").get_json()
    assert data["source"] == "builtin"  # Bob does not see Alice's settings


def test_viewer_can_save_own_settings_for_foreign_deck(app, setup):
    assert _client(app, 2).put("/decks/1/view-settings", json={"mode": "list"}).status_code == 200
    assert _db.session.query(DeckViewSettings).filter_by(user_id=2, deck_id=1).one().settings["mode"] == "list"


def test_rejects_non_object_and_oversized(app, setup):
    c = _client(app, 1)
    assert c.put("/decks/1/view-settings", json=[1, 2]).status_code == 400
    assert c.put("/decks/1/view-settings", json={"filter": {"name": "x" * 9000}}).status_code == 400


def test_unknown_deck_404(app, setup):
    assert _client(app, 1).get("/decks/999/view-settings").status_code == 404


@pytest.mark.parametrize("method,path", [("get", "/decks/1/view-settings"), ("put", "/decks/1/view-settings"),
                                         ("put", "/decks/view-settings/default")])
def test_login_required(app, setup, method, path):
    resp = getattr(app.test_client(), method)(path, json={})
    assert resp.status_code == 302 and "/auth/login" in resp.headers["Location"]


# --- sideboard and maybeboard: their own sort and filter (design pass) ---------------------------------------------

def test_the_sideboard_and_the_maybeboard_keep_their_own_sort_and_filter():
    raw = {'sort': [{'key': 'cmc', 'dir': 'asc'}], 'filter': {'name': 'elf'},
           'boards': {'side': {'sort': [{'key': 'price', 'dir': 'desc'}, {'key': 'name', 'dir': 'asc'}],
                               'filter': {'name': 'bolt', 'colors': ['R', 'X'], 'evil': 1}},
                      'maybe': {'filter': {'colors': ['G']}},
                      'custom': {'sort': [{'key': 'name'}]}, 'evil': 'x'}}
    s = clean_settings(raw)
    assert s['sort'] == [{'key': 'cmc', 'dir': 'asc'}] and s['filter'] == {'name': 'elf'}       # the page's own
    assert s['boards'] == {
        'side': {'sort': [{'key': 'price', 'dir': 'desc'}, {'key': 'name', 'dir': 'asc'}],
                 'filter': {'name': 'bolt', 'colors': ['R']}},
        'maybe': {'sort': [{'key': 'name', 'dir': 'asc'}], 'filter': {'colors': ['G']}}}
    assert clean_settings({'boards': 'nonsense'})['boards'] == {}
    # A custom board keeps its own settings under its id; other keys are dropped.
    custom = clean_settings({'boards': {'42': {'filter': {'name': 'x'}}, 'evil': {}, 'x1': {}}})['boards']
    assert custom == {'42': {'sort': [{'key': 'name', 'dir': 'asc'}], 'filter': {'name': 'x'}}}
    assert clean_settings(s) == s


def test_the_overview_has_the_board_controls_and_the_strip_kind(app):
    """The controls of a sideboard or maybeboard list are a template (all its text is translated in the page)."""
    import os
    root = os.path.join(os.path.dirname(__file__), '..', 'app')
    html = open(os.path.join(root, 'templates', 'decks', 'overview.html'), encoding='utf-8').read()
    assert 'id="dv-strip-tools-tpl"' in html and 'data-strip-filter="name"' in html and 'dv-strip-sort' in html
    js = open(os.path.join(root, 'static', 'js', 'deck_view.js'), encoding='utf-8').read()
    assert "boardView(stripKey(s))" in js and 'passes(e, v.filter)' in js and 'sorter(v.sort)' in js
