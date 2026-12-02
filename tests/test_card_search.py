"""Spec S7: card search - filters, tri-state printing filters, views, collection, deck warnings, presets."""
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColor, CardColorIdentity, CardFace, CardLegality, Color, ColorComponent,
                        ColorIdentity, Deck, DeckBoard, DeckComponent, DeckEvent, OracleTag, Player,
                        PlayerCollectionCard, SearchPreset, User)
from app.services import card_search_service as cs
from app.services import search_preset_service as presets
from app.services.deck_edit_service import DeckEditError

MODELS = (AuditLog, SearchPreset, DeckEvent, DeckComponent, DeckBoard, Deck, PlayerCollectionCard, OracleTag,
          CardLegality, CardColorIdentity, CardColor, CardFace, Card, ColorComponent, Color, User, Player,
          ColorIdentity)


def _user(id, name, player_id, role="user"):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role=role)
    user.set_password("pw")
    return user


def _card(id, name, oracle, *, colors="", identity=None, released=date(2020, 1, 1), legal=("commander",), **kw):
    kw.setdefault("type_line", "Creature — Elf")
    kw.setdefault("layout", "normal")
    kw.setdefault("rarity", "common")
    _db.session.add(Card(id=id, oracle_id=oracle, name=name, set_code=kw.pop("set_code", "aaa"), set_name="Set",
                         released_at=released, **kw))
    _db.session.flush()
    for c in colors:
        _db.session.add(CardColor(card_id=id, color=c))
    for c in (colors if identity is None else identity):
        _db.session.add(CardColorIdentity(card_id=id, color=c))
    for fmt in legal:
        _db.session.add(CardLegality(card_id=id, format=fmt, status="legal"))
    _db.session.add(CardFace(card_id=id, face_index=0, name=name, image_uri=f"https://img/{id}.jpg"))


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([_user(1, "alice", 1), _user(2, "bob", 2), _user(3, "noplayer", None),
                             Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="G", amount=1), Color(name="Green", abbreviation="G")])
        _db.session.flush()
        _db.session.add(ColorComponent(color_identity="G", color="Green"))
        # Llanowar Elves: two printings, the old one is the first print.
        _card("le1", "Llanowar Elves", "o-le", colors="G", released=date(1993, 8, 5), first_print=True,
              cmc=1, power="1", toughness="1", oracle_text="{T}: Add {G}.", price_eur=0.5, frame="1993")
        _card("le2", "Llanowar Elves", "o-le", colors="G", released=date(2019, 1, 1), first_print=False,
              cmc=1, power="1", toughness="1", oracle_text="{T}: Add {G}.", price_eur=0.2, frame="2015",
              reprint=True, has_foil=True)
        _card("bolt", "Lightning Bolt", "o-bolt", colors="R", cmc=1, type_line="Instant", first_print=True,
              oracle_text="Lightning Bolt deals 3 damage to any target.", price_eur=1.0, rarity="uncommon")
        _card("ring", "The One Ring", "o-ring", colors="", cmc=4, type_line="Legendary Artifact",
              first_print=True, is_universes_beyond=True, price_eur=50, rarity="mythic", legal=("commander", "modern"))
        _card("promo", "Sol Ring", "o-sol", colors="", cmc=1, type_line="Artifact", first_print=True, promo=True,
              legal=())
        _card("tok", "Elf Warrior", "o-tok", colors="G", layout="token", type_line="Token Creature — Elf")
        _db.session.add(OracleTag(oracle_id="o-le", tag="ramp"))
        _db.session.flush()
        _db.session.add(Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True,
                             color_identity="G", format="Commander"))
        _db.session.add(PlayerCollectionCard(player_id=1, card_id="le2", scryfall_id="le2", name="Llanowar Elves",
                                             count=2, finish="Normal", language="EN", condition="NM"))
        _db.session.commit()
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


def _names(filters, view="cards", sort="name", dir="asc", **kw):
    result = cs.search(cs.clean_filters(filters), cs.clean_options({"view": view, "sort": sort, "dir": dir}), **kw)
    return [r["name"] for r in result["results"]]


# --- cleaning ------------------------------------------------------------------------------------

def test_clean_filters_drops_junk():
    clean = cs.clean_filters({"name": "  elf  ", "colors": ["g", "x"], "cmc_min": "abc", "cmc_max": "3",
                              "rarity": ["rare", "nope"], "ub": "maybe", "promo": "exclude",
                              "frame": "1993", "frame_state": "require", "legal": "nonsense", "price_min": "-1"})
    assert clean == {"name": "elf", "colors": ["G"], "colors_mode": "including", "cmc_max": 3,
                     "rarity": ["rare"], "promo": "exclude", "frame": "1993", "frame_state": "require"}
    assert cs.clean_options({"view": "x", "sort": "popularity", "page": "0"}) == \
        {"view": "cards", "sort": "name", "dir": "asc", "page": 1}


# --- filters (F1) ----------------------------------------------------------------------------------

def test_no_filters_lists_every_card_once_but_no_tokens(app, base):
    assert _names({}) == ["Lightning Bolt", "Llanowar Elves", "Sol Ring", "The One Ring"]


def test_text_type_and_oracle_tag(app, base):
    assert _names({"name": "elves llan"}) == ["Llanowar Elves"]
    assert _names({"type": "legendary artifact"}) == ["The One Ring"]
    assert _names({"text": "damage target"}) == ["Lightning Bolt"]
    assert _names({"oracle_tag": "Ramp"}) == ["Llanowar Elves"]


def test_colors_and_modes(app, base):
    assert _names({"colors": ["G"]}) == ["Llanowar Elves"]
    assert _names({"colors": ["C"]}) == ["Sol Ring", "The One Ring"]
    assert _names({"colors": ["G", "R"], "colors_mode": "at_most"}) == \
        ["Lightning Bolt", "Llanowar Elves", "Sol Ring", "The One Ring"]
    assert _names({"colors": ["G", "R"], "colors_mode": "exactly"}) == []
    assert _names({"identity": ["G"], "identity_mode": "exactly"}) == ["Llanowar Elves"]


def test_numbers_price_rarity_legality(app, base):
    assert _names({"cmc_min": "4"}) == ["The One Ring"]
    assert _names({"power_min": "1", "power_max": "1"}) == ["Llanowar Elves"]
    assert _names({"price_min": "10"}) == ["The One Ring"]
    assert _names({"rarity": ["uncommon", "mythic"]}) == ["Lightning Bolt", "The One Ring"]
    assert _names({"legal": "modern"}) == ["The One Ring"]


# --- printing filters (F2) -------------------------------------------------------------------------

def test_tri_state_printing_filters(app, base):
    assert _names({"ub": "require"}) == ["The One Ring"]
    assert "The One Ring" not in _names({"ub": "exclude"})
    assert _names({"promo": "exclude"}) == ["Lightning Bolt", "Llanowar Elves", "The One Ring"]
    assert _names({"first_print": "require"}, view="prints") == \
        ["Lightning Bolt", "Llanowar Elves", "Sol Ring", "The One Ring"]
    prints = cs.search(cs.clean_filters({"first_print": "require", "name": "llanowar"}),
                       cs.clean_options({"view": "prints"}))["results"]
    assert [r["card_id"] for r in prints] == ["le1"]
    assert [r["card_id"] for r in cs.search(cs.clean_filters({"frame": "1993", "frame_state": "exclude",
                                                              "name": "llanowar"}),
                                            cs.clean_options({"view": "prints"}))["results"]] == ["le2"]
    assert _names({"finish": "foil", "finish_state": "require"}) == ["Llanowar Elves"]


# --- views and sorting (F3, F4) ------------------------------------------------------------------------

def test_prints_view_lists_owned_printings_first(app, base):
    result = cs.search({"name": "llanowar"}, cs.clean_options({"view": "prints", "sort": "released"}), player_id=1)
    assert [r["card_id"] for r in result["results"]] == ["le2", "le1"]          # owned first
    assert result["results"][0]["owned"] == 2 and result["results"][0]["free"] == 2


def test_cards_view_shows_an_owned_printing(app, base):
    one = cs.search({"name": "llanowar"}, cs.clean_options({}), player_id=1)["results"][0]
    assert one["card_id"] == "le2"
    other = cs.search({"name": "llanowar"}, cs.clean_options({}), player_id=2)["results"][0]
    assert other["card_id"] == "le2"                                               # newest non-promo


def test_sorting(app, base):
    assert _names({}, sort="price", dir="desc")[0] == "The One Ring"
    assert _names({}, sort="cmc", dir="desc")[0] == "The One Ring"
    assert _names({}, sort="released", dir="asc")[0] == "Llanowar Elves"


def test_paging(app, base, monkeypatch):
    monkeypatch.setattr(cs, "PAGE_SIZE", 3)
    first = cs.search({}, cs.clean_options({"page": "1"}))
    second = cs.search({}, cs.clean_options({"page": "2"}))
    assert (first["total"], first["pages"], len(first["results"]), len(second["results"])) == (4, 2, 3, 1)


# --- collection (F5) and decks (F6, F10) ------------------------------------------------------------------

def test_collection_filters(app, base):
    assert _names({"owned": "require"}, player_id=1) == ["Llanowar Elves"]
    assert "Llanowar Elves" not in _names({"owned": "exclude"}, player_id=1)
    line = DeckComponent(deck_id=1, name="Llanowar Elves", count=2, card_id="le2",
                         board_id=_db.session.scalar(sa.select(DeckBoard.id).where(DeckBoard.deck_id == 1,
                                                                                    DeckBoard.kind == "main")),
                         physical_status="in_deck")
    _db.session.add(line)
    _db.session.commit()
    assert _names({"free": "require"}, player_id=1) == []                       # both copies are in the deck
    result = cs.search({"name": "llanowar"}, cs.clean_options({}), player_id=1)["results"][0]
    assert result["decks"] == [{"id": 1, "name": "Elves"}]


def test_deck_filters_are_off_by_default_and_mark_illegal_cards(app, base):
    deck = _db.session.get(Deck, 1)
    rows = {r["name"]: r for r in cs.search({}, cs.clean_options({}), deck=deck)["results"]}
    assert set(rows) == {"Lightning Bolt", "Llanowar Elves", "Sol Ring", "The One Ring"}   # nothing hidden
    assert rows["Lightning Bolt"]["outside_identity"] and not rows["Llanowar Elves"]["outside_identity"]
    assert rows["Sol Ring"]["not_legal"] and not rows["The One Ring"]["not_legal"]
    assert _names({"deck_identity": "require"}, deck=deck) == ["Llanowar Elves", "Sol Ring", "The One Ring"]
    assert _names({"deck_legal": "exclude"}, deck=deck) == ["Sol Ring"]


def test_in_your_decks_lists_active_decks_only(app, base):
    from app.models import DeckBoard, DeckComponent
    _db.session.add(Deck(id=2, name="Old elves", commander="Leader", player_id=1, active=False,
                         color_identity="G", format="Commander"))
    _db.session.flush()
    for deck_id in (1, 2):
        board = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id,
                                                               DeckBoard.kind == "main"))
        _db.session.add(DeckComponent(deck_id=deck_id, card_id="le1", name="Llanowar Elves", count=1,
                                      board_id=board.id, in_deck=True))
    _db.session.commit()
    found = cs._decks_with(1, ["o-le"])["o-le"]
    assert [d["name"] for d in found] == ["Elves"]


# --- presets (F7) ---------------------------------------------------------------------------------------------

def test_presets_scope_and_defaults(app, base):
    deck = _db.session.get(Deck, 1)
    assert presets.default_filters(_u(1), deck) == {}                           # a new user: no filters
    mine = presets.save_preset(_u(1), "No UB", {"ub": "exclude"}, make_default=True)
    assert presets.default_filters(_u(1), deck) == {"ub": "exclude"}
    presets.save_preset(_u(1), "Elves", {"colors": ["G"]}, deck=deck, make_default=True)
    assert presets.default_filters(_u(1), deck) == {"colors": ["G"], "colors_mode": "including"}   # deck wins
    assert presets.default_filters(_u(1)) == {"ub": "exclude"}
    presets.save_preset(_u(1), "no ub", {"promo": "exclude"})                    # same name: overwritten
    assert _db.session.get(SearchPreset, mine.id).filters == {"promo": "exclude"}
    presets.set_default(_u(1), mine.id, on=False)
    assert presets.default_filters(_u(1)) == {}
    with pytest.raises(DeckEditError):
        presets.get_preset(_u(2), mine.id)
    with pytest.raises(DeckEditError):
        presets.save_preset(_u(2), "Not mine", {}, deck=deck)


# --- routes ------------------------------------------------------------------------------------------------------

def test_the_standalone_search_page_is_gone(app, base):
    # Removed (owner decision); the search lives in the deck pages. The functionality stays.
    assert _client(app, 1).get("/cards/search?s=1&name=bolt").status_code == 404


def test_the_search_in_a_deck_page(app, base):
    body = _client(app, 1).get("/decks/1/cards/edit?s=1&name=bolt").get_data(as_text=True)
    assert "Lightning Bolt" in body and "Llanowar Elves" not in body


# Flask-Login keeps the user on the app context's ``g``, so a test logs in as ONE user.
def test_search_in_another_users_deck_is_refused(app, base):
    assert _client(app, 2).get("/decks/1/cards/edit?s=1&name=bolt").status_code == 403


def test_search_without_a_player(app, base):
    result = cs.search(cs.clean_filters({"name": "elves"}), cs.clean_options({}), player_id=None)
    assert [r["name"] for r in result["results"]] == ["Llanowar Elves"]
    assert result["results"][0]["owned"] == 0


def test_search_routes_need_login(app, base):
    r = app.test_client().post("/cards/search/presets", data={"preset_name": "x"})
    assert r.status_code in (301, 302, 401)


def test_preset_routes(app, base):
    client = _client(app, 1)
    back = "/decks/1/cards/edit"
    r = client.post("/cards/search/presets", data={"preset_name": "Mine", "ub": "exclude", "back": back})
    assert r.headers["Location"].endswith(back)
    preset = _db.session.scalar(sa.select(SearchPreset))
    assert preset.filters == {"ub": "exclude"} and preset.deck_id is None
    assert "The One Ring" not in client.get(f"/decks/1/cards/edit?preset={preset.id}").get_data(as_text=True)
    client.post(f"/cards/search/presets/{preset.id}/default", data={"on": "1"})
    assert _db.session.get(SearchPreset, preset.id).is_default is True
    client.post(f"/cards/search/presets/{preset.id}/delete", data={})
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(SearchPreset)) == 0


def test_another_users_preset_cannot_be_deleted(app, base):
    preset = presets.save_preset(_u(1), "Mine", {"ub": "exclude"})
    _db.session.commit()
    _client(app, 2).post(f"/cards/search/presets/{preset.id}/delete", data={})
    assert _db.session.get(SearchPreset, preset.id) is not None


def test_panel_on_the_card_edit_page_adds_the_chosen_printing(app, base):
    client = _client(app, 1)
    page = client.get("/decks/1/cards/edit?s=1&name=llanowar&view=prints").get_data(as_text=True)
    assert "search-results" in page and "le1" in page
    side = _db.session.scalar(sa.select(DeckBoard.id).where(DeckBoard.deck_id == 1, DeckBoard.kind == "side"))
    back = "/decks/1/cards/edit?s=1&name=llanowar&view=prints"
    r = client.post("/decks/1/cards", data={"name": "Llanowar Elves", "card_id": "le1", "quantity": "2",
                                            "board_id": str(side), "back": back})
    assert r.status_code == 302 and r.headers["Location"].endswith(back)
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.deck_id == 1))
    assert (line.card_id, line.count, line.board_id) == ("le1", 2, side)
    page = client.get(back).get_data(as_text=True)
    assert f'<option value="{side}" selected>' in page                                # board remembered


def test_panel_on_a_linked_deck_has_no_add_buttons(app, base):
    deck = _db.session.get(Deck, 1)
    deck.decklist = "https://archidekt.com/decks/1"
    _db.session.commit()
    page = _client(app, 1).get("/decks/1/cards/edit?s=1&name=llanowar").get_data(as_text=True)
    assert "search-results" in page and 'class="cs-add"' not in page


def test_the_menu_has_no_card_search(app, base):
    html = _client(app, 1).get("/decks/1/cards/edit").get_data(as_text=True)
    menu = html[html.index('id="sidebar"'):html.index('class="sidebar__account"')]
    assert 'href="/cards/search"' not in html and "Card search" not in menu
