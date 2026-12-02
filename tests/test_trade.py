"""Spec S13: trade lists (for-trade copies, offered want list, visibility, matches, backup)."""
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AcquireItem, AuditLog, Card, CardFace, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckEvent, Player, PlayerCollectionCard as E, User)
from app.services import trade_service as svc

MODELS = (AuditLog, AcquireItem, DeckEvent, DeckComponent, DeckBoard, Deck, E, CardFace, Card, User, Player,
          ColorIdentity)


def _card(id, name, price=1.0, foil=2.0):
    card = Card(id=id, oracle_id='o-' + name.lower().replace(' ', '-'), name=name, type_line='Instant',
                layout='normal', set_code='aaa', set_name='Alpha', collector_number='1', rarity='common',
                released_at=date(2020, 1, 1), price_eur=price, price_eur_foil=foil)
    card.faces = [CardFace(face_index=0, name=name, image_uri=f'https://img/{id}.jpg')]
    _db.session.add(card)


def _entry(card_id, name, count=1, finish='Normal', language='EN', player_id=1, trade=0, location='', notes=None,
           price=None):
    entry = E(player_id=player_id, card_id=card_id, scryfall_id=card_id, finish=finish, condition='NM',
              language=language, name=name, count=count, for_trade_count=trade, location=location, notes=notes,
              purchase_price=price, set_code='aaa', set_name='Alpha', collector_number='1')
    _db.session.add(entry)
    _db.session.flush()
    return entry


def _want(player_id, card_id, count=1, finish='Normal', language='EN', offered=True, deck_id=None):
    item = AcquireItem(player_id=player_id, deck_id=deck_id, card_id=card_id, finish=finish, language=language,
                       count=count, offered=offered)
    _db.session.add(item)
    _db.session.flush()
    return item


@pytest.fixture()
def base(app):
    """Alice (player 1), Bob (player 2), Root (admin, no player). Trading is parked in the app (ENABLE_TRADING
    off); these tests switch it on to test the parked feature itself."""
    app.config['ENABLE_TRADING'] = True
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        for uid, name, pid, role in ((1, 'alice', 1, 'user'), (2, 'bob', 2, 'user'), (3, 'root', None, 'admin')):
            user = User(id=uid, username=name, email=f'{name}@e.com', player_id=pid, active=True, role=role)
            user.set_password('pw')
            _db.session.add(user)
        _db.session.add_all([Player(id=1, name='Alice'), Player(id=2, name='Bob'), ColorIdentity(name='G', amount=1)])
        _card('bolt', 'Lightning Bolt', price=2.0)
        _card('ring', 'Sol Ring', price=10.0)
        _card('elf', 'Llanowar Elves', price=0.5)
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
    app.config.pop('ENABLE_TRADING', None)


@pytest.fixture()
def parked(app, base):
    """Trading as the app has it now: switched off."""
    app.config['ENABLE_TRADING'] = False
    yield


def test_parked_trading_answers_404_and_hides_its_links(app, parked):
    entry = _entry('bolt', 'Lightning Bolt', 2, trade=1)
    _user(1).trade_visible = True
    _db.session.commit()
    client = _client(app, 1)
    for url in ('/trade/', '/trade/extras', '/trade/matches', '/trade/of/2'):
        assert client.get(url).status_code == 404, url
    assert client.post('/trade/visibility', data={'visible': '1'}).status_code == 404
    page = client.get(f'/collection/entry/{entry.id}/edit').get_data(as_text=True)
    assert 'entry-trade-form' not in page and 'id="nav-trade"' not in page
    assert _db.session.get(E, entry.id).for_trade_count == 1                # the data stays


def test_parked_trading_hides_the_link_on_the_player_page(app, parked):
    _user(1).trade_visible = True
    _db.session.commit()
    html = _client(app, 2).get('/user/1').get_data(as_text=True)
    assert 'mds-trade-link' not in html and '/trade/of/1' not in html


def _user(uid):
    return _db.session.get(User, uid)


def _client(app, uid):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_user(uid))


def _claim(card_id, count, deck_id=1, name='Elves'):
    _db.session.add(Deck(id=deck_id, name=name, commander='Leader', player_id=1, active=True, color_identity='G'))
    _db.session.flush()
    board = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == 'main'))
    _db.session.add(DeckComponent(deck_id=deck_id, card_id=card_id, name='x', count=count, board_id=board.id,
                                  in_deck=True, physical_status='in_deck', physical_finish='Normal',
                                  physical_language='EN'))
    _db.session.commit()


# --- marking copies ----------------------------------------------------------------------------------

def test_the_trade_count_is_read_as_at_most_the_copies_owned(app, base):
    entry = _entry('bolt', 'Lightning Bolt', count=3, trade=5)         # something lowered the count meanwhile
    assert svc.effective(entry) == 3
    assert svc.trade_rows(1, owner=True)[0]['count'] == 3


def test_set_for_trade_checks_the_range_and_the_owner(app, base):
    entry = _entry('bolt', 'Lightning Bolt', count=3)
    svc.set_for_trade(1, entry.id, 2)
    assert entry.for_trade_count == 2
    svc.set_for_trade(1, entry.id, 0)
    assert svc.trade_rows(1, owner=True) == []
    for bad in (4, -1, 'x', ''):
        with pytest.raises(svc.TradeError):
            svc.set_for_trade(1, entry.id, bad)
    with pytest.raises(svc.TradeError):
        svc.set_for_trade(2, entry.id, 1)                                # Bob cannot touch Alice's entry


def test_the_number_of_trade_lines_is_limited(app, base, monkeypatch):
    monkeypatch.setattr(svc, 'TRADE_LINES_MAX', 1)
    a, b = _entry('bolt', 'Lightning Bolt', 2), _entry('ring', 'Sol Ring', 2, finish='Foil')
    svc.set_for_trade(1, a.id, 1)
    svc.set_for_trade(1, a.id, 2)                                        # the same line again is fine
    with pytest.raises(svc.TradeError):
        svc.set_for_trade(1, b.id, 1)


def test_traded_away_removes_copies_and_the_entry_at_zero(app, base):
    entry = _entry('bolt', 'Lightning Bolt', count=3, trade=2)
    result = svc.traded_away(1, entry.id, 1)
    assert result == {'name': 'Lightning Bolt', 'copies': 1, 'removed': False}
    assert (entry.count, entry.for_trade_count) == (2, 1)
    with pytest.raises(svc.TradeError):
        svc.traded_away(1, entry.id, 2)                                  # only 1 is for trade
    entry_id = entry.id
    svc.traded_away(1, entry_id, 1)
    assert (entry.count, entry.for_trade_count) == (1, 0)
    only = _entry('ring', 'Sol Ring', count=1, trade=1)
    assert svc.traded_away(1, only.id, 1)['removed']
    assert _db.session.get(E, only.id) is None


# --- extras ------------------------------------------------------------------------------------------

def test_extras_go_on_the_list_after_a_preview(app, base):
    _entry('bolt', 'Lightning Bolt', 4)
    _entry('elf', 'Llanowar Elves', 2)
    _claim('elf', 2)                                                      # the deck uses both elves
    plan = svc.extras_plan(1)
    assert [p['name'] for p in plan] == ['Lightning Bolt'] and plan[0]['to_add'] == 4
    assert svc.trade_rows(1, owner=True) == []                            # the preview changed nothing
    assert svc.apply_extras(1, ['o-lightning-bolt']) == {'cards': 1, 'copies': 4}
    assert svc.extras_plan(1) == []                                       # nothing left to add
    assert svc.trade_rows(1, owner=True)[0]['count'] == 4


def test_apply_extras_only_takes_the_chosen_cards(app, base):
    _entry('bolt', 'Lightning Bolt', 2)
    _entry('ring', 'Sol Ring', 1)
    assert svc.apply_extras(1, ['o-sol-ring']) == {'cards': 1, 'copies': 1}
    assert [r['name'] for r in svc.trade_rows(1, owner=True)] == ['Sol Ring']


def test_a_trade_copy_used_by_a_deck_shows_a_warning(app, base):
    entry = _entry('elf', 'Llanowar Elves', 2)
    _claim('elf', 2)
    svc.set_for_trade(1, entry.id, 1)
    row = svc.trade_rows(1, owner=True)[0]
    assert row['deck_warning'] == ['Elves']
    assert 'deck_warning' not in svc.trade_rows(1, owner=False)[0]


# --- the want list -----------------------------------------------------------------------------------

def test_only_the_general_wishlist_and_offered_items_are_shown(app, base):
    _want(1, 'bolt', offered=True)
    hidden = _want(1, 'ring', offered=False)
    _claim('elf', 1)
    _want(1, 'elf', deck_id=1)                                            # an acquire list of a deck: not a want
    assert [r['name'] for r in svc.want_rows(1, owner=False)] == ['Lightning Bolt']
    assert [r['name'] for r in svc.want_rows(1, owner=True)] == ['Lightning Bolt', 'Sol Ring']
    assert svc.set_offered(1, [hidden.id], True) == 1
    assert len(svc.want_rows(1, owner=False)) == 2
    assert svc.set_offered(2, [hidden.id], False) == 0                    # not Bob's item


# --- visibility --------------------------------------------------------------------------------------

def test_the_lists_are_private_by_default(app, base):
    _entry('bolt', 'Lightning Bolt', 2, trade=2, location='Secret box', notes='my note', price=0.5)
    assert not svc.may_see(_user(1), _user(2))
    assert svc.may_see(_user(1), _user(1)) and svc.may_see(_user(1), _user(3))
    assert _client(app, 2).get('/trade/of/1').status_code == 404


def test_visible_lists_show_no_private_fields(app, base):
    _entry('bolt', 'Lightning Bolt', 2, trade=2, location='Secret box', notes='my note', price=0.5)
    _want(1, 'ring')
    _user(1).trade_visible = True
    _db.session.commit()
    html = _client(app, 2).get('/trade/of/1').get_data(as_text=True)
    assert 'Lightning Bolt' in html and 'Sol Ring' in html
    for private in ('Secret box', 'my note', '0.50', 'trade-admin-badge'):
        assert private not in html


def test_an_admin_sees_a_private_list_with_a_badge(app, base):
    _entry('bolt', 'Lightning Bolt', 2, trade=2)
    html = _client(app, 3).get('/trade/of/1').get_data(as_text=True)
    assert 'Lightning Bolt' in html and 'trade-admin-badge' in html


def test_the_owner_is_sent_to_the_own_page(app, base):
    r = _client(app, 1).get('/trade/of/1')
    assert r.status_code == 302 and r.headers['Location'].endswith('/trade/')


def test_the_owner_switches_visibility(app, base):
    client = _client(app, 1)
    client.post('/trade/visibility', data={'visible': '1'})
    assert _user(1).trade_visible
    client.post('/trade/visibility', data={})
    assert not _user(1).trade_visible


# --- matches -----------------------------------------------------------------------------------------

def test_matches_use_the_card_and_respect_finish_and_language_of_the_want(app, base):
    _want(1, 'bolt')                                                      # Alice wants any Lightning Bolt
    _want(1, 'ring', finish='Foil')                                       # and a foil Sol Ring
    _entry('bolt', 'Lightning Bolt', 2, trade=2, player_id=2)
    _entry('ring', 'Sol Ring', 1, trade=1, player_id=2)                   # not foil: no match
    _entry('elf', 'Llanowar Elves', 3, trade=3, player_id=1)              # Alice offers elves
    _want(2, 'elf', language='DE')                                        # Bob wants German elves: no match
    _user(2).trade_visible = True
    _db.session.commit()
    result = svc.matches(_user(1))
    assert len(result) == 1 and result[0]['name'] == 'Bob'
    assert [p['want']['name'] for p in result[0]['they_have']] == ['Lightning Bolt']
    assert result[0]['they_have_value'] == 4.0 and result[0]['i_have'] == []
    _entry('ring', 'Sol Ring', 1, finish='Foil', trade=1, player_id=2)
    assert {p['want']['name'] for p in svc.matches(_user(1))[0]['they_have']} == {'Lightning Bolt', 'Sol Ring'}


def test_a_private_list_gives_no_matches(app, base):
    _want(1, 'bolt')
    _entry('bolt', 'Lightning Bolt', 2, trade=2, player_id=2)
    assert svc.matches(_user(1)) == []


def test_the_pages_render(app, base):
    _entry('bolt', 'Lightning Bolt', 2, trade=1)
    _want(1, 'ring')
    client = _client(app, 1)
    for url in ('/trade/', '/trade/extras', '/trade/matches'):
        assert client.get(url).status_code == 200
    assert 'Lightning Bolt' in client.get('/trade/').get_data(as_text=True)


# --- routes ------------------------------------------------------------------------------------------

def test_every_trade_route_needs_a_login(app, base):
    client = app.test_client()
    for url in ('/trade/', '/trade/extras', '/trade/matches', '/trade/of/1'):
        r = client.get(url)
        assert r.status_code == 302 and '/auth/login' in r.headers['Location']
    for url in ('/trade/visibility', '/trade/offered', '/trade/extras', '/trade/entry/1', '/trade/entry/1/traded'):
        r = client.post(url)
        assert r.status_code == 302 and '/auth/login' in r.headers['Location']


def test_another_user_cannot_change_an_entry(app, base):
    entry = _entry('bolt', 'Lightning Bolt', 3)
    _db.session.commit()
    _client(app, 2).post(f'/trade/entry/{entry.id}', data={'count': '2'})
    assert _db.session.get(E, entry.id).for_trade_count == 0
    _client(app, 2).post(f'/trade/entry/{entry.id}/traded', data={'count': '1'})
    assert _db.session.get(E, entry.id).count == 3


def test_the_owner_changes_and_trades_away(app, base):
    entry = _entry('bolt', 'Lightning Bolt', 3)
    _db.session.commit()
    own = _client(app, 1)
    own.post(f'/trade/entry/{entry.id}', data={'count': '2'})
    assert _db.session.get(E, entry.id).for_trade_count == 2
    own.post(f'/trade/entry/{entry.id}/traded', data={'count': '1'})
    assert (_db.session.get(E, entry.id).count, _db.session.get(E, entry.id).for_trade_count) == (2, 1)


def test_the_offered_form_hides_unchecked_items(app, base):
    a, b = _want(1, 'bolt'), _want(1, 'ring')
    _db.session.commit()
    _client(app, 1).post('/trade/offered', data={'shown_id': [a.id, b.id], 'offered_id': [a.id]})
    assert _db.session.get(AcquireItem, a.id).offered and not _db.session.get(AcquireItem, b.id).offered


def test_the_edit_page_of_an_entry_has_the_trade_form(app, base):
    entry = _entry('bolt', 'Lightning Bolt', 3, trade=1)
    _db.session.commit()
    html = _client(app, 1).get(f'/collection/entry/{entry.id}/edit').get_data(as_text=True)
    assert 'entry-trade-form' in html


# --- backup ------------------------------------------------------------------------------------------

def test_the_backup_holds_trade_marks_and_offered_flags(app, base):
    from app.services.backup_service import build_backup
    _entry('bolt', 'Lightning Bolt', 3, trade=2)
    _want(1, 'ring', offered=False)
    _db.session.commit()
    data = build_backup(_user(1))
    assert data['collection']['entries'][0]['for_trade'] == 2
    assert data['acquire'][0]['offered'] is False


def test_a_restore_puts_the_trade_marks_back_and_never_changes_visibility(app, base):
    from app.services import backup_service, restore_service
    entry = _entry('bolt', 'Lightning Bolt', 3, trade=2, location='Box')
    item = _want(1, 'ring', offered=False)
    _user(1).trade_visible = True
    _db.session.commit()
    data = backup_service.build_backup(_user(1))
    entry.for_trade_count = 0
    _db.session.delete(item)
    _user(1).trade_visible = False
    _db.session.commit()
    restore_service.apply(_user(1), data, 'merge')
    _db.session.commit()
    marked = _db.session.scalars(sa.select(E).where(E.player_id == 1, E.scryfall_id == 'bolt')).all()
    assert sum(svc.effective(e) for e in marked) == 2
    assert [(a.offered) for a in _db.session.scalars(sa.select(AcquireItem).where(AcquireItem.player_id == 1))] == [False]
    assert not _user(1).trade_visible
