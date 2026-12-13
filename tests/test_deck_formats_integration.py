"""Spec S9 and decoupling plan 12.9: the commander follows the Commander board, the points list parser."""
from datetime import date
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardFace, ColorIdentity, Deck, DeckBoard,
                        DeckComponent, DeckComponentCategory, DeckEvent, Game, Participant, Player, User)
from app.services import deck_card_service as svc
from app.services.deck_board_service import move_lines
from app.services.deck_edit_service import DeckEditError  # noqa: F401
from scripts.format_lists import parse_points_page, plausible, run_formats_phase

from tests.split_helpers import STATS_MODELS

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, Participant, Game, *STATS_MODELS, DeckBoard, Deck,
          CardColorIdentity, CardFace, Card, User, Player, ColorIdentity)


def _card(id, name, type_line="Land"):
    _db.session.add(Card(id=id, oracle_id="o-" + id, name=name, type_line=type_line, layout="normal",
                         set_code="x", set_name="X", rarity="common", released_at=date(2020, 1, 1), lang="en"))


@pytest.fixture()
def base(app):
    """Alice's Commander deck 1 (commander Leader on the commander board, a Forest in the main deck)."""
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        user = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="user")
        user.set_password("pw")
        bob = User(id=2, username="bob", email="b@e.com", player_id=2, active=True, role="user")
        bob.set_password("pw")
        _db.session.add_all([user, bob, Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="G", amount=1), ColorIdentity(name="R", amount=1)])
        _card("forest", "Forest", "Basic Land — Forest")
        _card("leader", "Leader", "Legendary Creature — Elf")
        _card("boss", "Other Boss", "Legendary Creature — Goblin")
        _db.session.add_all([
            Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G"),
            Deck(id=2, name="Bobs", commander="B", player_id=2, active=True, color_identity="G")])
        _db.session.commit()
        deck = _db.session.get(Deck, 1)
        user = _db.session.get(User, 1)
        svc.add_card(deck, user, "Forest", quantity=3)
        svc.add_card(deck, user, "Leader", board=_board(1, "commander"))
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _board(deck_id, kind):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))


def _deck(id=1):
    return _db.session.get(Deck, id)


def _alice():
    return _db.session.get(User, 1)


def _add_game():
    """A game of decks 1 and 2: it is recorded with their linked statistics decks (decoupling plan 12)."""
    from tests.split_helpers import link_stats_decks
    link_stats_decks(1, 2, commit=False)
    _db.session.add(Game(id=1, date=date(2026, 1, 1), winner_id=1, cedh=False))
    _db.session.flush()
    _db.session.add_all([Participant(game_id=1, player_id=1, deck_id=1),
                         Participant(game_id=1, player_id=2, deck_id=2)])
    _db.session.commit()


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, user_id))


# --- the commander follows the Commander board (decoupling plan 12.9) ------------------------------

def _stats(deck_id=1):
    from app.models import StatsDeck
    return _db.session.get(StatsDeck, deck_id)


def test_the_commander_follows_the_board(app, base):
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Leader"))
    svc.remove_lines(_deck(), _alice(), [line.id])
    assert _deck().commander == "Leader"                              # an empty board changes nothing
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()
    assert (_deck().commander, _deck().partner) == ("Other Boss", None)


def test_a_second_card_on_the_board_is_the_partner(app, base):
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()
    assert (_deck().commander, _deck().partner) == ("Leader", "Other Boss")


def test_moving_a_card_to_the_board_makes_it_a_partner(app, base):
    forest = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Forest",
                                                               DeckComponent.deck_id == 1))
    move_lines(_deck(), _alice(), [forest.id], _board(1, "commander"))
    _db.session.commit()
    assert _deck().partner == "Forest"


def test_other_formats_do_not_follow_the_board(app, base):
    deck = _deck()
    deck.format = "Pauper"
    _db.session.commit()
    svc.add_card(deck, _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()
    assert _deck().commander == "Leader"


def test_a_new_commander_with_games_only_unlinks_the_statistics_deck(app, base):
    # Owner decision (6.12.2026): nothing is renamed, archived or created; the owner decides on the Settings tab.
    _add_game()
    old_id = _stats().id
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Leader"))
    svc.remove_lines(_deck(), _alice(), [line.id])
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()
    from app.models import StatsDeck
    from app.services.deck_link_service import stats_deck_of
    old = _db.session.get(StatsDeck, old_id)
    assert stats_deck_of(_deck()) is None
    assert old.decklist_id is None and old.commander == "Leader" and old.name == "Elves" and old.active
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(StatsDeck)
                              .where(StatsDeck.player_id == 1, StatsDeck.commander == "Other Boss")) == 0
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(Participant)
                              .where(Participant.deck_id == old_id)) == 1           # the games stay


def test_the_owner_links_an_unlinked_statistics_deck_with_the_same_commander(app, base):
    """After a commander change and back, the old statistics deck is offered and linked again (reactivated)."""
    _add_game()
    old_id = _stats().id
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Leader"))
    svc.remove_lines(_deck(), _alice(), [line.id])
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()
    from app.models import StatsDeck
    from app.services.deck_link_service import link, stats_link_candidates
    _db.session.get(StatsDeck, old_id).active = False                     # the owner archived it meanwhile
    boss = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Other Boss"))
    svc.remove_lines(_deck(), _alice(), [boss.id])
    svc.add_card(_deck(), _alice(), "Leader", board=_board(1, "commander"))
    _db.session.commit()
    assert [s.id for s in stats_link_candidates(_deck())] == [old_id]
    link(_deck(), _db.session.get(StatsDeck, old_id))
    _db.session.commit()
    old = _db.session.get(StatsDeck, old_id)
    assert old.decklist_id == 1 and old.active


def test_a_new_statistics_deck_asks_about_the_old_one_with_the_same_name(app, base):
    _add_game()
    old_id = _stats().id
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Leader"))
    svc.remove_lines(_deck(), _alice(), [line.id])
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()
    client = _client(app, 1)
    r = client.post("/decks/1/statistics-deck", follow_redirects=True)
    assert b"Choose what happens to it" in r.data
    from app.models import StatsDeck
    from app.services.deck_link_service import stats_deck_of
    assert stats_deck_of(_deck()) is None
    client.post("/decks/1/statistics-deck", data={"old_action": "archive"})
    old = _db.session.get(StatsDeck, old_id)
    new = stats_deck_of(_deck())
    assert old.name == "Elves (Leader)" and not old.active and old.decklist_id is None
    assert new is not None and new.id != old_id and new.name == "Elves" and new.commander == "Other Boss"


def test_a_reload_from_the_source_only_unlinks(app, base):
    from tests.split_helpers import link_stats_decks
    from app.services.deck_edit_service import follow_commander_board
    link_stats_decks(1)
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Leader"))
    line.name = "Other Boss"                                               # the source brought a new commander
    _db.session.flush()
    assert follow_commander_board(_deck(), automatic=True)
    _db.session.commit()
    assert _stats().decklist_id is None and _stats().commander == "Leader"


def test_a_new_commander_without_games_changes_the_statistics_deck(app, base):
    from tests.split_helpers import link_stats_decks
    link_stats_decks(1)
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Leader"))
    svc.remove_lines(_deck(), _alice(), [line.id])
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()
    assert _stats().decklist_id == 1 and _stats().commander == "Other Boss" and _stats().name == "Elves"


def test_the_route_tells_the_user_about_the_new_statistics_deck(app, base):
    _add_game()
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == "Leader"))
    svc.remove_lines(_deck(), _alice(), [line.id])
    _db.session.commit()
    board_id = _board(1, "commander").id
    r = _client(app, 1).post("/decks/1/cards", data={"name": "Other Boss", "board_id": board_id},
                             follow_redirects=True)
    assert r.status_code == 200 and b"no longer linked to its statistics deck" in r.data


def test_the_new_commander_page_is_gone(app, base):
    assert _client(app, 1).get("/decks/1/new-commander").status_code == 404


def test_overview_and_card_edit_page_show_the_rules_summary(app, base):
    client = _client(app, 1)
    page = client.get("/decks/overview/1")
    assert page.status_code == 200 and b'id="dv-rules"' in page.data
    assert b'id="dv-rules"' in client.get("/decks/1/cards/edit").data


# --- the points list ------------------------------------------------------------------------------------

SAMPLE = """<table><thead><tr><th>Card Name</th><th>Points</th><th>Colors</th></tr></thead><tbody>
<tr><td>Sol Ring</td><td>3</td><td>Colourless</td></tr>
<tr><td>Thassa&#8217;s Oracle</td><td>4</td><td>Blue</td></tr>
<tr><td>Not a number</td><td>x</td><td>-</td></tr>
<tr><td>  Mana   Crypt </td><td>5</td><td>Colourless</td></tr>
</tbody></table>"""


def test_points_page_is_parsed():
    assert parse_points_page(SAMPLE) == {"Sol Ring": 3, "Thassa's Oracle": 4, "Mana Crypt": 5}
    assert parse_points_page("<p>no table</p>") == {}
    assert parse_points_page("") == {}


def test_points_list_is_trusted_only_when_plausible():
    assert not plausible(0, 40)
    assert not plausible(9, 0)
    assert plausible(45, 0)
    assert plausible(45, 46)
    assert not plausible(20, 46)


def test_a_failed_fetch_keeps_the_stored_list():
    conn = MagicMock()

    def broken():
        raise RuntimeError("site down")

    run_formats_phase(conn, fetch=broken)      # must not raise
    conn.rollback.assert_called()
    conn.commit.assert_not_called()


def test_an_implausible_list_replaces_nothing():
    conn = MagicMock()
    conn.cursor.return_value.fetchone.return_value = (46,)
    run_formats_phase(conn, fetch=lambda: SAMPLE)    # 3 rows read against 46 stored
    conn.commit.assert_not_called()
    executed = " ".join(str(c) for c in conn.cursor.return_value.execute.call_args_list)
    assert "DELETE" not in executed


# --- "Set as commander" from the card popup -------------------------------------------------------

def _line(name):
    return _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == name,
                                                             DeckComponent.deck_id == 1))


def _on(name):
    return _db.session.get(DeckBoard, _line(name).board_id).kind


def test_set_as_commander_swaps_the_commander_and_the_card(app, base):
    from app.services.deck_board_service import set_as_commander
    svc.add_card(_deck(), _alice(), "Other Boss")                       # on the Mainboard
    _db.session.commit()
    assert set_as_commander(_deck(), _alice(), _line("Other Boss").id)
    _db.session.commit()
    assert (_deck().commander, _deck().partner) == ("Other Boss", None)
    assert _on("Other Boss") == "commander" and _on("Leader") == "main"


def test_undo_of_set_as_commander_brings_the_old_commander_back(app, base):
    from app.services import deck_undo_service as undo_svc
    from app.services.deck_board_service import set_as_commander
    svc.add_card(_deck(), _alice(), "Other Boss")
    _db.session.commit()
    set_as_commander(_deck(), _alice(), _line("Other Boss").id)
    _db.session.commit()
    undo_svc.undo(_deck(), _alice())
    _db.session.commit()
    assert _deck().commander == "Leader"
    assert _on("Leader") == "commander" and _on("Other Boss") == "main"


def test_set_as_commander_keeps_the_partner(app, base):
    from app.services.deck_board_service import set_as_commander
    _card("third", "Third Boss", "Legendary Creature — Elf")
    _db.session.commit()
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))   # the partner
    svc.add_card(_deck(), _alice(), "Third Boss")
    _db.session.commit()
    assert (_deck().commander, _deck().partner) == ("Leader", "Other Boss")
    assert set_as_commander(_deck(), _alice(), _line("Third Boss").id)
    _db.session.commit()
    assert (_deck().commander, _deck().partner) == ("Third Boss", "Other Boss")
    assert _on("Leader") == "main" and _on("Other Boss") == "commander"


def test_set_as_commander_of_the_partner_swaps_the_roles(app, base):
    from app.services.deck_board_service import set_as_commander
    svc.add_card(_deck(), _alice(), "Other Boss", board=_board(1, "commander"))
    _db.session.commit()
    assert set_as_commander(_deck(), _alice(), _line("Other Boss").id)
    _db.session.commit()
    assert (_deck().commander, _deck().partner) == ("Other Boss", "Leader")
    assert _on("Leader") == "commander"


def test_set_as_commander_refuses_several_copies_and_the_commander_itself(app, base):
    from app.services.deck_board_service import set_as_commander
    with pytest.raises(DeckEditError):
        set_as_commander(_deck(), _alice(), _line("Forest").id)        # 3 copies
    assert set_as_commander(_deck(), _alice(), _line("Leader").id) is False
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent)
                              .where(DeckEvent.kind == "board_move")) == 0


def test_set_as_commander_route(app, base):
    svc.add_card(_deck(), _alice(), "Other Boss")
    _db.session.commit()
    resp = _client(app, 1).post(f"/decks/1/cards/{_line('Other Boss').id}/set-commander", json={})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["commander"] == "Other Boss"


def test_set_as_commander_route_needs_the_owner(app, base):
    svc.add_card(_deck(), _alice(), "Other Boss")
    _db.session.commit()
    line_id = _line("Other Boss").id
    assert _client(app, 2).post(f"/decks/1/cards/{line_id}/set-commander", json={}).status_code == 403
    assert _deck().commander == "Leader"


def test_a_statistics_deck_without_a_decklist_can_be_archived(app, base):
    """Marx's Thromok, Mackenzie, Odric and Grist: archiving on the Settings page failed with a 500. The audit entry
    said 'Deck', which also writes a decklist event, and a statistics deck's id is no decklist id."""
    from app.models import StatsDeck
    _db.session.add(StatsDeck(id=900, name="Lonely", commander="Leader", player_id=1, active=True,
                              color_identity="G", version=0, patch=0, change=0))
    _db.session.commit()
    r = _client(app, 1).post("/decks/900/statistics/settings", data={"action": "archive"})
    assert r.status_code == 302
    _db.session.expire_all()
    assert _db.session.get(StatsDeck, 900).active is False
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent).where(DeckEvent.deck_id == 900)) == 0
    entry = _db.session.scalar(sa.select(AuditLog).where(AuditLog.action == "stats_deck_archive"))
    assert entry.entity_type == "StatsDeck" and entry.entity_id == "900"
    r = _client(app, 1).post("/decks/900/statistics/settings", data={"action": "reactivate"})
    assert r.status_code == 302 and _db.session.get(StatsDeck, 900).active is True
