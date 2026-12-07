import html
import json
import logging
import re
import time
import traceback
from urllib.parse import urlparse

import pyrchidekt
import requests
from flask import redirect, url_for
from flask_login import login_required
from pyrchidekt.api import getDeckById

import sqlalchemy as sa

from app import db, third_party_data
from app.auth import min_role_required, ROLE_MAINTAINER
from app.models import DeckComponent, DeckComponentCategory, Deck, DeckTag, Card
from app.services.deck_history import records_import
from app.third_party_data import bp

logger = logging.getLogger(__name__)


def resolve_card_id(uid, name):
    """Return a card_id that exists in our cards table.

    Prefers the exact printing uid from the source site. When that printing is
    not in our DB (we store one printing per card from Scryfall's default_cards
    bulk), fall back to any printing of the same name so the component still
    links to a real card instead of storing NULL. Returns None only when the
    card cannot be found at all.
    """
    if uid and db.session.get(Card, uid) is not None:
        return uid
    if name:
        fallback = db.session.scalar(
            sa.select(Card.id).where(Card.name == name).limit(1)
        )
        if fallback is not None:
            return fallback
    return None

# Canonical finish tokens, matching how the player collection stores them
# ('Normal' / 'Foil' / 'Etched'). Deck components store the same tokens so a
# card's finish can be matched against the collection.
_FINISH_NORMAL = 'Normal'
_FINISH_FOIL = 'Foil'
_FINISH_ETCHED = 'Etched'


def normalize_finish(value) -> str:
    """Map a source finish value to a canonical 'Normal'/'Foil'/'Etched' token.

    Accepts the varied shapes the source sites use — Archidekt's `modifier`
    ('Normal'/'Foil'/'Etched') and Moxfield's finish strings ('nonFoil'/'foil'/
    'etched'). Anything unrecognized (or empty) falls back to 'Normal'.
    """
    token = (value or '').strip().lower()
    if token in ('foil', 'f'):
        return _FINISH_FOIL
    if token in ('etched', 'foil-etched', 'foiletched'):
        return _FINISH_ETCHED
    return _FINISH_NORMAL


def moxfield_entry_finish(entry: dict) -> str:
    """Derive a canonical finish token from a Moxfield board entry.

    Moxfield has used a couple of shapes over time: a `finish` string
    ('nonFoil'/'foil'/'etched'), and/or boolean `isFoil` / `isEtched` flags.
    Check the string first, then the booleans; default to 'Normal'.
    """
    finish = entry.get('finish')
    if finish:
        return normalize_finish(finish)
    if entry.get('isEtched'):
        return _FINISH_ETCHED
    if entry.get('isFoil'):
        return _FINISH_FOIL
    return _FINISH_NORMAL


# Archidekt primary category of sideboard cards (compared lower-case). Since
# S5b these are imported onto the sideboard board instead of being skipped.
SKIPPED_ARCHIDEKT_CATEGORY = 'sideboard'


MOXFIELD_API_BASE = 'https://api2.moxfield.com/v2'
# Moxfield sits behind Cloudflare and rejects requests without a browser-like
# User-Agent, so we send one explicitly.
MOXFIELD_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    ),
}


MANABOX_BASE = 'https://manabox.app'
# A ManaBox share id, e.g. "AZuio7tud-KMfQKkueBJ0g" (URL-safe base64).
_MANABOX_ID_RE = re.compile(r'[A-Za-z0-9_-]{6,64}')
# ManaBox `boardCategory` values, taken from the enum in manabox.app's deck page
# script: commander=0, oathbreaker=1, signatureSpell=2, mainboard=3,
# sideboard=4, maybeboard=5. ManaBox's own card count treats 0-3 as the deck.
MANABOX_IN_DECK_BOARDS = {0, 1, 2, 3}
MANABOX_SIDEBOARD = 4
MANABOX_MAYBEBOARD = 5
_SCRYFALL_ID_RE = re.compile(
    r'/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.'
)
# The deck sits in the props of the page's "Main" Astro island.
_MANABOX_PROPS_RE = re.compile(
    r'<astro-island[^>]*component-export="Main"[^>]*props="([^"]*)"'
)


def _manabox_id_from_url(url):
    """Return the share id of a https://manabox.app/decks/<id> URL, else None."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or '').lower()
    if host not in ('manabox.app', 'www.manabox.app'):
        return None
    parts = [p for p in parsed.path.split('/') if p]
    if len(parts) >= 2 and parts[0] == 'decks' and _MANABOX_ID_RE.fullmatch(parts[1]):
        return parts[1]
    return None


def get_id_from_url(url):
    if 'manabox' in url:
        manabox_id = _manabox_id_from_url(url)
        return ('manabox', manabox_id) if manabox_id else None

    if 'archidekt' in url:
        splitted = url.split('/')
        next = False
        for i in splitted:
            if next == True:
                return ('archidekt', i)
            if i == 'decks':
                next = True
        return None

    if 'moxfield' in url:
        splitted = url.split('/')
        next = False
        for i in splitted:
            if next == True and i != '':
                return ('moxfield', i)
            if i == 'decks':
                next = True
        return None

    return None

# --- Boards (spec S5b) -------------------------------------------------------
# Each source's own grouping is mapped to a board kind; custom boards are
# (kind 'custom', name). Mapping helpers are pure so they can be tested.

def archidekt_board(primary_category, included: bool):
    """Board for an Archidekt card from its primary category and inclusion flag."""
    from app.models import BOARD_COMMANDER, BOARD_MAIN, BOARD_MAYBE, BOARD_SIDE
    cat = (primary_category or '').strip().lower()
    if cat == 'commander':
        return BOARD_COMMANDER, None
    if cat == SKIPPED_ARCHIDEKT_CATEGORY:
        return BOARD_SIDE, None
    return (BOARD_MAIN if included else BOARD_MAYBE), None


MOXFIELD_BOARDS = {
    'commanders': ('commander', None),
    'companions': ('companion', None),
    'mainboard': ('main', None),
    'signatureSpells': ('main', None),
    'sideboard': ('side', None),
    'maybeboard': ('maybe', None),
    'attractions': ('custom', 'Attractions'),
    'stickers': ('custom', 'Stickers'),
    'tokens': ('custom', 'Tokens'),
}


def manabox_board(code):
    """Board for a ManaBox boardCategory code, or None for an unknown code."""
    return {0: ('commander', None), 1: ('commander', None), 2: ('main', None), 3: ('main', None),
            MANABOX_SIDEBOARD: ('side', None), MANABOX_MAYBEBOARD: ('maybe', None)}.get(code)


def board_for(deck_id, kind, name=None):
    """The DeckBoard of this kind (custom: by name), created when missing."""
    from app.models import BOARD_CUSTOM, DeckBoard, _create_default_boards
    if kind == BOARD_CUSTOM:
        board = db.session.scalar(sa.select(DeckBoard).where(
            DeckBoard.deck_id == deck_id, DeckBoard.kind == BOARD_CUSTOM, DeckBoard.name == name))
        if board is None:
            last = db.session.scalar(
                sa.select(sa.func.max(DeckBoard.position)).where(DeckBoard.deck_id == deck_id)) or 0
            board = DeckBoard(deck_id=deck_id, name=name, kind=BOARD_CUSTOM, position=last + 1,
                              counts_deck=False, counts_price=False)
            db.session.add(board)
            db.session.flush()
        return board
    board = db.session.scalar(sa.select(DeckBoard).where(
        DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))
    if board is None:
        _create_default_boards(db.session.connection(), deck_id)
        board = db.session.scalar(sa.select(DeckBoard).where(
            DeckBoard.deck_id == deck_id, DeckBoard.kind == kind))
    return board


def replace_import_tags(deck_id, names) -> int:
    """Replace the deck's imported tags with ``names`` (S4b, Requirement 15.2).

    Only rows with source 'import' are deleted; tags the owner added on the
    site (source 'user') are kept. An imported name that equals a user tag is
    skipped, so it stays a single 'user' row. Names are stripped and
    de-duplicated in order. Returns the number of imported tags written.
    The caller owns the transaction (savepoint) and the commit.
    """
    from app.models import TAG_SOURCE_IMPORT, TAG_SOURCE_USER

    # DELETE before INSERT, flushed: the unit of work would otherwise order the
    # INSERTs first and violate the (deck_id, tag) unique constraint.
    DeckTag.query.filter(
        DeckTag.deck_id == deck_id, DeckTag.source == TAG_SOURCE_IMPORT
    ).delete(synchronize_session=False)
    db.session.flush()

    user_tags = set(db.session.scalars(
        sa.select(DeckTag.tag).where(DeckTag.deck_id == deck_id, DeckTag.source == TAG_SOURCE_USER)
    ).all())
    seen = set()
    for raw in names or []:
        name = str(raw).strip()
        if not name or name in seen or name in user_tags:
            continue
        seen.add(name)
        db.session.add(DeckTag(deck_id=deck_id, tag=name, source=TAG_SOURCE_IMPORT))
    db.session.flush()
    # The linked statistics deck keeps a copy of the list's tags (decoupling plan 11.3).
    from app.services.deck_link_service import copy_tags
    copy_tags(deck_id)
    return len(seen)


def _astro_value(value):
    """Decode an Astro island prop value.

    Astro serialises every prop as ``[type, payload]``: type 0 is a plain value
    (objects hold more encoded values), type 1 an array. Other types (dates,
    maps, ...) don't occur in the deck data and are returned as their payload.
    """
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], int):
        kind, payload = value
        if kind == 1:
            return [_astro_value(v) for v in payload]
        if isinstance(payload, dict):
            return {k: _astro_value(v) for k, v in payload.items()}
        return payload
    return value


def fetch_manabox_deck(manabox_id):
    """Return the deck dict embedded in a public ManaBox deck page.

    ManaBox has no public API. Its deck page (https://manabox.app/decks/<id>)
    is rendered on the server and carries the full deck, including every card,
    in the props of its "Main" component. Raises ValueError for a bad id or a
    page without deck data, and requests errors for network/HTTP failures.
    """
    manabox_id = manabox_id.strip()
    if not _MANABOX_ID_RE.fullmatch(manabox_id):
        raise ValueError('Invalid ManaBox deck id: %r' % manabox_id)
    response = requests.get(
        '%s/decks/%s' % (MANABOX_BASE, manabox_id),
        headers=MOXFIELD_HEADERS,  # same browser-like User-Agent
        timeout=30,
    )
    response.raise_for_status()
    match = _MANABOX_PROPS_RE.search(response.text)
    if not match:
        raise ValueError('No deck data found on the ManaBox page.')
    props = json.loads(html.unescape(match.group(1)))
    deck = _astro_value(props.get('deck'))
    if not isinstance(deck, dict) or not isinstance(deck.get('cards'), list):
        raise ValueError('Unexpected ManaBox deck format.')
    return deck


def manabox_scryfall_id(card: dict):
    """The printing's Scryfall id, read from its Scryfall image URL (or None)."""
    for image in card.get('images') or []:
        for url in (image or {}).values():
            match = _SCRYFALL_ID_RE.search(str(url))
            if match:
                return match.group(1)
    return None


# --- Source decks (spec S8): fetching is separate from writing ---------------
# ``fetch_*_source`` reads a deck from its site and returns plain data, without touching the
# database, so the sync can show a preview before anything changes (I7). ``write_source``
# replaces a deck's cards with such data; the ``load_cards_from_*`` loaders are the two steps.
#
# A source is {'name': str, 'tags': list[str] | None, 'lines': [line, ...]} with
# line = {'name', 'uid', 'quantity', 'kind', 'board_name', 'categories', 'finish'}.
# ``tags`` None means "leave the deck's imported tags as they are" (ManaBox, or a tag error).


def fetch_archidekt_source(archidekt_id):
    deck = pyrchidekt.api.getDeckById(archidekt_id.strip())
    # Which category names count as "in deck". A card's inclusion is decided by
    # its PRIMARY (first) category only — Archidekt lets a card carry several
    # categories (e.g. "Considered,Burn"), but the first one is authoritative.
    included_categories = {dc.name for dc in deck.categories if dc.included_in_deck}
    lines = []
    for card in deck.cards:
        try:
            name = card.card.oracle_card.name
            # De-duplicate while keeping order: Archidekt can list the same
            # category twice on one card (e.g. ['Removal (Artifact)',
            # 'Removal (Artifact)']), which would violate the
            # (deck_component_id, category) primary key and abort the import.
            categories = list(dict.fromkeys(card.categories))
            primary_category = categories[0] if categories else None
            # Board by primary category (spec S5b). The sideboard is imported onto its
            # own board, which does not count toward the deck, even when Archidekt
            # marks it "included in deck".
            kind, board_name = archidekt_board(primary_category, primary_category in included_categories)
            lines.append({'name': name, 'uid': card.card.uid, 'quantity': card.quantity, 'kind': kind,
                          'board_name': board_name, 'categories': categories,
                          'finish': normalize_finish(getattr(card, 'modifier', None))})
        except Exception:
            name = getattr(getattr(getattr(card, 'card', None), 'oracle_card', None), 'name', '?')
            logger.error('%s could not be processed: %s', name, traceback.format_exc())
    tags = None
    try:
        deck_tags = getattr(deck, 'deck_tags', [])
        logger.info(deck_tags)
        tags = [tag['name'] for tag in deck_tags or []]
    except Exception as e:
        logger.error('Error reading tags of Archidekt deck %s: %s', archidekt_id, e)
    return {'name': getattr(deck, 'name', ''), 'tags': tags, 'lines': lines}


def _moxfield_tags(deck):
    """Moxfield has no single flat "tags" list like Archidekt's deck_tags.

    User-applied tags live in `authorTags`, an object/map of category -> list of tag strings
    (e.g. {"Archetype": ["Combo"]}). Moxfield's curated categories live in `hubs`, a list of
    objects with a `name`. Both are flattened into tag strings. The parsing is defensive
    because an empty deck returns authorTags={} and hubs=[], and the populated shape is only
    loosely documented.
    """
    deck_tags = []
    author_tags = deck.get('authorTags') or {}
    if isinstance(author_tags, dict):
        for values in author_tags.values():
            if isinstance(values, (list, tuple)):
                deck_tags.extend(str(v) for v in values)
            else:
                deck_tags.append(str(values))
    elif isinstance(author_tags, (list, tuple)):
        deck_tags.extend(str(v) for v in author_tags)
    for hub in deck.get('hubs') or []:
        if isinstance(hub, dict):
            name = hub.get('name')
            if name:
                deck_tags.append(str(name))
        elif hub:
            deck_tags.append(str(hub))
    return deck_tags


def fetch_moxfield_source(moxfield_id):
    response = requests.get(
        '%s/decks/all/%s' % (MOXFIELD_API_BASE, moxfield_id.strip()),
        headers=MOXFIELD_HEADERS,
        timeout=30,
    )
    response.raise_for_status()
    deck = response.json()
    # Moxfield splits a deck into several named "boards", each a dict keyed by card name whose
    # value holds `quantity` and a nested `card` object. Every Moxfield board maps to one of
    # ours (spec S5b), the sideboard and the attractions, stickers and tokens boards included.
    lines = []
    for source_board, (kind, custom_name) in MOXFIELD_BOARDS.items():
        board = deck.get(source_board)
        if not isinstance(board, dict):          # Moxfield sends "tokens" as a plain list: not a card board
            continue
        for card_name, entry in board.items():
            try:
                card = entry.get('card', {})
                lines.append({'name': card.get('name', card_name), 'uid': card.get('scryfall_id'),
                              'quantity': entry.get('quantity', 1), 'kind': kind, 'board_name': custom_name,
                              'categories': [], 'finish': moxfield_entry_finish(entry)})
            except Exception:
                logger.error('%s could not be processed: %s', card_name, traceback.format_exc())
    tags = None
    try:
        tags = _moxfield_tags(deck)
        logger.info(tags)
    except Exception as e:
        logger.error('Error reading tags of Moxfield deck %s: %s', moxfield_id, e)
    return {'name': deck.get('name', ''), 'tags': tags, 'lines': lines}


def fetch_manabox_source(manabox_id):
    """ManaBox: commander, oathbreaker, signature spell and mainboard cards are in the deck
    (commander and oathbreaker on the commander zone); sideboard and maybeboard cards go to their
    own boards. The finish comes from `variant`. ManaBox decks have no deck tags."""
    deck = fetch_manabox_deck(manabox_id)
    lines = []
    for card in deck['cards']:
        name = card.get('name') if isinstance(card, dict) else None
        try:
            code = card.get('boardCategory')
            mapped = manabox_board(code)
            if mapped is None:
                logger.warning('Skipping %s: unknown ManaBox board %r', name, code)
                continue
            lines.append({'name': name, 'uid': manabox_scryfall_id(card), 'quantity': card.get('quantity', 1),
                          'kind': mapped[0], 'board_name': mapped[1], 'categories': [],
                          'finish': normalize_finish(card.get('variant'))})
        except Exception:
            logger.error('%s could not be processed: %s', name, traceback.format_exc())
    return {'name': deck.get('name', ''), 'tags': None, 'lines': lines}


SOURCE_FETCHERS = {
    'archidekt': fetch_archidekt_source,
    'moxfield': fetch_moxfield_source,
    'manabox': fetch_manabox_source,
}


def fetch_source(decksite, site_id):
    """The source deck for a deck's site and id; raises when the site is unknown or the fetch fails."""
    for key, fetcher in SOURCE_FETCHERS.items():
        if key in (decksite or ''):
            return fetcher(site_id.strip())
    raise ValueError('Unsupported deck source: %r' % decksite)


def write_source(deck_id, source):
    """Replace the deck's cards with the source's lines, then its imported tags. Commits."""
    for component in DeckComponent.query.filter(DeckComponent.deck_id == deck_id).all():
        db.session.delete(component)
    for line in source['lines']:
        try:
            board = board_for(deck_id, line['kind'], line['board_name'])
            # Resolve to a card_id that exists in our DB (falls back to another printing by
            # name when the exact printing isn't stored).
            card_id = resolve_card_id(line['uid'], line['name'])
            # Each card gets its own SAVEPOINT: if this card fails to save, only it is rolled
            # back and the rest of the import (and the deck link) still commits.
            with db.session.begin_nested():
                component = DeckComponent(
                    deck_id=deck_id, card_id=card_id, name=line['name'], count=line['quantity'],
                    board_id=board.id, in_deck=board.counts_deck, physical_finish=line['finish'])
                db.session.add(component)
                # Every category (ordered): position 0 = primary, >= 1 secondary. Flush first
                # so the component has an id to reference.
                db.session.flush()
                for position, category in enumerate(line['categories']):
                    db.session.add(DeckComponentCategory(
                        deck_component_id=component.id, category=category, position=position))
                db.session.flush()
        except Exception:
            logger.error('%s could not be processed: %s', line.get('name'), traceback.format_exc())
            continue
    if source.get('tags') is not None:
        # Tags inside a SAVEPOINT so a tag error rolls back only the tag changes.
        tag_savepoint = db.session.begin_nested()
        try:
            # Replace only the imported tags; tags the owner added stay.
            saved = replace_import_tags(deck_id, source['tags'])
            logger.info('Saved %d tags for deck %s', saved, deck_id)
            tag_savepoint.commit()
        except Exception as e:
            tag_savepoint.rollback()
            logger.error('Error saving tags for deck %s: %s%s', deck_id, str(e), traceback.format_exc())
    try:
        db.session.commit()
    except Exception as e:
        logger.error("Something went wrong while committing to the database for %s: %s",
                     source.get('name'), e)
        db.session.rollback()
    logger.info('end load cards....')


def _load(fetcher, site_id, deck_id):
    logger.info('load cards...')
    logger.info(site_id)
    try:
        source = fetcher(site_id)
    except Exception as e:
        logger.error("Failed to load deck %s: %s", site_id, e)
        return
    write_source(deck_id, source)


@records_import
def load_cards_from_archidekt(archidekt_id, deck_id):
    _load(fetch_archidekt_source, archidekt_id, deck_id)


@records_import
def load_cards_from_moxfield(moxfield_id, deck_id):
    _load(fetch_moxfield_source, moxfield_id, deck_id)


@records_import
def load_cards_from_manabox(manabox_id, deck_id):
    """Replace the deck's cards with the ManaBox deck's cards (see fetch_manabox_source)."""
    _load(fetch_manabox_source, manabox_id, deck_id)


@bp.route('/LoadAllDecks', methods=['GET'])
@min_role_required(ROLE_MAINTAINER)
@login_required
def load_all_decks():
    decks = Deck.query.all()
    for deck in decks:
        if not deck.decklist == None and deck.decksite == None:
            deckbuilder = third_party_data.deckbuilder.get_id_from_url(deck.decklist)
            if deckbuilder is None:
                logger.warning("Could not extract deck ID from URL: %s", deck.decklist)
                continue
            deck.decksite = deckbuilder[0].strip()
            deck.archidekt_id = deckbuilder[1].strip()
            db.session.commit()
        if not deck.decksite == None:
            try:
                if 'archidekt' in deck.decksite:
                    load_cards_from_archidekt(deck.archidekt_id.strip(), deck.id)
                    time.sleep(1)
                elif 'moxfield' in deck.decksite:
                    load_cards_from_moxfield(deck.archidekt_id.strip(), deck.id)
                    time.sleep(1)
                elif 'manabox' in deck.decksite:
                    load_cards_from_manabox(deck.archidekt_id.strip(), deck.id)
                    time.sleep(1)
            except Exception as e:
                logger.error("Error loading deck %s: %s", deck.id, e)
                deck.decksite = None
                deck.archidekt_id = None
                db.session.commit()

    return redirect(url_for('main.index'), code=302)
