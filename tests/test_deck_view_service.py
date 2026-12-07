"""Deck overview payload (spec S4a, Requirements 1, 6 and 19)."""
from contextlib import contextmanager
from decimal import Decimal

import pytest
from hypothesis import given, strategies as st
import sqlalchemy as sa
from sqlalchemy import event

from app import db as _db
from app.models import (Card, CardColor, CardColorIdentity, CardFace, ColorIdentity, Deck, DeckBoard,
                        DeckComponent, DeckComponentCategory, Player, PlayerCollectionCard, User)
from app.services.deck_view_service import (
    COMMANDER_GROUP, build_deck_entries, classify_type, display_price, price_summary)

MODELS = (DeckComponentCategory, DeckComponent, PlayerCollectionCard, CardColor,
          CardColorIdentity, CardFace, Card, Deck, User, Player, ColorIdentity)


def _card(cid, name, type_line="Creature — Elf", price=None, foil=None, etched=None, colors="G"):
    card = Card(id=cid, oracle_id="o-" + cid, name=name, cmc=2, type_line=type_line, layout="normal",
                set_code="SET", set_name="Set", rarity="common", mana_cost="{1}{G}",
                price_eur=price, price_eur_foil=foil, price_eur_etched=etched)
    card.faces = [CardFace(face_index=0, name=name, image_uri=f"https://img/{cid}.jpg")]
    card.colors = [CardColor(color=c) for c in colors]
    card.color_identity = [CardColorIdentity(color=c) for c in colors]
    return card


@pytest.fixture()
def deck(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.add_all([Player(id=1, name="Alice"), ColorIdentity(name="G", amount=1)])
        _db.session.add(Deck(id=1, name="Elves", commander="Leader", player_id=1, active=True,
                             color_identity="G", image_uri="https://img/chosen.jpg"))
        _db.session.commit()
        yield _db.session.get(Deck, 1)
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _add_cards(n):
    for i in range(n):
        cid = f"c{i}"
        _db.session.add(_card(cid, f"Card {i:03d}", price=Decimal("1.50")))
        comp = DeckComponent(deck_id=1, card_id=cid, name=f"Card {i:03d}", count=1, in_deck=True)
        comp.categories = [DeckComponentCategory(category="Ramp", position=0),
                           DeckComponentCategory(category="Draw", position=1)]
        _db.session.add(comp)
    _db.session.commit()


@contextmanager
def _count_statements():
    counter = {"n": 0}

    def on_exec(*_args, **_kwargs):
        counter["n"] += 1

    engine = _db.engine
    event.listen(engine, "before_cursor_execute", on_exec)
    try:
        yield counter
    finally:
        event.remove(engine, "before_cursor_execute", on_exec)


def _statements_for(n_cards, viewer):
    _add_cards(n_cards)
    _db.session.expire_all()
    deck = _db.session.get(Deck, 1)
    with _count_statements() as c:
        entries = build_deck_entries(deck, viewer)
    assert len(entries) == n_cards
    return c["n"]


@pytest.mark.parametrize("viewer", [None, 1])
def test_query_count_does_not_grow_with_deck_size(app, deck, viewer):
    small = _statements_for(10, viewer)
    for m in (DeckComponentCategory, DeckComponent, CardColor, CardColorIdentity, CardFace, Card):
        _db.session.query(m).delete()
    _db.session.commit()
    large = _statements_for(100, viewer)
    assert small == large, (small, large)


def _zone_id():
    return _db.session.scalar(sa.select(DeckBoard.id).where(DeckBoard.deck_id == 1, DeckBoard.kind == "commander"))


def test_entry_fields(app, deck):
    _db.session.add(_card("cmd", "Leader", type_line="Legendary Creature — Elf", price=Decimal("2.00")))
    _db.session.add(_card("x", "Llanowar Elves", foil=Decimal("3.20")))
    _db.session.add(DeckComponent(deck_id=1, card_id="cmd", name="Leader", count=1, in_deck=True,
                                  board_id=_zone_id()))
    comp = DeckComponent(deck_id=1, card_id="x", name="Llanowar Elves", count=2, in_deck=True,
                         physical_finish="Foil")
    comp.categories = [DeckComponentCategory(category="Ramp", position=0),
                       DeckComponentCategory(category="Mana", position=1)]
    _db.session.add(comp)
    _db.session.add(DeckComponent(deck_id=1, card_id="x", name="Maybe", count=1, in_deck=False))
    _db.session.commit()

    entries = {e["name"]: e for e in build_deck_entries(_db.session.get(Deck, 1))}
    assert set(entries) == {"Leader", "Llanowar Elves"}  # maybeboard row excluded
    leader, elves = entries["Leader"], entries["Llanowar Elves"]
    assert leader["is_commander"] and leader["type_group"] == COMMANDER_GROUP
    # The commander shows its chosen printing, not the deck's cover image.
    assert leader["image"] == "https://img/cmd.jpg"
    assert elves["type_group"] == "Creature"
    assert elves["categories"] == ["Ramp", "Mana"]
    assert elves["price_each"] == 3.20 and elves["price_total"] == 6.40
    assert elves["colors"] == "G" and elves["cmc"] == 2.0
    assert elves["collection_status"] is None  # no viewer


def test_the_partner_is_a_commander_too(app, deck):
    deck.partner = "Buddy"
    _db.session.add(_card("cmd", "Leader", type_line="Legendary Creature — Elf"))
    _db.session.add(_card("p", "Buddy", type_line="Legendary Creature — Dog"))
    zone = _zone_id()
    _db.session.add(DeckComponent(deck_id=1, card_id="cmd", name="Leader", count=1, in_deck=True, board_id=zone))
    _db.session.add(DeckComponent(deck_id=1, card_id="p", name="Buddy", count=1, in_deck=True, board_id=zone))
    _db.session.commit()
    entries = {e["name"]: e for e in build_deck_entries(_db.session.get(Deck, 1))}
    assert entries["Leader"]["is_commander"] and entries["Buddy"]["is_commander"]
    assert entries["Buddy"]["type_group"] == COMMANDER_GROUP
    assert entries["Leader"]["is_deck_commander"] and not entries["Buddy"]["is_deck_commander"]


def test_a_commander_copy_off_the_commander_board_stays_in_its_own_stack(app, deck):
    """Mottenman2: the deck's commander only on the Mainboard must not look like it is on the Commander board."""
    _db.session.add(_card("cmd", "Leader", type_line="Legendary Creature — Elf"))
    _db.session.add(DeckComponent(deck_id=1, card_id="cmd", name="Leader", count=1, in_deck=True))
    _db.session.commit()
    leader = build_deck_entries(_db.session.get(Deck, 1))[0]
    assert not leader["is_commander"] and not leader["is_deck_commander"]
    assert leader["type_group"] == "Creature"


def test_missing_price_is_none_and_not_counted(app, deck):
    _db.session.add(_card("a", "Priced", price=Decimal("4.00")))
    _db.session.add(_card("b", "Unpriced"))
    _db.session.add_all([
        DeckComponent(deck_id=1, card_id="a", name="Priced", count=1, in_deck=True),
        DeckComponent(deck_id=1, card_id="b", name="Unpriced", count=3, in_deck=True),
    ])
    _db.session.commit()
    entries = build_deck_entries(_db.session.get(Deck, 1))
    unpriced = next(e for e in entries if e["name"] == "Unpriced")
    assert unpriced["price_each"] is None and unpriced["price_total"] is None
    assert price_summary(entries) == {"total": 4.0, "missing": 1}


def test_viewer_gets_collection_status(app, deck):
    _db.session.add(_card("a", "Owned"))
    _db.session.add(DeckComponent(deck_id=1, card_id="a", name="Owned", count=1, in_deck=True))
    _db.session.add(PlayerCollectionCard(player_id=1, card_id="a", scryfall_id="a", finish="Normal",
                                         condition="NM", language="EN", name="Owned", count=1))
    _db.session.commit()
    [entry] = build_deck_entries(_db.session.get(Deck, 1), 1)
    assert entry["collection_status"] == "available"


@pytest.mark.parametrize("finish,expected", [
    ("Normal", 1.0), ("Foil", 2.0), ("Etched", 3.0), ("foil", 2.0), (None, 1.0), ("Glossy", None)])
def test_display_price_by_finish(finish, expected):
    card = Card(price_eur=Decimal("1.00"), price_eur_foil=Decimal("2.00"), price_eur_etched=Decimal("3.00"))
    assert display_price(card, finish) == expected


def test_display_price_missing_finish_price_is_none():
    assert display_price(Card(price_eur=Decimal("1.00")), "Etched") is None
    assert display_price(None, "Normal") is None


@pytest.mark.parametrize("type_line,fuse,expected", [
    ("Artifact Creature — Golem", False, "Creature"),
    ("Artifact Land", False, "Land"),
    ("Land Creature — Forest Dryad", False, "Creature"),
    ("Legendary Land // Legendary Creature — Spirit", False, "Land"),  # front face only
    ("Instant // Sorcery", True, "Sorcery"),                          # fuse: both halves
    ("Instant // Sorcery", False, "Instant"),
    ("Kindred Instant — Elf", False, "Instant"),
    ("Conspiracy", False, "Other"),
    ("", False, "Other"),
])
def test_classify_type(type_line, fuse, expected):
    assert classify_type(type_line, fuse) == expected


@given(st.lists(st.one_of(st.none(), st.decimals(min_value=0, max_value=500, places=2)), max_size=30),
       st.lists(st.integers(min_value=1, max_value=4), min_size=30, max_size=30))
def test_property_price_summary(prices, counts):
    """Totals cover exactly the priced lines; unpriced lines are counted, not summed as 0."""
    entries = []
    for p, n in zip(prices, counts):
        each = float(p) if p is not None else None
        entries.append({"price_total": round(each * n, 2) if each is not None else None})
    summary = price_summary(entries)
    assert summary["missing"] == sum(1 for p in prices if p is None)
    expected = round(sum(round(float(p) * n, 2) for p, n in zip(prices, counts) if p is not None), 2)
    assert summary["total"] == pytest.approx(expected)
