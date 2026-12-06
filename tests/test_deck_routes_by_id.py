"""Deck pages and APIs by id, old name URLs as redirects (spec S3)."""
import re
from pathlib import Path

import pytest
from flask_login import FlaskLoginClient
from hypothesis import HealthCheck, given, settings, strategies as st

from app import db as _db
from app.models import Achievement, ColorIdentity, Deck, DeckBoard, DeckEvent, Player, User
from tests.split_helpers import STATS_MODELS, link_stats_decks

ROOT = Path(__file__).resolve().parent.parent
MODELS = (*STATS_MODELS, DeckEvent, DeckBoard, Deck, User, Player, ColorIdentity)


@pytest.fixture()
def setup(app):
    """Alice (player 1, maintainer) owns decks 1 and 2; Bob (player 2, user) owns deck 3. Each decklist has its
    linked statistics deck with the same id (decoupling plan 12)."""
    with app.app_context():
        for model in MODELS:
            _db.session.query(model).delete()
        _db.session.commit()
        alice = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="maintainer")
        alice.set_password("pw")
        bob = User(id=2, username="bob", email="b@e.com", player_id=2, active=True, role="user")
        bob.set_password("pw")
        _db.session.add_all([alice, bob, Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="C", amount=0)])
        _db.session.add_all([
            Deck(id=1, name="Alpha Deck", commander="Cmd", player_id=1, active=True, color_identity="C",
                 version=1, patch=0, change=0),
            Deck(id=2, name="Beta/Gamma 100%", commander="Cmd", player_id=1, active=True, color_identity="C",
                 version=1, patch=0, change=0),
            Deck(id=3, name="Bob Deck", commander="Cmd", player_id=2, active=True, color_identity="C",
                 version=1, patch=0, change=0),
        ])
        _db.session.commit()
        link_stats_decks(1, 2, 3)
        yield _db.session
        _db.session.rollback()
        for model in MODELS:
            _db.session.query(model).delete()
        _db.session.commit()


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, user_id))


# --- id routes -----------------------------------------------------------

@pytest.mark.parametrize("path", ["/decks/1", "/decks/1/versions", "/decks/1/image", "/decks/1/edit",
                                  "/api/decks/1/performance", "/api/decks/1/participant-averages"])
def test_id_routes_render_for_owner(app, setup, path):
    resp = _client(app, 1).get(path)
    assert resp.status_code == 200, path


@pytest.mark.parametrize("path", ["/decks/999", "/decks/999/versions", "/decks/999/image", "/decks/999/edit"])
def test_unknown_id_is_404(app, setup, path):
    assert _client(app, 1).get(path).status_code == 404


@pytest.mark.parametrize("path", ["/api/decks/999/performance", "/api/decks/999/participant-averages"])
def test_unknown_id_api_is_json_404(app, setup, path):
    resp = _client(app, 1).get(path)
    assert resp.status_code == 404
    assert resp.get_json()["error"]


@pytest.mark.parametrize("path", ["/decks/1", "/decks/1/versions", "/decks/1/image", "/decks/1/edit",
                                  "/api/decks/1/performance", "/api/decks/1/participant-averages",
                                  "/decks/show/Alpha%20Deck", "/api/deck-performance/Alpha%20Deck"])
def test_anonymous_is_refused(app, setup, path):
    """Anonymous users get the login redirect (403 where the role check runs first)."""
    resp = app.test_client().get(path)
    if resp.status_code == 302:
        assert "/auth/login" in resp.headers["Location"]
    else:
        assert resp.status_code == 403


def test_participant_averages_needs_maintainer(app, setup):
    assert _client(app, 2).get("/api/decks/3/participant-averages").status_code == 403


def test_image_routes_refuse_other_players_deck(app, setup):
    client = _client(app, 2)
    assert client.get("/decks/1/image").status_code == 403
    assert client.post("/decks/1/image", data={"image_uri": "x"}).status_code == 403


def test_set_image_redirects_to_deck_page_by_id(app, setup):
    # Since S6a only an image of a printing of a card in the deck is accepted.
    from app.models import Card, CardFace
    _db.session.add(Card(id="cmd1", oracle_id="o", name="Cmd", type_line="Creature", layout="normal",
                         set_code="x", set_name="X", rarity="rare"))
    _db.session.flush()
    _db.session.add(CardFace(card_id="cmd1", face_index=0, name="Cmd", image_uri="https://img/x.jpg"))
    _db.session.commit()
    try:
        resp = _client(app, 1).post("/decks/1/image", data={"image_uri": "https://img/x.jpg"})
        assert resp.status_code == 302 and resp.headers["Location"].endswith("/decks/1")
        assert _db.session.get(Deck, 1).image_uri == "https://img/x.jpg"
    finally:
        _db.session.query(CardFace).delete()
        _db.session.query(Card).delete()
        _db.session.commit()


def test_edit_refuses_other_players_deck(app, setup):
    resp = _client(app, 2).get("/decks/1/edit")
    assert resp.status_code == 302 and "/decks/1" not in resp.headers["Location"]


def test_deck_page_links_use_ids(app, setup):
    body = _client(app, 1).get("/decks/1").data.decode()
    assert 'data-deck-id="1"' in body
    assert 'href="/decks/1/versions"' in body
    assert 'href="/decks/1/image"' in body
    assert 'name="deck_id" value="1"' in body
    assert "deckname" not in body


# --- legacy redirects ----------------------------------------------------

LEGACY = [
    ("/decks/show/{}", "/decks/{}"),
    ("/decks/edit/{}", "/decks/{}/edit"),
    ("/decks/choose_image/{}", "/decks/{}/image"),
    ("/decks/version-history/{}", "/decks/{}/versions"),
    ("/api/deck-performance/{}", "/api/decks/{}/performance"),
    ("/api/deck-participant-averages/{}", "/api/decks/{}/participant-averages"),
]


@pytest.mark.parametrize("old,new", LEGACY)
def test_legacy_get_redirects_with_302_and_keeps_query(app, setup, old, new):
    resp = _client(app, 1).get(old.format("Alpha%20Deck") + "?since=2024-01-01")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(new.format(1) + "?since=2024-01-01")


def test_legacy_post_redirects_with_307(app, setup):
    resp = _client(app, 1).post("/decks/set_commander_image/Alpha%20Deck", data={"image_uri": "x"})
    assert resp.status_code == 307
    assert resp.headers["Location"].endswith("/decks/1/image")


@pytest.mark.parametrize("old,new", LEGACY)
def test_legacy_unknown_name_is_404(app, setup, old, new):
    assert _client(app, 1).get(old.format("Nope")).status_code == 404


def test_legacy_ambiguous_name_is_404(app, setup):
    _db.session.add(Deck(id=4, name="Bob Deck", commander="Other", player_id=1, active=True,
                         color_identity="C", version=1, patch=0, change=0))
    _db.session.commit()
    link_stats_decks(4)
    assert _client(app, 1).get("/decks/show/Bob%20Deck").status_code == 404


@given(name=st.text(alphabet=st.characters(blacklist_categories=("Cs", "Cc"), blacklist_characters="/\\?#"),
                    min_size=1, max_size=30).filter(lambda s: s.strip() == s and s not in (".", "..")))
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_property_redirect_round_trip(app, setup, name):
    """Property 1: the old URL of any uniquely named deck lands on its id route."""
    from urllib.parse import quote
    deck = _db.session.get(Deck, 2)
    deck.name = name
    _db.session.commit()
    for old, new in LEGACY:
        resp = _client(app, 1).get(old.format(quote(name, safe="")))
        assert resp.status_code == 302, (old, name)
        assert resp.headers["Location"].endswith(new.format(2)), (old, name)


# --- achievements --------------------------------------------------------

def test_add_achievement_by_deck_id(app, setup):
    resp = _client(app, 1).post("/decks/achievements/add", data={"deck_id": "1", "titel": "First Blood", "anzahl": "2"})
    assert resp.status_code == 201
    ach = _db.session.get(Achievement, resp.get_json()["achievement"]["id"])
    assert ach.deck_id == 1 and ach.amount == 2


def test_add_achievement_name_fallback(app, setup):
    resp = _client(app, 1).post("/decks/achievements/add", data={"deckname": "Alpha Deck", "titel": "X"})
    assert resp.status_code == 201


def test_add_achievement_refuses_other_players_deck(app, setup):
    resp = _client(app, 2).post("/decks/achievements/add", data={"deck_id": "1", "titel": "X"})
    assert resp.status_code == 403
    assert _db.session.query(Achievement).count() == 0


def test_add_achievement_needs_deck_and_title(app, setup):
    assert _client(app, 1).post("/decks/achievements/add", data={"titel": "X"}).status_code == 400
    assert _client(app, 1).post("/decks/achievements/add", data={"deck_id": "1"}).status_code == 400


# --- payloads ------------------------------------------------------------

def test_deck_data_carries_deck_id(app, setup):
    rows = _client(app, 1).get("/api/deck-data").get_json()
    assert rows and all("deck_id" in r for r in rows)


# --- guard: no name URLs built anywhere ----------------------------------

OLD_FRAGMENTS = re.compile(
    r"/decks/show/|/decks/edit/|/decks/choose_image/|/decks/set_commander_image/|/decks/version-history/"
    r"|/api/deck-performance/|/api/deck-participant-averages/|url_for\([^)]*deckname\s*="
)
# The legacy route decorators themselves, plus the docstring that describes them.
ALLOWED = {
    ("app/decks/routes.py", "@bp.route('/edit/<deckname>'"),
    ("app/decks/routes.py", "@bp.route('/choose_image/<deckname>'"),
    ("app/decks/routes.py", "@bp.route('/set_commander_image/<deckname>'"),
    ("app/decks/routes.py", "@bp.route('/version-history/<deckname>'"),
    ("app/decks/routes.py", "@bp.route('/show/<deckname>'"),
    ("app/api/routes.py", "@bp.route('/deck-participant-averages/<deckname>'"),
    ("app/api/routes.py", "@bp.route('/deck-performance/<deckname>'"),
    ("app/decks/legacy.py", "Old links such as ``/decks/show/<name>``"),
}


def test_no_name_based_deck_links():
    problems = []
    for path in (ROOT / "app").rglob("*"):
        if path.suffix not in (".py", ".html", ".js") or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(ROOT).as_posix()
        for no, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if OLD_FRAGMENTS.search(line) and not any(rel == p and n in line for p, n in ALLOWED):
                problems.append(f"{rel}:{no}: {line.strip()[:120]}")
    assert not problems, "Name-based deck URL:\n" + "\n".join(problems)
