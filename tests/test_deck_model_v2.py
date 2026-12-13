"""Spec S5a: deck names per player, participant snapshots, visibility field."""
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient
from sqlalchemy.exc import IntegrityError

from app import db as _db
from app.api.queries import get_color_data
from app.models import (AuditLog, Card, CardFace, ColorIdentity, Deck, DeckBoard, DeckEvent, Game, Participant,
                        Player, StatsDeck, User, VISIBILITY_PRIVATE, VISIBILITY_SITE)
from app.services.game_service import ParticipantInput, create_game, update_game
from app.services.stats_service import compute_cedh_commander_ranking, get_color_identity_detail

MODELS = (AuditLog, Participant, Game, StatsDeck, DeckEvent, DeckBoard, Deck, CardFace, Card, User, Player,
          ColorIdentity)


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        alice = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="admin")
        alice.set_password("pw")
        _db.session.add_all([alice, Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="Azorius", amount=2), ColorIdentity(name="Esper", amount=3)])
        _db.session.flush()
        # Each deck is a decklist with its linked statistics deck (same id), as after migration 027.
        _db.session.add_all([
            Deck(id=1, name="Shared Name", commander="Old Cmd", partner="Old Partner", player_id=1,
                 active=True, color_identity="Azorius"),
            Deck(id=2, name="Other", commander="Bob Cmd", player_id=2, active=True,
                 color_identity="Esper"),
        ])
        _db.session.flush()
        _db.session.add_all([
            StatsDeck(id=1, name="Shared Name", commander="Old Cmd", partner="Old Partner", player_id=1,
                      active=True, color_identity="Azorius", decklist_id=1),
            StatsDeck(id=2, name="Other", commander="Bob Cmd", player_id=2, active=True,
                      color_identity="Esper", decklist_id=2),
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


def _game(game_id=1, winner=1, cedh=False):
    _db.session.add(Game(id=game_id, date=date(2026, 1, 1), winner_id=winner, cedh=cedh))
    _db.session.add_all([Participant(game_id=game_id, player_id=1, deck_id=1),
                         Participant(game_id=game_id, player_id=2, deck_id=2)])
    _db.session.commit()


# --- snapshots (Requirement 2) ----------------------------------------------

def test_snapshot_filled_on_insert(app, base):
    _game()
    p = _db.session.get(Participant, (1, 1))
    assert (p.commander, p.partner, p.color_identity) == ("Old Cmd", "Old Partner", "Azorius")


def test_changing_the_deck_does_not_change_old_games(app, base):
    _game(winner=1)
    deck = _db.session.get(StatsDeck, 1)
    deck.commander, deck.partner, deck.color_identity = "New Cmd", None, "Esper"
    _db.session.commit()

    p = _db.session.get(Participant, (1, 1))
    assert (p.commander, p.partner, p.color_identity) == ("Old Cmd", "Old Partner", "Azorius")
    by_name = {r["name"]: r for r in get_color_data(_db.session)}
    assert by_name["Azorius"]["games"] == 1 and by_name["Azorius"]["wins"] == 1
    assert by_name["Esper"]["games"] == 1 and by_name["Esper"]["wins"] == 0   # only Bob's deck
    detail = get_color_identity_detail("Azorius")
    assert detail["games"] == 1 and detail["wins"] == 1


def test_changing_a_participants_deck_takes_the_new_decks_values(app, base):
    _game()
    _db.session.add(StatsDeck(id=3, name="Third", commander="Third Cmd", player_id=1, active=True,
                              color_identity="Esper"))
    _db.session.commit()
    p = _db.session.get(Participant, (1, 1))
    p.deck_id = 3
    _db.session.commit()
    _db.session.expire_all()
    p = _db.session.get(Participant, (1, 1))
    assert (p.commander, p.partner, p.color_identity) == ("Third Cmd", None, "Esper")


def test_other_edits_keep_the_snapshot(app, base):
    _game()
    _db.session.get(StatsDeck, 1).commander = "New Cmd"
    _db.session.commit()
    p = _db.session.get(Participant, (1, 1))
    p.seat = 2
    _db.session.commit()
    _db.session.expire_all()
    assert _db.session.get(Participant, (1, 1)).commander == "Old Cmd"


def test_update_game_keeps_snapshot_for_the_same_deck(app, base, monkeypatch):
    # create_game / update_game write audit entries for the logged-in user;
    # this test is about the snapshot, so the audit write is stubbed.
    import app.services.game_service as gs
    monkeypatch.setattr(gs, "write_audit_log", lambda *a, **k: None)
    game = create_game(date=date(2026, 1, 1), first_player_id=1, winner_id=1, participants=[
        ParticipantInput(player_id=1, deck_id=1), ParticipantInput(player_id=2, deck_id=2)])
    _db.session.get(StatsDeck, 1).commander = "New Cmd"
    _db.session.get(StatsDeck, 2).commander = "Bob New"
    _db.session.commit()
    _db.session.add(StatsDeck(id=3, name="Bob Two", commander="Bob Two Cmd", player_id=2, active=True,
                              color_identity="Esper"))
    _db.session.commit()

    update_game(game, participants=[ParticipantInput(player_id=1, deck_id=1, seat=1),
                                    ParticipantInput(player_id=2, deck_id=3, seat=2)])
    _db.session.expire_all()
    assert _db.session.get(Participant, (game.id, 1)).commander == "Old Cmd"      # same deck: kept
    assert _db.session.get(Participant, (game.id, 2)).commander == "Bob Two Cmd"  # new deck: taken


def test_cedh_commander_ranking_uses_the_snapshot(app, base):
    for gid in range(1, 5):
        _game(game_id=gid, winner=1, cedh=True)
    deck = _db.session.get(StatsDeck, 1)
    deck.commander, deck.partner = "Renamed", None
    _db.session.commit()
    labels = {r["commander"] for r in compute_cedh_commander_ranking()}
    assert "Old Cmd + Old Partner" in labels and "Renamed" not in labels


# --- names per player (Requirement 1) ---------------------------------------

def test_same_name_allowed_for_different_players(app, base):
    _db.session.add(StatsDeck(id=3, name="Shared Name", commander="X", player_id=2, active=True,
                              color_identity="Esper"))
    _db.session.commit()
    assert _db.session.query(StatsDeck).filter_by(name="Shared Name").count() == 2


def test_same_name_rejected_for_the_same_player(app, base):
    _db.session.add(StatsDeck(id=3, name="Shared Name", commander="X", player_id=1, active=True,
                              color_identity="Azorius"))
    with pytest.raises(IntegrityError):
        _db.session.commit()
    _db.session.rollback()


def _card(name):
    card = Card(id="c-" + name, oracle_id="o-" + name, name=name, cmc=1, type_line="Legendary Creature",
                layout="normal", set_code="S", set_name="S", rarity="rare")
    card.faces = [CardFace(face_index=0, name=name, image_uri="https://img/x.jpg")]
    _db.session.add(card)
    _db.session.commit()


def test_quick_add_checks_names_per_player(app, base):
    _card("Some Cmd")
    c = _client(app)
    body = {"commander": "Some Cmd", "color_identity": "Azorius"}
    ok = c.post("/api/quick-add-deck", json={**body, "name": "Shared Name", "player": "Bob"})
    assert ok.status_code == 201
    clash = c.post("/api/quick-add-deck", json={**body, "name": "Shared Name", "player": "Alice"})
    assert clash.status_code == 409


# --- a deck with the same commander (or pair) as one the player already has ----------------------

def test_same_commander_matches_the_pair_in_either_order_and_archived_decks(app, base):
    from app.services.game_service import same_commander_decks
    pair = lambda c, p=None: [d.id for d in same_commander_decks(1, c, p)]
    assert pair("Old Cmd", "Old Partner") == [1]
    assert pair("old partner", " OLD CMD ") == [1]                 # swapped, other case and spaces
    assert pair("Old Cmd") == [] and pair("Old Cmd", "Someone Else") == []
    assert same_commander_decks(2, "Old Cmd", "Old Partner") == []  # another player's deck does not count
    _db.session.get(StatsDeck, 1).active = False
    _db.session.flush()
    assert pair("Old Cmd", "Old Partner") == [1]                   # archived decks count too


def test_quick_add_asks_before_a_second_deck_with_the_same_commander(app, base):
    _card("Old Cmd")
    c = _client(app)
    body = {"name": "Again", "commander": "Old Cmd", "partner": "Old Partner", "player": "Alice",
            "color_identity": "Azorius"}
    _db.session.get(StatsDeck, 1).active = False
    _db.session.commit()
    first = c.post("/api/quick-add-deck", json=body)
    assert first.status_code == 409 and first.get_json()["same_commander"] is True
    assert "Shared Name (archived)" in first.get_json()["error"]
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(StatsDeck).where(StatsDeck.name == "Again")) == 0
    confirmed = c.post("/api/quick-add-deck", json={**body, "confirm_same_commander": True})
    assert confirmed.status_code == 201
    # Another player with the same pair is not asked.
    assert c.post("/api/quick-add-deck", json={**body, "name": "Bobs", "player": "Bob"}).status_code == 201


def test_add_deck_page_shows_the_warning_and_creates_after_confirming(app, base):
    _card("Old Cmd")
    c = _client(app)
    form = {"name": "Again", "commander": "Old Cmd", "partner": "Old Partner", "player": "Alice",
            "color_identity": "Azorius", "submit": "Add Deck"}
    page = c.post("/DeckAdd", data=form)
    assert page.status_code == 200 and 'id="same-cmd-modal"' in page.get_data(as_text=True)
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(StatsDeck).where(StatsDeck.name == "Again")) == 0
    done = c.post("/DeckAdd", data={**form, "confirm_same_commander": "1"})
    assert done.status_code == 302
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(StatsDeck).where(StatsDeck.name == "Again")) == 1


def test_renaming_to_another_players_deck_name_is_allowed(app, base):
    c = _client(app)
    r = c.post("/decks/1/edit", data={"name": "Other", "decklist": "", "current_name": "Shared Name",
                                      "submit": "1", "visibility": VISIBILITY_SITE})
    assert r.status_code == 302
    assert _db.session.get(Deck, 1).name == "Other"
    assert _db.session.get(StatsDeck, 1).name == "Other"          # the linked statistics deck follows


# --- visibility (Requirement 3) ---------------------------------------------

def test_visibility_defaults_to_site_and_owner_can_change_it(app, base):
    assert _db.session.get(Deck, 1).visibility == VISIBILITY_SITE
    c = _client(app)
    c.post("/decks/1/edit", data={"name": "Shared Name", "decklist": "", "current_name": "Shared Name",
                                  "submit": "1", "visibility": VISIBILITY_PRIVATE})
    _db.session.expire_all()
    assert _db.session.get(Deck, 1).visibility == VISIBILITY_PRIVATE
    # A form without the field leaves the value alone.
    c.post("/decks/1/edit", data={"name": "Shared Name", "decklist": "", "current_name": "Shared Name",
                                  "submit": "1"})
    _db.session.expire_all()
    assert _db.session.get(Deck, 1).visibility == VISIBILITY_PRIVATE


def test_visibility_rejects_unknown_values(app, base):
    deck = _db.session.get(Deck, 1)
    deck.visibility = "public"
    with pytest.raises(IntegrityError):
        _db.session.commit()
    _db.session.rollback()
