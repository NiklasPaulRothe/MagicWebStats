"""Spec S10a: the collection page on the server - filters, sort, paging, groups, value, views, sets."""
import time
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (Card, CardColor, CardFace, CardSet, CollectionView, ColorIdentity, Deck, DeckBoard,
                        DeckComponent, DeckEvent, Player, PlayerCollectionCard, User)
from app.services import collection_browse_service as svc
from app.services.collection_service import get_collection_statuses

MODELS = (CollectionView, DeckEvent, DeckComponent, DeckBoard, Deck, PlayerCollectionCard, CardColor, CardFace,
          Card, CardSet, User, Player, ColorIdentity)


def _card(id, name, oracle=None, *, set_code="aaa", set_name="Alpha", number="1", rarity="common",
          type_line="Creature — Elf", colors="G", price=None, foil=None, etched=None,
          released=date(2020, 1, 1), layout="normal"):
    card = Card(id=id, oracle_id=oracle or "o-" + id, name=name, type_line=type_line, layout=layout,
                set_code=set_code, set_name=set_name, collector_number=number, rarity=rarity,
                released_at=released, price_eur=price, price_eur_foil=foil, price_eur_etched=etched)
    card.faces = [CardFace(face_index=0, name=name, image_uri=f"https://img/{id}.jpg")]
    card.colors = [CardColor(color=c) for c in colors]
    _db.session.add(card)


def _entry(card_id, name, count=1, finish="Normal", condition="NM", language="EN", player_id=1, **kw):
    _db.session.add(PlayerCollectionCard(player_id=player_id, card_id=card_id, scryfall_id=card_id, finish=finish,
                                         condition=condition, language=language, name=name, count=count, **kw))


@pytest.fixture()
def base(app):
    app.config['ENABLE_COLLECTION_EXTRAS'] = True     # set completion is parked in the app; tested here
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        alice = User(id=1, username="alice", email="a@e.com", player_id=1, active=True, role="user")
        alice.set_password("pw")
        bob = User(id=2, username="bob", email="b@e.com", player_id=2, active=True, role="user")
        bob.set_password("pw")
        _db.session.add_all([alice, bob, Player(id=1, name="Alice"), Player(id=2, name="Bob"),
                             ColorIdentity(name="G", amount=1)])
        _card("elf", "Llanowar Elves", price=0.5, foil=2.0, etched=3.0, colors="G", number="10")
        _card("bolt", "Lightning Bolt", type_line="Instant", colors="R", rarity="uncommon", price=1.0, foil=4.0,
              set_code="bbb", set_name="Beta", number="5", released=date(2021, 1, 1))
        _card("ring", "The One Ring", type_line="Legendary Artifact", colors="", rarity="mythic", price=50,
              set_code="bbb", set_name="Beta", number="6", released=date(2021, 1, 1))
        _card("elf2", "Llanowar Elves", oracle="o-elf", price=0.2, foil=1.0, set_code="ccc", set_name="Gamma",
              number="20", released=date(2022, 1, 1))
        _card("tok", "Elf Warrior", type_line="Token Creature — Elf", layout="token", set_code="aaa", number="T1")
        _card("noprice", "Cheap Thing", price=None, set_code="ccc", set_name="Gamma", number="21",
              type_line="Sorcery", colors="U")
        _entry("elf", "Llanowar Elves", 4, set_code="aaa", set_name="Alpha")
        _entry("elf", "Llanowar Elves", 1, finish="Foil", set_code="aaa", set_name="Alpha")
        _entry("elf", "Llanowar Elves", 1, finish="Etched", language="DE", set_code="aaa", set_name="Alpha")
        _entry("elf2", "Llanowar Elves", 2, condition="LP", set_code="ccc", set_name="Gamma")
        _entry("bolt", "Lightning Bolt", 3, set_code="bbb", set_name="Beta")
        _entry("ring", "The One Ring", 1, set_code="bbb", set_name="Beta")
        _entry("noprice", "Cheap Thing", 2, set_code="ccc", set_name="Gamma")
        _db.session.add(Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G"))
        _db.session.add(CardSet(code="aaa", name="Alpha", released_at=date(2020, 1, 1), digital=False))
        _db.session.add(CardSet(code="bbb", name="Beta", released_at=date(2021, 1, 1), digital=False))
        _db.session.add(CardSet(code="ccc", name="Gamma", released_at=date(2022, 1, 1), digital=False))
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _go(filters=None, **options):
    f = svc.clean_filters(filters or {})
    o = svc.clean_options(options)
    return svc.browse(1, f, o)


def _names(filters=None, **options):
    return [r["name"] for r in _go(filters, **options)["rows"]]


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, user_id))


def _claim(card_id, count, finish="Normal", language="EN", active=True):
    deck = _db.session.get(Deck, 1)
    deck.active = active
    board = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == 1, DeckBoard.kind == "main"))
    _db.session.add(DeckComponent(deck_id=1, card_id=card_id, name="x", count=count, board_id=board.id,
                                  in_deck=True, physical_status="in_deck", physical_finish=finish,
                                  physical_language=language))
    _db.session.commit()


# --- cleaning ---------------------------------------------------------------------------------------------

def test_clean_filters_drops_junk_and_clean_options_defaults():
    clean = svc.clean_filters({"name": "  elf  ", "colors": ["g", "x"], "rarity": ["rare", "nope"],
                               "finish": ["foil", "chrome"], "language": ["de", "xx"], "count_min": "abc",
                               "price_max": "-3", "status": ["spare", "bad"], "unknown": "1"})
    assert clean == {"name": "elf", "colors": ["G"], "colors_mode": "including", "rarity": ["rare"],
                     "finish": ["Foil"], "language": ["DE"], "status": ["spare"]}
    options = svc.clean_options({"per": "7", "sort": "nope", "dir": "x", "page": "0"})
    assert options["per"] == 50 and options["sort"] == "name" and options["dir"] == "asc" and options["page"] == 1
    assert svc.clean_options({"per": "100"})["per"] == 100
    assert svc.clean_filters("junk") == {}


# --- filters ----------------------------------------------------------------------------------------------

def test_no_filter_lists_every_entry_with_totals(app, base):
    data = _go()
    assert data["entries"] == 7 and data["cards"] == 14
    assert [r["name"] for r in data["rows"]][:2] == ["Cheap Thing", "Lightning Bolt"]


def test_text_filters(app, base):
    assert set(_names({"name": "elves llan"})) == {"Llanowar Elves"}
    assert _names({"type": "instant"}) == ["Lightning Bolt"]
    assert set(_names({"set": "bbb"})) == {"Lightning Bolt", "The One Ring"}
    assert set(_names({"set": "gamma"})) == {"Llanowar Elves", "Cheap Thing"}


def test_attribute_filters(app, base):
    assert _names({"rarity": ["mythic"]}) == ["The One Ring"]
    assert _names({"colors": ["R"]}) == ["Lightning Bolt"]
    assert _names({"colors": ["C"]}) == ["The One Ring"]
    assert len(_go({"finish": ["Foil", "Etched"]})["rows"]) == 2
    assert [r["language"] for r in _go({"language": ["DE"]})["rows"]] == ["DE"]
    assert [r["condition"] for r in _go({"condition": ["LP"]})["rows"]] == ["LP"]
    assert {r["name"] for r in _go({"count_min": 3})["rows"]} == {"Llanowar Elves", "Lightning Bolt"}
    assert _names({"count_max": 1, "finish": ["Normal"]}) == ["The One Ring"]


def test_price_filter_follows_the_finish(app, base):
    assert {(r["name"], r["finish"]) for r in _go({"price_min": 3})["rows"]} == {
        ("The One Ring", "Normal"), ("Llanowar Elves", "Etched")}
    assert _names({"price_max": 0.3}) == ["Llanowar Elves"]


# --- price and value --------------------------------------------------------------------------------------

def test_every_copy_is_priced_by_its_finish_and_a_missing_price_stays_missing(app, base):
    rows = {(r["name"], r["finish"], r["set_code"]): r for r in _go()["rows"]}
    assert rows[("Llanowar Elves", "Normal", "aaa")]["price"] == 0.5
    assert rows[("Llanowar Elves", "Foil", "aaa")]["price"] == 2.0
    assert rows[("Llanowar Elves", "Etched", "aaa")]["price"] == 3.0
    assert rows[("Llanowar Elves", "Normal", "ccc")]["price"] == 0.2
    assert rows[("Cheap Thing", "Normal", "ccc")]["price"] is None
    assert rows[("Cheap Thing", "Normal", "ccc")]["line"] is None


def test_value_counts_each_finish_and_reports_entries_without_a_price(app, base):
    data = _go()
    expected = 4 * 0.5 + 2.0 + 3.0 + 2 * 0.2 + 3 * 1.0 + 50
    assert data["value"] == round(expected, 2) and data["unpriced"] == 1
    filtered = _go({"set": "bbb"})
    assert filtered["value"] == 53.0 and filtered["unpriced"] == 0
    assert svc.collection_totals(1)["value"] == round(expected, 2)


def test_an_etched_copy_without_an_etched_price_is_not_priced_as_foil(app, base):
    _db.session.get(Card, "elf").price_eur_etched = None
    _db.session.commit()
    row = next(r for r in _go()["rows"] if r["finish"] == "Etched")
    assert row["price"] is None


# --- sort and paging --------------------------------------------------------------------------------------

def test_two_sort_keys_and_missing_prices_last(app, base):
    rows = _go(sort="count", dir="desc", sort2="name", dir2="asc")["rows"]
    assert [(r["count"], r["name"]) for r in rows][:3] == [(4, "Llanowar Elves"), (3, "Lightning Bolt"),
                                                            (2, "Cheap Thing")]
    by_price = _go(sort="price", dir="desc")["rows"]
    assert by_price[0]["name"] == "The One Ring" and by_price[-1]["name"] == "Cheap Thing"
    by_price = _go(sort="price", dir="asc")["rows"]
    assert by_price[-1]["name"] == "Cheap Thing"


def test_pages_never_overlap_or_skip(app, base):
    for i in range(130):
        _card(f"c{i}", "Same Name", oracle="o-same", set_code="zzz", number=str(i))
        _entry(f"c{i}", "Same Name", 1, set_code="zzz")
    _db.session.commit()
    seen = []
    for page in (1, 2, 3):
        data = _go(sort="name", page=str(page), per="50")
        seen += [r["id"] for r in data["rows"]]
    assert data["pages"] == 3 and data["page"] == 3
    assert len(seen) == len(set(seen)) == 137


def test_an_out_of_range_page_shows_the_last_page(app, base):
    data = _go(page="99")
    assert data["page"] == 1 and len(data["rows"]) == 7


# --- status in SQL equals the Python rule -----------------------------------------------------------------------

def test_status_in_sql_matches_the_python_rule(app, base):
    _claim("bolt", 3)                        # all copies claimed
    _claim("elf", 2)                         # some claimed, spare left
    _claim("ring", 2)                        # claimed more than owned
    _claim("elf", 1, finish="Foil")          # exactly the one foil copy
    python = get_collection_statuses(1)
    rows = _go()["rows"]
    for row in rows:
        key = (row["card_id"], row["finish"].lower(), row["language"].lower())
        assert row["status"] == python[key], row["name"]
    assert {r["status"] for r in rows} == {"owned_spare_available", "owned_in_deck", "owned_no_copy_available"}


def test_inactive_decks_do_not_claim(app, base):
    _claim("bolt", 3, active=False)
    assert all(r["status"] == "owned_spare_available" for r in _go()["rows"])


def test_status_filter(app, base):
    _claim("bolt", 3)
    assert _names({"status": ["in_deck"]}) == ["Lightning Bolt"]
    assert "Lightning Bolt" not in _names({"status": ["spare"]})
    assert _names({"status": ["no_copy"]}) == []


# --- one row per card -------------------------------------------------------------------------------------------

def test_one_row_per_card_adds_up_the_printings(app, base):
    data = _go(group="1")
    rows = {r["name"]: r for r in data["rows"]}
    assert data["group"] and data["total_rows"] == 4
    elves = rows["Llanowar Elves"]
    assert elves["count"] == 8 and elves["printings"] == 4
    assert elves["value"] == round(4 * 0.5 + 2.0 + 3.0 + 2 * 0.2, 2)
    assert rows["Cheap Thing"]["value"] is None
    assert _go(group="1", sort="count", dir="desc")["rows"][0]["name"] == "Llanowar Elves"


# --- saved views ------------------------------------------------------------------------------------------------

def test_views_are_saved_replaced_defaulted_and_limited(app, base):
    alice, bob = _db.session.get(User, 1), _db.session.get(User, 2)
    view = svc.save_view(alice, " Rares ", {"rarity": ["mythic"]}, {"view": "table", "page": "5"}, make_default=True)
    _db.session.commit()
    assert view.name == "Rares" and view.settings["filters"] == {"rarity": ["mythic"]}
    assert view.settings["options"]["view"] == "table" and "page" not in view.settings["options"]
    assert svc.default_settings(alice)["filters"] == {"rarity": ["mythic"]}
    again = svc.save_view(alice, "rares", {"name": "x"}, {})
    assert again.id == view.id and again.settings["filters"] == {"name": "x"}
    other = svc.save_view(alice, "Other", {}, {})
    svc.set_default(alice, other.id)
    assert [v.name for v in svc.list_views(alice) if v.is_default] == ["Other"]
    svc.clear_default(alice)
    assert svc.default_settings(alice) is None
    with pytest.raises(svc.CollectionViewError):
        svc.get_view(bob, view.id)
    with pytest.raises(svc.CollectionViewError):
        svc.save_view(alice, "   ", {}, {})
    for i in range(svc.MAX_VIEWS):
        try:
            svc.save_view(alice, f"v{i}", {}, {})
        except svc.CollectionViewError:
            break
    with pytest.raises(svc.CollectionViewError):
        svc.save_view(alice, "one too many", {}, {})
    _db.session.rollback()


# --- set completion ---------------------------------------------------------------------------------------------

def test_set_completion_counts_distinct_cards_and_ignores_tokens(app, base):
    sets = {s["code"]: s for s in svc.set_completion(1)}
    assert set(sets) == {"aaa", "bbb", "ccc"}
    assert sets["aaa"]["owned"] == 1 and sets["aaa"]["total"] == 1          # the token is not counted
    assert sets["bbb"]["owned"] == 2 and sets["bbb"]["total"] == 2 and sets["bbb"]["percent"] == 100
    assert sets["ccc"]["total"] == 2 and sets["ccc"]["owned"] == 2
    assert svc.set_completion(2) == []


def test_digital_sets_are_left_out(app, base):
    _db.session.get(CardSet, "bbb").digital = True
    _db.session.commit()
    assert "bbb" not in {s["code"] for s in svc.set_completion(1)}


# --- routes ------------------------------------------------------------------------------------------------------

def test_collection_page_renders_in_every_view(app, base):
    client = _client(app, 1)
    for query in ("", "?view=table", "?group=1", "?view=table&rarity=mythic&sort=price&sort2=name&dir2=desc",
                  "?name=elves&per=100", "?status=in_deck"):
        r = client.get("/collection" + query)
        assert r.status_code == 200, query
    body = client.get("/collection?view=table").data.decode()
    assert 'id="collection-grid"' in body and "data-entry-id" in body and 'id="collection-filters"' in body


def test_default_view_is_applied_without_arguments(app, base):
    svc.save_view(_db.session.get(User, 1), "Mythics", {"rarity": ["mythic"]}, {}, make_default=True)
    _db.session.commit()
    client = _client(app, 1)
    body = client.get("/collection").data.decode()
    assert "The One Ring" in body and "Lightning Bolt" not in body
    assert "Lightning Bolt" in client.get("/collection?view=grid").data.decode()


def test_view_routes_work_for_the_owner_only(app, base):
    view = svc.save_view(_db.session.get(User, 1), "Mine", {"name": "bolt"}, {})
    _db.session.commit()
    client = _client(app, 1)
    r = client.post(f"/collection/views/{view.id}", data={"action": "apply"})
    assert r.status_code == 302 and "name=bolt" in r.headers["Location"]
    assert client.post("/collection/views", data={"view_name": "Saved", "rarity": "mythic"}).status_code == 302
    assert [v.name for v in svc.list_views(_db.session.get(User, 1))] == ["Mine", "Saved"]
    r = client.post(f"/collection/views/{view.id}", data={"action": "delete"})
    assert r.status_code == 302
    assert _db.session.get(CollectionView, view.id) is None


def test_another_users_view_cannot_be_used(app, base):
    view = svc.save_view(_db.session.get(User, 1), "Mine", {}, {})
    _db.session.commit()
    client = _client(app, 2)
    client.post(f"/collection/views/{view.id}", data={"action": "delete"})
    assert _db.session.get(CollectionView, view.id) is not None


def test_sets_page_renders(app, base):
    r = _client(app, 1).get("/collection/sets")
    assert r.status_code == 200 and b'id="set-completion"' in r.data


def test_every_new_route_needs_login(app, base):
    anonymous = app.test_client()
    for url in ("/collection", "/collection/sets"):
        assert anonymous.get(url).status_code == 302
    assert anonymous.post("/collection/views", data={"view_name": "x"}).status_code == 302
    assert anonymous.post("/collection/views/1", data={"action": "delete"}).status_code == 302


# --- size ---------------------------------------------------------------------------------------------------------

def test_a_page_of_25000_entries_is_fast(app, base):
    cards = []
    for i in range(250):
        cid = f"big{i}"
        cards.append(Card(id=cid, oracle_id="o-" + cid, name=f"Big card {i}", type_line="Creature", layout="normal",
                          set_code="big", set_name="Big", collector_number=str(i), rarity="common",
                          released_at=date(2020, 1, 1), price_eur=1, price_eur_foil=2, price_eur_etched=3))
    _db.session.add_all(cards)
    _db.session.flush()
    rows = []
    for i in range(250):
        for finish in ("Normal", "Foil", "Etched"):
            for condition in ("NM", "LP", "MP", "HP"):
                for language in ("EN", "DE", "FR", "IT", "SP", "PT", "JP", "KR", "RU", "CS", "CT"):
                    if len(rows) < 25000:
                        rows.append(dict(player_id=1, card_id=f"big{i}", scryfall_id=f"big{i}", finish=finish,
                                         condition=condition, language=language, name=f"Big card {i}", count=1,
                                         set_code="big", set_name="Big"))
    _db.session.execute(sa.insert(PlayerCollectionCard), rows)
    _db.session.commit()
    started = time.perf_counter()
    data = _go({"name": "big card 1"}, sort="price", dir="desc", sort2="name")
    plain = _go(page="3")
    grouped = _go(group="1")
    elapsed = time.perf_counter() - started
    assert data["entries"] > 1000 and plain["entries"] >= 25000 and grouped["total_rows"] >= 180
    assert elapsed < 6, elapsed
