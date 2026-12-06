"""EDH Lingen: Commander rules plus the ban list of a Moxfield deck, read by the nightly job."""
from unittest.mock import MagicMock

from app.models import COMMANDER_RULE_FORMATS, DECK_FORMATS
from app.services.format_rules_service import FORMATS, Context, Line, evaluate_cards
from scripts.format_lists import BANLIST_FORMAT, banned_names, run_banlist_phase


def _lines(n=12):
    lines = [{'name': f'Card {i}', 'kind': 'main'} for i in range(n)]
    lines += [{'name': 'Golos, Tireless Pilgrim', 'kind': 'commander'}, {'name': 'Card 0', 'kind': 'side'},
              {'name': 'Wish', 'kind': 'companion'}, {'name': '', 'kind': 'main'}]
    return lines


def test_the_format_is_commander_with_community_bans():
    assert 'EDH Lingen' in DECK_FORMATS and 'EDH Lingen' in COMMANDER_RULE_FORMATS
    commander, lingen = FORMATS['Commander'], FORMATS['EDH Lingen']
    assert {k: v for k, v in lingen.items() if k != 'community_bans'} == commander
    assert lingen['community_bans'] and not commander.get('community_bans')


def test_a_card_on_the_list_is_banned_only_in_lingen():
    line = [Line(component_id=1, name='Card 3', count=1, board_kind='main', counts_deck=True, oracle_id='o',
                 type_line='Instant', oracle_text='', status='legal')]
    ctx = Context(format='EDH Lingen', bans={'card 3'})
    result = evaluate_cards('EDH Lingen', line, ctx)
    assert [f['code'] for f in result['findings']] == ['banned']
    assert evaluate_cards('Commander', line, Context(format='Commander', bans={'card 3'}))['problems'] == 0


def test_the_ban_names_include_every_board_once():
    names = banned_names(_lines())
    assert 'Golos, Tireless Pilgrim' in names and 'Wish' in names        # the commander counts too
    assert len(names) == 14 and names == sorted(names, key=str.lower)    # 'Card 0' on two boards: once


def test_the_list_replaces_the_stored_bans(monkeypatch):
    import psycopg2.extras
    inserted = []
    monkeypatch.setattr(psycopg2.extras, 'execute_values', lambda cur, sql, rows, **kw: inserted.extend(rows))
    conn = MagicMock()
    conn.cursor.return_value.fetchone.return_value = (10,)
    run_banlist_phase(conn, fetch=lambda: _lines())
    conn.commit.assert_called_once()
    executed = ' '.join(str(c) for c in conn.cursor.return_value.execute.call_args_list)
    assert 'DELETE FROM magic_stats_owner.format_bans' in executed and BANLIST_FORMAT in executed
    assert len(inserted) == 14 and all(row[0] == BANLIST_FORMAT for row in inserted)


def test_a_failed_or_tiny_list_keeps_the_stored_bans():
    conn = MagicMock()

    def broken():
        raise RuntimeError('moxfield down')
    run_banlist_phase(conn, fetch=broken)                       # must not raise
    conn.commit.assert_not_called()
    conn = MagicMock()
    conn.cursor.return_value.fetchone.return_value = (130,)
    run_banlist_phase(conn, fetch=lambda: _lines(12))           # 14 read against 130 stored
    conn.commit.assert_not_called()


def test_moxfield_tokens_sent_as_a_list_do_not_break_the_import(monkeypatch):
    from app.third_party_data import deckbuilder

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {'name': 'Bans', 'commanders': {}, 'tokens': [{'name': 'Treasure'}],
                    'mainboard': {'a': {'quantity': 1, 'card': {'name': 'Sol Ring', 'scryfall_id': 'x'}}}}
    monkeypatch.setattr(deckbuilder.requests, 'get', lambda *a, **k: Reply())
    source = deckbuilder.fetch_moxfield_source('abc')
    assert [(l['name'], l['kind']) for l in source['lines']] == [('Sol Ring', 'main')]


def test_the_database_check_allows_every_deck_format():
    """The format check must list every format of the application (EDH Lingen was rejected by it). Since the split
    (migrations 027, 028) the format belongs to the decklist: ck_decklists_format; 024 widened the old ck_decks_format."""
    import os
    import re
    root = os.path.join(os.path.dirname(__file__), '..', 'scripts')
    deckbuilder = os.path.join('migrations', 'deckbuilder')
    for path, name in (('schema.sql', 'ck_decklists_format'),
                       (os.path.join(deckbuilder, '027_split_decklists.sql'), 'ck_decklists_format'),
                       (os.path.join(deckbuilder, '024_deck_formats.sql'), 'ck_decks_format')):
        text = open(os.path.join(root, path), encoding='utf-8').read()
        block = re.search(name + r'\s+CHECK \(format IN \((.*?)\)\)', text, re.S).group(1)
        assert set(re.findall(r"'([^']+)'", block)) == set(DECK_FORMATS), path
