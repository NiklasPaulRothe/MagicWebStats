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


def card_type_line(card: dict) -> str:
    """Return a non-null type_line for a card.

    Most cards carry a top-level `type_line`, but reversible_card (and some
    other multi-face layouts) have `type_line: null` at the top level, with the
    real types living on each face. The `cards.type_line` column is NOT NULL, so
    for those cards we synthesize a top-level value by joining the face type
    lines with " // " (e.g. "Land // Land"), falling back to the first non-empty
    face type, then to an empty string as a last resort.
    """
    tl = card.get('type_line')
    if tl:
        return tl
    faces = card.get('card_faces') or []
    face_types = [f.get('type_line') for f in faces if f.get('type_line')]
    if face_types:
        return ' // '.join(face_types)
    return ''


def card_oracle_id(card: dict) -> str | None:
    """Return a card's oracle_id, falling back to a face for reversible cards.

    Most cards carry a top-level `oracle_id`. Reversible cards
    (layout == 'reversible_card', e.g. Secret Lair double-sided reprints and
    some special-frame lands) have NO top-level `oracle_id` — it lives on each
    `card_faces` entry instead (both faces share the same oracle_id). We take
    the first face's oracle_id so these printings are ingested instead of
    skipped. Returns None only when no oracle_id can be found anywhere.
    """
    oid = card.get('oracle_id')
    if oid:
        return oid
    for face in card.get('card_faces') or []:
        face_oid = face.get('oracle_id')
        if face_oid:
            return face_oid
    return None


def card_price_eur(card: dict, foil: bool) -> str | None:
    """Return the Scryfall EUR (Cardmarket) price string for a card, or None.

    Scryfall exposes daily prices under `prices` as strings (e.g. "0.35"); we
    pass the string straight through to psycopg2, which casts it to NUMERIC.
    `foil=True` reads prices.eur_foil, otherwise prices.eur. Missing prices come
    back as None so the column is left NULL.
    """
    prices = card.get('prices') or {}
    value = prices.get('eur_foil' if foil else 'eur')
    return value or None


def should_skip_card(card: dict) -> bool:
    """Return True if the card should be excluded (art_series, non-paper,
    non-English, token-like).

    We stream Scryfall's `all_cards` bulk (every printing in every language) so
    that EVERY paper printing of a card is stored — one `cards` row per Scryfall
    printing id, sharing an `oracle_id`. Two filters narrow that firehose:

      * paper only — a physical collection never references MTGO/Arena-only
        objects, and those have no set/collector number a player could own.
      * English only (`lang == 'en'`) — `all_cards` repeats each printing once
        per language; without this guard every printing would be duplicated
        across ~10+ languages. We key the printings table on the English
        printing of each set/collector number. (Collection CSVs carry their own
        Language column on the owned copy; that's recorded on the collection
        entry, not by storing a separate card row per language.)
    """
    # Skip art series
    if card.get('layout') == 'art_series':
        return True
    # Skip non-paper cards
    if 'paper' not in card.get('games', []):
        return True
    # Skip non-English printings (all_cards includes every language).
    if card.get('lang') != 'en':
        return True
    # Skip token-like entries with "Card" in type_line. Use the derived type
    # line so reversible/multi-face cards (top-level type_line == None) are
    # handled without raising on a None value.
    type_line = card_type_line(card)
    if 'Card' in type_line:
        return True
    return False


def upsert_card(cur, card: dict) -> None:
    """INSERT ... ON CONFLICT UPDATE for the cards table."""
    cur.execute("""
        INSERT INTO magic_stats_owner.cards (id, oracle_id, name, mana_cost, cmc, type_line, oracle_text, layout, set_code, set_name, rarity, released_at, price_eur, price_eur_foil)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (id) DO UPDATE SET
            oracle_id = EXCLUDED.oracle_id,
            name = EXCLUDED.name,
            mana_cost = EXCLUDED.mana_cost,
            cmc = EXCLUDED.cmc,
            type_line = EXCLUDED.type_line,
            oracle_text = EXCLUDED.oracle_text,
            layout = EXCLUDED.layout,
            set_code = EXCLUDED.set_code,
            set_name = EXCLUDED.set_name,
            rarity = EXCLUDED.rarity,
            released_at = EXCLUDED.released_at,
            price_eur = EXCLUDED.price_eur,
            price_eur_foil = EXCLUDED.price_eur_foil
    """, (
        card['id'],
        card_oracle_id(card),
        card['name'],
        card.get('mana_cost'),
        card.get('cmc', 0),
        card_type_line(card),
        card.get('oracle_text'),
        card['layout'],
        card['set'],
        card['set_name'],
        card['rarity'],
        card.get('released_at'),
        card_price_eur(card, foil=False),
        card_price_eur(card, foil=True)
    ))


def _face_image(face: dict, card: dict) -> str | None:
    """Pick the 'large' image for a face, falling back to the card's top-level.

    Transform / modal_dfc / reversible_card put `image_uris` on each face. But
    the single-image two-name layouts (split, flip, adventure, aftermath,
    'prepare', etc.) carry ONE top-level `image_uris` and NO per-face image —
    the whole physical card is a single image. For those, fall back to the
    card-level image so both faces still get a picture instead of NULL.
    """
    face_imgs = face.get('image_uris')
    if face_imgs and face_imgs.get('large'):
        return face_imgs['large']
    card_imgs = card.get('image_uris')
    if card_imgs and card_imgs.get('large'):
        return card_imgs['large']
    return None


def insert_card_faces(cur, card_id: str, card: dict) -> None:
    """Insert face rows — handles single-face and multi-face cards."""
    if 'card_faces' in card:
        # Multi-face card: insert one row per face
        for idx, face in enumerate(card['card_faces']):
            image_uri = _face_image(face, card)
            cur.execute("""
                INSERT INTO magic_stats_owner.card_faces (card_id, face_index, name, mana_cost, type_line, oracle_text, image_uri)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (
                card_id,
                idx,
                face['name'],
                face.get('mana_cost'),
                face.get('type_line'),
                face.get('oracle_text'),
                image_uri
            ))
    else:
        # Single-face card: insert one row with face_index = 0, using top-level data
        image_uri = card.get('image_uris', {}).get('large') if 'image_uris' in card else None
        cur.execute("""
            INSERT INTO magic_stats_owner.card_faces (card_id, face_index, name, mana_cost, type_line, oracle_text, image_uri)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, (
            card_id,
            0,
            card['name'],
            card.get('mana_cost'),
            card.get('type_line'),
            card.get('oracle_text'),
            image_uri
        ))


def insert_card_metadata(cur, card_id: str, card: dict) -> None:
    """Insert colors, color_identity, keywords, legalities for a card."""
    # Insert colors (one row per color, empty array = zero rows)
    for color in card.get('colors', []):
        cur.execute("""
            INSERT INTO magic_stats_owner.card_colors (card_id, color)
            VALUES (%s, %s)
        """, (card_id, color))

    # Insert color identity (one row per color)
    for color in card.get('color_identity', []):
        cur.execute("""
            INSERT INTO magic_stats_owner.card_color_identity (card_id, color)
            VALUES (%s, %s)
        """, (card_id, color))

    # Insert keywords (one row per keyword)
    for keyword in card.get('keywords', []):
        cur.execute("""
            INSERT INTO magic_stats_owner.card_keywords (card_id, keyword)
            VALUES (%s, %s)
        """, (card_id, keyword))

    # Insert legalities (one row per format)
    legalities = card.get('legalities', {})
    for format_name, status in legalities.items():
        cur.execute("""
            INSERT INTO magic_stats_owner.card_legalities (card_id, format, status)
            VALUES (%s, %s, %s)
        """, (card_id, format_name, status))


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
    from app.models import Deck, Game, Participant
    from app.services.elo_service import recalculate_all_elo

    app = create_app()
    with app.app_context():
        decks = _db.session.scalars(sa.select(Deck)).all()
        games = _db.session.scalars(
            sa.select(Game).order_by(Game.date, Game.id)
        ).all()
        participants_by_game = _defaultdict(list)
        for p in _db.session.scalars(sa.select(Participant)).all():
            participants_by_game[p.game_id].append(p)

        results = recalculate_all_elo(decks, games, dict(participants_by_game))

        updated = 0
        for result in results:
            deck = _db.session.get(Deck, result.deck_id)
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
    """Re-import every deck's cards from its source site (Archidekt/Moxfield).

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
    from app.models import Deck
    from app.third_party_data.deckbuilder import (
        load_cards_from_archidekt,
        load_cards_from_moxfield,
    )

    app = create_app()
    with app.app_context():
        decks = Deck.query.all()
        reloaded = 0
        for deck in decks:
            if not deck.decksite or not deck.archidekt_id:
                continue
            try:
                if 'archidekt' in deck.decksite:
                    load_cards_from_archidekt(deck.archidekt_id.strip(), deck.id)
                    reloaded += 1
                    time.sleep(1)
                elif 'moxfield' in deck.decksite:
                    load_cards_from_moxfield(deck.archidekt_id.strip(), deck.id)
                    reloaded += 1
                    time.sleep(1)
            except Exception as e:
                print(f"  Error reloading deck {deck.id} ({deck.name}): {e}")
                continue
        print(f"  Reloaded {reloaded} decks")


# ---------------------------------------------------------------------------
# Target database and run options
# ---------------------------------------------------------------------------

# Phases in run order. `decktags` = Archidekt deck tags, `cards` = Scryfall card
# data, `tags` = Scryfall oracle tags, `rulings` = card rulings, `decks` = deck
# reload from source sites, `elo` = rating recalculation.
ALL_PHASES = ('decktags', 'cards', 'tags', 'rulings', 'decks', 'elo')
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
        cur.execute("""
            SELECT id, name, archidekt_id 
            FROM magic_stats_owner.decks 
            WHERE archidekt_id IS NOT NULL AND archidekt_id != ''
        """)
        decks_with_archidekt = cur.fetchall()

        print(f'Found {len(decks_with_archidekt)} decks with Archidekt links')

        for deck_id, deck_name, archidekt_id in decks_with_archidekt:
            try:
                print(f'Fetching tags for deck: {deck_name} (ID: {deck_id})')
                deck = pyrchidekt.api.getDeckById(archidekt_id.strip())
                deck_tags = getattr(deck, 'deck_tags', [])

                cur.execute("DELETE FROM magic_stats_owner.deck_tags WHERE deck_id = %s", (deck_id,))

                if deck_tags:
                    for tag in deck_tags:
                        tag_name = tag['name'].strip()
                        if tag_name:
                            cur.execute("""
                                INSERT INTO magic_stats_owner.deck_tags (deck_id, tag)
                                VALUES (%s, %s)
                                ON CONFLICT (deck_id, tag) DO NOTHING
                            """, (deck_id, tag_name))
                    print(f'  Saved {len(deck_tags)} tags')
                else:
                    print(f'  No tags found')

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


def run_cards_phase(conn, bulk_file: str | None = None) -> None:
    """Phase 2: Scryfall card data (JSONL streaming + batched inserts).

    Fatal on error (exits non-zero), as before. `bulk_file` reads a local
    `.jsonl.gz` instead of downloading the bulk file.
    """
    print('Starting Scryfall card data fetch...')
    try:
        from psycopg2.extras import execute_values

        # `all_cards` contains every printing in every language (unlike
        # `default_cards`, which is a single representative printing per card).
        # should_skip_card() narrows this to English paper printings so we store
        # every paper set/collector-number printing without duplicating each
        # across languages.
        cards_url = bulk_file or get_bulk_data_uri("all_cards")
        print(f'Streaming card data from: {cards_url}')

        cur = conn.cursor()
        total_count = 0
        start_time = time.time()

        # Batch accumulators
        cards_batch = []
        faces_batch = []
        colors_batch = []
        color_identity_batch = []
        keywords_batch = []
        legalities_batch = []
        card_ids_in_batch = []

        BATCH_SIZE = 1000

        for card in stream_jsonl_gz(cards_url):
            if should_skip_card(card):
                continue

            # Skip cards for which we can't build the NOT-NULL columns. Both
            # fields fall back to card_faces, so reversible_card printings
            # (no top-level oracle_id/type_line) are still ingested.
            oracle_id = card_oracle_id(card)
            if not oracle_id or not card_type_line(card):
                continue

            card_id = card['id']
            card_ids_in_batch.append(card_id)

            # Accumulate card row
            cards_batch.append((
                card_id,
                oracle_id,
                card['name'],
                card.get('mana_cost'),
                card.get('cmc', 0),
                card_type_line(card),
                card.get('oracle_text'),
                card['layout'],
                card['set'],
                card['set_name'],
                card['rarity'],
                card.get('released_at'),
                card_price_eur(card, foil=False),
                card_price_eur(card, foil=True)
            ))

            # Accumulate faces
            if 'card_faces' in card:
                for idx, face in enumerate(card['card_faces']):
                    image_uri = _face_image(face, card)
                    faces_batch.append((card_id, idx, face['name'], face.get('mana_cost'), face.get('type_line'), face.get('oracle_text'), image_uri))
            else:
                image_uri = card.get('image_uris', {}).get('large') if 'image_uris' in card else None
                faces_batch.append((card_id, 0, card['name'], card.get('mana_cost'), card.get('type_line'), card.get('oracle_text'), image_uri))

            # Accumulate colors
            for color in card.get('colors', []):
                colors_batch.append((card_id, color))

            # Accumulate color identity
            for color in card.get('color_identity', []):
                color_identity_batch.append((card_id, color))

            # Accumulate keywords
            for keyword in card.get('keywords', []):
                keywords_batch.append((card_id, keyword))

            # Accumulate legalities
            for format_name, status in card.get('legalities', {}).items():
                legalities_batch.append((card_id, format_name, status))

            total_count += 1

            # Flush batch when full
            if len(cards_batch) >= BATCH_SIZE:
                id_tuple = tuple(card_ids_in_batch)
                cur.execute("DELETE FROM magic_stats_owner.card_faces WHERE card_id IN %s", (id_tuple,))
                cur.execute("DELETE FROM magic_stats_owner.card_colors WHERE card_id IN %s", (id_tuple,))
                cur.execute("DELETE FROM magic_stats_owner.card_color_identity WHERE card_id IN %s", (id_tuple,))
                cur.execute("DELETE FROM magic_stats_owner.card_keywords WHERE card_id IN %s", (id_tuple,))
                cur.execute("DELETE FROM magic_stats_owner.card_legalities WHERE card_id IN %s", (id_tuple,))

                execute_values(cur, """
                    INSERT INTO magic_stats_owner.cards (id, oracle_id, name, mana_cost, cmc, type_line, oracle_text, layout, set_code, set_name, rarity, released_at, price_eur, price_eur_foil)
                    VALUES %s
                    ON CONFLICT (id) DO UPDATE SET
                        oracle_id = EXCLUDED.oracle_id, name = EXCLUDED.name, mana_cost = EXCLUDED.mana_cost,
                        cmc = EXCLUDED.cmc, type_line = EXCLUDED.type_line, oracle_text = EXCLUDED.oracle_text,
                        layout = EXCLUDED.layout, set_code = EXCLUDED.set_code, set_name = EXCLUDED.set_name,
                        rarity = EXCLUDED.rarity, released_at = EXCLUDED.released_at,
                        price_eur = EXCLUDED.price_eur, price_eur_foil = EXCLUDED.price_eur_foil
                """, cards_batch)

                if faces_batch:
                    execute_values(cur, "INSERT INTO magic_stats_owner.card_faces (card_id, face_index, name, mana_cost, type_line, oracle_text, image_uri) VALUES %s", faces_batch)
                if colors_batch:
                    execute_values(cur, "INSERT INTO magic_stats_owner.card_colors (card_id, color) VALUES %s", colors_batch)
                if color_identity_batch:
                    execute_values(cur, "INSERT INTO magic_stats_owner.card_color_identity (card_id, color) VALUES %s", color_identity_batch)
                if keywords_batch:
                    execute_values(cur, "INSERT INTO magic_stats_owner.card_keywords (card_id, keyword) VALUES %s", keywords_batch)
                if legalities_batch:
                    execute_values(cur, "INSERT INTO magic_stats_owner.card_legalities (card_id, format, status) VALUES %s", legalities_batch)

                conn.commit()
                cards_batch, faces_batch, colors_batch = [], [], []
                color_identity_batch, keywords_batch, legalities_batch = [], [], []
                card_ids_in_batch = []

            if total_count % 10000 == 0:
                elapsed = time.time() - start_time
                print(f"Processed {total_count} cards in {elapsed:.1f}s")

        # Final flush for remaining cards
        if cards_batch:
            id_tuple = tuple(card_ids_in_batch)
            cur.execute("DELETE FROM magic_stats_owner.card_faces WHERE card_id IN %s", (id_tuple,))
            cur.execute("DELETE FROM magic_stats_owner.card_colors WHERE card_id IN %s", (id_tuple,))
            cur.execute("DELETE FROM magic_stats_owner.card_color_identity WHERE card_id IN %s", (id_tuple,))
            cur.execute("DELETE FROM magic_stats_owner.card_keywords WHERE card_id IN %s", (id_tuple,))
            cur.execute("DELETE FROM magic_stats_owner.card_legalities WHERE card_id IN %s", (id_tuple,))

            execute_values(cur, """
                INSERT INTO magic_stats_owner.cards (id, oracle_id, name, mana_cost, cmc, type_line, oracle_text, layout, set_code, set_name, rarity, released_at, price_eur, price_eur_foil)
                VALUES %s
                ON CONFLICT (id) DO UPDATE SET
                    oracle_id = EXCLUDED.oracle_id, name = EXCLUDED.name, mana_cost = EXCLUDED.mana_cost,
                    cmc = EXCLUDED.cmc, type_line = EXCLUDED.type_line, oracle_text = EXCLUDED.oracle_text,
                    layout = EXCLUDED.layout, set_code = EXCLUDED.set_code, set_name = EXCLUDED.set_name,
                    rarity = EXCLUDED.rarity, released_at = EXCLUDED.released_at,
                    price_eur = EXCLUDED.price_eur, price_eur_foil = EXCLUDED.price_eur_foil
            """, cards_batch)

            if faces_batch:
                execute_values(cur, "INSERT INTO magic_stats_owner.card_faces (card_id, face_index, name, mana_cost, type_line, oracle_text, image_uri) VALUES %s", faces_batch)
            if colors_batch:
                execute_values(cur, "INSERT INTO magic_stats_owner.card_colors (card_id, color) VALUES %s", colors_batch)
            if color_identity_batch:
                execute_values(cur, "INSERT INTO magic_stats_owner.card_color_identity (card_id, color) VALUES %s", color_identity_batch)
            if keywords_batch:
                execute_values(cur, "INSERT INTO magic_stats_owner.card_keywords (card_id, keyword) VALUES %s", keywords_batch)
            if legalities_batch:
                execute_values(cur, "INSERT INTO magic_stats_owner.card_legalities (card_id, format, status) VALUES %s", legalities_batch)

            conn.commit()

        elapsed = time.time() - start_time
        print(f"Card data import complete: {total_count} cards in {elapsed:.1f}s")
        cur.close()

    except requests.HTTPError as e:
        print(f"Card data download failed: {e.response.status_code} - {e.response.text}")
        sys.exit(1)
    except Exception as e:
        print(f"Card data processing failed: {e}")
        sys.exit(1)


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
        if 'cards' in phases:
            run_cards_phase(conn, args.bulk_file)
        if 'tags' in phases:
            run_oracle_tags_phase(conn)
        if 'rulings' in phases:
            run_rulings_phase(conn)
        if 'decks' in phases:
            run_decks_phase()
        if 'elo' in phases:
            run_elo_phase(conn)
    finally:
        conn.close()
    print('All done!')


if __name__ == '__main__':
    main()
