"""Spec S11b: version names, the "currently played" mark, the version of a game, results per version, compare."""
from datetime import date
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import (AuditLog, Card, CardColorIdentity, CardFace, ColorIdentity, Deck, DeckBoard, DeckComponent,
                        DeckComponentCategory, DeckEvent, DeckVersionCard, DeckVersionHistory, Game, Participant,
                        Player, StatsDeck, StatsDeckTag, StatsDeckVersion, User)
from app.services import deck_card_service as svc
from app.services import deck_link_service as link
from app.services import deck_version_service as vs
from app.services.deck_edit_service import DeckEditError
from app.services.deck_service import version_change
from app.services.game_service import ParticipantInput, create_game, played_version_of, update_game

MODELS = (AuditLog, DeckEvent, DeckComponentCategory, DeckComponent, Participant, Game, StatsDeckVersion,
          StatsDeckTag, StatsDeck, DeckVersionCard, DeckVersionHistory, DeckBoard, Deck, CardColorIdentity, CardFace,
          Card, User, Player, ColorIdentity)


def _card(id, name, type_line, price=None):
    _db.session.add(Card(id=id, oracle_id='o-' + id, name=name, type_line=type_line, layout='normal',
                         set_code='x', set_name='X', rarity='common', released_at=date(2020, 1, 1), lang='en',
                         price_eur=price))


def _board(deck_id, kind):
    return _db.session.scalar(sa.select(DeckBoard).where(DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))


@pytest.fixture()
def base(app):
    """Deck 1 (Alice) has versions 0.0.1 (2 Forest), 0.1.0 (+ Bolt), 1.0.0 (+ Leader) and then Dear unversioned.

    Deck 2 belongs to Bob and has no version. Deck 3 is Alice's private deck.
    """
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
        _card('forest', 'Forest', 'Basic Land — Forest', 0.10)
        _card('bolt', 'Bolt', 'Instant', 1.00)
        _card('leader', 'Leader', 'Legendary Creature — Elf', 2.50)
        _card('dear', 'Dear Rock', 'Artifact', 40.00)
        _db.session.add_all([
            Deck(id=1, name='Elves', commander='Leader', player_id=1, active=True, color_identity='G'),
            Deck(id=2, name='Bobs', commander='Leader', player_id=2, active=True, color_identity='G'),
            Deck(id=3, name='Secret', commander='Leader', player_id=1, active=True, color_identity='G',
                 visibility='private')])
        _db.session.commit()
        for deck_id in (1, 2, 3):                    # each list has its statistics deck (same id), as after 027
            link.create_stats_deck(_db.session.get(Deck, deck_id))
        _db.session.commit()
        deck, user = _db.session.get(Deck, 1), _db.session.get(User, 1)
        svc.add_card(deck, user, 'Forest', quantity=2)
        link.new_version(deck, 'change', 'first', keep_played=False)
        _db.session.commit()
        svc.add_card(deck, user, 'Bolt')
        link.new_version(deck, 'patch', 'second', keep_played=False)
        _db.session.commit()
        svc.add_card(deck, user, 'Leader', board=_board(1, 'commander'))
        link.new_version(deck, 'rework', 'third', keep_played=False)
        _db.session.commit()
        svc.add_card(deck, user, 'Dear Rock')
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


@pytest.fixture(autouse=True)
def _no_audit_without_a_request(monkeypatch):
    """The game service writes an audit log entry for the logged-in user; there is no request here."""
    monkeypatch.setattr('app.services.game_service.write_audit_log', lambda *a, **k: None)


def _client(app, user_id=None):
    app.test_client_class = FlaskLoginClient
    return app.test_client() if user_id is None else app.test_client(user=_db.session.get(User, user_id))


def _deck(id=1):
    return _db.session.get(Deck, id)


def _stats(id=1):
    """The statistics deck of list ``id``: it holds the played mark (decoupling plan 11.4)."""
    return _db.session.get(StatsDeck, id)


def _alice():
    return _db.session.get(User, 1)


def _bob():
    return _db.session.get(User, 2)


# --- names -----------------------------------------------------------------------------------------

def test_labels_and_keys():
    assert vs.label_of(1, 2, 3) == '1.2.3' and vs.label_of(None, None, None) == '0.0.0'
    assert vs.is_label('1.0.0') and not vs.is_label('1.0') and not vs.is_label('') and not vs.is_label(None)
    assert vs.label_key('1.0.0') > vs.label_key('0.9.9') > vs.label_key(None)


def test_the_versions_of_a_deck_newest_first(app, base):
    versions = vs.list_versions(_deck())
    assert [v.label for v in versions] == ['1.0.0', '0.1.0', '0.0.1', '0.0.0']
    assert [v.has_cards for v in versions] == [True, True, True, False]
    assert [v.is_current for v in versions] == [True, False, False, False]
    assert [v.is_played for v in versions] == [True, False, False, False]


def test_a_deck_without_history_has_the_start_version_only(app, base):
    assert [v.label for v in vs.list_versions(_deck(2))] == ['0.0.0']
    assert vs.list_versions(_deck(2))[0].is_current


# --- the played mark -------------------------------------------------------------------------------

def test_the_played_version_is_the_current_one_until_marked(app, base):
    deck = _deck()
    assert vs.played_label(deck) == '1.0.0'
    assert vs.set_played_version(deck, _alice(), '0.1.0') is True
    _db.session.commit()
    assert vs.played_label(_deck()) == '0.1.0'
    assert vs.set_played_version(_deck(), _alice(), '0.1.0') is False
    assert vs.set_played_version(_deck(), _alice(), '') is True
    _db.session.commit()
    assert _stats().played_version is None


def test_the_start_version_can_be_marked(app, base):
    assert vs.set_played_version(_deck(), _alice(), '0.0.0') is True


def test_a_version_that_does_not_exist_cannot_be_marked(app, base):
    with pytest.raises(DeckEditError):
        vs.set_played_version(_deck(), _alice(), '9.9.9')


def test_only_the_owner_marks_a_version(app, base):
    with pytest.raises(DeckEditError):
        vs.set_played_version(_deck(), _bob(), '0.1.0')


def test_the_service_alone_keeps_the_mark_when_a_newer_version_is_made(app, base):
    """version_change itself does not touch the mark; the create-version form decides (see below)."""
    vs.set_played_version(_deck(), _alice(), '0.1.0')
    _db.session.commit()
    version_change(_deck(), 'later')
    _db.session.commit()
    assert vs.played_label(_deck()) == '0.1.0' and vs.current_label(_deck()) == '1.0.1'


# --- a new version becomes the played version unless the box is ticked (design pass) ----------------

def _owner_client(app):
    from flask_login import FlaskLoginClient
    app.test_client_class = FlaskLoginClient
    return app.test_client(user=_alice())


@pytest.mark.parametrize('button', ['version_changed', 'version_patched', 'version_reworked'])
def test_a_new_version_becomes_the_played_version(app, base, button):
    vs.set_played_version(_deck(), _alice(), '0.1.0')
    _db.session.commit()
    r = _owner_client(app).post('/decks/1/edit', data={button: '1', 'next': 'overview'})
    assert r.status_code == 302
    deck = _deck()
    assert _stats().played_version is None and vs.played_label(deck) == vs.current_label(deck) != '1.0.0'
    assert vs.current_label(_stats()) == vs.current_label(deck)        # the statistics deck got the version too


def test_ticking_the_box_keeps_the_marked_version(app, base):
    vs.set_played_version(_deck(), _alice(), '0.1.0')
    _db.session.commit()
    _owner_client(app).post('/decks/1/edit', data={'version_changed': '1', 'keep_played_version': 'y'})
    deck = _deck()
    assert vs.current_label(deck) == '1.0.1' and vs.played_label(deck) == '0.1.0'


def test_ticking_the_box_pins_the_version_played_before(app, base):
    assert _stats().played_version is None                    # it followed the newest version (1.0.0)
    _owner_client(app).post('/decks/1/edit', data={'version_patched': '1', 'keep_played_version': 'y'})
    deck = _deck()
    assert vs.current_label(deck) == '1.1.0' and _stats().played_version == '1.0.0'


def test_the_version_forms_have_the_box(app, base):
    page = _owner_client(app).get('/decks/overview/1').get_data(as_text=True)
    assert page.count('name="keep_played_version"') == 2 and "play the new version yet" in page
    assert 'name="keep_played_version" type="checkbox" value="y" checked' not in page       # unticked by default


# --- the version of a game -------------------------------------------------------------------------

def _game(*pairs, **kw):
    """Create a game with ``(player_id, deck_id[, extra ParticipantInput kwargs])`` participants."""
    inputs = [ParticipantInput(player_id=p[0], deck_id=p[1], **(p[2] if len(p) > 2 else {})) for p in pairs]
    return create_game(date(2026, 1, 1), pairs[0][0], pairs[0][0], inputs, **kw)


def _version_of(game_id, player_id):
    return _db.session.scalar(sa.select(Participant.deck_version).where(
        Participant.game_id == game_id, Participant.player_id == player_id))


def test_a_new_game_records_the_current_version_of_every_deck(app, base):
    game = _game((1, 1), (2, 2))
    assert _version_of(game.id, 1) == '1.0.0'
    assert _version_of(game.id, 2) == '0.0.0'


def test_a_new_game_records_the_marked_version(app, base):
    vs.set_played_version(_deck(), _alice(), '0.1.0')
    _db.session.commit()
    game = _game((1, 1), (2, 2))
    assert _version_of(game.id, 1) == '0.1.0'
    assert played_version_of(1) == '0.1.0'


def test_a_game_can_be_created_without_a_version(app, base):
    game = _game((1, 1, {'deck_version_set': True}), (2, 2))
    assert _version_of(game.id, 1) is None


def test_editing_a_game_keeps_the_stored_version_of_an_unchanged_deck(app, base):
    game = _game((1, 1), (2, 2))
    vs.set_played_version(_deck(), _alice(), '0.0.1')
    _db.session.commit()
    update_game(_db.session.get(Game, game.id), participants=[
        ParticipantInput(player_id=1, deck_id=1), ParticipantInput(player_id=2, deck_id=2)])
    assert _version_of(game.id, 1) == '1.0.0'


def test_editing_a_game_with_another_deck_takes_that_decks_version(app, base):
    game = _game((1, 1), (2, 2))
    _db.session.add(StatsDeck(id=4, name='Other', commander='Leader', player_id=1, active=True,
                              color_identity='G', version=2, patch=1, change=0))
    _db.session.commit()
    update_game(_db.session.get(Game, game.id), participants=[
        ParticipantInput(player_id=1, deck_id=4), ParticipantInput(player_id=2, deck_id=2)])
    assert _version_of(game.id, 1) == '2.1.0'


def test_editing_a_game_can_set_the_version_or_clear_it(app, base):
    game = _game((1, 1), (2, 2))
    update_game(_db.session.get(Game, game.id), participants=[
        ParticipantInput(player_id=1, deck_id=1, deck_version='0.0.1', deck_version_set=True),
        ParticipantInput(player_id=2, deck_id=2, deck_version=None, deck_version_set=True)])
    assert _version_of(game.id, 1) == '0.0.1' and _version_of(game.id, 2) is None


def test_old_games_without_a_version_stay_without_one(app, base):
    game = _game((1, 1), (2, 2))
    _db.session.execute(sa.update(Participant).values(deck_version=None))
    _db.session.commit()
    update_game(_db.session.get(Game, game.id), participants=[
        ParticipantInput(player_id=1, deck_id=1), ParticipantInput(player_id=2, deck_id=2)])
    assert _version_of(game.id, 1) is None


def test_a_chosen_game_version_must_exist_for_the_deck(app, base):
    deck = _stats()                    # a game row records the statistics deck's version
    assert vs.check_game_version(deck, '') is None and vs.check_game_version(deck, None) is None
    assert vs.check_game_version(deck, '0.1.0') == '0.1.0'
    with pytest.raises(vs.GameVersionError):
        vs.check_game_version(deck, '7.7.7')


def test_the_version_choices_start_with_not_recorded(app, base):
    choices = vs.version_choices(_stats(), '0.1.0')
    assert choices[0][0] == '' and [c[0] for c in choices[1:]] == ['1.0.0', '0.1.0', '0.0.1', '0.0.0']
    assert vs.version_choices(_stats(), '5.0.0')[1][0] == '5.0.0'       # a stored value is kept


def test_both_sides_list_the_same_versions_after_new_versions(app, base):
    """Rule 11.4.1: a new decklist version raises the linked statistics deck by the same type."""
    assert [v.label for v in vs.list_versions(_stats())] == [v.label for v in vs.list_versions(_deck())]
    assert [v.has_cards for v in vs.list_versions(_stats())] == [False, False, False, False]


def test_a_game_records_the_linked_list_and_its_version(app, base):
    game = _game((1, 1), (2, 2))
    row = _db.session.scalar(sa.select(Participant).where(Participant.game_id == game.id, Participant.player_id == 1))
    assert (row.decklist_id, row.decklist_version) == (1, '1.0.0')


# --- results per version ---------------------------------------------------------------------------

def test_results_per_version_group_games_and_wins():
    games = {1: SimpleNamespace(winner_id=1, date=date(2026, 1, 1)), 2: SimpleNamespace(winner_id=2, date=date(2026, 2, 1)),
             3: SimpleNamespace(winner_id=1, date=date(2026, 3, 1)), 4: SimpleNamespace(winner_id=1, date=date(2026, 4, 1))}
    rows = [SimpleNamespace(game_id=1, player_id=1, deck_version='1.0.0'),
            SimpleNamespace(game_id=2, player_id=1, deck_version='1.0.0'),
            SimpleNamespace(game_id=3, player_id=1, deck_version='0.1.0'),
            SimpleNamespace(game_id=4, player_id=1, deck_version=None)]
    result = vs.results_per_version(rows, games)
    assert [r['version'] for r in result] == ['1.0.0', '0.1.0', None]
    top = result[0]
    assert (top['games'], top['wins'], top['winrate']) == (2, 1, 50.0)
    assert top['first'] == date(2026, 1, 1) and top['last'] == date(2026, 2, 1)
    assert result[2]['games'] == 1


def test_results_ignore_rows_without_a_game():
    assert vs.results_per_version([SimpleNamespace(game_id=9, player_id=1, deck_version='1.0.0')], {}) == []


def test_the_deck_page_shows_the_results_per_version(app, base):
    _game((1, 1), (2, 2))
    html = _client(app, 1).get('/decks/1').get_data(as_text=True)
    assert 'dd-version-results' in html and '1.0.0' in html
    assert 'dd-compare-link' in html


def test_the_deck_page_without_games_has_no_results_table(app, base):
    html = _client(app, 1).get('/decks/1').get_data(as_text=True)
    assert 'dd-version-results' not in html


# --- compare ---------------------------------------------------------------------------------------

def test_a_side_is_a_version_or_the_deck_now(app, base):
    old = vs.resolve_side(1, '0.0.1', _alice())
    assert [ln['name'] for ln in old.lines] == ['Forest'] and old.label == '0.0.1'
    now = vs.resolve_side(1, '', _alice())
    assert {ln['name'] for ln in now.lines} == {'Forest', 'Bolt', 'Leader', 'Dear Rock'} and now.label is None


def test_a_version_without_a_card_list_cannot_be_compared(app, base):
    with pytest.raises(vs.CompareError):
        vs.resolve_side(1, '0.0.0', _alice())
    with pytest.raises(vs.CompareError):
        vs.resolve_side(1, '4.0.0', _alice())
    with pytest.raises(vs.CompareError):
        vs.resolve_side(1, 'abc', _alice())
    with pytest.raises(vs.CompareError):
        vs.resolve_side(999, '', _alice())


def test_a_private_deck_of_another_user_cannot_be_compared(app, base):
    with pytest.raises(vs.CompareForbidden):
        vs.resolve_side(3, '', _bob())
    assert vs.resolve_side(3, '', _alice()).deck.id == 3


def test_two_versions_of_a_deck(app, base):
    a, b = vs.resolve_side(1, '0.0.1', _alice()), vs.resolve_side(1, '1.0.0', _alice())
    result = vs.compare_lists(a.lines, b.lines)
    assert {c['name'] for c in result['only_b']} == {'Bolt', 'Leader'} and result['only_a'] == []
    assert [c['name'] for c in result['both']] == ['Forest'] and result['changed'] == []
    assert (result['cards_a'], result['cards_b']) == (2, 4)
    assert result['price_a'] == 0.2 and result['price_b'] == 3.7 and result['price_diff'] == 3.5


def test_a_version_against_the_deck_now(app, base):
    result = vs.compare_lists(vs.resolve_side(1, '1.0.0', _alice()).lines, vs.resolve_side(1, '', _alice()).lines)
    assert [c['name'] for c in result['only_b']] == ['Dear Rock'] and result['price_diff'] == 40.0


def test_changed_counts_are_listed(app, base):
    svc.add_card(_deck(), _alice(), 'Forest', quantity=3)
    _db.session.commit()
    result = vs.compare_lists(vs.resolve_side(1, '1.0.0', _alice()).lines, vs.resolve_side(1, '', _alice()).lines)
    assert result['changed'] == [{'board': 'Mainboard', 'name': 'Forest', 'a': 2, 'b': 5}]


def test_two_different_decks(app, base):
    svc.add_card(_deck(2), _bob(), 'Bolt')
    _db.session.commit()
    result = vs.compare_lists(vs.resolve_side(1, '', _alice()).lines, vs.resolve_side(2, '', _alice()).lines)
    assert [c['name'] for c in result['both']] == ['Bolt']
    assert 'Forest' in [c['name'] for c in result['only_a']]


def test_the_same_list_twice_is_identical(app, base):
    lines = vs.resolve_side(1, '1.0.0', _alice()).lines
    result = vs.compare_lists(lines, lines)
    assert not (result['only_a'] or result['only_b'] or result['changed']) and result['price_diff'] == 0


def test_the_choosers_list_only_visible_decks(app, base):
    assert {d['id'] for d in vs.chooser_decks(_bob())} == {1, 2}
    assert {d['id'] for d in vs.chooser_decks(_alice())} == {1, 2, 3}


# --- pages -----------------------------------------------------------------------------------------

def test_the_compare_page_needs_a_login(app, base):
    r = _client(app).get('/decks/compare')
    assert r.status_code in (301, 302) and '/login' in r.headers['Location']


def test_the_compare_page_without_choices(app, base):
    r = _client(app, 1).get('/decks/compare')
    assert r.status_code == 200 and 'dc-form' in r.get_data(as_text=True)


def test_the_compare_page_shows_two_versions(app, base):
    r = _client(app, 1).get('/decks/compare?a_deck=1&a_version=0.0.1&b_deck=1&b_version=1.0.0')
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'dc-result' in html and 'dc-price' in html and 'Leader' in html


def test_the_compare_page_offers_the_versions_of_a_chosen_deck(app, base):
    html = _client(app, 1).get('/decks/compare?a_deck=1').get_data(as_text=True)
    assert 'dc-a-version' in html and '0.1.0' in html and 'dc-b-version' not in html


def test_the_compare_page_reports_a_version_without_a_card_list(app, base):
    html = _client(app, 1).get('/decks/compare?a_deck=1&a_version=0.0.0&b_deck=1').get_data(as_text=True)
    assert 'dc-error' in html and 'dc-result' not in html


def test_the_compare_page_refuses_a_private_deck(app, base):
    assert _client(app, 2).get('/decks/compare?a_deck=3&b_deck=1').status_code == 403


def test_the_compare_page_ignores_a_bad_deck_id(app, base):
    assert _client(app, 1).get('/decks/compare?a_deck=abc&b_deck=1').status_code == 200


def test_the_owner_marks_and_clears_the_version_on_the_page(app, base):
    client = _client(app, 1)
    assert client.post('/decks/1/played-version', data={'version': '0.1.0'}).status_code in (301, 302)
    assert _stats().played_version == '0.1.0'
    html = client.get('/decks/1/versions').get_data(as_text=True)
    assert 'vh-played' in html and 'currently played' in html
    client.post('/decks/1/played-version', data={'version': ''})
    assert _stats().played_version is None


def test_a_wrong_version_is_not_marked(app, base):
    _client(app, 1).post('/decks/1/played-version', data={'version': '8.8.8'})
    assert _stats().played_version is None


def test_another_user_cannot_mark_a_version(app, base):
    assert _client(app, 2).post('/decks/1/played-version', data={'version': '0.1.0'}).status_code == 403
    assert _stats().played_version is None


def test_marking_needs_a_login(app, base):
    r = _client(app).post('/decks/1/played-version', data={'version': '0.1.0'})
    assert r.status_code in (301, 302, 401) and _stats().played_version is None


def test_the_versions_page_offers_marks_to_the_owner_only(app, base):
    assert 'Mark as played' in _client(app, 1).get('/decks/1/versions').get_data(as_text=True)


def test_the_versions_page_has_no_mark_buttons_for_others(app, base):
    html = _client(app, 2).get('/decks/1/versions').get_data(as_text=True)
    assert 'Mark as played' not in html and 'Compare' in html
