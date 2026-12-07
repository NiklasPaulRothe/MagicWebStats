"""Spec S12c: shared folders, collection visibility and card packages."""
import json
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardPackage, CardPackageLine, ColorIdentity, Deck,
                        DeckBoard, DeckComponent, DeckComponentCategory, DeckEvent, DeckFolder, Player,
                        PlayerCollectionCard, User)
from app.services import sharing_service as svc

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, DeckBoard, Deck, DeckFolder, CardPackageLine,
          CardPackage, PlayerCollectionCard, CardColorIdentity, Card, User, Player, ColorIdentity)


def _wipe():
    for m in MODELS:
        _db.session.query(m).delete()
    _db.session.commit()


def _card(id, name, identity='', type_line='Instant', price=None):
    card = Card(id=id, oracle_id='o-' + id, name=name, type_line=type_line, layout='normal', set_code='x',
                set_name='X', rarity='common', released_at=date(2020, 1, 1), lang='en', price_eur=price)
    card.color_identity = [CardColorIdentity(color=c) for c in identity]
    _db.session.add(card)


@pytest.fixture()
def base(app):
    """Alice (player 1) has folders and decks; Bob (player 2) is another user; Root is an admin."""
    with app.app_context():
        _wipe()
        for uid, name, pid, role in ((1, 'alice', 1, 'user'), (2, 'bob', 2, 'user'), (3, 'root', None, 'admin')):
            user = User(id=uid, username=name, email=f'{name}@e.com', player_id=pid, active=True, role=role)
            user.set_password('pw')
            _db.session.add(user)
        _db.session.add_all([Player(id=1, name='Alice'), Player(id=2, name='Bob'), ColorIdentity(name='G', amount=1)])
        _card('bolt', 'Lightning Bolt', 'R', price=1.0)
        _card('growth', 'Rampant Growth', 'G', type_line='Sorcery')
        _card('ring', 'Sol Ring', '', type_line='Artifact')
        _db.session.add_all([
            DeckFolder(id=1, player_id=1, name='Commander', shared=True),
            DeckFolder(id=2, player_id=1, name='Secret sub', parent_id=1, shared=False),
            DeckFolder(id=3, player_id=1, name='Shared sub', parent_id=1, shared=True),
            DeckFolder(id=4, player_id=1, name='Hidden', shared=False)])
        _db.session.add_all([
            Deck(id=1, name='Elves', commander='Leader', player_id=1, active=True, color_identity='G', folder_id=1),
            Deck(id=2, name='Private one', commander='Leader', player_id=1, active=True, color_identity='G',
                 folder_id=1, visibility='private'),
            Deck(id=3, name='Old one', commander='Leader', player_id=1, active=False, color_identity='G', folder_id=1),
            Deck(id=4, name='Bob deck', commander='Leader', player_id=2, active=True, color_identity='G')])
        _db.session.add(PlayerCollectionCard(player_id=1, card_id='bolt', scryfall_id='bolt', finish='Normal',
                                             condition='NM', language='EN', name='Lightning Bolt', count=4,
                                             location='Secret box', notes='my note', purchase_price=0.5))
        _db.session.commit()
        yield
        _db.session.rollback()
        _wipe()


def _user(uid):
    return _db.session.get(User, uid)


def _client(app, uid=None):
    app.test_client_class = FlaskLoginClient
    return app.test_client() if uid is None else app.test_client(user=_user(uid))


# --- shared folders ------------------------------------------------------------------------------

def test_others_see_site_wide_decks_and_archived_ones_marked(app, base):
    view = svc.folder_view(1, _user(2))
    names = {d['name']: d for d in view['decks']}
    assert set(names) == {'Elves', 'Old one'} and names['Old one']['archived']
    assert [f['name'] for f in view['subfolders']] == ['Shared sub']        # each folder has its own switch


def test_the_owner_sees_everything_with_marks(app, base):
    view = svc.folder_view(1, _user(1))
    assert {d['name'] for d in view['decks']} == {'Elves', 'Old one', 'Private one'}
    assert {f['name'] for f in view['subfolders']} == {'Secret sub', 'Shared sub'}
    assert next(d for d in view['decks'] if d['name'] == 'Private one')['private']


def test_a_folder_that_is_not_shared_is_not_found_for_others(app, base):
    with pytest.raises(svc.NotVisible):
        svc.folder_view(4, _user(2))
    with pytest.raises(svc.NotVisible):
        svc.folder_view(2, _user(2))
    assert svc.folder_view(4, _user(3))['folder'].id == 4                  # admins see it


def test_only_the_owner_shares_a_folder(app, base):
    with pytest.raises(svc.NotAllowed):
        svc.set_folder_shared(_db.session.get(DeckFolder, 4), _user(2), True)
    svc.set_folder_shared(_db.session.get(DeckFolder, 4), _user(1), True)
    assert _db.session.get(DeckFolder, 4).shared


def test_the_share_switch_and_the_folder_page(app, base):
    client = _client(app, 1)
    r = client.post('/decks/folders/4/shared', data=json.dumps({'shared': True}), content_type='application/json')
    assert r.status_code == 200 and r.get_json()['shared'] is True
    assert client.post('/decks/folders/4/shared', data=json.dumps({'shared': 'x'}),
                       content_type='application/json').status_code == 400


def test_another_user_cannot_switch_sharing(app, base):
    r = _client(app, 2).post('/decks/folders/4/shared', data=json.dumps({'shared': True}),
                             content_type='application/json')
    assert r.status_code == 403 and not _db.session.get(DeckFolder, 4).shared


def test_the_shared_folder_page_for_others(app, base):
    client = _client(app, 2)
    html = client.get('/decks/folders/1').get_data(as_text=True)
    assert 'Elves' in html and 'Old one' in html and 'Private one' not in html and 'Secret sub' not in html
    assert client.get('/decks/folders/4').status_code == 404


def test_the_player_page_lists_shared_folders(app, base):
    html = _client(app, 2).get('/user/1').get_data(as_text=True)
    assert 'mds-shared' in html and 'Commander' in html and 'Hidden' not in html


# --- collection visibility -----------------------------------------------------------------------

def test_a_collection_is_private_by_default(app, base):
    assert not svc.may_see_collection(_user(1), _user(2))
    assert svc.may_see_collection(_user(1), _user(1)) and svc.may_see_collection(_user(1), _user(3))
    assert _client(app, 2).get('/collection/of/1').status_code == 404


def test_a_visible_collection_is_read_only_without_private_fields(app, base):
    _user(1).collection_visible = True
    _db.session.commit()
    html = _client(app, 2).get('/collection/of/1?view=table').get_data(as_text=True)
    assert 'Lightning Bolt' in html and 'public-collection-totals' in html and '4.00' in html   # value shown
    for private in ('Secret box', 'my note', 'collection-bulk', 'collection_edit_entry', 'Import'):
        assert private not in html


def test_the_owner_switches_visibility(app, base):
    client = _client(app, 1)
    client.post('/collection/visibility', data={'visible': '1'})
    assert _user(1).collection_visible
    client.post('/collection/visibility', data={'visible': '0'})
    assert not _user(1).collection_visible


def test_the_player_page_links_a_visible_collection(app, base):
    _user(1).collection_visible = True
    _db.session.commit()
    assert 'mds-collection-link' in _client(app, 2).get('/user/1').get_data(as_text=True)


def test_an_admin_sees_a_private_collection_with_a_badge(app, base):
    html = _client(app, 3).get('/collection/of/1').get_data(as_text=True)
    assert 'collection-admin-badge' in html


def test_set_completion_on_the_read_only_page(app, base):
    _user(1).collection_visible = True
    _db.session.commit()
    assert 'public-sets' in _client(app, 2).get('/collection/of/1?sets=1').get_data(as_text=True)


# --- card packages -------------------------------------------------------------------------------

def _package(public=False):
    package = svc.create_package(_user(1), 'Ramp', 'Green ramp', 'Commander', public)
    svc.add_line(package, _user(1), 'Rampant Growth', 2, 'Ramp')
    svc.add_line(package, _user(1), 'Sol Ring')
    _db.session.commit()
    return package


def test_a_package_names_cards_and_has_a_colour_identity(app, base):
    package = _package()
    assert [(ln.name, ln.count, ln.category, ln.oracle_id) for ln in package.lines] == [
        ('Rampant Growth', 2, 'Ramp', 'o-growth'), ('Sol Ring', 1, None, 'o-ring')]
    assert svc.colour_identity(package) == 'G'
    svc.add_line(package, _user(1), 'Rampant Growth', 1)                     # the same card adds to its line
    assert package.lines[0].count == 3 and len(package.lines) == 2


def test_package_input_is_checked(app, base):
    with pytest.raises(svc.SharingError):
        svc.create_package(_user(1), '')
    with pytest.raises(svc.SharingError):
        svc.create_package(_user(1), 'x', fmt='Nonsense')
    package = _package()
    with pytest.raises(svc.SharingError):
        svc.add_line(package, _user(1), 'No Such Card')
    with pytest.raises(svc.SharingError):
        svc.add_line(package, _user(1), 'Sol Ring', 100)


def test_a_pasted_list_reports_unknown_lines(app, base):
    package = svc.create_package(_user(1), 'Burn')
    result = svc.add_list(package, _user(1), '4 Lightning Bolt [Removal]\n1 Nothing Like It\n')
    assert result['added'] == 1 and result['unknown'][0]['raw'] == '1 Nothing Like It'
    assert (package.lines[0].count, package.lines[0].category) == (4, 'Removal')


def test_a_private_package_is_hidden_from_others(app, base):
    package = _package()
    with pytest.raises(svc.NotVisible):
        svc.get_package(package.id, _user(2))
    assert svc.public_packages(_user(2)) == []
    assert _client(app, 2).get(f'/packages/{package.id}').status_code == 404


def test_others_see_and_copy_a_public_package_but_cannot_change_it(app, base):
    package = _package(public=True)
    assert [p['name'] for p in svc.public_packages(_user(2))] == ['Ramp']
    with pytest.raises(svc.NotAllowed):
        svc.add_line(package, _user(2), 'Sol Ring')
    copy = svc.copy_package(package, _user(2))
    _db.session.commit()
    assert copy.user_id == 2 and not copy.public and [ln.name for ln in copy.lines] == ['Rampant Growth', 'Sol Ring']
    svc.add_line(copy, _user(2), 'Lightning Bolt')
    assert len(package.lines) == 2                                           # the original is untouched


def test_adding_a_package_to_a_deck_merges_and_records_one_event(app, base):
    package = _package()
    deck = _db.session.get(Deck, 1)
    from app.services.deck_card_service import add_card
    add_card(deck, _user(1), 'Sol Ring')
    _db.session.commit()
    events = _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent).where(DeckEvent.deck_id == 1))
    result = svc.add_package_to_deck(package, deck, _user(1))
    _db.session.commit()
    assert result == {'added': 1, 'merged': 1, 'missing': 0}
    lines = {ln.name: ln for ln in _db.session.scalars(sa.select(DeckComponent).where(DeckComponent.deck_id == 1))}
    assert lines['Sol Ring'].count == 2 and lines['Rampant Growth'].count == 2
    assert [c.category for c in lines['Rampant Growth'].categories] == ['Ramp']
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent).where(DeckEvent.deck_id == 1)) == events + 1


def test_a_package_is_not_added_to_the_commander_zone_or_another_users_deck(app, base):
    from app.services.deck_edit_service import DeckEditError
    package = _package(public=True)
    commander = _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == 1, DeckBoard.kind == 'commander'))
    with pytest.raises(DeckEditError):
        svc.add_package_to_deck(package, _db.session.get(Deck, 1), _user(1), commander)
    with pytest.raises(DeckEditError):
        svc.add_package_to_deck(package, _db.session.get(Deck, 1), _user(2))


def test_the_package_pages(app, base):
    client = _client(app, 1)
    r = client.post('/packages/new', data={'name': 'Mana', 'format': ''})
    assert r.status_code == 302
    package = _db.session.scalar(sa.select(CardPackage).where(CardPackage.name == 'Mana'))
    client.post(f'/packages/{package.id}/lines', data={'name': 'Sol Ring', 'count': '1'})
    client.post(f'/packages/{package.id}/paste', data={'text': '2 Lightning Bolt'})
    html = client.get(f'/packages/{package.id}').get_data(as_text=True)
    assert 'Sol Ring' in html and 'Lightning Bolt' in html and 'package-add' in html
    r = client.post('/packages/to-deck', data={'package': str(package.id), 'deck_id': '1'})
    assert r.status_code == 302 and '/decks/1/cards/edit' in r.headers['Location']
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckComponent).where(DeckComponent.deck_id == 1)) == 2
    assert 'package-panel' in client.get('/decks/1/cards/edit').get_data(as_text=True)
    client.post(f'/packages/{package.id}/delete')
    assert _db.session.get(CardPackage, package.id) is None


def test_another_user_cannot_edit_a_public_package_through_the_pages(app, base):
    package = _package(public=True)
    assert _client(app, 2).post(f'/packages/{package.id}/lines', data={'name': 'Sol Ring'}).status_code == 403


def test_the_package_pages_need_a_login(app, base):
    for url in ('/packages/', '/collection/of/1', '/decks/folders/1'):
        r = _client(app).get(url)
        assert r.status_code in (301, 302) and '/login' in r.headers['Location']


def test_packages_are_in_the_backup(app, base):
    from app.services import backup_service, restore_service
    _package(public=True)
    data = json.loads(json.dumps(backup_service.build_backup(_user(1))))
    assert data['packages'][0]['name'] == 'Ramp' and len(data['packages'][0]['lines']) == 2
    restore_service.apply(_user(2), data, 'merge')
    _db.session.commit()
    restored = _db.session.scalar(sa.select(CardPackage).where(CardPackage.user_id == 2))
    assert restored.name == 'Ramp' and len(restored.lines) == 2
