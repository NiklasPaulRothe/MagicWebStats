"""Card packages, design pass: the check of a package (legality and copies), the tiles of the overview, the
package page as stacks, table or list, the add-to-deck preview, export, − / + and card suggestions."""
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColor, CardColorIdentity, CardFace, CardLegality, CardPackage,
                        CardPackageLine, ColorIdentity, Deck, DeckBoard, DeckComponent, DeckComponentCategory,
                        DeckEvent, FormatBan, Player, PlayerCollectionCard, User)
from app.services import card_name_index
from app.services import sharing_service as svc
from app.services.format_rules_service import Context, Line, evaluate_cards
from app.services.package_view_service import export_text, package_view, tiles

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, DeckBoard, Deck, CardPackageLine, CardPackage,
          PlayerCollectionCard, CardLegality, CardColor, CardColorIdentity, CardFace, Card, User, Player,
          ColorIdentity)


def _card(id, name, identity='', type_line='Instant', price=None, cmc=1, legal='legal', text=''):
    card = Card(id=id, oracle_id='o-' + id, name=name, type_line=type_line, layout='normal', set_code='x',
                set_name='X', rarity='common', released_at=date(2020, 1, 1), lang='en', price_eur=price, cmc=cmc,
                oracle_text=text)
    card.color_identity = [CardColorIdentity(color=c) for c in identity]
    card.colors = [CardColor(color=c) for c in identity]
    card.faces = [CardFace(face_index=0, name=name, image_uri=f'https://img/large/{id}.jpg')]
    card.legalities = [CardLegality(format='commander', status=legal)]
    _db.session.add(card)


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS + (FormatBan,):
            _db.session.query(m).delete()
        _db.session.commit()
        for uid, name, pid in ((1, 'alice', 1), (2, 'bob', 2)):
            user = User(id=uid, username=name, email=f'{name}@e.com', player_id=pid, active=True, role='user')
            user.set_password('pw')
            _db.session.add(user)
        _db.session.add_all([Player(id=1, name='Alice'), Player(id=2, name='Bob'), ColorIdentity(name='G', amount=1)])
        _card('growth', 'Rampant Growth', 'G', 'Sorcery', price=0.5, cmc=2)
        _card('ring', 'Sol Ring', '', 'Artifact', price=1.5, cmc=1)
        _card('crypt', 'Mana Crypt', '', 'Artifact', price=150.0, cmc=0, legal='banned')
        _card('bolt', 'Lightning Bolt', 'R', 'Instant', price=1.0, cmc=1)
        _card('forest', 'Forest', 'G', 'Basic Land — Forest', price=0.1, cmc=0)
        _db.session.add(Deck(id=1, name='Elves', commander='Leader', player_id=1, active=True, color_identity='G'))
        _db.session.add(PlayerCollectionCard(player_id=1, card_id='growth', scryfall_id='growth', finish='Normal',
                                             condition='NM', language='EN', name='Rampant Growth', count=1))
        _db.session.commit()
        card_name_index.reset_cache()
        yield
        card_name_index.reset_cache()
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _user(uid):
    return _db.session.get(User, uid)


def _client(app, uid=None):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_user(uid)) if uid else app.test_client()


def _package(fmt='Commander', public=False, uid=1):
    package = svc.create_package(_user(uid), 'Ramp', 'Green ramp', fmt, public)
    svc.add_line(package, _user(uid), 'Rampant Growth', 1, 'Ramp')
    svc.add_line(package, _user(uid), 'Sol Ring', 2, 'Rocks')
    svc.add_line(package, _user(uid), 'Forest', 5)
    _db.session.commit()
    return package


# --- the check ------------------------------------------------------------------------------

def L(id, name, count=1, type_line='Instant', status='legal', text=''):
    return Line(component_id=id, name=name, count=count, board_kind='main', counts_deck=True, oracle_id='o-' + name,
                type_line=type_line, oracle_text=text, status=status)


def test_a_commander_package_is_checked_for_legality_and_copies_only():
    lines = [L(1, 'Sol Ring', 2), L(2, 'Forest', 30, 'Basic Land — Forest'), L(3, 'Mana Crypt', status='banned'),
             L(4, 'Persistent Petitioners', 12, 'Creature', text='A deck can have any number of cards named Persistent Petitioners.'),
             L(5, 'Bolt', status='not_legal')]
    result = evaluate_cards('Commander', lines, Context(format='Commander'))
    assert sorted(f['code'] for f in result['findings']) == ['banned', 'copies', 'not_legal']
    assert result['problems'] == 3 and result['by_line'][1] == ['Sol Ring: 2 copies, at most 1 allowed.']
    # A part of a deck: no size, no commander.
    assert 'deck_size' not in {f['code'] for f in result['findings']}


def test_any_format_is_not_checked():
    assert evaluate_cards('', [L(1, 'Sol Ring', 9)], Context(format=''))['has_rules'] is False


def test_a_modern_package_allows_four_copies():
    result = evaluate_cards('Modern', [L(1, 'Bolt', 4), L(2, 'Other', 5)], Context(format='Modern'))
    assert [f['code'] for f in result['findings']] == ['copies'] and result['findings'][0]['lines'] == [2]


# --- what the pages show -----------------------------------------------------------------------

def test_the_package_view_resolves_the_cards(app, base):
    view = package_view(_package(), _user(1))
    entries = {e['name']: e for e in view['entries']}
    assert entries['Rampant Growth']['image'] == 'https://img/large/growth.jpg'
    assert entries['Rampant Growth']['type_group'] == 'Sorcery' and entries['Rampant Growth']['categories'] == ['Ramp']
    assert entries['Sol Ring']['price_total'] == 3.0 and entries['Sol Ring']['rule_notes']
    assert entries['Rampant Growth']['owned'] == 1 and entries['Rampant Growth']['owned_enough']
    assert entries['Forest']['rule_notes'] == []                        # basics: any number
    assert view['identity'] == 'G'                                      # from the cards, no commander involved
    assert view['totals'] == {'cards': 8, 'lines': 3, 'price': 4.0, 'unpriced': 0, 'owned': 1}
    assert view['rules']['problems'] == 1 and view['cover'] and view['facts']['curve'][1:3] == [2, 1]


def test_tiles_for_own_and_public_packages(app, base):
    mine = _package()
    other = svc.create_package(_user(2), 'Burn', None, None, True)
    svc.add_line(other, _user(2), 'Lightning Bolt', 4)
    _db.session.commit()
    t = {x['name']: x for x in tiles([mine, other], _user(1))}
    assert t['Ramp']['problems'] == 1 and t['Ramp']['has_rules'] and 'sol ring' in t['Ramp']['search']
    assert t['Burn']['has_rules'] is False and t['Burn']['owner'] == 'bob' and t['Burn']['identity'] == 'R'


def test_the_export_is_a_list_that_can_be_pasted_back(app, base):
    assert export_text(_package()) == '5 Forest\n1 Rampant Growth [Ramp]\n2 Sol Ring [Rocks]\n'


# --- the pages ---------------------------------------------------------------------------------

def test_the_overview_shows_tiles(app, base):
    _package()
    html = _client(app, 1).get('/packages/').get_data(as_text=True)
    assert 'class="pk-tile"' in html and 'Ramp' in html and '1 problem' in html and 'id="pk-new-modal"' in html
    assert 'How the tiles read' not in html


@pytest.mark.parametrize('view', ['stacks', 'table', 'list'])
def test_the_package_page_in_every_view(app, base, view):
    package = _package()
    html = _client(app, 1).get(f'/packages/{package.id}?view={view}&group=type').get_data(as_text=True)
    assert 'Sol Ring' in html and 'Rampant Growth' in html and 'package-add' in html
    assert 'id="package-rules"' in html and 'Sol Ring: 2 copies, at most 1 allowed.' in html
    assert 'id="pk-add-modal"' in html and 'Package facts' in html


def test_another_user_sees_a_public_package_read_only(app, base):
    package = _package(public=True)
    html = _client(app, 2).get(f'/packages/{package.id}').get_data(as_text=True)
    assert 'package-copy' in html and 'package-add' not in html and 'package-settings' not in html


def test_the_add_preview(app, base):
    package = _package()
    from app.services.deck_card_service import add_card
    add_card(_db.session.get(Deck, 1), _user(1), 'Sol Ring')
    _db.session.commit()
    d = _client(app, 1).get(f'/packages/{package.id}/preview?deck_id=1').get_json()
    assert d['ok'] and d['already'] == ['Sol Ring'] and d['new'] == ['Forest', 'Rampant Growth']
    assert d['outside'] == [] and [b['kind'] for b in d['boards']].count('commander') == 0


def test_the_add_preview_is_for_own_decks(app, base):
    package = _package(public=True)
    assert _client(app, 2).get(f'/packages/{package.id}/preview?deck_id=1').status_code == 403


def test_adding_from_the_package_page_goes_to_the_deck(app, base):
    package = _package()
    r = _client(app, 1).post(f'/packages/{package.id}/to-deck', data={'deck_id': '1', 'next': 'overview'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/decks/overview/1')


def test_plus_and_minus_on_a_card(app, base):
    package = _package()
    line = next(ln for ln in package.lines if ln.name == 'Sol Ring')
    client = _client(app, 1)
    client.post(f'/packages/{package.id}/lines/{line.id}/step', data={'delta': '1'})
    assert _db.session.get(CardPackageLine, line.id).count == 3
    client.post(f'/packages/{package.id}/lines/{line.id}/step', data={'delta': '-1'})
    client.post(f'/packages/{package.id}/lines/{line.id}/step', data={'delta': '-1'})
    client.post(f'/packages/{package.id}/lines/{line.id}/step', data={'delta': '-1'})
    assert _db.session.get(CardPackageLine, line.id) is None                 # at zero the card leaves


def test_export_and_suggest_routes(app, base):
    package = _package()
    client = _client(app, 1)
    r = client.get(f'/packages/{package.id}/export')
    assert r.status_code == 200 and 'attachment' in r.headers['Content-Disposition'] and b'2 Sol Ring [Rocks]' in r.data
    assert client.get('/packages/card-suggest?q=sol rnig').get_json()['names'][0] == 'Sol Ring'


def test_the_new_routes_need_a_login(app, base):
    package = _package()
    client = _client(app)
    for url in (f'/packages/{package.id}/preview?deck_id=1', f'/packages/{package.id}/export',
                '/packages/card-suggest?q=sol'):
        r = client.get(url)
        assert r.status_code in (301, 302) and '/login' in r.headers['Location'], url
    r = client.post(f'/packages/{package.id}/lines/1/step', data={'delta': '1'})
    assert r.status_code in (301, 302)
