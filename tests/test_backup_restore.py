"""Spec S12a: a user's own backup (JSON and zip) and the restore (preview, merge, override, replace)."""
import io
import json
import zipfile
from datetime import date

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (
    AcquireItem, Achievement, AuditLog, BoardTemplate, Card, CardColorIdentity, CardFace, CardTag,
    CollectionEntryTag, CollectionTag, CollectionView, ColorIdentity, Deck, DeckBoard, DeckComponent,
    DeckComponentCategory, DeckComponentTag, DeckEvent, DeckFolder, DeckSnapshot, DeckSnapshotBoard,
    DeckSnapshotLine, DeckTag, DeckVersionCard, DeckVersionHistory, DeckViewSettings, Game, Participant, Player,
    PlayerCollectionCard, SearchPreset, User)
from app.services import backup_service, restore_service
from app.services import deck_card_service as svc
from app.services.deck_service import version_change
from tests.split_helpers import STATS_MODELS, link_stats_decks

MODELS = (AuditLog, DeckEvent, DeckComponentTag, DeckComponentCategory, DeckComponent, Participant, Game,
          DeckSnapshotLine, DeckSnapshotBoard, DeckSnapshot, DeckVersionCard, DeckVersionHistory, *STATS_MODELS,
          DeckTag, AcquireItem, DeckViewSettings, SearchPreset, CardTag, DeckBoard, Deck, DeckFolder,
          CollectionEntryTag, CollectionTag, PlayerCollectionCard, CollectionView, BoardTemplate,
          CardColorIdentity, CardFace, Card, User, Player, ColorIdentity)


def _card(id, name, type_line, set_code='x', number='1'):
    _db.session.add(Card(id=id, oracle_id='o-' + id, name=name, type_line=type_line, layout='normal',
                         set_code=set_code, set_name=set_code.upper(), collector_number=number, rarity='common',
                         released_at=date(2020, 1, 1), lang='en'))


def _wipe():
    for m in MODELS:
        _db.session.query(m).delete()
    _db.session.commit()


@pytest.fixture()
def base(app):
    """Alice (player 1) has a deck in a folder with cards, marks, tags, a version, a snapshot, an achievement,
    a collection entry with a tag, a wishlist item and settings. Bob (player 2) has nothing."""
    with app.app_context():
        _wipe()
        alice = User(id=1, username='alice', email='a@e.com', player_id=1, active=True, role='user')
        alice.set_password('pw')
        bob = User(id=2, username='bob', email='b@e.com', player_id=2, active=True, role='user')
        bob.set_password('pw')
        admin = User(id=3, username='root', email='r@e.com', player_id=None, active=True, role='admin')
        admin.set_password('pw')
        _db.session.add_all([alice, bob, admin, Player(id=1, name='Alice'), Player(id=2, name='Bob'),
                             ColorIdentity(name='G', amount=1)])
        _card('forest', 'Forest', 'Basic Land — Forest')
        _card('leader', 'Leader', 'Legendary Creature — Elf')
        _card('elf', 'Llanowar Elves', 'Creature — Elf', 'abc', '7')
        folder = DeckFolder(id=1, player_id=1, name='Green')
        _db.session.add(folder)
        _db.session.add(DeckFolder(id=2, player_id=1, name='Elves', parent_id=1))
        _db.session.add(Deck(id=1, name='Elves', commander='Leader', player_id=1, active=True, color_identity='G',
                             folder_id=2, notes='Go wide', decklist='https://archidekt.com/decks/1/x',
                             decksite='archidekt', archidekt_id='1'))
        _db.session.add(Deck(id=2, name='Old', commander='Leader', player_id=1, active=False, color_identity='G'))
        _db.session.commit()
        link_stats_decks(1, 2)             # as after migration 027: the statistics decks hold games and achievements
        deck, user = _db.session.get(Deck, 1), _db.session.get(User, 1)
        deck.decklist, deck.decksite, deck.archidekt_id = None, None, None     # unlinked while editing
        _db.session.commit()
        svc.add_card(deck, user, 'Forest', quantity=10)
        svc.add_card(deck, user, 'Leader', board=_board(1, 'commander'))
        svc.add_card(deck, user, 'Llanowar Elves')
        _db.session.commit()
        elf = _line(1, 'Llanowar Elves')
        elf.physical_status, elf.physical_finish = 'in_deck', 'Foil'
        elf.categories = [DeckComponentCategory(category='Ramp', position=0)]
        tag = CardTag(user_id=1, deck_id=None, name='mana')
        _db.session.add(tag)
        _db.session.flush()
        _db.session.add(DeckComponentTag(deck_component_id=elf.id, tag_id=tag.id))
        _db.session.add(DeckTag(deck_id=1, tag='tribal', source='user'))
        _db.session.add(Achievement(deck_id=1, title='Win with 20 elves', description='', amount=1, achieved=0))
        version_change(deck, 'first')
        from app.services.deck_snapshot_service import create_snapshot
        create_snapshot(deck, user, 'before the rework')
        deck.decklist, deck.decksite, deck.archidekt_id = 'https://archidekt.com/decks/1/x', 'archidekt', '1'
        entry = PlayerCollectionCard(player_id=1, card_id='elf', scryfall_id='elf', finish='Foil', condition='NM',
                                     language='EN', name='Llanowar Elves', set_code='abc', set_name='ABC',
                                     collector_number='7', count=3, location='Binder 1', purchase_price=1.5)
        _db.session.add(entry)
        _db.session.flush()
        ctag = CollectionTag(player_id=1, name='trade')
        _db.session.add(ctag)
        _db.session.flush()
        _db.session.add(CollectionEntryTag(entry_id=entry.id, tag_id=ctag.id))
        _db.session.add(AcquireItem(player_id=1, deck_id=None, card_id='forest', count=2))
        _db.session.add(BoardTemplate(user_id=1, name='Ideas', position=0))
        _db.session.add(CollectionView(user_id=1, name='Foils', settings={'finish': 'Foil'}))
        _db.session.add(SearchPreset(user_id=1, deck_id=1, name='Elf search', filters={'q': 'elf'}))
        _db.session.commit()
        yield
        _db.session.rollback()
        _wipe()


@pytest.fixture(autouse=True)
def _no_audit(monkeypatch):
    """The game service writes an audit row for the logged-in user; there is no request in these tests."""
    monkeypatch.setattr('app.services.game_service.write_audit_log', lambda *a, **k: None)


def _board(deck_id, kind):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))


def _line(deck_id, name):
    return _db.session.scalar(sa.select(DeckComponent).where(DeckComponent.deck_id == deck_id,
                                                             DeckComponent.name == name))


def _user(user_id):
    return _db.session.get(User, user_id)


def _client(app, user_id=None):
    app.test_client_class = FlaskLoginClient
    return app.test_client() if user_id is None else app.test_client(user=_user(user_id))


def _backup():
    return json.loads(json.dumps(backup_service.build_backup(_user(1))))


def _decks_of(player_id):
    return {d.name: d for d in _db.session.scalars(sa.select(Deck).where(Deck.player_id == player_id))}


# --- the backup ------------------------------------------------------------------------------------

def test_the_backup_holds_the_users_data(app, base):
    data = _backup()
    assert data['format'] == backup_service.FORMAT and data['version'] == backup_service.VERSION
    assert ['Green'] in data['folders'] and ['Green', 'Elves'] in data['folders']
    decks = {d['name']: d for d in data['decks']}
    assert set(decks) == {'Elves', 'Old'}
    elves = decks['Elves']
    assert elves['folder'] == ['Green', 'Elves'] and elves['notes'] == 'Go wide'
    assert elves['decklist'] == 'https://archidekt.com/decks/1/x'
    line = next(ln for ln in elves['lines'] if ln['name'] == 'Llanowar Elves')
    assert (line['status'], line['finish'], line['categories'], line['tags']) == ('in_deck', 'Foil', ['Ramp'], ['mana'])
    assert line['scryfall_id'] == 'elf'
    assert {b['kind'] for b in elves['boards']} >= {'main', 'commander'}
    assert elves['tags'] == [{'tag': 'tribal', 'source': 'user'}]
    assert elves['achievements'][0]['title'] == 'Win with 20 elves'
    assert elves['versions'][0]['comment'] == 'first' and elves['versions'][0]['cards']
    assert elves['snapshots'][0]['name'] == 'before the rework'
    entry = data['collection']['entries'][0]
    assert (entry['location'], entry['tags'], entry['purchase_price']) == ('Binder 1', ['trade'], '1.50')
    assert data['acquire'][0]['scryfall_id'] == 'forest' and data['acquire'][0]['deck'] is None
    assert data['settings']['board_templates'][0]['name'] == 'Ideas'
    assert data['settings']['card_tags'] == ['mana']
    assert data['settings']['search_presets'][0]['deck'] == 'Elves'
    assert data['collection']['views'][0]['name'] == 'Foils'


def test_the_backup_has_nothing_of_other_users(app, base):
    data = backup_service.build_backup(_user(2))
    assert data['decks'] == [] and data['collection']['entries'] == [] and data['acquire'] == []


def test_the_zip_is_readable_without_the_site(app, base):
    archive = zipfile.ZipFile(io.BytesIO(backup_service.build_zip(_user(1), 'moxfield')))
    names = set(archive.namelist())
    assert 'backup.json' in names and 'collection.csv' in names
    assert 'decks/Green/Elves/Elves.txt' in names
    assert 'decks/Archived/Old.txt' in names
    assert 'Llanowar Elves' in archive.read('decks/Green/Elves/Elves.txt').decode('utf-8')
    assert 'Binder 1' in archive.read('collection.csv').decode('utf-8')


def test_an_unknown_deck_file_format_falls_back_to_text(app, base):
    archive = zipfile.ZipFile(io.BytesIO(backup_service.build_zip(_user(1), 'nonsense')))
    assert 'Mainboard' in archive.read('decks/Green/Elves/Elves.txt').decode('utf-8')


# --- reading a file --------------------------------------------------------------------------------

@pytest.mark.parametrize('text', ['not json', '[]', '{"format": "other", "version": 1}',
                                  '{"format": "magicwebstats-backup", "version": 99}',
                                  '{"format": "magicwebstats-backup", "version": 1, "decks": {}}'])
def test_files_that_are_not_a_backup_are_refused(text):
    with pytest.raises(restore_service.RestoreError):
        restore_service.parse(text)


def test_a_file_that_is_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(restore_service, 'MAX_BYTES', 10)
    with pytest.raises(restore_service.RestoreError):
        restore_service.parse('{"format": "magicwebstats-backup", "version": 1}')


# --- restore into another user (round trip) -------------------------------------------------------

def test_the_preview_changes_nothing(app, base):
    result = restore_service.preview(_user(2), _backup(), 'merge')
    _db.session.rollback()
    assert result['decks_new'] == 2 and result['decks_existing'] == 0
    assert result['collection']['entries_new'] == 1 and result['folders_new'] == 2
    assert _decks_of(2) == {}


def test_a_round_trip_restores_everything(app, base):
    report = restore_service.apply(_user(2), _backup(), 'merge')
    _db.session.commit()
    assert sorted(report['created']) == ['Elves', 'Old'] and report['unknown'] == []
    decks = _decks_of(2)
    elves = decks['Elves']
    assert elves.notes == 'Go wide' and elves.decklist == 'https://archidekt.com/decks/1/x'  # the link is kept
    assert not decks['Old'].active
    assert [f.name for f in _db.session.scalars(sa.select(DeckFolder).where(DeckFolder.id == elves.folder_id))] == ['Elves']
    line = _line(elves.id, 'Llanowar Elves')
    assert (line.physical_status, line.physical_finish, line.card_id) == ('in_deck', 'Foil', 'elf')
    assert [c.category for c in line.categories] == ['Ramp']
    tag_names = set(_db.session.scalars(sa.select(CardTag.name).join(DeckComponentTag, DeckComponentTag.tag_id == CardTag.id)
                                        .where(DeckComponentTag.deck_component_id == line.id)))
    assert tag_names == {'mana'}
    assert _line(elves.id, 'Forest').count == 10
    assert _db.session.scalar(sa.select(DeckBoard.kind).join(DeckComponent, DeckComponent.board_id == DeckBoard.id)
                              .where(DeckComponent.id == _line(elves.id, 'Leader').id)) == 'commander'
    assert _db.session.scalar(sa.select(DeckTag.tag).where(DeckTag.deck_id == elves.id)) == 'tribal'
    assert _db.session.scalar(sa.select(Achievement.title).where(Achievement.deck_id == elves.id)) == 'Win with 20 elves'
    version = _db.session.scalar(sa.select(DeckVersionHistory).where(DeckVersionHistory.deck_id == elves.id))
    assert version.comment == 'first' and version.cards
    assert _db.session.scalar(sa.select(DeckSnapshot.name).where(DeckSnapshot.deck_id == elves.id)) == 'before the rework'
    entry = _db.session.scalar(sa.select(PlayerCollectionCard).where(PlayerCollectionCard.player_id == 2))
    assert (entry.count, entry.location, float(entry.purchase_price)) == (3, 'Binder 1', 1.5)
    assert _db.session.scalar(sa.select(AcquireItem.card_id).where(AcquireItem.player_id == 2)) == 'forest'
    assert _db.session.scalar(sa.select(BoardTemplate.name).where(BoardTemplate.user_id == 2)) == 'Ideas'
    assert _db.session.scalar(sa.select(SearchPreset.deck_id).where(SearchPreset.user_id == 2)) == elves.id
    assert _db.session.scalar(sa.select(CollectionView.name).where(CollectionView.user_id == 2)) == 'Foils'
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckEvent).where(
        DeckEvent.deck_id == elves.id, DeckEvent.kind == 'import')) == 1


def test_a_card_with_an_unknown_id_is_found_by_name(app, base):
    data = _backup()
    elves = next(d for d in data['decks'] if d['name'] == 'Elves')
    next(ln for ln in elves['lines'] if ln['name'] == 'Llanowar Elves')['scryfall_id'] = 'gone'
    elves['lines'].append({'board': 'Mainboard', 'scryfall_id': 'gone2', 'name': 'Nothing Like This', 'count': 1})
    preview = restore_service.preview(_user(2), data, 'merge')
    assert preview['unknown_total'] == 1
    report = restore_service.apply(_user(2), data, 'merge')
    assert _line(_decks_of(2)['Elves'].id, 'Llanowar Elves').card_id == 'elf'
    assert report['unknown'] == [{'deck': 'Elves', 'name': 'Nothing Like This'}]


def test_a_deck_with_an_unknown_colour_identity_is_not_restored(app, base):
    data = _backup()
    data['decks'][0]['color_identity'] = 'Rainbow'
    report = restore_service.apply(_user(2), data, 'merge')
    assert len(report['skipped']) == 1 and len(report['created']) == 1


# --- merge into the same user ---------------------------------------------------------------------

def test_an_existing_deck_is_skipped_by_default(app, base):
    data = _backup()
    svc.add_card(_db.session.get(Deck, 2), _user(1), 'Forest', quantity=1)
    _db.session.commit()
    report = restore_service.apply(_user(1), data, 'merge')
    assert report['created'] == [] and {s['name'] for s in report['skipped']} == {'Elves', 'Old'}
    entry = _db.session.scalar(sa.select(PlayerCollectionCard).where(PlayerCollectionCard.player_id == 1))
    assert entry.count == 6                                   # merged under the S10b rule
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(AcquireItem)) == 1   # not twice
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(BoardTemplate)) == 1


def test_override_replaces_the_cards_and_saves_a_snapshot_first(app, base):
    data = _backup()
    deck = _db.session.get(Deck, 1)
    _line(1, 'Forest').count = 3
    deck.notes = 'changed'
    _db.session.commit()
    before = _db.session.scalar(sa.select(sa.func.count()).select_from(DeckSnapshot).where(DeckSnapshot.deck_id == 1))
    report = restore_service.apply(_user(1), data, 'merge', {'0': 'override'})
    _db.session.commit()
    assert report['overridden'] == ['Elves']
    assert _line(1, 'Forest').count == 10 and _db.session.get(Deck, 1).notes == 'Go wide'
    names = list(_db.session.scalars(sa.select(DeckSnapshot.name).where(DeckSnapshot.deck_id == 1)))
    assert len(names) == before + 2                     # the safety copy and the backup's snapshot
    assert any(n.startswith('Before restore') for n in names)


def _add_game(deck_id):
    from app.services.game_service import ParticipantInput, create_game
    create_game(date(2026, 1, 1), 1, 1, [ParticipantInput(player_id=1, deck_id=deck_id),
                                         ParticipantInput(player_id=2, deck_id=deck_id)])


def test_another_commander_warns_and_unlinks_the_statistics_deck(app, base):
    # Owner decision (6.12.2026): the override is allowed with a warning; the list is unlinked and its statistics
    # deck keeps its games, name and commander. A restore never changes or deletes statistics.
    from app.models import StatsDeck
    data = _backup()
    _add_game(1)
    plan = {r['name']: r for r in restore_service.deck_plan(1, data, 'merge')}
    assert plan['Elves']['override_allowed'] and plan['Elves']['games'] >= 1 and not plan['Elves']['warning']
    data['decks'][0]['commander'] = 'Someone Else'
    plan = {r['name']: r for r in restore_service.deck_plan(1, data, 'merge')}
    assert plan['Elves']['override_allowed'] and plan['Elves']['warning']
    stats = _db.session.scalar(sa.select(StatsDeck).where(StatsDeck.decklist_id == 1))
    assert stats is not None
    report = restore_service.apply(_user(1), data, 'merge', {'0': 'override'})
    _db.session.commit()
    assert report['overridden'] == ['Elves'] and [w['name'] for w in report['warnings']] == ['Elves']
    assert _db.session.get(Deck, 1).commander == 'Someone Else'
    stats = _db.session.get(StatsDeck, stats.id)
    assert stats.decklist_id is None and stats.commander == 'Leader'


def test_override_of_a_deck_with_games_keeps_its_identity(app, base):
    data = _backup()
    _add_game(1)
    report = restore_service.apply(_user(1), data, 'merge', {'0': 'override'})
    assert report['overridden'] == ['Elves']
    deck = _db.session.get(Deck, 1)
    assert (deck.commander, deck.color_identity) == ('Leader', 'G')


# --- replace ---------------------------------------------------------------------------------------

def test_replace_needs_the_confirmation_word(app, base):
    with pytest.raises(restore_service.RestoreError):
        restore_service.apply(_user(1), _backup(), 'replace', {}, 'yes')


def test_replace_removes_decks_without_games_and_keeps_decks_with_games(app, base):
    data = _backup()
    data['decks'] = [d for d in data['decks'] if d['name'] == 'Old']
    data['collection']['entries'] = []
    _add_game(1)
    preview = restore_service.preview(_user(1), data, 'replace')
    assert preview['removed'] == {'decks': 1, 'kept_with_games': 1, 'entries': 1}
    report = restore_service.apply(_user(1), data, 'replace', {}, 'REPLACE')
    _db.session.commit()
    decks = _decks_of(1)
    assert set(decks) == {'Elves', 'Old'} and decks['Elves'].id == 1      # kept, Old restored new
    assert report['created'] == ['Old'] and report['removed']['decks'] == 1
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(PlayerCollectionCard)) == 0
    assert decks['Elves'].folder_id is None
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckFolder)) == 2   # restored from the backup


# --- pages -----------------------------------------------------------------------------------------

def test_the_pages_need_a_login(app, base):
    for url in ('/backup/', '/backup/download'):
        r = _client(app).get(url)
        assert r.status_code in (301, 302) and '/login' in r.headers['Location']


def test_the_backup_page_and_the_downloads(app, base):
    client = _client(app, 1)
    assert 'backup-download' in client.get('/backup/').get_data(as_text=True)
    r = client.get('/backup/download?kind=json')
    assert r.status_code == 200 and json.loads(r.get_data(as_text=True))['user'] == 'alice'
    r = client.get('/backup/download?kind=zip&deck_format=archidekt')
    assert r.status_code == 200 and r.mimetype == 'application/zip'


def test_only_an_admin_downloads_another_users_backup(app, base):
    assert _client(app, 2).get('/backup/user/1/download').status_code == 403


def test_an_admin_downloads_another_users_backup(app, base):
    r = _client(app, 3).get('/backup/user/1/download')
    assert r.status_code == 200 and json.loads(r.get_data(as_text=True))['user'] == 'alice'


def _upload(client, text, mode='merge'):
    return client.post('/backup/restore', data={'mode': mode, 'file': (io.BytesIO(text.encode('utf-8')), 'b.json')},
                       content_type='multipart/form-data')


def test_upload_preview_and_apply(app, base):
    text = json.dumps(_backup())
    client = _client(app, 2)
    r = _upload(client, text)
    assert r.status_code == 302 and '/backup/restore/' in r.headers['Location']
    token = r.headers['Location'].rstrip('/').split('/')[-1]
    html = client.get(f'/backup/restore/{token}').get_data(as_text=True)
    assert 'restore-decks' in html and 'Elves' in html
    assert _decks_of(2) == {}
    r = client.post(f'/backup/restore/{token}/apply', data={})
    assert r.status_code == 200 and 'restore-report' in r.get_data(as_text=True)
    assert set(_decks_of(2)) == {'Elves', 'Old'}


def test_a_bad_upload_is_refused(app, base):
    r = _upload(_client(app, 2), 'nonsense')
    assert r.status_code == 302 and r.headers['Location'].endswith('/backup/')


def test_a_restore_of_another_user_cannot_be_used(app, base):
    # One login per test (Flask-Login keeps the user on g): the upload of another user is written directly.
    import os
    import uuid
    directory = os.path.join(app.config['COLLECTION_IMPORT_DIR'], 'restores')
    os.makedirs(directory, exist_ok=True)
    token = uuid.uuid4().hex
    with open(os.path.join(directory, token + '.json'), 'w', encoding='utf-8') as handle:
        json.dump({'user_id': 2, 'mode': 'merge', 'text': json.dumps(_backup())}, handle)
    assert _client(app, 1).get(f'/backup/restore/{token}').status_code == 404
    assert _client(app, 1).post(f'/backup/restore/{token}/apply').status_code == 404


def test_cancel_drops_the_upload(app, base):
    client = _client(app, 2)
    token = _upload(client, json.dumps(_backup())).headers['Location'].rstrip('/').split('/')[-1]
    client.post(f'/backup/restore/{token}/cancel')
    r = client.get(f'/backup/restore/{token}')
    assert r.status_code == 302 and _decks_of(2) == {}
