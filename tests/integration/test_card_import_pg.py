"""Integration tests: the card import against a throwaway local Postgres database.

Spec S1 deckbuilder-card-data, tasks 10.1 to 10.3 (Property 7, Requirements 2.3,
5.7, 11.3, 11.5).

These tests only run when TEST_PG_URL points at a SEPARATE, throwaway local
database, for example:

    TEST_PG_URL=postgresql://postgres:<pw>@localhost:5432/mws_test

The database is rebuilt from scripts/schema.sql (its `magic_stats_owner`
schema is dropped first). The tests refuse any host other than localhost /
127.0.0.1 and any database name used by DATABASE_URL or LOCAL_DATABASE_URL, so
they can never touch the development or production data.
"""
import gzip
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

pytestmark = pytest.mark.pg

ROOT = Path(__file__).resolve().parents[2]
TABLES_BY_CARD = {
    'cards': None,
    'card_faces': 'card_id, face_index, name, mana_cost, type_line, oracle_text, image_uri, power, toughness',
    'card_colors': None, 'card_color_identity': None, 'card_keywords': None, 'card_legalities': None,
    'card_promo_types': None, 'card_frame_effects': None, 'card_produced_mana': None,
    'card_token_links': None,
}


def _db_name(url):
    return urlsplit((url or '').replace('postgres://', 'postgresql://')).path.lstrip('/')


def _guarded_test_url():
    url = os.environ.get('TEST_PG_URL')
    if not url:
        pytest.skip('TEST_PG_URL is not set (throwaway local Postgres database for integration tests)')
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    parts = urlsplit(url.replace('postgres://', 'postgresql://'))
    if parts.hostname not in ('localhost', '127.0.0.1'):
        pytest.fail(f'TEST_PG_URL must point at localhost, not {parts.hostname!r}')
    protected = {_db_name(os.environ.get('DATABASE_URL')), _db_name(os.environ.get('LOCAL_DATABASE_URL'))}
    if _db_name(url) in protected:
        pytest.fail(f'TEST_PG_URL uses database {_db_name(url)!r}, which DATABASE_URL or '
                    'LOCAL_DATABASE_URL also uses. Use a separate throwaway database.')
    return url.replace('postgres://', 'postgresql://')


@pytest.fixture()
def pg(tmp_path):
    import psycopg2

    conn = psycopg2.connect(_guarded_test_url())
    cur = conn.cursor()
    cur.execute('DROP SCHEMA IF EXISTS magic_stats_owner CASCADE')
    cur.execute((ROOT / 'scripts' / 'schema.sql').read_text(encoding='utf-8'))
    cur.execute('SET search_path TO public')
    conn.commit()
    cur.close()
    yield conn
    conn.rollback()
    conn.close()


def card(card_id, name, oracle=None, *, lang='en', released='2020-01-01', set_code='tst',
         number='1', layout='normal', type_line='Instant', games=('paper',), all_parts=None,
         reprint=False, **extra):
    data = {
        'id': card_id, 'oracle_id': oracle or f'o-{name}', 'name': name, 'lang': lang,
        'released_at': released, 'layout': layout, 'type_line': type_line, 'oracle_text': 'Text',
        'mana_cost': '{1}', 'cmc': 1.0, 'colors': ['U'], 'color_identity': ['U'], 'keywords': ['Flash'],
        'legalities': {'commander': 'legal', 'vintage': 'legal'}, 'games': list(games),
        'finishes': ['nonfoil', 'foil'], 'promo': False, 'reprint': reprint, 'booster': True,
        'set': set_code, 'set_name': f'Set {set_code}', 'set_type': 'expansion',
        'collector_number': number, 'rarity': 'common', 'border_color': 'black', 'frame': '2015',
        'security_stamp': 'oval', 'promo_types': ['boosterfun'], 'frame_effects': ['legendary'],
        'produced_mana': ['U'], 'image_uris': {'large': f'https://img/{card_id}.jpg'},
        'prices': {'eur': '1.00', 'eur_foil': '2.00', 'usd': '1.10'},
    }
    if all_parts:
        data['all_parts'] = all_parts
    data.update(extra)
    return data


def write_bulk(path, cards):
    with gzip.open(path, 'wt', encoding='utf-8') as fh:
        for c in cards:
            fh.write(json.dumps(c) + '\n')
    return str(path)


def run_import(conn, bulk):
    from scripts.fetch_card_data import run_cards_phase
    run_cards_phase(conn, bulk)


def dump(conn):
    """All rows of the card tables, in a stable order (face ids excluded)."""
    out = {}
    cur = conn.cursor()
    for table, cols in TABLES_BY_CARD.items():
        cur.execute(f'SELECT {cols or "*"} FROM magic_stats_owner.{table} ORDER BY 1, 2')
        out[table] = sorted(cur.fetchall(), key=repr)
    cur.close()
    return out


def scalar(conn, sql, params=None):
    cur = conn.cursor()
    cur.execute(sql, params)
    value = cur.fetchone()[0]
    cur.close()
    return value


TITAN_PARTS = [{'id': 'tok-zombie', 'component': 'token', 'name': 'Zombie', 'type_line': 'Token Creature — Zombie'}]
SAMPLE = [
    card('opt-1', 'Opt', released='2018-01-01'),
    card('opt-2', 'Opt', released='2021-01-01', reprint=True, set_code='abc', number='5'),
    card('titan', 'Grave Titan', type_line='Creature — Giant', power='6', toughness='6', all_parts=TITAN_PARTS),
    card('tok-zombie', 'Zombie', layout='token', type_line='Token Creature — Zombie', power='2', toughness='2',
         oracle_text='', set_code='ttst'),
    card('opt-de', 'Opt', lang='de'),                                   # has English: not stored
    card('jp-only-ja', 'Only Japanese', lang='ja', set_code='jpn', number='9'),
    card('jp-only-de', 'Only Japanese', lang='de', set_code='jpn', number='9'),
    card('arena', 'Arena Card', games=('arena',)),                      # digital only: not stored
    card('art', 'Art Card', layout='art_series'),                       # art series: not stored
]


def test_import_stores_expected_rows(pg, tmp_path):
    run_import(pg, write_bulk(tmp_path / 'a.jsonl.gz', SAMPLE))

    ids = {r[0] for r in dump(pg)['cards']}
    assert ids == {'opt-1', 'opt-2', 'titan', 'tok-zombie', 'jp-only-ja'}
    assert scalar(pg, "SELECT lang FROM magic_stats_owner.cards WHERE id = 'jp-only-ja'") == 'ja'
    assert scalar(pg, "SELECT first_print FROM magic_stats_owner.cards WHERE id = 'opt-1'") is True
    assert scalar(pg, "SELECT first_print FROM magic_stats_owner.cards WHERE id = 'opt-2'") is False
    assert scalar(pg, "SELECT resolved_token_card_id FROM magic_stats_owner.card_token_links "
                      "WHERE source_card_id = 'titan'") == 'tok-zombie'
    assert scalar(pg, "SELECT token_identity FROM magic_stats_owner.cards WHERE id = 'tok-zombie'") == 'zombie|U|2|2|'
    assert float(scalar(pg, "SELECT price_usd FROM magic_stats_owner.cards WHERE id = 'opt-1'")) == pytest.approx(1.10)
    assert scalar(pg, "SELECT price_eur_etched FROM magic_stats_owner.cards WHERE id = 'opt-1'") is None


# Property 7: Import is idempotent.  Validates: Requirements 11.5, 5.7
def test_property_7_import_is_idempotent(pg, tmp_path):
    bulk = write_bulk(tmp_path / 'a.jsonl.gz', SAMPLE)
    run_import(pg, bulk)
    first = dump(pg)
    run_import(pg, bulk)
    assert dump(pg) == first


def test_token_link_removed_by_scryfall_disappears(pg, tmp_path):
    run_import(pg, write_bulk(tmp_path / 'a.jsonl.gz', SAMPLE))
    without_parts = [{**c, 'all_parts': []} if c['id'] == 'titan' else c for c in SAMPLE]
    run_import(pg, write_bulk(tmp_path / 'b.jsonl.gz', without_parts))
    assert scalar(pg, "SELECT count(*) FROM magic_stats_owner.card_token_links") == 0


def test_referenced_printing_missing_from_bulk_stays_and_is_reported(pg, tmp_path, capsys):
    run_import(pg, write_bulk(tmp_path / 'a.jsonl.gz', SAMPLE))
    cur = pg.cursor()
    cur.execute("INSERT INTO magic_stats_owner.players (name) VALUES ('Tester') RETURNING id")
    player_id = cur.fetchone()[0]
    cur.execute("""INSERT INTO magic_stats_owner.player_collection
                   (player_id, card_id, scryfall_id, finish, condition, language, name)
                   VALUES (%s, 'opt-2', 'opt-2', 'Normal', 'NM', 'DE', 'Opt')""", (player_id,))
    pg.commit()
    cur.close()
    capsys.readouterr()

    run_import(pg, write_bulk(tmp_path / 'b.jsonl.gz', [c for c in SAMPLE if c['id'] != 'opt-2']))

    assert scalar(pg, "SELECT count(*) FROM magic_stats_owner.cards WHERE id = 'opt-2'") == 1
    assert scalar(pg, "SELECT card_id FROM magic_stats_owner.player_collection") == 'opt-2'
    report = capsys.readouterr().out
    assert 'referenced printings not in bulk     1' in report
    assert 'opt-2 Opt: 0 deck lines, 1 collection entries' in report


def test_first_print_moves_to_an_older_printing(pg, tmp_path):
    run_import(pg, write_bulk(tmp_path / 'a.jsonl.gz', SAMPLE))
    older = card('opt-0', 'Opt', released='2001-01-01', set_code='old', number='3')
    run_import(pg, write_bulk(tmp_path / 'b.jsonl.gz', SAMPLE + [older]))
    assert scalar(pg, "SELECT first_print FROM magic_stats_owner.cards WHERE id = 'opt-0'") is True
    assert scalar(pg, "SELECT first_print FROM magic_stats_owner.cards WHERE id = 'opt-1'") is False
    assert scalar(pg, "SELECT count(*) FROM magic_stats_owner.cards "
                      "WHERE oracle_id = 'o-Opt' AND first_print") == 1


def test_no_card_row_is_ever_deleted(pg, tmp_path):
    run_import(pg, write_bulk(tmp_path / 'a.jsonl.gz', SAMPLE))
    before = scalar(pg, 'SELECT count(*) FROM magic_stats_owner.cards')
    run_import(pg, write_bulk(tmp_path / 'b.jsonl.gz', SAMPLE[:1]))
    assert scalar(pg, 'SELECT count(*) FROM magic_stats_owner.cards') == before
