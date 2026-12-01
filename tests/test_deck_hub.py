"""Design pass: the deck hub (header and tabs) on every deck page, the My Decks tree and the collection chips."""
import pytest
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, ColorIdentity, Deck, DeckBoard, DeckComponent, DeckEvent, DeckFolder, Player, User)
from app.services import deck_hub_service as svc

MODELS = (AuditLog, DeckEvent, DeckComponent, DeckBoard, Deck, DeckFolder, User, Player, ColorIdentity)

PAGES = ('/decks/overview/{id}', '/decks/{id}', '/decks/{id}/analysis', '/decks/{id}/versions',
         '/decks/{id}/history', '/decks/{id}/edit', '/decks/{id}/cards/edit', '/decks/{id}/boards')


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        for uid, name in ((1, 'alice'), (2, 'bob')):
            user = User(id=uid, username=name, email=f'{name}@e.com', player_id=uid, active=True, role='user')
            user.set_password('pw')
            _db.session.add(user)
        _db.session.add_all([Player(id=1, name='Alice'), Player(id=2, name='Bob'), ColorIdentity(name='G', amount=1),
                             DeckFolder(id=1, player_id=1, name='Graveyard')])
        _db.session.add_all([
            Deck(id=1, name='Elves', commander='Leader', player_id=1, active=True, color_identity='G', folder_id=1),
            Deck(id=2, name='Secret', commander='Hidden Leader', player_id=1, active=True, color_identity='G',
                 visibility='private')])
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _client(app, uid):
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_db.session.get(User, uid))


def test_hub_data_for_the_owner(app, base):
    data = svc.hub(1, _db.session.get(User, 1))
    assert data['name'] == 'Elves' and data['owner'] and data['cards_visible'] and data['folder'] == 'Graveyard'
    assert data['games'] == 0 and data['version'] and not data['private']


def test_hub_is_none_for_an_unknown_deck(app, base):
    assert svc.hub(999, _db.session.get(User, 1)) is None


def test_art_crop_replaces_the_image_size():
    assert svc.art_crop('https://x/large/a.jpg') == 'https://x/art_crop/a.jpg'
    assert svc.art_crop(None) is None


@pytest.mark.parametrize('page', PAGES)
def test_every_deck_page_has_the_hub_for_the_owner(app, base, page):
    html = _client(app, 1).get(page.format(id=1)).get_data(as_text=True)
    assert 'id="deck-hub"' in html and 'hub-tabs' in html
    assert 'id="hub-add-cards"' in html and 'Settings' in html


def test_the_active_tab_matches_the_page(app, base):
    client = _client(app, 1)
    html = client.get('/decks/1/analysis').get_data(as_text=True)
    assert 'hub-tab is-active' in html and 'id="dv-analysis-link"' in html
    assert 'aria-current="page">Analysis' in html


def _hub(html):
    start = html.index('id="deck-hub"')
    return html[start:html.index('</section>', start)]


def test_another_user_gets_no_owner_tabs_and_no_card_tabs_for_a_private_deck(app, base):
    hub = _hub(_client(app, 2).get('/decks/2').get_data(as_text=True))
    assert 'hub-add-cards' not in hub and '>Settings<' not in hub and '>History<' not in hub
    assert '>Analysis<' not in hub and '>Cards<' not in hub             # the card list is private
    assert '>Statistics<' in hub


def test_another_user_sees_the_cards_tab_of_a_site_wide_deck(app, base):
    hub = _hub(_client(app, 2).get('/decks/1').get_data(as_text=True))
    assert '>Cards<' in hub and 'hub-add-cards' not in hub and '>Settings<' not in hub


def test_my_decks_has_the_folder_tree(app, base):
    html = _client(app, 1).get('/decks/mine').get_data(as_text=True)
    assert 'id="md-tree"' in html and 'Graveyard' in html and 'md-tree-link' in html


def test_collection_has_the_saved_view_chips(app, base):
    html = _client(app, 1).get('/collection').get_data(as_text=True)
    assert 'collection-view-chips' in html
