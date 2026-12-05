"""Spec S10b: edit entries, locations, tags, bulk edit, import formats with a preview, export, extras."""
import io
from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColor, CardFace, CollectionEntryTag, CollectionTag, CollectionView,
                        ColorIdentity, Deck, DeckBoard, DeckComponent, DeckEvent, Player, PlayerCollectionCard as E,
                        User)
from app.services import collection_browse_service as browse
from app.services import collection_edit_service as svc
from app.services import collection_export_service as export
from app.services import collection_import_service as imp

MODELS = (AuditLog, CollectionEntryTag, CollectionTag, CollectionView, DeckEvent, DeckComponent, DeckBoard, Deck, E,
          CardColor, CardFace, Card, User, Player, ColorIdentity)


def _card(id, name, oracle=None, *, set_code="aaa", set_name="Alpha", number="1", price=1.0, foil=2.0, etched=3.0,
          rarity="common"):
    card = Card(id=id, oracle_id=oracle or "o-" + id, name=name, type_line="Creature — Elf", layout="normal",
                set_code=set_code, set_name=set_name, collector_number=number, rarity=rarity,
                released_at=date(2020, 1, 1), price_eur=price, price_eur_foil=foil, price_eur_etched=etched)
    card.faces = [CardFace(face_index=0, name=name, image_uri=f"https://img/{id}.jpg")]
    _db.session.add(card)


def _entry(card_id, name, count=1, finish="Normal", condition="NM", language="EN", location="", price=None,
           notes=None, player_id=1):
    entry = E(player_id=player_id, card_id=card_id, scryfall_id=card_id, finish=finish, condition=condition,
              language=language, name=name, count=count, location=location, purchase_price=price, notes=notes)
    _db.session.add(entry)
    _db.session.flush()
    return entry


@pytest.fixture()
def base(app):
    app.config['ENABLE_COLLECTION_EXTRAS'] = True     # locations and extras are parked in the app; tested here
    app.config['ENABLE_ACQUIRE'] = True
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
        _card("elf", "Llanowar Elves", oracle="o-elf", number="10")
        _card("elf2", "Llanowar Elves", oracle="o-elf", set_code="ccc", set_name="Gamma", number="20", price=0.2)
        _card("bolt", "Lightning Bolt", set_code="bbb", set_name="Beta", number="5", price=2.0)
        _card("ring", "The One Ring", set_code="bbb", set_name="Beta", number="6", price=50)
        _card("twin1", "Twin", set_code="ddd", set_name="Delta", number="7")
        _card("twin2", "Twin", set_code="ddd", set_name="Delta", number="8")
        _card("solo", "Only One", set_code="eee", set_name="Epsilon", number="1")
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _all():
    return sorted((e.scryfall_id, e.finish, e.condition, e.language, e.location, e.count)
                  for e in _db.session.scalars(sa.select(E).where(E.player_id == 1)))


def _client(app, user_id):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, user_id))


def _claim(card_id, count, finish="Normal", language="EN"):
    _db.session.add(Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True, color_identity="G"))
    _db.session.flush()
    board = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == 1, DeckBoard.kind == "main"))
    _db.session.add(DeckComponent(deck_id=1, card_id=card_id, name="x", count=count, board_id=board.id,
                                  in_deck=True, physical_status="in_deck", physical_finish=finish,
                                  physical_language=language))
    _db.session.commit()


def _form(entry, **values):
    base_values = dict(move=str(entry.count), finish=entry.finish, condition=entry.condition,
                       language=entry.language, card_id=entry.card_id, location=entry.location or "",
                       notes=entry.notes or "", purchase_price=str(entry.purchase_price or ""), tags="")
    base_values.update(values)
    return base_values


# --- editing one entry --------------------------------------------------------------------------------

def test_edit_changes_every_field(app, base):
    entry = _entry("elf", "Llanowar Elves", 3)
    result = svc.edit_entry(1, entry.id, _form(entry, finish="foil", condition="LP", language="de", location=" Binder 1 ",
                                                notes="signed by nobody", purchase_price="1,5", tags="deck, Trade"))
    _db.session.commit()
    e = _db.session.get(E, entry.id)
    assert (e.finish, e.condition, e.language, e.location, e.notes, e.count) == (
        "Foil", "LP", "DE", "Binder 1", "signed by nobody", 3)
    assert e.purchase_price == Decimal("1.50")
    assert svc.tag_names_by_entry([e.id])[e.id] == ["deck", "Trade"]
    assert not result.merged and not result.split


def test_edit_validates_input(app, base):
    entry = _entry("elf", "Llanowar Elves", 3)
    for bad in (dict(finish="chrome"), dict(condition="zz"), dict(language="xx"), dict(purchase_price="abc"),
                dict(purchase_price="-1"), dict(notes="x" * 501), dict(move="0"), dict(move="9"), dict(move="x"),
                dict(tags=",".join(f"t{i}" for i in range(21))), dict(tags="x" * 41)):
        with pytest.raises(svc.CollectionEditError):
            svc.edit_entry(1, entry.id, _form(entry, **bad))
    _db.session.rollback()


def test_printing_can_change_only_to_the_same_card(app, base):
    entry = _entry("elf", "Llanowar Elves", 2)
    svc.edit_entry(1, entry.id, _form(entry, card_id="elf2"))
    e = _db.session.get(E, entry.id)
    assert (e.card_id, e.scryfall_id, e.set_code, e.collector_number) == ("elf2", "elf2", "ccc", "20")
    with pytest.raises(svc.CollectionEditError):
        svc.edit_entry(1, entry.id, _form(e, card_id="bolt"))
    _db.session.rollback()


def test_moving_some_copies_makes_a_second_entry(app, base):
    entry = _entry("elf", "Llanowar Elves", 4, price=Decimal("1.00"))
    result = svc.edit_entry(1, entry.id, _form(entry, move="2", location="Red box", tags="trade"))
    _db.session.commit()
    assert result.split and not result.merged
    assert _all() == [("elf", "Normal", "NM", "EN", "", 2), ("elf", "Normal", "NM", "EN", "Red box", 2)]
    moved = result.entry
    assert svc.tag_names_by_entry([moved.id])[moved.id] == ["trade"]
    with pytest.raises(svc.CollectionEditError):          # moving some copies without changing anything
        svc.edit_entry(1, entry.id, _form(_db.session.get(E, entry.id), move="1"))
    _db.session.rollback()


def test_an_edit_that_makes_two_entries_equal_merges_them(app, base):
    a = _entry("elf", "Llanowar Elves", 2, price=Decimal("1.00"), notes="keep me")
    b = _entry("elf", "Llanowar Elves", 2, condition="LP", price=Decimal("3.00"))
    svc.set_entry_tags(1, a, ["old"])
    result = svc.edit_entry(1, b.id, _form(b, condition="NM", tags="new"))
    _db.session.commit()
    assert result.merged and result.entry.id == a.id
    assert _all() == [("elf", "Normal", "NM", "EN", "", 4)]
    merged = _db.session.get(E, a.id)
    assert merged.purchase_price == Decimal("2.00") and merged.notes == "keep me"
    assert svc.tag_names_by_entry([a.id])[a.id] == ["new", "old"]


def test_partial_move_into_an_existing_entry_adds_to_it(app, base):
    a = _entry("elf", "Llanowar Elves", 1, location="Binder")
    b = _entry("elf", "Llanowar Elves", 3)
    result = svc.edit_entry(1, b.id, _form(b, move="2", location="Binder"))
    _db.session.commit()
    assert result.merged and result.split
    assert _all() == [("elf", "Normal", "NM", "EN", "", 1), ("elf", "Normal", "NM", "EN", "Binder", 3)]


def test_merge_price_ignores_an_unknown_price(app, base):
    assert svc.merge_price(2, None, 2, Decimal("4")) == Decimal("4")
    assert svc.merge_price(2, Decimal("2"), 2, None) == Decimal("2")
    assert svc.merge_price(1, Decimal("1"), 3, Decimal("2")) == Decimal("1.75")
    assert svc.merge_price(1, None, 1, None) is None


def test_the_same_card_can_sit_in_two_places(app, base):
    _entry("elf", "Llanowar Elves", 1, location="A")
    _entry("elf", "Llanowar Elves", 1, location="B")
    _db.session.commit()
    assert len(_all()) == 2


def test_editing_claimed_copies_warns_and_goes_ahead(app, base):
    entry = _entry("elf", "Llanowar Elves", 3)
    _claim("elf", 2)
    assert svc.edit_entry(1, entry.id, _form(entry, location="Box")).affected_decks == []   # 3 owned, 2 claimed
    result = svc.edit_entry(1, entry.id, _form(_db.session.get(E, entry.id), move="2", finish="Foil"))
    assert [d["name"] for d in result.affected_decks] == ["Elves"]                        # 1 left, 2 claimed
    assert sorted(e[1] for e in _all()) == ["Foil", "Normal"]


def test_nobody_edits_another_players_entry(app, base):
    entry = _entry("elf", "Llanowar Elves", 2, player_id=2)
    with pytest.raises(svc.EntryForbidden):
        svc.edit_entry(1, entry.id, _form(entry))
    with pytest.raises(svc.EntryNotFound):
        svc.get_entry(1, 99999)
    _db.session.rollback()


# --- locations ------------------------------------------------------------------------------------------------

def test_locations_are_listed_renamed_and_merged(app, base):
    _entry("elf", "Llanowar Elves", 2, location="Binder 1")
    _entry("bolt", "Lightning Bolt", 3, location="Binder 1")
    _entry("elf", "Llanowar Elves", 1, location="Binder 2")
    _entry("ring", "The One Ring", 1)
    _db.session.commit()
    listed = {l["name"]: l for l in svc.list_locations(1)}
    assert listed["Binder 1"]["entries"] == 2 and listed["Binder 1"]["cards"] == 5 and listed[""]["entries"] == 1
    result = svc.rename_location(1, "Binder 1", "Binder 2")
    _db.session.commit()
    assert result == {"entries": 2, "merged": 1}
    assert _all() == [("bolt", "Normal", "NM", "EN", "Binder 2", 3), ("elf", "Normal", "NM", "EN", "Binder 2", 3),
                      ("ring", "Normal", "NM", "EN", "", 1)]
    with pytest.raises(svc.CollectionEditError):
        svc.rename_location(1, "Nowhere", "x")
    _db.session.rollback()


# --- tags -------------------------------------------------------------------------------------------------------

def test_tags_rename_join_and_delete(app, base):
    a = _entry("elf", "Llanowar Elves", 1)
    b = _entry("bolt", "Lightning Bolt", 1)
    svc.set_entry_tags(1, a, ["mana", "keep"])
    svc.set_entry_tags(1, b, ["Burn"])
    _db.session.commit()
    ids = {t["name"]: t["id"] for t in svc.list_tags(1)}
    svc.rename_tag(1, ids["Burn"], "burn spells")
    assert svc.tag_names_by_entry([b.id])[b.id] == ["burn spells"]
    svc.rename_tag(1, ids["mana"], "KEEP")                     # joins "keep"
    assert [t["name"] for t in svc.list_tags(1)] == ["burn spells", "keep"]
    assert svc.tag_names_by_entry([a.id])[a.id] == ["keep"]
    svc.delete_tag(1, ids["keep"])
    assert svc.tag_names_by_entry([a.id]) == {}
    burn_id = ids["Burn"]                                      # renamed above, still the same tag
    with pytest.raises(svc.CollectionEditError):
        svc.rename_tag(2, burn_id, "x")                        # not the owner's tag
    _db.session.rollback()


def test_tag_names_have_no_case_duplicates():
    assert svc.clean_tag_names("a, A ,b,,") == ["a", "b"]


def test_browse_filters_by_location_and_tag_and_totals_paid(app, base):
    a = _entry("elf", "Llanowar Elves", 2, location="Box", price=Decimal("1.50"))
    b = _entry("bolt", "Lightning Bolt", 1, price=Decimal("4.00"))
    svc.set_entry_tags(1, a, ["x", "y"])
    svc.set_entry_tags(1, b, ["y"])
    _db.session.commit()

    def names(filters, **options):
        return sorted(r["name"] for r in browse.browse(1, browse.clean_filters(filters),
                                                       browse.clean_options(options))["rows"])
    assert names({"location": "Box"}) == ["Llanowar Elves"]
    assert names({"location": "-"}) == ["Lightning Bolt"]
    assert names({"tag": ["y"]}) == ["Lightning Bolt", "Llanowar Elves"]
    assert names({"tag": ["x", "y"], "tag_mode": "all"}) == ["Llanowar Elves"]
    assert names({"tag": ["x"], "tag_mode": "all"}) == ["Llanowar Elves"]
    data = browse.browse(1, {}, browse.clean_options({}))
    assert data["paid"] == 7.0
    rows = {r["name"]: r for r in data["rows"]}
    assert rows["Llanowar Elves"]["tags"] == ["x", "y"] and rows["Llanowar Elves"]["location"] == "Box"
    assert [r["name"] for r in browse.browse(1, {}, browse.clean_options({"sort": "location"}))["rows"]][0] == \
        "Lightning Bolt"


# --- bulk -----------------------------------------------------------------------------------------------------------

def test_bulk_actions(app, base):
    a = _entry("elf", "Llanowar Elves", 2)
    b = _entry("bolt", "Lightning Bolt", 1)
    svc.bulk_apply(1, [a.id, b.id], "location", " Shelf ")
    svc.bulk_apply(1, [a.id, b.id], "tag_add", "pile, big")
    svc.bulk_apply(1, [a.id], "tag_remove", "pile")
    svc.bulk_apply(1, [a.id, b.id], "condition", "lp")
    svc.bulk_apply(1, [b.id], "language", "de")
    svc.bulk_apply(1, [b.id], "finish", "foil")
    _db.session.commit()
    assert _all() == [("bolt", "Foil", "LP", "DE", "Shelf", 1), ("elf", "Normal", "LP", "EN", "Shelf", 2)]
    assert svc.tag_names_by_entry([a.id, b.id]) == {a.id: ["big"], b.id: ["big", "pile"]}


def test_bulk_change_merges_entries_that_become_equal(app, base):
    a = _entry("elf", "Llanowar Elves", 2)
    b = _entry("elf", "Llanowar Elves", 3, condition="LP")
    svc.bulk_apply(1, [b.id], "condition", "NM")
    _db.session.commit()
    assert _all() == [("elf", "Normal", "NM", "EN", "", 5)]


def test_bulk_is_all_or_nothing(app, base):
    a = _entry("elf", "Llanowar Elves", 2)
    other = _entry("bolt", "Lightning Bolt", 1, player_id=2)
    _db.session.commit()
    with pytest.raises(svc.CollectionEditError):
        svc.bulk_apply(1, [a.id, other.id], "location", "X")
    with pytest.raises(svc.CollectionEditError):
        svc.bulk_apply(1, [a.id], "colour", "X")
    with pytest.raises(svc.CollectionEditError):
        svc.bulk_apply(1, [], "location", "X")
    _db.session.rollback()
    assert _db.session.get(E, a.id).location == ""


def test_bulk_remove_reports_the_decks_that_lose_copies(app, base):
    a = _entry("elf", "Llanowar Elves", 2)
    _claim("elf", 2)
    assert [d["name"] for d in svc.claim_overflow_after_removal(1, [a])] == ["Elves"]
    result = svc.bulk_apply(1, [a.id], "remove")
    _db.session.commit()
    assert result["entries"] == 1 and result["cards"] == 2 and _all() == []


def test_bulk_route_asks_before_it_removes(app, base):
    a = _entry("elf", "Llanowar Elves", 2)
    _db.session.commit()
    client = _client(app, 1)
    page = client.post("/collection/bulk", data={"action": "remove", "entry_id": [str(a.id)], "back": "/collection"})
    assert page.status_code == 200 and b"confirm-remove-text" in page.data and len(_all()) == 1
    done = client.post("/collection/bulk", data={"action": "remove", "entry_id": [str(a.id)], "confirm": "1"})
    assert done.status_code == 302 and _all() == []


def test_bulk_route_applies_to_all_matching_entries(app, base):
    _entry("elf", "Llanowar Elves", 2)
    _entry("elf2", "Llanowar Elves", 1)
    _entry("bolt", "Lightning Bolt", 1)
    _db.session.commit()
    client = _client(app, 1)
    r = client.post("/collection/bulk", data={"action": "location", "location_value": "Elf box",
                                              "all_matching": "1", "name": "elves"})
    assert r.status_code == 302
    assert sorted(e[4] for e in _all()) == ["", "Elf box", "Elf box"]


# --- import ---------------------------------------------------------------------------------------------------------------

ARCHIDEKT = ("Quantity,Name,Finish,Condition,Language,Edition Name,Edition Code,Collector Number,Scryfall ID,"
             "Tags,Purchase Price\n")
MOXFIELD = ('"Count","Tradelist Count","Name","Edition","Condition","Language","Foil","Tags","Last Modified",'
            '"Collector Number","Alter","Proxy","Purchase Price"\n')
DECKBOX = "Count,Tradelist Count,Name,Edition,Card Number,Condition,Language,Foil\n"


def _parse(text, fmt="auto", mapping=None):
    rows, used = imp.parse(text, fmt, mapping)
    imp.resolve(rows)
    return rows, used


def test_archidekt_file_with_tags_and_price(app, base):
    rows, fmt = _parse(ARCHIDEKT + '2,Llanowar Elves,Foil,Near Mint,English,Alpha,aaa,10,elf,"deck, mana",3.50\n')
    assert fmt == "archidekt"
    row = rows[0]
    assert (row.card_id, row.count, row.finish, row.condition, row.language, row.tags, row.price) == (
        "elf", 2, "Foil", "NM", "EN", ["deck", "mana"], Decimal("3.50"))


def test_moxfield_file_matches_by_set_and_number(app, base):
    rows, fmt = _parse(MOXFIELD + '1,0,Lightning Bolt,bbb,Lightly Played,German,foil,"red",2026-01-01,5,,,2.25\n'
                                  '1,0,Lightning Bolt,bbb,Near Mint,English,,,2026-01-01,999,,,\n')
    assert fmt == "moxfield"
    good, bad = rows
    assert (good.card_id, good.condition, good.language, good.finish, good.price) == (
        "bolt", "LP", "DE", "Foil", Decimal("2.25"))
    assert bad.card_id is None and bad.error


def test_deckbox_file_matches_by_set_name(app, base):
    rows, fmt = _parse(DECKBOX + "3,0,The One Ring,Beta,6,Near Mint,English,\n")
    assert fmt == "deckbox" and rows[0].card_id == "ring" and rows[0].count == 3


def test_manabox_file_with_a_foreign_price_and_a_binder(app, base):
    header = ("Name,Set code,Set name,Collector number,Foil,Rarity,Quantity,ManaBox ID,Scryfall ID,Purchase price,"
              "Misprint,Altered,Signed,Condition,Language,Proxy,Purchase price currency,Added,Binder Name\n")
    rows, fmt = _parse(header + "Lightning Bolt,bbb,Beta,5,normal,common,1,1,bolt,4.00,false,false,false,"
                                "near_mint,en,false,USD,2026-01-01,Blue binder\n")
    assert fmt == "manabox" and rows[0].price is None and rows[0].foreign_price and rows[0].location == "Blue binder"


def test_a_line_is_never_guessed_between_printings(app, base):
    rows, _ = _parse("Count,Name,Edition,Collector Number\n1,Twin,ddd,\n1,Twin,,\n1,Twin,ddd,7\n1,Only One,,\n"
                     "1,Nobody,,\n", fmt="generic",
                     mapping={"count": "Count", "name": "Name", "set": "Edition", "number": "Collector Number"})
    ambiguous_set, ambiguous_name, exact, single, unknown = rows
    assert ambiguous_set.card_id is None and ambiguous_set.error
    assert ambiguous_name.card_id is None and ambiguous_name.error
    assert exact.card_id == "twin1"
    assert single.card_id == "solo"
    assert unknown.card_id is None and unknown.error


def test_a_generic_file_needs_a_mapping_with_a_name_or_id_and_a_count(app, base):
    with pytest.raises(imp.ImportError_):
        imp.parse("A,B\n1,2\n", "generic", {"count": "A"})
    with pytest.raises(imp.ImportError_):
        imp.parse("A,B\n1,2\n", "generic", {"name": "A"})
    assert imp.guess_mapping(["Name", "Count", "Set", "Binder"])["location"] == "Binder"


def test_bad_lines_are_reported_not_fatal(app, base):
    rows, _ = _parse(ARCHIDEKT + "0,Llanowar Elves,Normal,NM,EN,,,,elf,,\n"
                                 "1,,Normal,NM,EN,,,,,,\n"
                                 "1,Llanowar Elves,Normal,Pristine,EN,,,,elf,,\n"
                                 "1,Llanowar Elves,Normal,NM,Klingon,,,,elf,,\n"
                                 "1,Llanowar Elves,Normal,NM,EN,,,,elf,,\n")
    assert [bool(r.error) for r in rows] == [True, True, True, True, False]


def test_preview_changes_nothing_and_counts_merges(app, base):
    _entry("elf", "Llanowar Elves", 1)
    _db.session.commit()
    rows, _ = _parse(ARCHIDEKT + "2,Llanowar Elves,Normal,NM,EN,,,,elf,,\n1,Lightning Bolt,Normal,NM,EN,,,,bolt,,\n"
                                 "1,Ghost,Normal,NM,EN,,,,ghost,,\n")
    result = imp.preview(1, rows, "add")
    assert (result["rows"], result["matched"], result["entries_new"], result["entries_merged"], result["cards"],
            result["problem_count"]) == (3, 2, 1, 1, 3, 1)
    assert imp.preview(1, rows, "replace")["removed_entries"] == 1
    assert _all() == [("elf", "Normal", "NM", "EN", "", 1)]


def test_apply_add_and_replace(app, base):
    _entry("elf", "Llanowar Elves", 1, price=Decimal("1.00"))
    _db.session.commit()
    text = ARCHIDEKT + '2,Llanowar Elves,Normal,NM,EN,,,,elf,"a,b",4.00\n1,Lightning Bolt,Normal,NM,EN,,,,bolt,,\n'
    rows, _ = _parse(text)
    result = imp.apply(1, rows, "add")
    _db.session.commit()
    assert result["created"] == 1 and result["merged"] == 1 and result["cards"] == 3
    assert _all() == [("bolt", "Normal", "NM", "EN", "", 1), ("elf", "Normal", "NM", "EN", "", 3)]
    elf = _db.session.scalar(sa.select(E).where(E.scryfall_id == "elf"))
    assert elf.purchase_price == Decimal("3.00") and svc.tag_names_by_entry([elf.id])[elf.id] == ["a", "b"]
    rows, _ = _parse(ARCHIDEKT + "1,Lightning Bolt,Foil,NM,EN,,,,bolt,,\n")
    imp.apply(1, rows, "replace")
    _db.session.commit()
    assert _all() == [("bolt", "Foil", "NM", "EN", "", 1)]


def test_apply_refuses_a_file_without_a_match(app, base):
    rows, _ = _parse(ARCHIDEKT + "1,Ghost,Normal,NM,EN,,,,ghost,,\n")
    with pytest.raises(imp.ImportError_):
        imp.apply(1, rows, "add")
    _db.session.rollback()


def test_import_routes_preview_then_apply_and_cancel(app, base):
    client = _client(app, 1)
    text = ARCHIDEKT + "2,Llanowar Elves,Normal,NM,EN,,,,elf,,\n"
    data = {"csv_file": (io.BytesIO(text.encode()), "c.csv")}
    r = client.post("/collection/import", data=data, content_type="multipart/form-data")
    assert r.status_code == 302 and "/collection/import/" in r.headers["Location"]
    token_url = r.headers["Location"]
    page = client.get(token_url)
    assert page.status_code == 200 and b"import-preview" in page.data and _all() == []
    cancelled = client.post(token_url + "/cancel")
    assert cancelled.status_code == 302 and _all() == []
    assert client.get(token_url).status_code == 302            # expired after cancel


def test_import_routes_generic_file_asks_for_the_columns(app, base):
    client = _client(app, 1)
    text = "Card,How many,Where\nOnly One,2,Shelf\n"
    r = client.post("/collection/import", data={"csv_file": (io.BytesIO(text.encode()), "c.csv"), "format": "generic"},
                    content_type="multipart/form-data")
    token_url = r.headers["Location"]
    assert b"map_name" in client.get(token_url).data
    mapped = client.post(token_url + "/map", data={"map_name": "Card", "map_count": "How many", "map_location": "Where"})
    assert mapped.status_code == 302
    page = client.get(token_url)
    assert b"import-preview" in page.data
    client.post(token_url + "/apply")
    assert _all() == [("solo", "Normal", "NM", "EN", "Shelf", 2)]


def test_another_players_import_token_is_refused(app, base):
    from app.collection import routes
    with app.test_request_context():
        token = routes._store_import(2, ARCHIDEKT + "1,Llanowar Elves,Normal,NM,EN,,,,elf,,\n", "add", "auto")
    client = _client(app, 1)
    assert client.get(f"/collection/import/{token}").status_code == 404
    assert client.post(f"/collection/import/{token}/apply").status_code == 404
    assert client.get("/collection/import/not-a-token").status_code == 404
    assert _all() == []


# --- export -------------------------------------------------------------------------------------------------------------------

def test_export_columns_and_formula_guard(app, base):
    entry = _entry("elf", "Llanowar Elves", 2, location="=SUM(A1)", notes="+hello", price=Decimal("1.5"))
    svc.set_entry_tags(1, entry, ["a"])
    _db.session.commit()
    text = "".join(export.export_csv(1, {}, columns=["name", "count", "location", "tags", "notes", "price", "value",
                                                     "purchase_price", "bogus"]))
    lines = text.splitlines()
    assert lines[0] == "Name,Quantity,Location,Tags,Notes,Purchase Price,Current Price,Current Value"
    assert "'=SUM(A1)" in text and "'+hello" in text and "1.50" in text


def test_export_only_what_matches_the_filters(app, base):
    _entry("elf", "Llanowar Elves", 2)
    _entry("bolt", "Lightning Bolt", 1)
    _db.session.commit()
    text = "".join(export.export_csv(1, browse.clean_filters({"name": "bolt"}), preset="site"))
    assert "Lightning Bolt" in text and "Llanowar" not in text


def test_site_export_can_be_imported_again(app, base):
    a = _entry("elf", "Llanowar Elves", 3, finish="Foil", condition="LP", language="DE", location="Box 1",
               price=Decimal("2.25"), notes="note")
    b = _entry("bolt", "Lightning Bolt", 1)
    svc.set_entry_tags(1, a, ["x", "y"])
    _db.session.commit()
    before = _all()
    text = "".join(export.export_csv(1, {}, preset="site"))
    rows, fmt = _parse(text)
    assert fmt == "archidekt" and all(not r.error for r in rows)
    imp.apply(1, rows, "replace")
    _db.session.commit()
    assert _all() == before
    elf = _db.session.scalar(sa.select(E).where(E.scryfall_id == "elf"))
    assert elf.purchase_price == Decimal("2.25") and elf.notes == "note"
    assert svc.tag_names_by_entry([elf.id])[elf.id] == ["x", "y"]


def test_manabox_export_can_be_imported_again(app, base):
    _entry("elf", "Llanowar Elves", 2, finish="Etched", condition="HP", language="JP", location="Blue")
    _db.session.commit()
    before = _all()
    text = "".join(export.export_csv(1, {}, preset="manabox"))
    rows, fmt = _parse(text)
    assert fmt == "manabox"
    imp.apply(1, rows, "replace")
    _db.session.commit()
    assert _all() == before


def test_export_routes(app, base):
    _entry("elf", "Llanowar Elves", 2)
    _db.session.commit()
    client = _client(app, 1)
    assert client.get("/collection/export").status_code == 200
    r = client.get("/collection/export?preset=site&download=1")
    assert r.status_code == 200 and r.mimetype == "text/csv" and b"Llanowar Elves" in r.data
    r = client.get("/collection/export?download=1&col=name&col=count")
    assert r.data.decode().splitlines()[0] == "Name,Quantity"


# --- extras ----------------------------------------------------------------------------------------------------------------------

def test_extras_are_owned_minus_what_active_decks_use(app, base):
    _entry("elf", "Llanowar Elves", 3)
    _entry("elf2", "Llanowar Elves", 1)
    _entry("bolt", "Lightning Bolt", 2)
    _entry("ring", "The One Ring", 1)
    _db.session.commit()
    _claim("elf", 3)                                            # the deck uses 3 elves (any printing counts)
    deck = _db.session.get(Deck, 1)
    board = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == 1, DeckBoard.kind == "main"))
    _db.session.add(DeckComponent(deck_id=1, card_id="ring", name="ring", count=1, board_id=board.id, in_deck=True))
    _db.session.commit()
    rows = {r["name"]: r for r in svc.extras(1)}
    assert set(rows) == {"Llanowar Elves", "Lightning Bolt"}
    assert rows["Llanowar Elves"]["extras"] == 1 and rows["Lightning Bolt"]["extras"] == 2
    assert rows["Lightning Bolt"]["value"] == 4.0
    deck.active = False
    _db.session.commit()
    assert {r["name"]: r["extras"] for r in svc.extras(1)}["Llanowar Elves"] == 4


# --- routes -------------------------------------------------------------------------------------------------------------------------

def test_edit_page_and_save_route(app, base):
    entry = _entry("elf", "Llanowar Elves", 2)
    _db.session.commit()
    client = _client(app, 1)
    page = client.get(f"/collection/entry/{entry.id}/edit")
    assert page.status_code == 200 and b'name="move"' in page.data
    r = client.post(f"/collection/entry/{entry.id}/edit",
                    data=_form(entry, location="Shelf", notes="n", purchase_price="1", tags="t"))
    assert r.status_code == 302
    assert _db.session.get(E, entry.id).location == "Shelf"
    audit = _db.session.scalar(sa.select(AuditLog).where(AuditLog.action == "collection_edit"))
    assert audit is not None
    bad = client.post(f"/collection/entry/{entry.id}/edit", data=_form(entry, finish="chrome"))
    assert bad.status_code == 200


def test_edit_routes_are_for_the_owner_only(app, base):
    entry = _entry("elf", "Llanowar Elves", 2, player_id=2)
    _db.session.commit()
    client = _client(app, 1)
    assert client.get(f"/collection/entry/{entry.id}/edit").status_code == 403
    assert client.get("/collection/entry/99999/edit").status_code == 404
    assert client.post("/collection/bulk", data={"action": "location", "location_value": "x",
                                                 "entry_id": [str(entry.id)]}).status_code == 302
    assert _db.session.get(E, entry.id).location == ""


def test_pages_render(app, base):
    _entry("elf", "Llanowar Elves", 2, location="Box")
    _db.session.commit()
    client = _client(app, 1)
    for url in ("/collection", "/collection?view=table", "/collection/locations", "/collection/tags",
                "/collection/extras", "/collection/export", "/collection?location=Box&view=table"):
        assert client.get(url).status_code == 200, url
    body = client.get("/collection?view=table").data.decode()
    assert 'name="entry_id"' in body and "Box" in body and 'id="collection-bulk"' in body


def test_every_new_route_needs_login(app, base):
    anonymous = app.test_client()
    for url in ("/collection/locations", "/collection/tags", "/collection/extras", "/collection/export",
                "/collection/entry/1/edit", "/collection/import/" + "a" * 32):
        assert anonymous.get(url).status_code == 302, url
    for url in ("/collection/bulk", "/collection/import", "/collection/locations/rename", "/collection/tags/1",
                "/collection/import/" + "a" * 32 + "/apply"):
        assert anonymous.post(url, data={}).status_code == 302, url
