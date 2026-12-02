"""The card search beside the deck's cards: the optional search syntax, the short list, the "View all" popup."""
from datetime import date

import pytest
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColor, CardColorIdentity, CardFace, CardLegality, Color, ColorComponent,
                        ColorIdentity, Deck, DeckBoard, DeckComponent, DeckEvent, OracleTag, Player,
                        PlayerCollectionCard, SearchPreset, User)
from app.services.card_search_service import clean_filters, expand_query, has_syntax, parse_query

MODELS = (AuditLog, SearchPreset, DeckEvent, DeckComponent, DeckBoard, Deck, PlayerCollectionCard, OracleTag,
          CardLegality, CardColorIdentity, CardColor, CardFace, Card, ColorComponent, Color, User, Player,
          ColorIdentity)


def _user(id, name, player_id):
    user = User(id=id, username=name, email=f"{name}@e.com", player_id=player_id, active=True, role="user")
    user.set_password("pw")
    return user


def _card(id, name, *, colors="G", cmc=1, type_line="Creature — Elf", price=1.0):
    _db.session.add(Card(id=id, oracle_id="o-" + id, name=name, set_code="aaa", set_name="Set", layout="normal",
                         rarity="common", type_line=type_line, cmc=cmc, price_eur=price, released_at=date(2020, 1, 1)))
    _db.session.flush()
    for c in colors:
        _db.session.add(CardColor(card_id=id, color=c))
        _db.session.add(CardColorIdentity(card_id=id, color=c))
    _db.session.add(CardLegality(card_id=id, format="commander", status="legal"))
    _db.session.add(CardFace(card_id=id, face_index=0, name=name, image_uri=f"https://img/{id}.jpg"))


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        _db.session.add_all([_user(1, "alice", 1), _user(2, "bob", 2), Player(id=1, name="Alice"),
                             Player(id=2, name="Bob"), ColorIdentity(name="G", amount=1),
                             Color(name="Green", abbreviation="G")])
        _db.session.flush()
        _db.session.add(ColorComponent(color_identity="G", color="Green"))
        for i in range(20):
            _card(f"elf{i:02d}", f"Elf Number {i:02d}", cmc=i % 5)
        _card("bolt", "Lightning Bolt", colors="R", type_line="Instant")
        _db.session.add_all([
            Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G"),
            Deck(id=2, name="Linked", commander="Leader", player_id=1, active=True, color_identity="G",
                 decklist="https://archidekt.com/decks/1")])
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _client(app, uid):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, uid))


# --- the search syntax ---------------------------------------------------------------------

def test_plain_words_are_the_name_and_keys_become_filters():
    f = clean_filters(parse_query('elf t:creature c:g mv<=3 o:"draw a card" r:m s:MH3 f:edh tag:ramp'))
    assert f["name"] == "elf" and f["type"] == "creature" and f["text"] == "draw a card"
    assert f["colors"] == ["G"] and f["colors_mode"] == "including"
    assert f["cmc_max"] == 3 and "cmc_min" not in f
    assert f["rarity"] == ["mythic"] and f["set"] == "mh3" and f["legal"] == "commander"
    assert f["oracle_tag"] == "ramp"


def test_colors_numbers_and_collection_keys():
    assert parse_query("c=ug")["colors_mode"] == "exactly"
    assert parse_query("id:golgari") == {"identity": ["B", "G"], "identity_mode": "at_most"}
    assert parse_query("mv>2 pow=4") == {"cmc_min": 3, "power_min": 4, "power_max": 4}
    assert parse_query("eur<2.5")["price_max"] == 2.5
    assert parse_query("is:owned -is:free") == {"owned": "require", "free": "exclude"}


def test_unknown_keys_and_names_with_colons_stay_in_the_name():
    assert parse_query("Circle of Protection: Red")["name"] == "Circle of Protection: Red"
    assert parse_query("foo:bar elf")["name"] == "foo:bar elf"
    assert not has_syntax("Circle of Protection: Red") and has_syntax("elf t:creature")


def test_expand_query_leaves_a_plain_name_alone():
    assert expand_query({"name": "Lightning Bolt", "type": "instant"}) == {"name": "Lightning Bolt", "type": "instant"}
    out = expand_query({"name": "t:elf", "type": "instant"})
    assert out["type"] == "elf" and "name" not in out


# --- the panel ------------------------------------------------------------------------------

def test_the_panel_uses_the_syntax_and_shows_the_line_as_typed(app, base):
    html = _client(app, 1).get("/decks/overview/1?s=1&name=t:instant").get_data(as_text=True)
    assert "Lightning Bolt" in html and "Elf Number 00" not in html
    assert 'value="t:instant"' in html


def test_the_panel_lists_the_first_results_and_offers_all(app, base):
    html = _client(app, 1).get("/decks/overview/1?s=1&name=elf").get_data(as_text=True)
    assert html.count('class="sp-row cs-result"') == 15
    assert 'id="sp-view-all"' in html and "View all 20 results" in html
    assert 'id="sp-all-modal"' in html and 'id="card-search-form"' in html


def test_the_tabs_show_how_many_filters_are_set(app, base):
    html = _client(app, 1).get("/decks/overview/1?s=1&cmc_min=1&cmc_max=3&tab=numbers").get_data(as_text=True)
    assert 'id="sp-tab-numbers" class="sp-tab-radio" checked' in html
    assert 'Numbers <span class="sp-badge">2</span>' in html


def test_view_all_needs_a_login(app, base):
    r = app.test_client().get("/decks/1/cards/search-all?name=elf")
    assert r.status_code in (301, 302) and "/login" in r.headers["Location"]


def test_view_all_is_for_the_owner(app, base):
    assert _client(app, 2).get("/decks/1/cards/search-all?name=elf").status_code == 403


def test_view_all_is_closed_for_a_linked_deck(app, base):
    assert _client(app, 1).get("/decks/2/cards/search-all?name=elf").status_code == 403


def test_view_all_shows_every_result_as_tiles_with_add_controls(app, base):
    html = _client(app, 1).get("/decks/1/cards/search-all?name=elf&page=1").get_data(as_text=True)
    assert html.count('class="sa-tile"') == 20 and "cs-result" not in html   # no search-page row styles
    assert 'name="board_id"' in html and 'class="sa-add cs-quick-add"' in html and 'data-sa-page="2"' in html
