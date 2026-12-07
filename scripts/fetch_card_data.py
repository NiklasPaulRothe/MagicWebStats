import gzip
import json
import os
import sys
import time
from typing import Iterator

import psycopg2
import requests
from dotenv import load_dotenv
import pyrchidekt
from pyrchidekt.api import getDeckById

# Run as `python scripts/fetch_card_data.py`, only scripts/ is on sys.path. The later phases import the `app`
# package (ban lists, deck reload, Elo), so the project root has to be importable too.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

def get_bulk_data_uri(bulk_type: str) -> str:
    """Fetch the jsonl_download_uri for the given bulk data type from Scryfall API."""
    headers = {'User-Agent': 'MagicWebStats/1.0', 'Accept': 'application/json'}
    response = requests.get("https://api.scryfall.com/bulk-data", headers=headers)
    response.raise_for_status()
    bulk_data = response.json()
    for entry in bulk_data.get('data', []):
        if entry['type'] == bulk_type:
            return entry['jsonl_download_uri']
    raise ValueError(f"Bulk data type '{bulk_type}' not found")


def stream_jsonl_gz(source: str) -> Iterator[dict]:
    """Stream a gzipped JSONL file, yielding one parsed dict per line.

    `source` is either an http(s) URL (streamed from Scryfall) or a path to a
    local `.jsonl.gz` file (``--bulk-file``, used for local runs and tests).
    """
    import io

    if source.startswith(('http://', 'https://')):
        headers = {'User-Agent': 'MagicWebStats/1.0'}
        response = requests.get(source, stream=True, headers=headers)
        response.raise_for_status()

        # The file itself is gzip-compressed (not Content-Encoding),
        # so we decompress manually. Disable urllib3's decode to get raw bytes.
        response.raw.decode_content = False
        decompressed = gzip.GzipFile(fileobj=response.raw)
    else:
        decompressed = gzip.open(source, 'rb')
    reader = io.TextIOWrapper(io.BufferedReader(decompressed, buffer_size=65536), encoding='utf-8')

    line_num = 0
    for line in reader:
        line_num += 1
        line = line.strip()
        if not line:
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            print(f"Warning: malformed JSON at line {line_num}, skipping")
            continue


# card_type_line / card_oracle_id live in card_extract (pure, tested) and are
# re-exported here under their old names. The module is importable both when
# this file runs as a script (scripts/ on sys.path) and as `scripts.fetch_card_data`.
try:
    from scripts.format_lists import run_banlist_phase, run_formats_phase
    from scripts import card_import_report as _report
    from scripts.card_extract import (  # noqa: F401  (card_type_line/card_oracle_id re-exported)
        CARD_COLUMNS, card_oracle_id, card_row, card_type_line, choose_first_prints, face_rows,
        frame_effect_rows, keep_in_pass1, keep_in_pass2, language_rank, pass2_key,
        produced_mana_rows, promo_type_rows, token_link_rows,
    )
except ImportError:  # run as `python scripts/fetch_card_data.py`
    from format_lists import run_banlist_phase, run_formats_phase  # type: ignore[no-redef]
    import card_import_report as _report  # type: ignore[no-redef]
    from card_extract import (  # type: ignore[no-redef]  # noqa: F401
        CARD_COLUMNS, card_oracle_id, card_row, card_type_line, choose_first_prints, face_rows,
        frame_effect_rows, keep_in_pass1, keep_in_pass2, language_rank, pass2_key,
        produced_mana_rows, promo_type_rows, token_link_rows,
    )


def process_oracle_tags(cur, tags_url: str) -> None:
    """Download oracle tags JSONL, truncate oracle_tags table, batch insert."""
    cur.execute("TRUNCATE magic_stats_owner.oracle_tags")

    batch = []
    for tag_obj in stream_jsonl_gz(tags_url):
        if tag_obj.get('type') != 'oracle':
            continue
        label = tag_obj['label']
        for tagging in tag_obj.get('taggings', []):
            oracle_id = tagging.get('oracle_id')
            if oracle_id:
                batch.append((oracle_id, label))
                if len(batch) >= 1000:
                    _execute_oracle_tags_batch(cur, batch)
                    batch = []
    if batch:
        _execute_oracle_tags_batch(cur, batch)


def _execute_oracle_tags_batch(cur, batch: list) -> None:
    """Helper to batch insert oracle tag rows."""
    from psycopg2.extras import execute_values
    execute_values(
        cur,
        "INSERT INTO magic_stats_owner.oracle_tags (oracle_id, tag) VALUES %s",
        batch
    )


def process_rulings(cur, rulings_url: str) -> int:
    """Download the Scryfall rulings JSONL, replace card_rulings, batch insert.

    Each entry in the rulings bulk file looks like:
        {"object": "ruling", "oracle_id": "...", "source": "wotc",
         "published_at": "2004-10-04", "comment": "..."}
    Rulings key on oracle_id (shared across printings). We truncate and reload
    so stale rulings are dropped, matching how oracle_tags is handled. Returns
    the number of ruling rows inserted.
    """
    cur.execute("TRUNCATE magic_stats_owner.card_rulings")

    inserted = 0
    batch = []
    for ruling in stream_jsonl_gz(rulings_url):
        oracle_id = ruling.get('oracle_id')
        comment = ruling.get('comment')
        # comment is NOT NULL in the schema; skip malformed/empty entries.
        if not oracle_id or not comment:
            continue
        batch.append((
            oracle_id,
            ruling.get('source'),
            ruling.get('published_at'),
            comment,
        ))
        if len(batch) >= 1000:
            _execute_rulings_batch(cur, batch)
            inserted += len(batch)
            batch = []
    if batch:
        _execute_rulings_batch(cur, batch)
        inserted += len(batch)
    return inserted


def _execute_rulings_batch(cur, batch: list) -> None:
    """Helper to batch insert ruling rows."""
    from psycopg2.extras import execute_values
    execute_values(
        cur,
        "INSERT INTO magic_stats_owner.card_rulings "
        "(oracle_id, source, published_at, comment) VALUES %s",
        batch
    )


# ---------------------------------------------------------------------------
# Deck strength rating (capped, confidence-weighted).
#
# There is ONE authoritative implementation: app/services/elo_service.py. The
# nightly job computes ratings by calling that service (via the ORM, inside a
# Flask app context) and persists exactly like the admin route GET /decks/elo.
# This deliberately does NOT re-implement the algorithm here -- a second copy
# drifted out of sync in the past, so the duplicate was removed.
# ---------------------------------------------------------------------------

def calculate_elo_ratings(conn=None):
    """Recalculate deck strength ratings using the single source of truth.

    Loads every deck, game and participant via the ORM and delegates to
    ``app.services.elo_service.recalculate_all_elo``, then persists the result
    (elo_rating, elo_rd, elo_games) with the same <5-games -> NULL gate as the
    admin route. Runs inside its own Flask app context, so the legacy ``conn``
    argument (a raw psycopg2 connection) is accepted for backwards-compatible
    call sites but ignored.
    """
    from collections import defaultdict as _defaultdict

    import sqlalchemy as sa

    from app import create_app, db as _db
    from app.models import Game, Participant, StatsDeck
    from app.services.elo_service import recalculate_all_elo

    app = create_app()
    with app.app_context():
        decks = _db.session.scalars(sa.select(StatsDeck)).all()
        games = _db.session.scalars(
            sa.select(Game).order_by(Game.date, Game.id)
        ).all()
        participants_by_game = _defaultdict(list)
        for p in _db.session.scalars(sa.select(Participant)).all():
            participants_by_game[p.game_id].append(p)

        results = recalculate_all_elo(decks, games, dict(participants_by_game))

        updated = 0
        for result in results:
            deck = _db.session.get(StatsDeck, result.deck_id)
            deck.elo_games = result.games_played
            if result.games_played >= 5:
                deck.elo_rating = round(result.new_rating)
                deck.elo_rd = round(result.rd)
                updated += 1
            else:
                deck.elo_rating = None
                deck.elo_rd = None
            _db.session.add(deck)
        _db.session.commit()

    print(f"  Updated {updated} decks with strength ratings ({len(games)} games processed)")


def reload_all_decks():
    """Re-import every linked deck's cards from its source site (Archidekt/Moxfield/ManaBox).

    Owner decision (spec S8, Q6): linked decks keep their nightly refresh; they cannot be changed
    on the site. Since S8 the refresh keeps the owner's collection marks (in deck, proxy, finish,
    language), like "apply" after "Check for changes" on the site.

    Reuses the application's import functions so the nightly run applies the
    same logic as a manual import: all cards are stored with an in_deck flag
    (derived from the card's primary category / board), and card ids that
    aren't present as that exact printing fall back to another printing by
    name. Must run AFTER the Scryfall card-data phase so the name fallback can
    resolve against fresh card rows.

    Runs inside a Flask app context because the import functions use the ORM.
    """
    # Imported lazily so the card-data phases don't depend on the app package.
    from app import create_app
    from app import db as _db
    from app.models import Deck
    from app.services.deck_sync_service import reload_keeping_marks

    app = create_app()
    with app.app_context():
        decks = Deck.query.all()
        reloaded = 0
        for deck in decks:
            if not deck.decksite or not deck.archidekt_id:
                continue
            if not any(site in deck.decksite for site in ('archidekt', 'moxfield', 'manabox')):
                continue
            try:
                # Same as "apply" after "Check for changes" (spec S8, owner decision Q6): the card
                # list follows the source and the owner's collection marks are kept.
                reload_keeping_marks(deck)
                # The commander follows the board. Nobody watches the nightly run, so a new commander only
                # unlinks the statistics deck (the owner decides on the list's Settings tab).
                from app.services.deck_edit_service import follow_commander_board
                follow_commander_board(deck, automatic=True)
                _db.session.commit()
                reloaded += 1
                time.sleep(1)
            except Exception as e:
                _db.session.rollback()
                print(f"  Error reloading deck {deck.id} ({deck.name}): {e}")
                continue
        print(f"  Reloaded {reloaded} decks")


# ---------------------------------------------------------------------------
# Target database and run options
# ---------------------------------------------------------------------------

# Phases in run order. `decktags` = Archidekt deck tags, `sets` = Scryfall set
# list, `cards` = Scryfall card data, `tags` = Scryfall oracle tags, `rulings` = card rulings, `decks` = deck
# reload from source sites, `formats` = Canadian Highlander points list (S9), `elo` = rating recalculation.
ALL_PHASES = ('decktags', 'sets', 'cards', 'tags', 'rulings', 'formats', 'decks', 'elo')
LOCAL_HOSTS = ('localhost', '127.0.0.1')


class TargetError(Exception):
    """The requested target database is not allowed."""


def _normalise_url(url: str | None) -> str:
    return (url or '').strip().replace('postgres://', 'postgresql://')


def resolve_target(target: str, environ) -> str:
    """Return the database URL for `target` ('prod' or 'local').

    'prod' returns DATABASE_URL (today's behaviour, used by the nightly job).
    'local' returns LOCAL_DATABASE_URL and refuses it when it equals
    DATABASE_URL or does not point at localhost / 127.0.0.1, so a local run can
    never write to the production database by mistake.
    """
    from urllib.parse import urlsplit

    prod_url = _normalise_url(environ.get('DATABASE_URL'))
    if target == 'prod':
        if not prod_url:
            raise TargetError('DATABASE_URL is not set.')
        return prod_url
    if target != 'local':
        raise TargetError(f'Unknown target {target!r}; use prod or local.')

    local_url = _normalise_url(environ.get('LOCAL_DATABASE_URL'))
    if not local_url:
        raise TargetError('LOCAL_DATABASE_URL is not set.')
    # The host check is what keeps a local run off production. DATABASE_URL
    # may legitimately equal LOCAL_DATABASE_URL (the owner points the app at
    # the local copy while testing), so equality alone is not refused.
    host = urlsplit(local_url).hostname
    if host not in LOCAL_HOSTS:
        raise TargetError(f'LOCAL_DATABASE_URL host {host!r} is not local; refusing to run.')
    return local_url


def parse_phases(value: str | None) -> tuple[str, ...]:
    """Parse the --phases comma list. None or 'all' means every phase."""
    if value is None or value.strip().lower() == 'all':
        return ALL_PHASES
    phases = tuple(p.strip().lower() for p in value.split(',') if p.strip())
    unknown = [p for p in phases if p not in ALL_PHASES]
    if unknown:
        raise ValueError(f"Unknown phase(s): {', '.join(unknown)}. "
                         f"Choose from: {', '.join(ALL_PHASES)}")
    return phases


def parse_args(argv=None):
    import argparse

    parser = argparse.ArgumentParser(
        description='Nightly data import: deck tags, Scryfall card data, oracle '
                    'tags, rulings, deck reload, Elo recalculation.')
    parser.add_argument(
        '--target', choices=('prod', 'local'), default='prod',
        help='Database to write to. prod (default) uses DATABASE_URL, as the '
             'nightly job does. local uses LOCAL_DATABASE_URL and refuses to run '
             'unless it is a different, local database.')
    parser.add_argument(
        '--phases', default=None,
        help=f"Comma list of phases to run (default: all). Choose from: {', '.join(ALL_PHASES)}.")
    parser.add_argument(
        '--bulk-file', default=None,
        help='Read Scryfall all_cards from this local .jsonl.gz instead of downloading it.')
    args = parser.parse_args(argv)
    try:
        args.phases = parse_phases(args.phases)
    except ValueError as e:
        parser.error(str(e))
    if args.bulk_file and not os.path.isfile(args.bulk_file):
        parser.error(f'--bulk-file not found: {args.bulk_file}')
    return args


# ---------------------------------------------------------------------------
# Phases
# ---------------------------------------------------------------------------

def run_decktags_phase(conn) -> None:
    """Phase 1: Archidekt deck tags (non-fatal)."""
    print('Fetching deck tags from Archidekt...')
    try:
        cur = conn.cursor()
        # The decklist owns its tags (decoupling plan 11.3, migration 027); the linked statistics deck gets a copy.
        cur.execute("""
            SELECT id, name, archidekt_id
            FROM magic_stats_owner.decklists
            WHERE archidekt_id IS NOT NULL AND archidekt_id != ''
        """)
        decks_with_archidekt = cur.fetchall()

        print(f'Found {len(decks_with_archidekt)} decks with Archidekt links')

        for deck_id, deck_name, archidekt_id in decks_with_archidekt:
            try:
                print(f'Fetching tags for deck: {deck_name} (ID: {deck_id})')
                deck = pyrchidekt.api.getDeckById(archidekt_id.strip())
                deck_tags = getattr(deck, 'deck_tags', [])

                # Replace only the imported tags; tags the owner added on the
                # site (source 'user') stay (S4b, migration deckbuilder/003).
                # A user tag with the same text wins: ON CONFLICT keeps it.
                cur.execute("DELETE FROM magic_stats_owner.decklist_tags "
                            "WHERE deck_id = %s AND source = 'import'", (deck_id,))

                if deck_tags:
                    for tag in deck_tags:
                        tag_name = tag['name'].strip()
                        if tag_name:
                            cur.execute("""
                                INSERT INTO magic_stats_owner.decklist_tags (deck_id, tag, source)
                                VALUES (%s, %s, 'import')
                                ON CONFLICT (deck_id, tag) DO NOTHING
                            """, (deck_id, tag_name))
                    print(f'  Saved {len(deck_tags)} tags')
                else:
                    print(f'  No tags found')

                # The linked statistics deck's copy follows the list (plan 11.3).
                cur.execute("""
                    DELETE FROM magic_stats_owner.deck_tags t
                    USING magic_stats_owner.decks s
                    WHERE s.decklist_id = %s AND t.deck_id = s.id
                """, (deck_id,))
                cur.execute("""
                    INSERT INTO magic_stats_owner.deck_tags (deck_id, tag, source)
                    SELECT s.id, l.tag, l.source
                    FROM magic_stats_owner.decklist_tags l
                    JOIN magic_stats_owner.decks s ON s.decklist_id = l.deck_id
                    WHERE l.deck_id = %s
                    ON CONFLICT (deck_id, tag) DO NOTHING
                """, (deck_id,))

                conn.commit()
                time.sleep(1)

            except Exception as e:
                print(f'  Error fetching tags for deck {deck_name}: {str(e)}')
                conn.rollback()
                continue

        print('Deck tags fetching completed!')
        cur.close()

    except Exception as e:
        print(f'Archidekt tags phase failed: {str(e)}')
        # Continue with the next phase regardless


def run_sets_phase(conn) -> None:
    """Sets: upsert Scryfall's set list into `sets` (non-fatal, never deletes)."""
    print('Fetching Scryfall set list...')
    try:
        from psycopg2.extras import execute_values

        headers = {'User-Agent': 'MagicWebStats/1.0', 'Accept': 'application/json'}
        response = requests.get('https://api.scryfall.com/sets', headers=headers, timeout=60)
        response.raise_for_status()
        rows = []
        for s in response.json().get('data', []):
            if not s.get('code') or not s.get('name'):
                continue
            rows.append((s['code'], s.get('id'), s['name'], s.get('set_type'), s.get('released_at'),
                         s.get('parent_set_code'), s.get('card_count'), s.get('digital'),
                         s.get('icon_svg_uri')))
        cur = conn.cursor()
        execute_values(cur, """
            INSERT INTO magic_stats_owner.sets
                (code, scryfall_id, name, set_type, released_at, parent_set_code, card_count, digital, icon_svg_uri)
            VALUES %s
            ON CONFLICT (code) DO UPDATE SET
                scryfall_id = EXCLUDED.scryfall_id, name = EXCLUDED.name, set_type = EXCLUDED.set_type,
                released_at = EXCLUDED.released_at, parent_set_code = EXCLUDED.parent_set_code,
                card_count = EXCLUDED.card_count, digital = EXCLUDED.digital,
                icon_svg_uri = EXCLUDED.icon_svg_uri, updated_at = now()
        """, rows)
        conn.commit()
        cur.close()
        print(f'Sets import complete: {len(rows)} sets.')
    except Exception as e:
        print(f"Sets import failed (non-fatal): {e}")
        conn.rollback()


# ---------------------------------------------------------------------------
# Card phase (spec S1): two passes over the bulk file, one flush function
# ---------------------------------------------------------------------------

_CHILD_TABLES = ('card_faces', 'card_colors', 'card_color_identity', 'card_keywords',
                 'card_legalities', 'card_promo_types', 'card_frame_effects', 'card_produced_mana')
_VALID_COLORS = frozenset('WUBRG')
_VALID_LEGALITY = frozenset(('legal', 'not_legal', 'banned', 'restricted'))


def _card_upsert_sql() -> str:
    cols = ', '.join(CARD_COLUMNS)
    updates = ', '.join(f'{c} = EXCLUDED.{c}' for c in CARD_COLUMNS if c != 'id')
    return (f"INSERT INTO magic_stats_owner.cards ({cols}) VALUES %s "
            f"ON CONFLICT (id) DO UPDATE SET {updates}")


def flush_batch(conn, cards: list[dict]) -> None:
    """Write one batch of cards and all their child rows, then commit.

    Child rows (faces, colors, color identity, keywords, legalities, promo
    types, frame effects, produced mana, token links) are deleted for the
    batch ids and re-inserted, so a card's child rows always match the latest
    Scryfall data. The cards themselves are upserted by id and never deleted.
    `first_print` is not touched here (computed after both passes).
    On error the transaction is rolled back and the exception re-raised.
    """
    if not cards:
        return
    from psycopg2.extras import execute_values

    # One row per id within a batch (the upsert cannot touch a row twice).
    unique = list({c['id']: c for c in cards}.values())
    ids = [c['id'] for c in unique]

    card_rows, faces, colors, identity, keywords, legalities = [], [], [], [], [], []
    promo, frames, mana, links = [], [], [], []
    for card in unique:
        cid = card['id']
        card_rows.append(card_row(card))
        faces.extend(face_rows(card))
        colors.extend({(cid, c) for c in (card.get('colors') or []) if c in _VALID_COLORS})
        identity.extend({(cid, c) for c in (card.get('color_identity') or []) if c in _VALID_COLORS})
        keywords.extend({(cid, k) for k in (card.get('keywords') or []) if k})
        legalities.extend((cid, f, s) for f, s in (card.get('legalities') or {}).items()
                          if s in _VALID_LEGALITY)
        promo.extend(promo_type_rows(card))
        frames.extend(frame_effect_rows(card))
        mana.extend(produced_mana_rows(card))
        links.extend(token_link_rows(card))

    cur = conn.cursor()
    try:
        for table in _CHILD_TABLES:
            cur.execute(f"DELETE FROM magic_stats_owner.{table} WHERE card_id = ANY(%s)", (ids,))
        cur.execute("DELETE FROM magic_stats_owner.card_token_links WHERE source_card_id = ANY(%s)", (ids,))

        execute_values(cur, _card_upsert_sql(), card_rows, page_size=500)
        if faces:
            execute_values(cur, """INSERT INTO magic_stats_owner.card_faces
                (card_id, face_index, name, mana_cost, type_line, oracle_text, image_uri, power, toughness)
                VALUES %s""", faces)
        for table, cols, rows in (
                ('card_colors', '(card_id, color)', colors),
                ('card_color_identity', '(card_id, color)', identity),
                ('card_keywords', '(card_id, keyword)', keywords),
                ('card_legalities', '(card_id, format, status)', legalities),
                ('card_promo_types', '(card_id, promo_type)', promo),
                ('card_frame_effects', '(card_id, frame_effect)', frames),
                ('card_produced_mana', '(card_id, color)', mana),
                ('card_token_links', '(source_card_id, token_card_id, token_name, token_type_line)', links)):
            if rows:
                execute_values(cur, f"INSERT INTO magic_stats_owner.{table} {cols} VALUES %s", rows)
        conn.commit()
    except Exception:
        conn.rollback()
        print(f"Batch failed (rolled back): first id {ids[0]}, last id {ids[-1]}")
        raise
    finally:
        cur.close()


def _download_bulk(url: str) -> str:
    """Download the gzipped bulk file to a temporary file; return its path."""
    import tempfile

    fd, path = tempfile.mkstemp(prefix='scryfall_all_cards_', suffix='.jsonl.gz')
    headers = {'User-Agent': 'MagicWebStats/1.0'}
    try:
        with os.fdopen(fd, 'wb') as fh, requests.get(url, stream=True, headers=headers, timeout=120) as resp:
            resp.raise_for_status()
            resp.raw.decode_content = False
            for chunk in resp.iter_content(chunk_size=1 << 20, decode_unicode=False):
                fh.write(chunk)
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    return path


def resolve_token_links(conn) -> None:
    """Set card_token_links.resolved_token_card_id (decision D5).

    1. the given token id, when that printing is stored;
    2. otherwise a stored token/emblem with the same name and type line,
       newest release first, then the lowest id;
    3. otherwise NULL (listed in the run report).
    """
    cur = conn.cursor()
    cur.execute("""
        UPDATE magic_stats_owner.card_token_links l
        SET resolved_token_card_id = l.token_card_id
        WHERE l.resolved_token_card_id IS DISTINCT FROM l.token_card_id
          AND EXISTS (SELECT 1 FROM magic_stats_owner.cards c WHERE c.id = l.token_card_id)""")
    cur.execute("""
        UPDATE magic_stats_owner.card_token_links l
        SET resolved_token_card_id = sub.id
        FROM (SELECT DISTINCT ON (name, type_line) id, name, type_line
              FROM magic_stats_owner.cards
              WHERE layout IN ('token', 'double_faced_token', 'emblem')
              ORDER BY name, type_line, released_at DESC NULLS LAST, id) sub
        WHERE NOT EXISTS (SELECT 1 FROM magic_stats_owner.cards c WHERE c.id = l.token_card_id)
          AND sub.name = l.token_name
          AND sub.type_line IS NOT DISTINCT FROM l.token_type_line
          AND l.resolved_token_card_id IS DISTINCT FROM sub.id""")
    conn.commit()
    cur.close()


def update_first_prints(conn) -> tuple[int, int]:
    """Recompute cards.first_print for all rows (decision D2).

    Only rows whose value changes are written. Returns (set_true, set_false).
    """
    from psycopg2.extras import execute_values

    cur = conn.cursor()
    cur.execute("""SELECT id, oracle_id, released_at, reprint, promo, booster, set_type,
                          collector_number, first_print FROM magic_stats_owner.cards""")
    cols = ('id', 'oracle_id', 'released_at', 'reprint', 'promo', 'booster', 'set_type',
            'collector_number', 'first_print')
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    winners = choose_first_prints(rows)
    to_true = [(r['id'],) for r in rows if r['id'] in winners and r['first_print'] is not True]
    to_false = [(r['id'],) for r in rows if r['id'] not in winners and r['first_print'] is not False]
    for value, ids in ((True, to_true), (False, to_false)):
        if ids:
            execute_values(cur, f"""UPDATE magic_stats_owner.cards c SET first_print = {str(value).upper()}
                                    FROM (VALUES %s) AS v(id) WHERE c.id = v.id""", ids, page_size=1000)
    conn.commit()
    cur.close()
    return len(to_true), len(to_false)


def run_cards_phase(conn, bulk_file: str | None = None) -> None:
    """Phase 2: Scryfall card data, two passes over the bulk file (spec S1).

    Pass 1 stores English paper printings with all attributes. Pass 2 stores
    paper printings of cards that have no English paper printing, one language
    per card, set and collector number. Then token links are resolved,
    first_print is recomputed and a run report is printed.

    Fatal on error (exits non-zero), as before. Card rows are never deleted.
    """
    collect_counts, format_counts = _report.collect_counts, _report.format_counts
    referenced_printings, usage_of = _report.referenced_printings, _report.usage_of

    print('Starting Scryfall card data fetch...')
    temp_path = None
    timings = {}
    try:
        t_start = time.time()
        cur = conn.cursor()
        cards_before = _count(cur, "SELECT count(*) FROM magic_stats_owner.cards")
        referenced = referenced_printings(cur)
        cur.close()

        if bulk_file:
            source = bulk_file
        else:
            url = get_bulk_data_uri("all_cards")
            print(f'Downloading card data from: {url}')
            temp_path = _download_bulk(url)
            source = temp_path
        print(f'Reading card data from: {source}')

        # ----- pass 1: English paper printings --------------------------------
        t0 = time.time()
        english_oracles: set = set()
        seen_ids: set = set()
        batch: list = []
        pass1 = 0
        for card in stream_jsonl_gz(source):
            if not keep_in_pass1(card):
                continue
            batch.append(card)
            english_oracles.add(card_oracle_id(card))
            seen_ids.add(card['id'])
            pass1 += 1
            if len(batch) >= BATCH_SIZE:
                flush_batch(conn, batch)
                batch = []
            if pass1 % 10000 == 0:
                print(f"  pass 1: {pass1} cards in {time.time() - t0:.1f}s")
        flush_batch(conn, batch)
        timings['pass 1'] = time.time() - t0
        print(f"Pass 1 complete: {pass1} English printings in {timings['pass 1']:.1f}s")

        # ----- pass 2: cards without an English paper printing ---------------
        t0 = time.time()
        best: dict = {}
        for card in stream_jsonl_gz(source):
            if not keep_in_pass2(card, english_oracles):
                continue
            key = pass2_key(card)
            current = best.get(key)
            if current is None or (language_rank(card.get('lang')), card['id']) < (
                    language_rank(current.get('lang')), current['id']):
                best[key] = card
        pass2_cards = list(best.values())
        for i in range(0, len(pass2_cards), BATCH_SIZE):
            flush_batch(conn, pass2_cards[i:i + BATCH_SIZE])
        seen_ids.update(c['id'] for c in pass2_cards)
        timings['pass 2'] = time.time() - t0
        print(f"Pass 2 complete: {len(pass2_cards)} printings of non-English-only cards in {timings['pass 2']:.1f}s")

        # ----- post-steps -----------------------------------------------------
        t0 = time.time()
        resolve_token_links(conn)
        set_true, set_false = update_first_prints(conn)
        timings['post-steps'] = time.time() - t0

        # ----- run report -----------------------------------------------------
        cur = conn.cursor()
        counts = collect_counts(cur)
        missing = sorted(set(referenced) - seen_ids)
        cur.execute("SELECT id, oracle_id FROM magic_stats_owner.cards WHERE id = ANY(%s)", (list(referenced),))
        changed_oracle = sorted(cid for cid, oid in cur.fetchall() if referenced.get(cid) != oid)
        missing_usage = usage_of(cur, missing[:50])
        cur.close()

        print('')
        print('===== Card import run report =====')
        print(f"cards before / after                 {cards_before} / {counts['cards_total']}"
              f"   (added {counts['cards_total'] - cards_before})")
        print(f"pass 1 English printings             {pass1}")
        print(f"pass 2 printings (no English)        {len(pass2_cards)}")
        print(f"first_print changed                  +{set_true} true, +{set_false} false")
        for line in format_counts(counts):
            print(line)
        print(f"referenced printings not in bulk     {len(missing)}")
        for cid, name, decks, coll in missing_usage:
            print(f"    {cid} {name}: {decks} deck lines, {coll} collection entries")
        print(f"referenced printings, oracle changed {len(changed_oracle)}"
              + (f"   e.g. {', '.join(changed_oracle[:10])}" if changed_oracle else ''))
        for label, seconds in timings.items():
            print(f"time {label:<32}{seconds:.1f}s")
        print(f"time card phase total               {time.time() - t_start:.1f}s")
        print('==================================')

    except requests.HTTPError as e:
        print(f"Card data download failed: {e.response.status_code} - {e.response.text}")
        sys.exit(1)
    except Exception as e:
        print(f"Card data processing failed: {e}")
        sys.exit(1)
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError as e:
                print(f"Warning: could not delete temporary file {temp_path}: {e}")


BATCH_SIZE = 1000


def _count(cur, sql: str) -> int:
    cur.execute(sql)
    return cur.fetchone()[0]


def run_oracle_tags_phase(conn) -> None:
    """Phase 3: Oracle tags (non-fatal)."""
    print('Fetching oracle tags...')
    try:
        tags_url = get_bulk_data_uri("oracle_tags")
        cur = conn.cursor()
        process_oracle_tags(cur, tags_url)
        conn.commit()
        cur.close()
        print('Oracle tags import complete.')
    except Exception as e:
        print(f"Oracle tags failed (non-fatal): {e}")
        conn.rollback()
        # Card data already committed, so we continue (Req 6.6)


def run_rulings_phase(conn) -> None:
    """Phase 4: Card rulings (non-fatal)."""
    print('Fetching card rulings...')
    try:
        rulings_url = get_bulk_data_uri("rulings")
        cur = conn.cursor()
        count = process_rulings(cur, rulings_url)
        conn.commit()
        cur.close()
        print(f'Card rulings import complete: {count} rulings.')
    except Exception as e:
        print(f"Card rulings failed (non-fatal): {e}")
        conn.rollback()
        # Card data already committed, so we continue.


def run_decks_phase() -> None:
    """Phase 5: Re-import decks from their source sites (non-fatal).

    Runs after card data so the name-based printing fallback resolves against
    fresh card rows. Refreshes each deck's cards + the in_deck flags.
    """
    print('Reloading decks from source sites...')
    try:
        reload_all_decks()
        print('Deck reload complete.')
    except Exception as e:
        print(f"Deck reload failed (non-fatal): {e}")


def run_elo_phase(conn) -> None:
    """Phase 6: Elo rating recalculation (non-fatal)."""
    print('Recalculating Elo ratings...')
    try:
        calculate_elo_ratings(conn)
        print('Elo ratings updated.')
    except Exception as e:
        print(f"Elo calculation failed (non-fatal): {e}")


def main(argv=None) -> None:
    args = parse_args(argv)
    load_dotenv()

    try:
        db_url = resolve_target(args.target, os.environ)
    except TargetError as e:
        print(f'ERROR: {e}')
        sys.exit(2)

    # Phases that build the Flask app (deck reload, Elo) read DATABASE_URL via
    # config.py. Point it at the chosen target BEFORE the app is imported so a
    # local run never touches production. (config.py's load_dotenv does not
    # override variables that are already set.)
    os.environ['DATABASE_URL'] = db_url
    phases = args.phases
    print(f"Fetching Card Data... target={args.target} phases={','.join(phases)}"
          + (f" bulk-file={args.bulk_file}" if args.bulk_file else ''))

    conn = psycopg2.connect(db_url)
    try:
        if 'decktags' in phases:
            run_decktags_phase(conn)
        if 'sets' in phases:
            run_sets_phase(conn)
        if 'cards' in phases:
            run_cards_phase(conn, args.bulk_file)
        if 'tags' in phases:
            run_oracle_tags_phase(conn)
        if 'rulings' in phases:
            run_rulings_phase(conn)
        if 'formats' in phases:
            run_formats_phase(conn)
            run_banlist_phase(conn)
        if 'decks' in phases:
            run_decks_phase()
        if 'elo' in phases:
            run_elo_phase(conn)
    finally:
        conn.close()
    print('All done!')


if __name__ == '__main__':
    main()
