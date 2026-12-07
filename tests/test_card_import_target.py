"""Tests for the target guard and run options of scripts/fetch_card_data.py.

The nightly import writes to DATABASE_URL (production). Local runs must use
LOCAL_DATABASE_URL and must never fall back to production. These tests pin the
guard in `resolve_target` and the parsing of --phases / --bulk-file.

Spec: deckbuilder-card-data, Requirement 13.3a.
"""
import gzip

import pytest

from scripts.fetch_card_data import (
    ALL_PHASES,
    TargetError,
    parse_args,
    parse_phases,
    resolve_target,
    stream_jsonl_gz,
)

PROD = 'postgresql://user:pw@prod.example.com:5432/proddb'
LOCAL = 'postgresql://postgres:pw@localhost:5432/devdb'


# --- resolve_target ---------------------------------------------------------

def test_prod_returns_database_url():
    assert resolve_target('prod', {'DATABASE_URL': PROD, 'LOCAL_DATABASE_URL': LOCAL}) == PROD


def test_prod_normalises_postgres_scheme():
    env = {'DATABASE_URL': 'postgres://user:pw@prod.example.com/proddb'}
    assert resolve_target('prod', env) == 'postgresql://user:pw@prod.example.com/proddb'


def test_prod_without_url_is_refused():
    with pytest.raises(TargetError):
        resolve_target('prod', {})


def test_local_returns_local_url():
    assert resolve_target('local', {'DATABASE_URL': PROD, 'LOCAL_DATABASE_URL': LOCAL}) == LOCAL


def test_local_accepts_loopback_ip():
    url = 'postgresql://postgres:pw@127.0.0.1:5432/devdb'
    assert resolve_target('local', {'DATABASE_URL': PROD, 'LOCAL_DATABASE_URL': url}) == url


def test_local_without_url_is_refused():
    with pytest.raises(TargetError):
        resolve_target('local', {'DATABASE_URL': PROD})


def test_local_equal_to_database_url_is_allowed_when_both_are_local():
    # The owner may point DATABASE_URL at the local copy while testing.
    assert resolve_target('local', {'DATABASE_URL': LOCAL, 'LOCAL_DATABASE_URL': LOCAL}) == LOCAL


def test_local_equal_to_remote_database_url_is_refused():
    remote = 'postgresql://u:p@prod.example.com:5432/proddb'
    with pytest.raises(TargetError):
        resolve_target('local', {'DATABASE_URL': remote, 'LOCAL_DATABASE_URL': remote})


@pytest.mark.parametrize('host', ['prod.example.com', '10.0.0.5', 'localhost.evil.com', 'db'])
def test_local_with_non_local_host_is_refused(host):
    env = {'DATABASE_URL': PROD, 'LOCAL_DATABASE_URL': f'postgresql://u:p@{host}:5432/devdb'}
    with pytest.raises(TargetError):
        resolve_target('local', env)


def test_unknown_target_is_refused():
    with pytest.raises(TargetError):
        resolve_target('staging', {'DATABASE_URL': PROD, 'LOCAL_DATABASE_URL': LOCAL})


# --- parse_phases / parse_args ---------------------------------------------

def test_default_phases_are_all_in_order():
    assert parse_phases(None) == ALL_PHASES
    assert parse_phases('all') == ALL_PHASES
    assert ALL_PHASES == ('decktags', 'sets', 'cards', 'tags', 'rulings', 'formats', 'decks', 'elo')


def test_phase_list_is_parsed_and_normalised():
    assert parse_phases(' Cards, tags ,rulings') == ('cards', 'tags', 'rulings')


def test_unknown_phase_is_rejected():
    with pytest.raises(ValueError):
        parse_phases('cards,everything')


def test_parse_args_defaults_keep_nightly_behaviour():
    args = parse_args([])
    assert args.target == 'prod'
    assert args.phases == ALL_PHASES
    assert args.bulk_file is None


def test_parse_args_local_run(tmp_path):
    bulk = tmp_path / 'all_cards.jsonl.gz'
    bulk.write_bytes(gzip.compress(b'{}\n'))
    args = parse_args(['--target', 'local', '--phases', 'cards,tags', '--bulk-file', str(bulk)])
    assert args.target == 'local'
    assert args.phases == ('cards', 'tags')
    assert args.bulk_file == str(bulk)


def test_parse_args_rejects_missing_bulk_file(tmp_path):
    with pytest.raises(SystemExit):
        parse_args(['--bulk-file', str(tmp_path / 'missing.jsonl.gz')])


def test_parse_args_rejects_unknown_target():
    with pytest.raises(SystemExit):
        parse_args(['--target', 'staging'])


# --- stream_jsonl_gz from a local file -------------------------------------

def test_stream_reads_local_file_and_skips_bad_lines(tmp_path):
    bulk = tmp_path / 'sample.jsonl.gz'
    bulk.write_bytes(gzip.compress(b'{"id": "a"}\n\nnot json\n{"id": "b"}\n'))
    assert [c['id'] for c in stream_jsonl_gz(str(bulk))] == ['a', 'b']
