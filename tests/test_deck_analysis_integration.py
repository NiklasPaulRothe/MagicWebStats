"""Spec S11a: loading the analysis from the database, the analysis page, the budget."""
from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardFace, CardProducedMana, ColorIdentity, Deck,
                        DeckBoard, DeckComponent, DeckComponentCategory, DeckEvent, OracleTag, Player, User)
from app.services import deck_card_service as svc
from app.services.deck_analysis_service import analyse_deck
from app.services.deck_edit_service import DeckEditError, parse_budget, set_budget

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, DeckBoard, Deck, OracleTag,
          CardProducedMana, CardColorIdentity, CardFace, Card, User, Player, ColorIdentity)


def _card(id, name, type_line, cost=None, cmc=0, price=None, layout='normal', game_changer=None):
    _db.session.add(Card(id=id, oracle_id='o-' + id, name=name, type_line=type_line, mana_cost=cost, cmc=cmc,
                         layout=layout, set_code='x', set_name='X', rarity='common',
                         released_at=date(2020, 1, 1), lang='en', price_eur=price, game_changer=game_changer))


@pytest.fixture()
def base(app):
    """Alice's Commander deck 1 with a few cards, Bob's deck 2 and a private deck 3 of Alice."""
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        alice = User(id=1, username='alice', email='a@e.com', player_id=1, active=True, role='user')
        alice.set_password('pw')
        bob = User(id=2, username='bob', email='b@e.com', player_id=2, active=True, role='user')
        bob.set_password('pw')
        _db.session.add_all([alice, bob, Player(id=1, name='Alice'), Player(id=2, name='Bob'),
                             ColorIdentity(name='G', amount=1)])
        _card('forest', 'Forest', 'Basic Land — Forest', None, 0, 0.10)
        _card('leader', 'Leader', 'Legendary Creature — Elf', '{1}{G}{G}', 3, 2.50)
        _card('bolt', 'Bolt', 'Instant', '{R}', 1, 1.00)
        _card('fireice', 'Fire // Ice', 'Instant // Instant', '{1}{R} // {1}{U}', 4, 0.50, layout='split')
        _card('cradle', "Gaea's Cradle", 'Legendary Land', None, 0, 90.00, game_changer=True)
        _db.session.add_all([
            CardProducedMana(card_id='forest', color='G'), CardProducedMana(card_id='cradle', color='G'),
            OracleTag(oracle_id='o-bolt', tag='Spot Removal'),
            OracleTag(oracle_id='o-fireice', tag='tutor-to-hand'),
            Deck(id=1, name='Elves', commander='Leader', player_id=1, active=True, color_identity='G'),
            Deck(id=2, name='Bobs', commander='B', player_id=2, active=True, color_identity='G'),
            Deck(id=3, name='Secret', commander='Leader', player_id=1, active=True, color_identity='G',
                 visibility='private')])
        _db.session.commit()
        user = _db.session.get(User, 1)
        deck = _db.session.get(Deck, 1)
        svc.add_card(deck, user, 'Forest', quantity=4)
        svc.add_card(deck, user, 'Leader', board=_board(1, 'commander'))
        svc.add_card(deck, user, 'Bolt', quantity=2)
        svc.add_card(deck, user, 'Fire // Ice')
        svc.add_card(deck, user, "Gaea's Cradle")
        svc.add_card(deck, user, 'Bolt', board=_board(1, 'side'))
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _board(deck_id, kind):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))


def _client(app, user_id=None):
    app.test_client_class = FlaskLoginClient
    if user_id is None:
        return app.test_client()
    return app.test_client(user=_db.session.get(User, user_id))


# --- loading ---------------------------------------------------------------------------------------

def test_the_analysis_is_built_from_the_database(app, base):
    result = analyse_deck(_db.session.get(Deck, 1))
    assert result['cards'] == 4 + 1 + 2 + 1 + 1                       # the side board is not the deck
    counts = {b['label']: b['count'] for b in result['curve']['buckets']}
    assert counts['1'] == 2 and counts['2'] == 1 and counts['3'] == 1   # Fire // Ice has the front face's value 2
    pips = {c['color']: c['count'] for c in result['pips']['colors']}
    assert pips['G'] == 2 and pips['R'] == 3 and pips['U'] == 0         # Bolt x2, Fire // Ice front face {1}{R}
    prod = {r['color']: r for r in result['production']}
    assert prod['G']['lands'] == 5 and prod['G']['others'] == 0
    assert result['roles']['lands'] == 5 and result['roles']['removal'] == 2
    assert result['roles']['tag_data'] is True


def test_tags_are_matched_ignoring_case_and_the_bracket_is_estimated(app, base):
    b = analyse_deck(_db.session.get(Deck, 1))['bracket']
    assert b['value'] == '3' and b['game_changers'] == ["Gaea's Cradle"]
    assert b['tutor_count'] == 1 and b['tutors'] == ['Fire']       # the front face name


def test_cedh_decks_are_bracket_five(app, base):
    """A cEDH deck by its games (the deck flag is gone): most of its games are cEDH games."""
    from app.models import Game, Participant
    from tests.split_helpers import clear_stats_decks, link_stats_decks
    deck = _db.session.get(Deck, 1)
    assert analyse_deck(deck)['bracket']['value'] != '5'     # no statistics deck yet: no games
    link_stats_decks(1)                                       # the games belong to the linked statistics deck
    assert analyse_deck(deck)['bracket']['value'] != '5'
    _db.session.add(Game(id=1, date=date(2026, 1, 1), winner_id=1, cedh=True))
    _db.session.flush()
    _db.session.add(Participant(game_id=1, player_id=1, deck_id=1))
    _db.session.commit()
    try:
        assert analyse_deck(deck)['bracket']['value'] == '5'
    finally:
        _db.session.query(Participant).delete()
        _db.session.query(Game).delete()
        clear_stats_decks()
        _db.session.commit()


def test_prices_match_the_deck_header(app, base):
    from app.services.deck_view_service import deck_price_total
    deck = _db.session.get(Deck, 1)
    assert analyse_deck(deck)['prices']['total'] == deck_price_total(1)['total']
    names = [b['name'] for b in analyse_deck(deck)['prices']['boards']]
    assert 'Sideboard' in names


def test_a_deck_without_cards_has_an_analysis(app, base):
    result = analyse_deck(_db.session.get(Deck, 2))
    assert result['cards'] == 0 and result['roles']['tag_data'] is False


# --- the page --------------------------------------------------------------------------------------

def test_the_page_needs_a_login(app, base):
    r = _client(app).get('/decks/1/analysis')
    assert r.status_code in (301, 302) and '/login' in r.headers['Location']


def test_the_owner_sees_the_analysis(app, base):
    r = _client(app, 1).get('/decks/1/analysis')
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    for marker in ('da-bracket-value', 'da-curve', 'da-pips', 'da-types', 'da-production', 'da-roles'):
        assert marker in html
    assert 'da-legality' not in html and 'da-price-total' not in html      # the header has the legality
    assert 'da-top-prices' not in html                                     # the list of the dearest cards is gone
    assert '<html' not in html                                             # a fragment for the popup
    assert 'da-donut' in html and 'da-seg-' in html                        # the donut and the stacked curve


def test_another_user_sees_a_site_wide_deck(app, base):
    assert _client(app, 2).get('/decks/1/analysis').status_code == 200


def test_another_user_may_not_see_a_private_deck(app, base):
    assert _client(app, 2).get('/decks/3/analysis').status_code == 403


def test_the_page_of_a_missing_deck_is_404(app, base):
    assert _client(app, 1).get('/decks/999/analysis').status_code == 404


def test_the_page_of_an_empty_deck_renders(app, base):
    assert _client(app, 2).get('/decks/2/analysis').status_code == 200


def test_the_page_says_when_there_is_no_tag_data(app, base):
    _db.session.query(OracleTag).delete()
    _db.session.commit()
    html = _client(app, 1).get('/decks/1/analysis').get_data(as_text=True)
    assert 'da-no-tags' in html


def test_other_formats_show_no_bracket(app, base):
    deck = _db.session.get(Deck, 1)
    deck.format = 'Modern'
    _db.session.commit()
    html = _client(app, 1).get('/decks/1/analysis').get_data(as_text=True)
    assert 'da-bracket-value' not in html


def test_the_deck_page_links_to_the_analysis(app, base):
    html = _client(app, 1).get('/decks/overview/1').get_data(as_text=True)
    assert 'dv-analysis-link' in html


# --- budget ----------------------------------------------------------------------------------------

def test_parse_budget():
    assert parse_budget('') is None and parse_budget('  ') is None and parse_budget(None) is None
    assert parse_budget('150') == Decimal('150.00')
    assert parse_budget('99,5') == Decimal('99.50')
    for bad in ('abc', '-1', '2000000', 'nan', 'inf'):
        with pytest.raises(DeckEditError):
            parse_budget(bad)


def test_the_owner_sets_and_clears_the_budget(app, base):
    deck, alice = _db.session.get(Deck, 1), _db.session.get(User, 1)
    assert set_budget(deck, alice, '100') is True
    _db.session.commit()
    assert float(_db.session.get(Deck, 1).budget_eur) == 100.0
    assert set_budget(deck, alice, '100.00') is False
    assert set_budget(deck, alice, '') is True
    _db.session.commit()
    assert _db.session.get(Deck, 1).budget_eur is None


def test_another_user_may_not_set_a_budget(app, base):
    with pytest.raises(DeckEditError):
        set_budget(_db.session.get(Deck, 1), _db.session.get(User, 2), '10')


def test_over_budget_shows_a_warning_on_both_pages(app, base):
    deck = _db.session.get(Deck, 1)
    deck.budget_eur = 10
    _db.session.commit()
    client = _client(app, 1)
    assert 'da-over-budget' in client.get('/decks/1/analysis').get_data(as_text=True)
    assert 'dv-over-budget' in client.get('/decks/overview/1').get_data(as_text=True)


def test_under_budget_shows_no_warning(app, base):
    deck = _db.session.get(Deck, 1)
    deck.budget_eur = 100000
    _db.session.commit()
    client = _client(app, 1)
    assert 'da-over-budget' not in client.get('/decks/1/analysis').get_data(as_text=True)
    assert 'dv-over-budget' not in client.get('/decks/overview/1').get_data(as_text=True)


def test_the_edit_page_saves_the_budget(app, base):
    client = _client(app, 1)
    page = client.get('/decks/1/edit')
    assert page.status_code == 200 and 'budget_eur' in page.get_data(as_text=True)


# --- design pass: categories, identity, no price-by-board ---------------------------------------------------------------

def test_the_categories_of_the_deck_are_counted_by_main_category(app, base):
    from app.models import DeckComponent
    deck, user = _db.session.get(Deck, 1), _db.session.get(User, 1)
    bolts = [l.id for l in _db.session.scalars(sa.select(DeckComponent).where(DeckComponent.name == 'Bolt'))
             if l.board_id == _board(1, 'main').id]
    svc.set_categories(deck, user, bolts, ['Removal', 'Burn'])
    _db.session.commit()
    from app.services.deck_analysis_service import categories_of
    cats = {c['name']: c['count'] for c in categories_of(deck)}
    assert cats['Removal'] == 2 and 'Burn' not in cats                      # only the first category counts
    assert cats[None] > 0                                                   # the other cards have none


def test_the_page_offers_categories_only_when_the_deck_has_some(app, base):
    html = _client(app, 1).get('/decks/1/analysis').get_data(as_text=True)
    assert 'value="categories"' not in html and 'da-categories' not in html
    deck, user = _db.session.get(Deck, 1), _db.session.get(User, 1)
    from app.models import DeckComponent
    line = _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.name == 'Forest'))
    svc.set_categories(deck, user, [line.id], ['Lands'])
    _db.session.commit()
    html = _client(app, 1).get('/decks/1/analysis').get_data(as_text=True)
    assert 'value="categories"' in html and 'da-categories' in html and 'Lands' in html


def test_the_price_by_board_card_is_gone(app, base):
    html = _client(app, 1).get('/decks/1/analysis').get_data(as_text=True)
    assert 'da-prices' not in html and 'Price by board' not in html


def test_a_commander_deck_shows_only_the_commanders_colors(app, base):
    from app.models import Color, ColorComponent
    from app.services.deck_analysis_service import identity_letters
    _db.session.add_all([Color(name='Green', abbreviation='G'), ColorComponent(color_identity='G', color='Green')])
    _db.session.commit()
    try:
        assert identity_letters(_db.session.get(Deck, 1)) == 'G'
        html = _client(app, 1).get('/decks/1/analysis').get_data(as_text=True)
        section = html[html.index('id="da-production"'):html.index('id="da-breakdown"')]
        assert 'Green' in section and 'Red' not in section and 'Blue' not in section
        deck = _db.session.get(Deck, 1)
        deck.format = 'Modern'
        _db.session.commit()
        assert identity_letters(deck) is None
    finally:
        _db.session.query(ColorComponent).delete()
        _db.session.query(Color).delete()
        _db.session.commit()
