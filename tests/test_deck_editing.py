"""Spec S6a: create, edit, delete, clone, detach, owner-only writes, privacy rule."""
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardFace, Color, ColorComponent, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckComponentCategory, DeckEvent, DeckTag, DeckVersionCard, DeckVersionHistory,
                        Game, Participant, Player, User)
from app.services.deck_edit_service import (DeckEditError, can_edit, can_view_cards,
                                            clone_deck, create_deck, delete_deck, detach_deck,
                                            update_details)
from app.services.stats_service import get_card_usage_counts
from tests.split_helpers import STATS_MODELS, link_stats_decks

MODELS = (AuditLog, DeckVersionCard, DeckVersionHistory, DeckEvent, DeckTag, DeckComponentCategory,
          DeckComponent, DeckBoard, Participant, Game, *STATS_MODELS, Deck, CardColorIdentity, CardFace, Card, User,
          Player, ColorComponent, Color, ColorIdentity)


def _user(id, name, player_id, role):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role=role)
    user.set_password("pw")
    return user


@pytest.fixture()
def base(app):
    """Alice (owner, role user), Bob (user), Max (maintainer), Ada (admin)."""
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([
            _user(1, "alice", 1, "user"), _user(2, "bob", 2, "user"),
            _user(3, "max", 3, "maintainer"), _user(4, "ada", 4, "admin"),
            Player(id=1, name="Alice"), Player(id=2, name="Bob"), Player(id=3, name="Max"),
            Player(id=4, name="Ada"), ColorIdentity(name="G", amount=1)])
        _db.session.add(Card(id="c1", oracle_id="o1", name="Elf Lord", type_line="Creature", layout="normal",
                             set_code="x", set_name="X", rarity="rare"))
        _db.session.flush()
        _db.session.add(Deck(id=1, name="Elves", commander="Elf Lord", player_id=1, active=True,
                             color_identity="G"))
        _db.session.commit()
        link_stats_decks(1)
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _u(id):
    return _db.session.get(User, id)


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_u(user_id))


def _add_game(deck_id=1):
    _db.session.add(Game(id=1, date=date(2026, 1, 1), winner_id=1, cedh=False))
    _db.session.add(Deck(id=2, name="Bobs", commander="Elf Lord", player_id=2, active=True,
                         color_identity="G"))
    _db.session.flush()
    link_stats_decks(2, commit=False)
    _db.session.add_all([Participant(game_id=1, player_id=1, deck_id=deck_id),
                         Participant(game_id=1, player_id=2, deck_id=2)])
    _db.session.commit()


def _card_line(deck_id=1, name="Forest", **kw):
    main = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id,
                                                          DeckBoard.kind == "main"))
    line = DeckComponent(deck_id=deck_id, name=name, count=kw.pop("count", 1), board_id=main.id,
                         in_deck=True, **kw)
    _db.session.add(line)
    _db.session.commit()
    return line


# --- create (Requirement 1) ---------------------------------------------------

def test_create_deck(app, base):
    deck = create_deck(_u(1), name="Fresh", commander="Elf Lord", color_identity="G", format="Brawl")
    _db.session.commit()
    assert (deck.player_id, deck.format, deck.status, deck.visibility) == (1, "Brawl", "building", "site")
    assert {b.kind for b in _db.session.scalars(sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id))} \
        == {"main", "commander", "companion", "side", "maybe"}
    assert _db.session.scalar(sa.select(DeckEvent.kind).where(DeckEvent.deck_id == deck.id)) == "create"


@pytest.mark.parametrize("kwargs", [
    {"name": "  "}, {"name": "Elves"}, {"commander": "Nobody"}, {"color_identity": "Nope"},
    {"format": "Cube"}, {"visibility": "link"}])
def test_create_deck_rejects_bad_input(app, base, kwargs):
    args = dict(name="Fresh", commander="Elf Lord", color_identity="G")
    args.update(kwargs)
    with pytest.raises(DeckEditError):
        create_deck(_u(1), **args)


def test_create_needs_a_linked_player(app, base):
    nobody = User(id=9, username="nobody", email="n@e.com", player_id=None, active=True, role="user")
    with pytest.raises(DeckEditError):
        create_deck(nobody, name="X", commander="Elf Lord", color_identity="G")


# --- edit (Requirement 2) -------------------------------------------------------

def test_update_details_records_an_event_with_the_values_for_undo(app, base):
    deck = _db.session.get(Deck, 1)
    changed = update_details(deck, _u(1), status="finished", format="Pauper", notes="secret plan")
    _db.session.commit()
    assert set(changed) == {"status", "format", "notes"}
    assert (deck.status, deck.format, deck.notes) == ("finished", "Pauper", "secret plan")
    event = _db.session.scalar(sa.select(DeckEvent).where(DeckEvent.kind == "details"))
    # The values are kept in full so an undo can restore them; the history is for owner and admins.
    assert event.data["notes"] == [None, "secret plan"]


def test_update_details_without_change_writes_no_event(app, base):
    update_details(_db.session.get(Deck, 1), _u(1), status="building")
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent)) == 0


@pytest.mark.parametrize("kwargs", [{"status": "dead"}, {"format": "Cube"}, {"name": ""},
                                    {"notes": "x" * 20001}])
def test_update_details_rejects_bad_values(app, base, kwargs):
    with pytest.raises(DeckEditError):
        update_details(_db.session.get(Deck, 1), _u(1), **kwargs)


@pytest.mark.parametrize("user_id", [2, 3, 4])
def test_only_the_owner_edits(app, base, user_id):
    deck = _db.session.get(Deck, 1)
    assert can_edit(deck, _u(1)) and not can_edit(deck, _u(user_id))   # not even maintainer or admin
    with pytest.raises(DeckEditError):
        update_details(deck, _u(user_id), status="retired")


def test_archive_and_reactivate_keep_status_in_step(app, base):
    from app.services.deck_service import archive_deck, dearchive_deck
    deck = _db.session.get(Deck, 1)
    archive_deck(deck)
    assert (deck.active, deck.status) == (False, "retired")
    dearchive_deck(deck)
    assert (deck.active, deck.status) == (True, "building")


def test_the_status_archived_archives_and_another_status_reactivates(app, base):
    deck = _db.session.get(Deck, 1)
    update_details(deck, _u(1), status="retired")
    assert (deck.active, deck.status) == (False, "retired")
    update_details(deck, _u(1), status="finished")
    assert (deck.active, deck.status) == (True, "finished")


def test_saving_details_with_the_same_status_leaves_the_archive_alone(app, base):
    deck = _db.session.get(Deck, 1)
    deck.active, deck.status = False, "building"              # archived before the two were tied together
    _db.session.flush()
    update_details(deck, _u(1), status="building", notes="x")
    assert deck.active is False


def test_undo_of_the_status_archived_reactivates(app, base):
    from app.services import deck_undo_service as undo_svc
    deck = _db.session.get(Deck, 1)
    update_details(deck, _u(1), status="retired")
    _db.session.commit()
    undo_svc.undo(_db.session.get(Deck, 1), _u(1))
    _db.session.commit()
    deck = _db.session.get(Deck, 1)
    assert deck.active is True and deck.status != "retired"


def test_the_status_is_labelled_archived():
    from app.decks.forms import DECK_STATUS_LABELS
    assert DECK_STATUS_LABELS['retired'] == 'Archived'


# --- delete (Requirement 3, Q4: very important) ----------------------------------

def test_a_list_whose_statistics_deck_has_games_can_be_deleted(app, base):
    """Decoupling plan 12.8: the list goes, its statistics deck and the games stay."""
    from app.models import StatsDeck
    _add_game()
    delete_deck(_db.session.get(Deck, 1), _u(1))
    _db.session.commit()
    assert _db.session.get(Deck, 1) is None
    stats = _db.session.get(StatsDeck, 1)
    assert stats is not None and stats.decklist_id is None and stats.active
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(Participant)) == 2


def test_the_delete_route_can_archive_the_statistics_deck(app, base):
    from app.models import StatsDeck
    _add_game()
    r = _client(app, 1).post("/decks/1/delete", data={"confirm_name": "Elves", "stats_action": "archive"})
    assert r.status_code == 302
    assert _db.session.get(Deck, 1) is None
    assert _db.session.get(StatsDeck, 1).active is False


def test_a_statistics_deck_with_games_is_never_deleted_with_its_list(app, base):
    from app.models import StatsDeck
    _add_game()
    delete_deck(_db.session.get(Deck, 1), _u(1), stats_action="delete")
    _db.session.commit()
    assert _db.session.get(StatsDeck, 1) is not None


def test_an_unplayed_statistics_deck_can_be_deleted_with_its_list(app, base):
    from app.models import StatsDeck
    delete_deck(_db.session.get(Deck, 1), _u(1), stats_action="delete")
    _db.session.commit()
    assert _db.session.get(StatsDeck, 1) is None


def test_deck_without_games_is_deleted(app, base):
    # The database cascade to the cards runs on PostgreSQL (checked there), not on the
    # SQLite test database, so only the deck itself is asserted here.
    delete_deck(_db.session.get(Deck, 1), _u(1))
    _db.session.commit()
    assert _db.session.get(Deck, 1) is None


# Flask-Login keeps the user on the app context's ``g``, so a test logs in as ONE user.
def test_delete_route_needs_the_name(app, base):
    assert _client(app, 1).post("/decks/1/delete", data={"confirm_name": "wrong"}).status_code == 302
    assert _db.session.get(Deck, 1) is not None


def test_delete_route_deletes_for_the_owner(app, base):
    assert _client(app, 1).post("/decks/1/delete", data={"confirm_name": "Elves"}).status_code == 302
    assert _db.session.get(Deck, 1) is None
    assert _db.session.query(AuditLog).filter_by(action="deck_delete").count() == 1

# --- clone (Requirement 4) --------------------------------------------------------

def test_clone_copies_cards_and_not_marks(app, base):
    line = _card_line(name="Forest", count=3, physical_status="in_deck", physical_finish="Foil")
    _db.session.add(DeckComponentCategory(deck_component_id=line.id, category="Land", position=0))
    _db.session.add(DeckTag(deck_id=1, tag="elves", source="import"))
    _db.session.commit()
    copy = clone_deck(_db.session.get(Deck, 1), _u(1))
    _db.session.commit()
    assert copy.id != 1 and copy.name == "Elves copy" and copy.version == 1
    new = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.deck_id == copy.id))
    assert (new.name, new.count, new.physical_status, new.physical_finish) == ("Forest", 3, "unset", "Foil")
    assert new.primary_category == "Land"
    assert _db.session.scalar(sa.select(DeckTag.source).where(DeckTag.deck_id == copy.id)) == "user"
    assert _db.session.scalar(sa.select(DeckComponent.physical_status).where(DeckComponent.id == line.id)) \
        == "in_deck"                                           # the original keeps its mark
    assert game_free(copy.id)


def game_free(deck_id):
    return _db.session.scalar(sa.select(sa.func.count()).select_from(Participant)
                              .where(Participant.deck_id == deck_id)) == 0


def test_clone_names_stay_unique(app, base):
    first = clone_deck(_db.session.get(Deck, 1), _u(1))
    second = clone_deck(_db.session.get(Deck, 1), _u(1))
    assert {first.name, second.name} == {"Elves copy", "Elves copy 2"}


def test_cannot_clone_a_foreign_deck(app, base):
    with pytest.raises(DeckEditError):
        clone_deck(_db.session.get(Deck, 1), _u(2))


# --- detach (Requirement 5) -------------------------------------------------------

def test_detach_keeps_cards_and_marks(app, base):
    deck = _db.session.get(Deck, 1)
    deck.decklist, deck.decksite, deck.archidekt_id = "https://archidekt.com/decks/5", "archidekt", "5"
    _card_line(physical_status="in_deck")
    detach_deck(deck, _u(1))
    _db.session.commit()
    assert (deck.decklist, deck.decksite, deck.archidekt_id) == (None, None, None)
    assert _db.session.scalar(sa.select(DeckComponent.physical_status)) == "in_deck"
    assert _db.session.scalar(sa.select(DeckEvent.kind).where(DeckEvent.kind == "detach")) == "detach"
    with pytest.raises(DeckEditError):
        detach_deck(deck, _u(1))                                 # already local


# --- privacy rule (Requirement 6) -------------------------------------------------

@pytest.mark.parametrize("visibility,user_id,allowed", [
    ("site", 2, True), ("private", 1, True), ("private", 2, False),
    ("private", 3, False),                                       # maintainer: no
    ("private", 4, True)])                                       # admin: yes
def test_can_view_cards(app, base, visibility, user_id, allowed):
    deck = _db.session.get(Deck, 1)
    deck.visibility = visibility
    assert can_view_cards(deck, _u(user_id)) is allowed


@pytest.mark.parametrize("path", ["/decks/overview/1", "/decks/1/entries", "/decks/1/versions",
                                  "/decks/1/card/c1/printings"])
@pytest.mark.parametrize("user_id,status", [(1, 200), (2, 403), (3, 403), (4, 200)])
def test_private_card_surfaces(app, base, path, user_id, status):
    _db.session.get(Deck, 1).visibility = "private"
    _db.session.commit()
    got = _client(app, user_id).get(path).status_code
    if status == 403:
        assert got == 403
    else:
        assert got != 403


def test_site_deck_surfaces_stay_open(app, base):
    assert _client(app, 2).get("/decks/1/entries").status_code == 200


def test_private_deck_page_shows_statistics_but_no_card_data(app, base):
    deck = _db.session.get(Deck, 1)
    deck.visibility, deck.decklist = "private", "https://example.org/secret-list"
    _db.session.add(DeckTag(deck_id=1, tag="secrettag"))
    _db.session.commit()
    body = _client(app, 2).get("/decks/1").get_data(as_text=True)
    assert "secret-list" not in body and "secrettag" not in body
    assert "The card list of this deck is private." in body


@pytest.mark.parametrize("user_id,badge", [(1, False), (4, True)])
def test_owner_and_admin_see_a_private_deck_page(app, base, user_id, badge):
    deck = _db.session.get(Deck, 1)
    deck.visibility = "private"
    _db.session.add(DeckTag(deck_id=1, tag="secrettag"))
    _db.session.commit()
    body = _client(app, user_id).get("/decks/1").get_data(as_text=True)
    assert "secrettag" in body
    assert ("only the owner and admins" in body.lower()) is badge


def test_card_usage_skips_private_decks_of_others(app, base):
    deck = _db.session.get(Deck, 1)
    deck.decksite, deck.archidekt_id, deck.visibility = "archidekt", "1", "private"
    _db.session.add(Card(id="c2", oracle_id="o2", name="Forest", type_line="Land", layout="normal",
                         set_code="x", set_name="X", rarity="common"))
    _db.session.flush()
    _card_line(card_id="c2")
    names = lambda user: {c["name"] for c in get_card_usage_counts(user)}
    assert "Forest" in names(_u(1)) and "Forest" in names(_u(4))
    assert "Forest" not in names(_u(2)) and "Forest" not in names(_u(3))


# --- cover image (B11): any printing of any card in the deck ----------------------

def _face(card_id, name, uri):
    _db.session.add(Card(id=card_id, oracle_id="o" + card_id, name=name, type_line="Land", layout="normal",
                         set_code="x", set_name="X", rarity="common"))
    _db.session.flush()
    _db.session.add(CardFace(card_id=card_id, face_index=0, name=name, image_uri=uri))
    _db.session.commit()


def test_cover_can_come_from_any_card_in_the_deck(app, base):
    _face("f1", "Forest", "https://img/forest.jpg")
    _card_line(name="Forest")
    r = _client(app, 1).post("/decks/1/image", data={"image_uri": "https://img/forest.jpg"})
    assert r.status_code == 302
    assert _db.session.get(Deck, 1).image_uri == "https://img/forest.jpg"
    assert _db.session.scalar(sa.select(DeckEvent.kind).where(DeckEvent.kind == "cover_image")) == "cover_image"


def test_cover_refuses_a_card_outside_the_deck_and_free_urls(app, base):
    _face("f2", "Island", "https://img/island.jpg")           # not in the deck
    client = _client(app, 1)
    client.post("/decks/1/image", data={"image_uri": "https://img/island.jpg"})
    client.post("/decks/1/image", data={"image_uri": "https://evil.example/x.jpg"})
    assert _db.session.get(Deck, 1).image_uri is None


def test_cover_picker_lists_deck_cards_and_rejects_others(app, base):
    _face("f1", "Forest", "https://img/forest.jpg")
    _card_line(name="Forest")
    client = _client(app, 1)
    assert "https://img/forest.jpg" in client.get("/decks/1/image?card=Forest").get_data(as_text=True)
    assert client.get("/decks/1/image?card=Island").status_code == 404


# --- owner-only writes and authentication (Requirement 7) ------------------------

@pytest.mark.parametrize("path", ["/decks/1/clone", "/decks/1/detach", "/decks/1/delete"])
@pytest.mark.parametrize("user_id", [2, 3, 4])
def test_write_routes_refuse_other_users(app, base, path, user_id):
    assert _client(app, user_id).post(path, data={"confirm_name": "Elves"}).status_code == 403
    assert _db.session.get(Deck, 1) is not None


@pytest.mark.parametrize("method,path", [("get", "/decks/new"), ("post", "/decks/new"),
                                         ("post", "/decks/1/clone"), ("post", "/decks/1/detach"),
                                         ("post", "/decks/1/delete")])
def test_new_routes_need_login(app, base, method, path):
    r = getattr(app.test_client(), method)(path)
    assert r.status_code in (301, 302, 401) and "login" in (r.headers.get("Location") or "login")


def _green_commander(card_id="c1"):
    """The colour identity of a new deck is computed from its commander: make that card green."""
    _db.session.add(Color(name="Green", abbreviation="G"))
    _db.session.flush()
    _db.session.add_all([ColorComponent(color_identity="G", color="Green"),
                         CardColorIdentity(card_id=card_id, color="G")])
    _db.session.commit()


def test_create_through_the_route(app, base):
    _green_commander()
    r = _client(app, 1).post("/decks/new", data={
        "name": "Via route", "commander": "Elf Lord", "color_identity": "G", "format": "Commander",
        "visibility": "private"})
    assert r.status_code == 302
    deck = _db.session.scalar(sa.select(Deck).where(Deck.name == "Via route"))
    assert deck.player_id == 1 and deck.visibility == "private"
    assert _db.session.query(AuditLog).filter_by(action="deck_create").count() == 1


def test_new_deck_in_a_folder_goes_into_that_folder(app, base):
    from app.models import DeckFolder
    _green_commander()
    mine, bobs = DeckFolder(player_id=1, name="Mine"), DeckFolder(player_id=2, name="Bobs")
    _db.session.add_all([mine, bobs])
    _db.session.commit()
    try:
        data = {"name": "In folder", "commander": "Elf Lord", "color_identity": "G", "format": "Commander",
                "visibility": "site"}
        assert _client(app, 1).post(f"/decks/new?folder_id={mine.id}", data=data).status_code == 302
        assert _db.session.scalar(sa.select(Deck.folder_id).where(Deck.name == "In folder")) == mine.id
        # Someone else's folder: the deck goes to the top level.
        data["name"] = "Not in folder"
        assert _client(app, 1).post(f"/decks/new?folder_id={bobs.id}", data=data).status_code == 302
        assert _db.session.scalar(sa.select(Deck.folder_id).where(Deck.name == "Not in folder")) is None
    finally:
        _db.session.rollback()
        _db.session.query(DeckFolder).delete()
        _db.session.commit()


def test_edit_form_applies_only_sent_fields(app, base):
    deck = _db.session.get(Deck, 1)
    deck.status, deck.visibility = "finished", "private"
    _db.session.commit()
    r = _client(app, 1).post("/decks/1/edit", data={"name": "Elves", "decklist": "", "submit": "y"})
    assert r.status_code == 302
    _db.session.expire_all()
    deck = _db.session.get(Deck, 1)
    assert (deck.status, deck.visibility) == ("finished", "private")   # a form without them changes nothing
    r = _client(app, 1).post("/decks/1/edit", data={"name": "Elves", "decklist": "", "status": "on_shelf",
                                                    "notes": "hi", "submit": "y"})
    _db.session.expire_all()
    assert _db.session.get(Deck, 1).status == "on_shelf"
