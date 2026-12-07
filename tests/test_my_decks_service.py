"""My Decks data (spec S4b, Requirements 13, 16, 17, 19.2) and list settings (13.4)."""
import datetime as dt
from contextlib import contextmanager
from decimal import Decimal

import pytest
from sqlalchemy import event

from app import db as _db
from app.models import (Card, CardFace, CardTokenLink, Color, ColorComponent, ColorIdentity, Deck,
                        DeckBoard, DeckComponent, DeckFolder, DeckTag, DeckViewSettings, Game, Participant,
                        Player, StatsDeck, User, TAG_SOURCE_USER)
from app.services import view_settings as vs
from app.services.my_decks_service import deck_prices, folder_summary, load_my_decks

MODELS = (DeckViewSettings, Participant, Game, DeckTag, DeckComponent, CardTokenLink, CardFace, Card,
          StatsDeck, DeckBoard, Deck, DeckFolder, ColorComponent, Color, ColorIdentity, User, Player)


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.add_all([
            Player(id=1, name="Alice"), Player(id=2, name="Bob"),
            Color(name="Green", abbreviation="G", img="/g.svg"), Color(name="White", abbreviation="W", img="/w.svg"),
            Color(name="Colorless", abbreviation="C", img="/c.svg"),
            ColorIdentity(name="Selesnya", amount=2), ColorIdentity(name="Mono-Green", amount=1),
        ])
        _db.session.flush()
        _db.session.add_all([
            ColorComponent(color_identity="Selesnya", color="Green"),
            ColorComponent(color_identity="Selesnya", color="White"),
            ColorComponent(color_identity="Mono-Green", color="Green"),
        ])
        user = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="admin")
        user.set_password("pw")
        _db.session.add(user)
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


STATS_FIELDS = ("elo_rating", "elo_rd", "elo_games")


def _deck(i, folder_id=None, active=True, identity="Mono-Green", player_id=1, **kw):
    """A decklist with its linked statistics deck (same id, as after migration 027); Elo goes to the latter."""
    stats_kw = {k: kw.pop(k) for k in STATS_FIELDS if k in kw}
    d = Deck(id=i, name=f"Deck {i:02d}", commander=f"Cmd {i}", player_id=player_id, active=active,
             color_identity=identity, folder_id=folder_id, **kw)
    _db.session.add(d)
    _db.session.flush()
    _db.session.add(StatsDeck(id=i, name=d.name, commander=d.commander, player_id=player_id, active=active,
                              color_identity=identity, decklist_id=i, **stats_kw))
    return d


def _card(cid, oracle=None, price=None, foil=None):
    c = Card(id=cid, oracle_id=oracle or "o-" + cid, name=cid, cmc=1, type_line="Creature", layout="normal",
             set_code="S", set_name="S", rarity="common", price_eur=price, price_eur_foil=foil)
    _db.session.add(c)
    return c


def _populate(n):
    folder = DeckFolder(id=1, player_id=1, name="F")
    _db.session.add(folder)
    _db.session.flush()
    _card("c", price=Decimal("2.00"))
    _db.session.add(Game(id=1, date=dt.date(2026, 1, 1)))
    _db.session.flush()
    for i in range(1, n + 1):
        _deck(i, folder_id=1 if i % 2 else None)
        _db.session.flush()
        _db.session.add_all([DeckTag(deck_id=i, tag=f"t{i}"), DeckTag(deck_id=i, tag="mine", source=TAG_SOURCE_USER),
                             DeckComponent(deck_id=i, card_id="c", name="c", count=2, in_deck=True)])
    _db.session.add(Participant(game_id=1, player_id=1, deck_id=1))
    _db.session.commit()


@contextmanager
def _count():
    counter = {"n": 0}

    def on_exec(*_a, **_k):
        counter["n"] += 1

    event.listen(_db.engine, "before_cursor_execute", on_exec)
    try:
        yield counter
    finally:
        event.remove(_db.engine, "before_cursor_execute", on_exec)


def _statements(n):
    _populate(n)
    _db.session.expire_all()
    with _count() as c:
        data = load_my_decks(1)
    assert len(data["decks"]) == n
    return c["n"]


def test_query_count_does_not_grow(app, base):
    small = _statements(3)
    for m in (Participant, Game, DeckTag, DeckComponent, StatsDeck, DeckBoard, Deck, DeckFolder, Card):
        _db.session.query(m).delete()
    _db.session.commit()
    assert _statements(12) == small


def test_deck_fields(app, base):
    _db.session.add_all([DeckFolder(id=1, player_id=1, name="Top"), DeckFolder(id=2, player_id=1, name="Sub", parent_id=1)])
    _db.session.flush()
    _deck(1, folder_id=2, identity="Selesnya", pinned=True, elo_rating=612.4, elo_games=7,
          decksite="archidekt", archidekt_id="9")
    _deck(2, elo_rating=500.0, elo_games=3)                 # not rated yet
    _deck(3, active=False)                                  # archived: not listed
    _deck(4, player_id=2)                                   # Bob's: not listed
    _card("a", price=Decimal("1.50"), foil=Decimal("4.00"))
    _card("b")                                              # no price
    _db.session.flush()
    _db.session.add_all([
        DeckComponent(deck_id=1, card_id="a", name="a", count=2, in_deck=True),                        # 3.00
        DeckComponent(deck_id=1, card_id="a", name="a", count=1, in_deck=True, physical_finish="Foil"),  # 4.00
        DeckComponent(deck_id=1, card_id="b", name="b", count=1, in_deck=True),                        # missing
        DeckComponent(deck_id=1, card_id="a", name="a", count=5, in_deck=False),                       # maybeboard
        DeckTag(deck_id=1, tag="Mine", source=TAG_SOURCE_USER), DeckTag(deck_id=1, tag="Imp"),
    ])
    _db.session.commit()

    data = load_my_decks(1)
    decks = {d["id"]: d for d in data["decks"]}
    assert set(decks) == {1, 2}
    d1 = decks[1]
    assert d1["folder_path"] == ["Top", "Sub"]
    assert d1["pinned"] is True and d1["linked"] is True
    assert d1["price"] == 7.0 and d1["price_missing"] == 1
    assert d1["elo"] == 612 and decks[2]["elo"] is None
    assert d1["color_imgs"] == ["/w.svg", "/g.svg"] and d1["color_count"] == 2   # WUBRG order
    assert d1["tags"] == [{"tag": "Imp", "user": False}, {"tag": "Mine", "user": True}]
    assert data["identities"] == ["Mono-Green", "Selesnya"]
    assert {f["id"]: f["deck_count"] for f in data["folders"]} == {1: 0, 2: 1}


def test_deck_prices_without_lines(app, base):
    assert deck_prices([]) == {}


def test_folder_summary_scopes_and_tokens(app, base):
    _db.session.add_all([DeckFolder(id=1, player_id=1, name="Top"), DeckFolder(id=2, player_id=1, name="Sub", parent_id=1)])
    _db.session.flush()
    _deck(1, folder_id=1)
    _deck(2, folder_id=2)
    _deck(3, folder_id=2, active=False)
    _deck(4)                                     # root
    _card("maker-a", oracle="MAKER", price=Decimal("1.00"))
    _card("maker-b", oracle="MAKER", price=Decimal("1.00"))   # other printing, same card
    tok = _card("tok", oracle="TOK")
    tok.layout = "token"
    tok.token_identity = "zombie"
    _db.session.flush()
    _db.session.add_all([
        CardFace(card_id="tok", face_index=0, name="Zombie", image_uri="https://img/tok.jpg"),
        CardTokenLink(source_card_id="maker-a", token_card_id="tok", token_name="Zombie", resolved_token_card_id="tok"),
        CardTokenLink(source_card_id="maker-b", token_card_id="tok", token_name="Zombie", resolved_token_card_id="tok"),
        DeckComponent(deck_id=1, card_id="maker-a", name="m", count=1, in_deck=True),
        DeckComponent(deck_id=2, card_id="maker-b", name="m", count=1, in_deck=True),
        DeckComponent(deck_id=3, card_id="maker-a", name="m", count=1, in_deck=True),
        DeckComponent(deck_id=4, card_id="maker-a", name="m", count=1, in_deck=True),
    ])
    _db.session.commit()

    top = folder_summary(1, 1)
    assert top["deck_count"] == 2 and top["price"] == 2.0
    assert [t["name"] for t in top["tokens"]] == ["tok"]
    assert top["tokens"][0]["decks"] == ["Deck 01", "Deck 02"]       # both printings count

    assert folder_summary(1, 1, include_sub=False)["deck_count"] == 1
    assert folder_summary(1, 1, include_archived=True)["deck_count"] == 3
    assert folder_summary(1, None)["deck_count"] == 3                 # root: all active decks
    assert folder_summary(1, None, include_sub=False)["deck_count"] == 1  # root only: unfiled decks


# --- list settings (Requirement 13.4) --------------------------------------

def test_list_settings_are_validated_and_kept_apart(app, base):
    saved = vs.save_list_settings(1, {"sort": "price", "dir": "desc", "all_folders": True, "junk": 1,
                                      "filter": {"name": " elf ", "pinned": True, "tag": 5}})
    assert saved == {"sort": "price", "dir": "desc", "all_folders": True, "filter": {"name": "elf", "pinned": True}}
    assert vs.load_list_settings(1) == saved
    # A default row holding only the list settings is not a deck-view default.
    assert vs.load_settings(1, 99)[1] == "builtin"
    # Saving the deck-view default keeps the list settings, and vice versa.
    vs.save_settings(1, None, {"mode": "table"})
    assert vs.load_list_settings(1) == saved
    vs.save_list_settings(1, {"sort": "games"})
    assert vs.load_settings(1, 99) == (vs.clean_settings({"mode": "table"}), "default")
    assert vs.load_list_settings(1)["sort"] == "games"


def test_list_settings_defaults(app, base):
    assert vs.load_list_settings(1) == vs.DEFAULT_LIST_SETTINGS
    assert vs.clean_list_settings({"sort": "bogus", "dir": "up"})["sort"] == "name"
