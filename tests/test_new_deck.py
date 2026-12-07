"""New deck screen: suggestions for commander and partner, and the colour identity as the sum of both."""
import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardFace, Color, ColorComponent, ColorIdentity, Deck,
                        DeckBoard, DeckComponent, DeckEvent, Player, User)
from app.services import card_name_index
from app.services.deck_edit_service import DeckEditError, create_deck, identity_of

MODELS = (AuditLog, DeckEvent, DeckComponent, DeckBoard, Deck, CardColorIdentity, CardFace, Card, ColorComponent,
          Color, ColorIdentity, User, Player)

COLORS = (('White', 'W'), ('Blue', 'U'), ('Black', 'B'), ('Red', 'R'), ('Green', 'G'), ('Colorless', 'C'))
IDENTITIES = {'Colorless': [], 'Izzet': ['Blue', 'Red'], 'Dimir': ['Blue', 'Black'], 'Grixis': ['Blue', 'Black', 'Red'],
              'Mono-Green': ['Green']}


def _card(id, name, identity=''):
    card = Card(id=id, oracle_id='o-' + id, name=name, type_line='Legendary Creature', layout='normal', set_code='x',
                set_name='X', rarity='rare')
    card.color_identity = [CardColorIdentity(color=c) for c in identity]
    card.faces = [CardFace(face_index=0, name=name, image_uri=f'https://img/{id}.jpg')]
    _db.session.add(card)


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        user = User(id=1, username='alice', email='a@e.com', player_id=1, active=True, role='user')
        user.set_password('pw')
        _db.session.add_all([user, Player(id=1, name='Alice')])
        _db.session.add_all([Color(name=n, abbreviation=a, img=f'/img/{a}.svg') for n, a in COLORS])
        _db.session.add_all([ColorIdentity(name=n, amount=len(c)) for n, c in IDENTITIES.items()])
        _db.session.flush()
        _db.session.add_all([ColorComponent(color_identity=n, color=c) for n, cs in IDENTITIES.items() for c in cs])
        _card('niv', 'Niv-Mizzet, Parun', 'UR')
        _card('kraum', 'Kraum, Ludevic\'s Opus', 'UR')
        _card('tymna', 'Tymna the Weaver', 'WB')
        _card('thrasios', 'Thrasios, Triton Hero', 'GU')
        _card('vial', 'Vial Smasher the Fierce', 'BR')
        _card('talrand', 'Talrand, Sky Summoner', 'U')
        _card('ashnod', 'Ashnod, Flesh Mechanist')
        _card('lord', 'Elf Lord', 'G')
        _db.session.commit()
        card_name_index.reset_cache()
        yield
        card_name_index.reset_cache()
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _client(app):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, 1))


def test_the_identity_is_the_sum_of_commander_and_partner(app, base):
    assert identity_of('Niv-Mizzet, Parun')['name'] == 'Izzet'
    assert identity_of('Niv-Mizzet, Parun', 'Talrand, Sky Summoner')['name'] == 'Izzet'    # blue adds nothing
    # Izzet + a black-red partner: blue, red and black.
    found = identity_of('Kraum, Ludevic\'s Opus', 'Vial Smasher the Fierce')
    assert found['letters'] == 'UBR' and found['name'] == 'Grixis'
    assert identity_of('Ashnod, Flesh Mechanist')['name'] == 'Colorless'
    assert identity_of('Nobody At All')['name'] is None and identity_of('Nobody At All')['known'] == [False]


def test_a_deck_gets_the_summed_identity_when_none_is_given(app, base):
    deck = create_deck(_db.session.get(User, 1), name='Grix', commander="Kraum, Ludevic's Opus",
                       partner='Vial Smasher the Fierce')
    assert deck.color_identity == 'Grixis'
    with pytest.raises(DeckEditError):       # white and black has no row in this test's identities
        create_deck(_db.session.get(User, 1), name='Nope', commander='Tymna the Weaver')


def test_the_identity_route_and_the_suggestions(app, base):
    client = _client(app)
    data = client.get('/decks/new/identity', query_string={'commander': "Kraum, Ludevic's Opus",
                                                           'partner': 'Vial Smasher the Fierce'}).get_json()
    assert data['name'] == 'Grixis' and data['letters'] == 'UBR' and data['unknown'] == []
    bad = client.get('/decks/new/identity', query_string={'commander': 'Elf Lord', 'partner': 'Zzzz'}).get_json()
    assert bad['name'] is None and bad['unknown'] == ['partner']
    names = client.get('/decks/new/suggest', query_string={'q': 'niv miz'}).get_json()['names']
    assert names and names[0] == 'Niv-Mizzet, Parun'


def test_the_page_is_for_logged_in_users_only(app, base):
    anonymous = app.test_client()
    for path in ('/decks/new', '/decks/new/suggest?q=elf', '/decks/new/identity'):
        assert anonymous.get(path).status_code in (301, 302, 401)


def test_the_page_and_creating_without_an_identity(app, base):
    client = _client(app)
    html = client.get('/decks/new').get_data(as_text=True)
    assert 'id="dn-commander"' in html and 'id="dn-partner"' in html and 'name="color_identity"' not in html
    r = client.post('/decks/new', data={'name': 'Two', 'commander': "Kraum, Ludevic's Opus",
                                        'partner': 'Vial Smasher the Fierce', 'format': 'Commander',
                                        'visibility': 'site'})
    assert r.status_code == 302
    assert _db.session.scalar(sa.select(Deck.color_identity).where(Deck.name == 'Two')) == 'Grixis'


def _commander_lines(deck_id):
    return sorted((l.name, l.count) for l in _db.session.scalars(
        sa.select(DeckComponent).join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(DeckComponent.deck_id == deck_id, DeckBoard.kind == 'commander')))


def test_the_chosen_commander_and_partner_are_cards_on_the_commander_board(app, base):
    deck = create_deck(_db.session.get(User, 1), name='Cards', commander="Kraum, Ludevic's Opus",
                       partner='Vial Smasher the Fierce')
    _db.session.commit()
    assert _commander_lines(deck.id) == [("Kraum, Ludevic's Opus", 1), ('Vial Smasher the Fierce', 1)]
    assert deck.image_uri == 'https://img/kraum.jpg'          # the commander's image, not the partner's
    alone = create_deck(_db.session.get(User, 1), name='Alone', commander='Elf Lord')
    _db.session.commit()
    assert _commander_lines(alone.id) == [('Elf Lord', 1)]


def test_a_pasted_list_with_the_commander_does_not_count_it_twice(app, base):
    from app.services.decklist_import_service import apply_import, build_preview
    user = _db.session.get(User, 1)
    deck = create_deck(user, name='Pasted', commander='Elf Lord')
    _db.session.commit()
    text = 'Commander\n1 Elf Lord\n\nDeck\n1 Tymna the Weaver\n'
    preview = build_preview(deck, user, text, 'add')
    elf = next(r for r in preview['rows'] if r['name'] == 'Elf Lord')
    assert elf['status'] == 'existing' and elf['default_choice'] == 'keep'
    apply_import(deck, user, text, 'add')
    _db.session.commit()
    assert _commander_lines(deck.id) == [('Elf Lord', 1)]
