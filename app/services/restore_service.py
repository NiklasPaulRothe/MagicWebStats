"""Restore a backup (spec S12a). ``preview`` changes nothing; ``apply`` writes and does not commit.

Merge (the default) adds what is missing. Replace first removes the user's decks without games, the folders,
the collection, the acquire lists and the settings (board templates, saved views and presets). Decks with games
are never deleted. A deck whose name the user already has is skipped unless the user chose "override" for it;
overriding a deck with another commander unlinks it from its statistics deck. A restore never deletes statistics.
Cards are found by Scryfall id, else by name (owned printing first); a card found neither way is reported.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa

from app import db
from app.models import (
    DECK_FORMAT_COMMANDER, DECK_FORMATS, DECK_STATUS_BUILDING, DECK_STATUSES, VISIBILITIES, VISIBILITY_SITE,
    AcquireItem, Achievement, BoardTemplate, Card, CardTag, CollectionEntryTag, CollectionTag, CollectionView,
    ColorIdentity, Deck, DeckBoard, DeckFolder, DeckSnapshot, DeckSnapshotBoard, DeckSnapshotLine, DeckTag,
    DeckVersionCard, DeckVersionHistory, DeckViewSettings, PlayerCollectionCard, SearchPreset, TAG_SOURCE_USER)
from app.services.backup_service import FORMAT, VERSION
from app.services.deck_edit_service import game_count
from app.services.deck_history import diff_lines, record_event, snapshot_lines

MAX_BYTES = 20 * 1024 * 1024
MODES = ('merge', 'replace')
CHOICES = ('skip', 'override')
REPLACE_WORD = 'REPLACE'
BOARD_KINDS = ('main', 'commander', 'companion', 'side', 'maybe', 'custom')
STATUSES = ('unset', 'in_deck', 'proxy', 'paper_proxy')
MAX_LINES = 5000
MAX_SNAPSHOTS = 50


def _t(message, **kw):
    from app.i18n import _
    return _(message, **kw)


class RestoreError(Exception):
    """The file or the request cannot be used. ``str(error)`` is fit for the user."""


# --- reading the file ------------------------------------------------------------------------------

def parse(text: str) -> dict:
    """The backup as a dict, or a RestoreError when it is not a backup of a known version."""
    if len(text.encode('utf-8')) > MAX_BYTES:
        raise RestoreError(_t('The file is too large (at most %(mb)s MB).', mb=MAX_BYTES // (1024 * 1024)))
    try:
        data = json.loads(text)
    except ValueError:
        raise RestoreError(_t('This file is not a backup of this site (it is not valid JSON).'))
    if not isinstance(data, dict) or data.get('format') != FORMAT:
        raise RestoreError(_t('This file is not a backup of this site.'))
    if data.get('version') != VERSION:
        raise RestoreError(_t('This backup has a version this site cannot read (%(version)s).',
                              version=data.get('version')))
    for key, kind in (('decks', list), ('folders', list), ('acquire', list), ('collection', dict),
                      ('settings', dict)):
        if not isinstance(data.get(key, kind()), kind):
            raise RestoreError(_t('The backup is damaged (%(part)s).', part=key))
        data.setdefault(key, kind())
    return data


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _str(value, limit=None) -> str:
    text = '' if value is None else str(value)
    return text[:limit] if limit else text


def _int(value, default=0, low=None, high=None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if low is not None and number < low:
        return default
    if high is not None and number > high:
        number = high
    return number


def _when(value):
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _decks(data) -> list[dict]:
    return [d for d in _list(data.get('decks')) if isinstance(d, dict) and _str(d.get('name')).strip()]


# --- cards ---------------------------------------------------------------------------------------

@dataclass
class CardFinder:
    """Scryfall id first, else the card by name (owned printing first). Results are cached."""
    player_id: int | None
    known: set = field(default_factory=set)
    by_name: dict = field(default_factory=dict)

    def preload(self, ids) -> None:
        ids = {i for i in ids if i} - self.known
        ids = list(ids)
        for start in range(0, len(ids), 500):
            self.known.update(db.session.scalars(sa.select(Card.id).where(Card.id.in_(ids[start:start + 500]))))

    def find(self, scryfall_id, name) -> str | None:
        if scryfall_id and scryfall_id in self.known:
            return scryfall_id
        if scryfall_id and db.session.get(Card, scryfall_id) is not None:
            self.known.add(scryfall_id)
            return scryfall_id
        key = (name or '').strip().lower()
        if not key:
            return None
        if key not in self.by_name:
            from app.services.deck_card_service import choose_default_printing
            from app.services.decklist_import_service import _printings_by_name
            printings = _printings_by_name(key)
            self.by_name[key] = choose_default_printing(self.player_id, printings).id if printings else None
        return self.by_name[key]


def _all_line_ids(decks) -> set:
    ids = set()
    for deck in decks:
        ids.update(_str(ln.get('scryfall_id')) for ln in _list(deck.get('lines')) if isinstance(ln, dict))
    return ids


# --- the preview ---------------------------------------------------------------------------------

def _same_deck(existing: Deck, backup: dict) -> bool:
    return (existing.commander == _str(backup.get('commander'))
            and (existing.partner or '') == _str(backup.get('partner'))
            and existing.color_identity == _str(backup.get('color_identity')))


def deck_plan(player_id: int, data: dict, mode: str) -> list[dict]:
    """One row per backup deck: is it new, does it exist, may it be overridden, and why not."""
    existing = {d.name: d for d in db.session.scalars(sa.select(Deck).where(Deck.player_id == player_id))}
    rows = []
    for index, backup in enumerate(_decks(data)):
        name = _str(backup.get('name')).strip()
        deck = existing.get(name)
        games = game_count(deck.id) if deck is not None else 0
        from app.services.deck_link_service import stats_deck_of
        linked = deck is not None and stats_deck_of(deck) is not None
        if deck is not None and mode == 'replace' and games == 0:
            deck = None                                  # replace deletes it first, so it is new again
        row = {'index': index, 'name': name, 'lines': len(_list(backup.get('lines'))), 'status': 'new',
               'games': games, 'override_allowed': True, 'reason': None, 'warning': None}
        if deck is not None:
            row['status'] = 'exists'
            if linked and not _same_deck(deck, backup):
                # Allowed, with a warning: the list is unlinked from its statistics deck, which keeps its games.
                row['warning'] = _t('The backup has another commander, partner or colour identity. The list will '
                                    'be unlinked from its statistics deck (it keeps its games).')
            if len(list(db.session.scalars(sa.select(DeckSnapshot.id).where(DeckSnapshot.deck_id == deck.id)))) \
                    >= MAX_SNAPSHOTS:
                row['override_allowed'] = False
                row['reason'] = _t('The deck already has %(max)s snapshots, so no safety copy can be made.',
                                   max=MAX_SNAPSHOTS)
        elif db.session.get(ColorIdentity, _str(backup.get('color_identity'))) is None:
            row['status'] = 'invalid'
            row['reason'] = _t('The colour identity %(value)s is unknown on this site.',
                               value=_str(backup.get('color_identity')))
        rows.append(row)
    return rows


def _collection_rows(data) -> list:
    from app.services import collection_import_service as imp
    rows = []
    for number, e in enumerate(_list((data.get('collection') or {}).get('entries')), start=1):
        if not isinstance(e, dict):
            continue
        try:
            price = Decimal(str(e['purchase_price'])) if e.get('purchase_price') not in (None, '') else None
        except (InvalidOperation, ValueError):
            price = None
        rows.append(imp.Row(
            line=number, name=_str(e.get('name')), count=_int(e.get('count'), 1, 1, 9999),
            scryfall_id=_str(e.get('scryfall_id')), set_text=_str(e.get('set_code')),
            number=_str(e.get('collector_number')), finish=imp.norm_finish(_str(e.get('finish'))),
            condition=_str(e.get('condition') or 'NM').upper(), language=_str(e.get('language') or 'EN').upper(),
            location=_str(e.get('location'), 60).strip(), tags=[_str(t, 40) for t in _list(e.get('tags')) if t][:20],
            price=price if price is None or price >= 0 else None, notes=_str(e.get('notes')) or None))
    return rows


def preview(user, data: dict, mode: str) -> dict:
    """What a restore would do. Changes nothing."""
    from app.services import collection_import_service as imp
    if mode not in MODES:
        raise RestoreError(_t('Unknown restore mode.'))
    player_id = user.player_id
    decks = _decks(data)
    finder = CardFinder(player_id)
    finder.preload(_all_line_ids(decks))
    unknown = []
    for deck in decks:
        for ln in _list(deck.get('lines')):
            if isinstance(ln, dict) and finder.find(_str(ln.get('scryfall_id')), _str(ln.get('name'))) is None:
                unknown.append({'deck': _str(deck.get('name')), 'name': _str(ln.get('name'))})
    rows = _collection_rows(data)
    collection = imp.preview(player_id, rows, 'replace' if mode == 'replace' else 'add') if rows else None
    existing_paths = set()
    from app.services.backup_service import folder_paths
    existing_paths = {tuple(p) for p in folder_paths(player_id).values()} if mode == 'merge' else set()
    folders = {tuple(_str(x) for x in p) for p in _list(data.get('folders')) if isinstance(p, list) and p}
    plan = deck_plan(player_id, data, mode)
    result = {
        'mode': mode, 'user': _str(data.get('user')), 'created_at': _str(data.get('created_at')),
        'decks': plan, 'decks_new': sum(1 for r in plan if r['status'] == 'new'),
        'decks_existing': sum(1 for r in plan if r['status'] == 'exists'),
        'unknown_cards': unknown[:200], 'unknown_total': len(unknown),
        'collection': collection, 'collection_problems': (collection or {}).get('problems', [])[:50],
        'folders_new': len(folders - existing_paths),
        'acquire': len(_list(data.get('acquire'))),
        'settings': {k: len(_list((data.get('settings') or {}).get(k)))
                     for k in ('board_templates', 'card_tags', 'view_settings', 'search_presets')},
        'views': len(_list((data.get('collection') or {}).get('views'))),
    }
    if mode == 'replace':
        result['removed'] = {
            'decks': sum(1 for d in db.session.scalars(sa.select(Deck).where(Deck.player_id == player_id))
                         if game_count(d.id) == 0),
            'kept_with_games': sum(1 for d in db.session.scalars(sa.select(Deck).where(Deck.player_id == player_id))
                                   if game_count(d.id) > 0),
            'entries': db.session.scalar(sa.select(sa.func.count()).select_from(PlayerCollectionCard)
                                         .where(PlayerCollectionCard.player_id == player_id)) or 0,
        }
    return result


# --- apply ---------------------------------------------------------------------------------------

def _purge_deck_rows(deck_id: int) -> None:
    """The rows that belong to a deck. The database deletes them with the deck; this does it explicitly,
    so the result is the same where foreign keys do not cascade (SQLite in the tests)."""
    from app.models import (DeckComponent, DeckComponentCategory, DeckComponentTag, DeckEvent)
    lines = sa.select(DeckComponent.id).where(DeckComponent.deck_id == deck_id)
    db.session.execute(sa.delete(DeckComponentTag).where(DeckComponentTag.deck_component_id.in_(lines)))
    db.session.execute(sa.delete(DeckComponentCategory).where(DeckComponentCategory.deck_component_id.in_(lines)))
    db.session.execute(sa.delete(DeckComponent).where(DeckComponent.deck_id == deck_id))
    versions = sa.select(DeckVersionHistory.id).where(DeckVersionHistory.deck_id == deck_id)
    db.session.execute(sa.delete(DeckVersionCard).where(DeckVersionCard.version_history_id.in_(versions)))
    db.session.execute(sa.delete(DeckVersionHistory).where(DeckVersionHistory.deck_id == deck_id))
    snapshots = sa.select(DeckSnapshot.id).where(DeckSnapshot.deck_id == deck_id)
    db.session.execute(sa.delete(DeckSnapshotLine).where(DeckSnapshotLine.snapshot_id.in_(snapshots)))
    db.session.execute(sa.delete(DeckSnapshotBoard).where(DeckSnapshotBoard.snapshot_id.in_(snapshots)))
    # Achievements belong to the statistics deck, which a restore never deletes.
    for model in (DeckSnapshot, DeckBoard, DeckTag, CardTag, DeckViewSettings, SearchPreset,
                  AcquireItem, DeckEvent):
        db.session.execute(sa.delete(model).where(model.deck_id == deck_id))
    db.session.flush()


def _clear(user) -> dict:
    """Replace mode: remove the user's own data except decks with games. Card tags stay (decks use them)."""
    from app.services.deck_edit_service import delete_deck
    player_id = user.player_id
    removed = {'decks': 0, 'entries': 0}
    for deck in list(db.session.scalars(sa.select(Deck).where(Deck.player_id == player_id))):
        if game_count(deck.id) == 0:
            _purge_deck_rows(deck.id)
            db.session.expire(deck)
            delete_deck(deck, user, stats_action='keep')       # a restore never deletes from the statistics
            removed['decks'] += 1
        else:
            deck.folder_id = None
    db.session.flush()
    folders = list(db.session.scalars(sa.select(DeckFolder).where(DeckFolder.player_id == player_id)))
    for folder in folders:
        folder.parent_id = None
    db.session.flush()
    for folder in folders:
        db.session.delete(folder)
    entry_ids = sa.select(PlayerCollectionCard.id).where(PlayerCollectionCard.player_id == player_id)
    db.session.execute(sa.delete(CollectionEntryTag).where(CollectionEntryTag.entry_id.in_(entry_ids)))
    removed['entries'] = db.session.execute(
        sa.delete(PlayerCollectionCard).where(PlayerCollectionCard.player_id == player_id)).rowcount or 0
    for tag in list(db.session.scalars(sa.select(CollectionTag).where(CollectionTag.player_id == player_id))):
        db.session.delete(tag)                 # through the session: a new tag may get the same id later
    db.session.execute(sa.delete(AcquireItem).where(AcquireItem.player_id == player_id))
    for model in (BoardTemplate, CollectionView, SearchPreset, DeckViewSettings):
        db.session.execute(sa.delete(model).where(model.user_id == user.id))
    from app.models import CardPackage
    for package in list(db.session.scalars(sa.select(CardPackage).where(CardPackage.user_id == user.id))):
        db.session.delete(package)            # through the session, so its lines go with it everywhere
    db.session.flush()
    return removed


def _folders(player_id: int, data: dict, decks: list[dict]) -> dict[tuple, int]:
    """Folder id per path, created when missing."""
    from app.services.backup_service import folder_paths
    by_path = {tuple(p): fid for fid, p in folder_paths(player_id).items()}
    wanted = {tuple(_str(x, 255) for x in p) for p in _list(data.get('folders')) if isinstance(p, list) and p}
    wanted |= {tuple(_str(x, 255) for x in _list(d.get('folder'))) for d in decks if _list(d.get('folder'))}
    for path in sorted(wanted, key=len):
        parent = None
        for depth in range(1, len(path) + 1):
            part = path[:depth]
            if part not in by_path:
                folder = DeckFolder(player_id=player_id, name=part[-1] or '_', parent_id=parent)
                db.session.add(folder)
                db.session.flush()
                by_path[part] = folder.id
            parent = by_path[part]
    return by_path


def _global_tags(user, names) -> dict[str, int]:
    tags = {t.name.lower(): t.id for t in db.session.scalars(
        sa.select(CardTag).where(CardTag.user_id == user.id, CardTag.deck_id.is_(None)))}
    for name in names:
        name = _str(name, 40).strip()
        if name and name.lower() not in tags:
            tag = CardTag(user_id=user.id, deck_id=None, name=name)
            db.session.add(tag)
            db.session.flush()
            tags[name.lower()] = tag.id
    return tags


def _deck_tags(user, deck: Deck, names) -> dict[str, int]:
    tags = {t.name.lower(): t.id for t in db.session.scalars(sa.select(CardTag).where(CardTag.deck_id == deck.id))}
    for name in names:
        name = _str(name, 40).strip()
        if name and name.lower() not in tags:
            tag = CardTag(user_id=user.id, deck_id=deck.id, name=name)
            db.session.add(tag)
            db.session.flush()
            tags[name.lower()] = tag.id
    return tags


def _tag_ids(names, deck_tags, global_tags) -> list[int]:
    ids = []
    for name in _list(names):
        key = _str(name).strip().lower()
        tag_id = deck_tags.get(key) or global_tags.get(key)
        if tag_id and tag_id not in ids:
            ids.append(tag_id)
    return ids


def _details(deck: Deck, backup: dict, keep_identity: bool) -> None:
    from app.services.deck_edit_service import NOTES_MAX_LENGTH, parse_budget
    if not keep_identity:
        deck.commander = _str(backup.get('commander')).strip() or deck.commander
        deck.partner = _str(backup.get('partner')).strip() or None
        if db.session.get(ColorIdentity, _str(backup.get('color_identity'))) is not None:
            deck.color_identity = _str(backup.get('color_identity'))
    fmt = _str(backup.get('format'))
    deck.format = fmt if fmt in DECK_FORMATS else (deck.format or DECK_FORMAT_COMMANDER)
    status = _str(backup.get('status'))
    deck.status = status if status in DECK_STATUSES else (deck.status or DECK_STATUS_BUILDING)
    visibility = _str(backup.get('visibility'))
    deck.visibility = visibility if visibility in VISIBILITIES else (deck.visibility or VISIBILITY_SITE)
    deck.notes = _str(backup.get('notes'), NOTES_MAX_LENGTH) or None
    from app.services.primer_service import MAX_PRIMER
    deck.primer = _str(backup.get('primer'), MAX_PRIMER) or None
    try:
        deck.budget_eur = parse_budget(backup.get('budget_eur'))
    except Exception:
        deck.budget_eur = None
    deck.image_uri = _str(backup.get('image_uri')) or None
    deck.decklist = _str(backup.get('decklist')) or None
    deck.decksite = _str(backup.get('decksite')) or None
    deck.archidekt_id = _str(backup.get('archidekt_id')) or None
    deck.pinned = bool(backup.get('pinned'))
    # 'cedh' in older backups is ignored: a deck is cEDH by its games (the deck flag is gone).
    deck.active = bool(backup.get('active', True))


def _played_version(deck: Deck, backup: dict) -> None:
    """The played mark belongs to the linked statistics deck (decoupling plan 11.4); without one it is skipped."""
    from app.services.deck_link_service import stats_deck_of
    from app.services.deck_version_service import is_label
    stats = stats_deck_of(deck)
    if stats is not None:
        played = _str(backup.get('played_version'))
        stats.played_version = played if is_label(played) else None


def _boards_payload(deck: Deck, backup: dict) -> list[dict]:
    from app.services.deck_undo_service import deck_state
    boards = []
    seen = set()
    for b in _list(backup.get('boards')):
        if not isinstance(b, dict) or not _str(b.get('name')).strip() or _str(b.get('name')) in seen:
            continue
        seen.add(_str(b.get('name')))
        kind = _str(b.get('kind'))
        boards.append({'board_id': None, 'name': _str(b.get('name'), 100), 'kind': kind if kind in BOARD_KINDS
                       else 'custom', 'position': _int(b.get('position'), 0), 'hidden': bool(b.get('hidden')),
                       'counts_deck': bool(b.get('counts_deck')), 'counts_price': bool(b.get('counts_price'))})
    if not any(b['kind'] == 'main' for b in boards):
        boards += [b for b in deck_state(deck)['boards'] if b['name'] not in seen]
    return boards


def _write_cards(user, deck: Deck, backup: dict, finder: CardFinder, global_tags: dict, report: dict) -> dict:
    from app.services.deck_card_service import clean_categories
    from app.services.deck_undo_service import _h_deck_state
    boards = _boards_payload(deck, backup)
    main = next((b['name'] for b in boards if b['kind'] == 'main'), boards[0]['name'] if boards else None)
    names = {b['name'] for b in boards}
    deck_tags = _deck_tags(user, deck, _list(backup.get('card_tags')))
    lines = []
    for ln in _list(backup.get('lines'))[:MAX_LINES]:
        if not isinstance(ln, dict):
            continue
        card_id = finder.find(_str(ln.get('scryfall_id')), _str(ln.get('name')))
        if card_id is None:
            report['unknown'].append({'deck': deck.name, 'name': _str(ln.get('name'))})
            continue
        try:
            categories = clean_categories([_str(c) for c in _list(ln.get('categories'))])
        except Exception:
            categories = []
        status = _str(ln.get('status'))
        lines.append({'line_id': None, 'card_id': card_id, 'name': _str(ln.get('name')) or None,
                      'count': _int(ln.get('count'), 1, 1, 999), 'board_id': None,
                      'board': _str(ln.get('board')) if _str(ln.get('board')) in names else main,
                      'finish': _str(ln.get('finish')) or 'Normal', 'language': _str(ln.get('language')) or 'EN',
                      'status': status if status in STATUSES else 'unset', 'categories': categories,
                      'tags': _tag_ids(ln.get('tags'), deck_tags, global_tags)})
    _h_deck_state(deck, {'boards': boards, 'lines': lines})
    return deck_tags


def _deck_tag_rows(deck: Deck, backup: dict) -> None:
    have = {t.tag for t in db.session.scalars(sa.select(DeckTag).where(DeckTag.deck_id == deck.id))}
    for t in _list(backup.get('tags')):
        if isinstance(t, dict) and _str(t.get('tag')).strip() and _str(t.get('tag'), 255) not in have:
            have.add(_str(t.get('tag'), 255))
            source = _str(t.get('source'))
            db.session.add(DeckTag(deck_id=deck.id, tag=_str(t.get('tag'), 255),
                                   source=source if source in ('import', 'user') else TAG_SOURCE_USER))
    from app.services.deck_link_service import copy_tags
    copy_tags(deck.id)


def _achievements(deck: Deck, backup: dict) -> None:
    """Achievements belong to the linked statistics deck; without one they are skipped."""
    from app.services.deck_link_service import stats_deck_of
    stats = stats_deck_of(deck)
    if stats is None:
        return
    have = {a.title for a in db.session.scalars(sa.select(Achievement).where(Achievement.deck_id == stats.id))}
    for a in _list(backup.get('achievements')):
        if isinstance(a, dict) and _str(a.get('title')) not in have:
            have.add(_str(a.get('title')))
            db.session.add(Achievement(deck_id=stats.id, title=_str(a.get('title')) or None,
                                       description=_str(a.get('description')) or None,
                                       amount=_int(a.get('amount'), 1, 0), achieved=_int(a.get('achieved'), 0, 0)))


def _versions(user, deck: Deck, backup: dict) -> None:
    from app.models import StatsDeckVersion
    from app.services.deck_link_service import stats_deck_of
    stats = stats_deck_of(deck)
    stats_had_history = stats is not None and db.session.scalar(
        sa.select(StatsDeckVersion.id).where(StatsDeckVersion.deck_id == stats.id).limit(1)) is not None
    for v in _list(backup.get('versions')):
        if not isinstance(v, dict):
            continue
        prev, new = _list(v.get('previous')) + [0, 0, 0], _list(v.get('new')) + [0, 0, 0]
        row = DeckVersionHistory(
            deck_id=deck.id, change_type=_str(v.get('change_type'), 20) or 'change', comment=_str(v.get('comment')) or None,
            previous_version=_int(prev[0], 0, 0), previous_patch=_int(prev[1], 0, 0), previous_change=_int(prev[2], 0, 0),
            new_version=_int(new[0], 0, 0), new_patch=_int(new[1], 0, 0), new_change=_int(new[2], 0, 0),
            timestamp=_when(v.get('timestamp')) or datetime.now(), user_id=user.id)
        row.cards = [DeckVersionCard(board_kind=_str(c.get('board_kind')) or 'main', board_name=_str(c.get('board_name')),
                                     card_id=_str(c.get('scryfall_id')) or None, name=_str(c.get('name')),
                                     count=_int(c.get('count'), 1, 1), finish=_str(c.get('finish')) or None,
                                     language=_str(c.get('language')) or None)
                     for c in _list(v.get('cards')) if isinstance(c, dict)]
        db.session.add(row)
        # A statistics deck made for the restored list starts with the same history (plan 11.4, rule 5), so its
        # games can be given any of these versions. One that already has history keeps its own.
        if stats is not None and not stats_had_history:
            db.session.add(StatsDeckVersion(
                deck_id=stats.id, change_type=row.change_type, comment=row.comment,
                previous_version=row.previous_version, previous_patch=row.previous_patch,
                previous_change=row.previous_change, new_version=row.new_version, new_patch=row.new_patch,
                new_change=row.new_change, timestamp=row.timestamp, user_id=user.id))


def _snapshots(user, deck: Deck, backup: dict, report: dict, deck_tags: dict, global_tags: dict) -> None:
    count = db.session.scalar(sa.select(sa.func.count()).select_from(DeckSnapshot)
                              .where(DeckSnapshot.deck_id == deck.id)) or 0
    for s in _list(backup.get('snapshots')):
        if not isinstance(s, dict):
            continue
        if count >= MAX_SNAPSHOTS:
            report['snapshots_skipped'] += 1
            continue
        snapshot = DeckSnapshot(deck_id=deck.id, user_id=user.id, name=_str(s.get('name'), 100) or '_',
                                note=_str(s.get('note')) or None)
        created = _when(s.get('created_at'))
        if created is not None:
            snapshot.created_at = created
        snapshot.boards = [DeckSnapshotBoard(
            name=_str(b.get('name')), kind=_str(b.get('kind')) if _str(b.get('kind')) in BOARD_KINDS else 'custom',
            position=_int(b.get('position'), 0), hidden=bool(b.get('hidden')), counts_deck=bool(b.get('counts_deck')),
            counts_price=bool(b.get('counts_price'))) for b in _list(s.get('boards')) if isinstance(b, dict)]
        snapshot.lines = [DeckSnapshotLine(
            board_name=_str(ln.get('board')), card_id=_str(ln.get('scryfall_id')) or None, name=_str(ln.get('name')),
            count=_int(ln.get('count'), 1, 1), finish=_str(ln.get('finish')) or None,
            language=_str(ln.get('language')) or None, categories=[_str(c) for c in _list(ln.get('categories'))],
            tags=_tag_ids(ln.get('tags'), deck_tags, global_tags)) for ln in _list(s.get('lines')) if isinstance(ln, dict)]
        db.session.add(snapshot)
        count += 1


def _new_deck(user, backup: dict, folder_id, stats_deck: bool = True) -> Deck:
    name = _str(backup.get('name'), 255).strip()
    version = _list(backup.get('version')) + [0, 0, 0]
    deck = Deck(name=name, commander=_str(backup.get('commander')).strip() or name,
                color_identity=_str(backup.get('color_identity')), player_id=user.player_id, folder_id=folder_id,
                version=_int(version[0], 0, 0), patch=_int(version[1], 0, 0), change=_int(version[2], 0, 0))
    _details(deck, backup, keep_identity=False)
    db.session.add(deck)
    db.session.flush()
    # With the page's "also create statistics decks" (decoupling plan 12.8). An unlinked statistics deck of the
    # same name and commander (its old games) is linked instead of making a new one.
    if stats_deck:
        from app.services.deck_link_service import create_stats_deck
        create_stats_deck(deck)
    return deck


def _restore_decks(user, data: dict, mode: str, choices: dict, finder: CardFinder, global_tags: dict,
                   folders: dict, report: dict, stats_decks: bool = True) -> dict[str, int]:
    from app.formatting import format_date
    from app.services.deck_snapshot_service import create_snapshot
    plan = {row['index']: row for row in deck_plan(user.player_id, data, mode)}
    existing = {d.name: d for d in db.session.scalars(sa.select(Deck).where(Deck.player_id == user.player_id))}
    for index, backup in enumerate(_decks(data)):
        row = plan[index]
        folder_id = folders.get(tuple(_str(x, 255) for x in _list(backup.get('folder')))) \
            if _list(backup.get('folder')) else None
        if row['status'] == 'invalid':
            report['skipped'].append({'name': row['name'], 'reason': row['reason']})
            continue
        deck = existing.get(row['name'])
        if deck is not None:
            if choices.get(index, 'skip') != 'override':
                report['skipped'].append({'name': row['name'], 'reason': _t('A deck with this name exists.')})
                if folder_id and deck.folder_id is None:
                    deck.folder_id = folder_id
                continue
            if not row['override_allowed']:
                report['skipped'].append({'name': row['name'], 'reason': row['reason']})
                continue
            before = snapshot_lines(deck.id)
            create_snapshot(deck, user, _t('Before restore %(date)s', date=format_date(date.today())))
            other_identity = not _same_deck(deck, backup)
            _details(deck, backup, keep_identity=False)
            from app.services.deck_link_service import unlink
            if other_identity and unlink(deck) is not None:
                # Never touch the statistics: the link breaks, the statistics deck keeps its games, name and
                # commander (the preview showed this as a warning).
                report.setdefault('warnings', []).append(
                    {'name': deck.name, 'reason': _t('Another commander: the list was unlinked from its '
                                                     'statistics deck, which keeps its games.')})
            _played_version(deck, backup)
            if folder_id:
                deck.folder_id = folder_id
            deck_tags = _write_cards(user, deck, backup, finder, global_tags, report)
            _deck_tag_rows(deck, backup)
            _achievements(deck, backup)
            _snapshots(user, deck, backup, report, deck_tags, global_tags)
            report['overridden'].append(deck.name)
        else:
            before = []
            deck = _new_deck(user, backup, folder_id, stats_decks)
            _played_version(deck, backup)
            deck_tags = _write_cards(user, deck, backup, finder, global_tags, report)
            _deck_tag_rows(deck, backup)
            _achievements(deck, backup)
            _versions(user, deck, backup)
            _snapshots(user, deck, backup, report, deck_tags, global_tags)
            existing[deck.name] = deck
            report['created'].append(deck.name)
        db.session.flush()
        diff = diff_lines(before, snapshot_lines(deck.id))
        record_event(deck.id, 'import', {'source': 'backup', 'added': diff['added'][:200],
                                         'removed': diff['removed'][:200], 'changed': diff['changed'][:200],
                                         'added_total': len(diff['added']), 'removed_total': len(diff['removed']),
                                         'changed_total': len(diff['changed'])})
    return {name: d.id for name, d in existing.items()}


def _restore_collection(user, data: dict, report: dict) -> None:
    from app.services import collection_import_service as imp
    rows = _collection_rows(data)
    if rows:
        try:
            result = imp.apply(user.player_id, rows, 'add')
        except imp.ImportError_:
            result = {'created': 0, 'merged': 0, 'cards': 0, 'skipped': len(rows)}
        report['collection'] = result
        _restore_trade_marks(user, data)
    from app.services.collection_edit_service import _tags_for
    names = [_str(n, 40).strip() for n in _list((data.get('collection') or {}).get('tags')) if _str(n).strip()]
    if names:
        _tags_for(user.player_id, names)


def _restore_trade_marks(user, data: dict) -> None:
    """Copies the backup offered for trade stay offered. Never lowers a mark the user already has. The
    visibility switch of the trade lists is not restored: it stays as the user set it."""
    from app.services import collection_import_service as imp
    marks = {}
    for e in _list((data.get('collection') or {}).get('entries')):
        if isinstance(e, dict) and _int(e.get('for_trade'), 0, 0, 9999) > 0:
            key = (_str(e.get('scryfall_id')), imp.norm_finish(_str(e.get('finish'))).lower(),
                   _str(e.get('condition') or 'NM').upper(), _str(e.get('language') or 'EN').upper(),
                   _str(e.get('location'), 60).strip())
            marks[key] = marks.get(key, 0) + _int(e.get('for_trade'), 0, 0, 9999)
    if not marks:
        return
    for entry in db.session.scalars(sa.select(PlayerCollectionCard).where(
            PlayerCollectionCard.player_id == user.player_id)):
        key = (entry.scryfall_id, (entry.finish or '').lower(), (entry.condition or '').upper(),
               (entry.language or '').upper(), (entry.location or '').strip())
        if key in marks:
            entry.for_trade_count = max(int(entry.for_trade_count or 0), min(marks[key], int(entry.count)))


def _restore_acquire(user, data: dict, deck_ids: dict, finder: CardFinder, report: dict) -> None:
    have = {(a.deck_id or 0, a.card_id, a.finish, a.language) for a in db.session.scalars(
        sa.select(AcquireItem).where(AcquireItem.player_id == user.player_id))}
    for item in _list(data.get('acquire')):
        if not isinstance(item, dict):
            continue
        deck_name = item.get('deck')
        deck_id = deck_ids.get(_str(deck_name)) if deck_name else None
        if deck_name and deck_id is None:
            continue
        card_id = finder.find(_str(item.get('scryfall_id')), _str(item.get('name')))
        if card_id is None:
            report['unknown'].append({'deck': _str(deck_name), 'name': _str(item.get('name'))})
            continue
        key = (deck_id or 0, card_id, _str(item.get('finish')) or 'Normal', _str(item.get('language')) or 'EN')
        if key in have:
            continue
        have.add(key)
        db.session.add(AcquireItem(player_id=user.player_id, deck_id=deck_id, card_id=card_id, finish=key[2],
                                   language=key[3], count=_int(item.get('count'), 1, 1, 99),
                                   note=_str(item.get('note'), 200) or None,
                                   offered=item.get('offered') is not False))
        report['acquire'] += 1


def _restore_settings(user, data: dict, deck_ids: dict) -> None:
    from app.services.view_settings import save_settings
    settings = data.get('settings') or {}
    names = {t.name.lower() for t in db.session.scalars(sa.select(BoardTemplate).where(BoardTemplate.user_id == user.id))}
    for t in _list(settings.get('board_templates')):
        if isinstance(t, dict) and _str(t.get('name')).strip() and _str(t.get('name')).lower() not in names:
            names.add(_str(t.get('name')).lower())
            db.session.add(BoardTemplate(user_id=user.id, name=_str(t.get('name'), 100), position=_int(t.get('position'), 0),
                                         hidden=bool(t.get('hidden')), counts_deck=bool(t.get('counts_deck')),
                                         counts_price=bool(t.get('counts_price'))))
    views = {v.name for v in db.session.scalars(sa.select(CollectionView).where(CollectionView.user_id == user.id))}
    for v in _list((data.get('collection') or {}).get('views')):
        if isinstance(v, dict) and _str(v.get('name')).strip() and _str(v.get('name')) not in views:
            views.add(_str(v.get('name')))
            db.session.add(CollectionView(user_id=user.id, name=_str(v.get('name'), 60),
                                          settings=v.get('settings') if isinstance(v.get('settings'), dict) else {},
                                          is_default=False))
    presets = {(p.deck_id, p.name) for p in db.session.scalars(sa.select(SearchPreset).where(SearchPreset.user_id == user.id))}
    for p in _list(settings.get('search_presets')):
        if not isinstance(p, dict) or not _str(p.get('name')).strip():
            continue
        deck_id = deck_ids.get(_str(p.get('deck'))) if p.get('deck') else None
        if p.get('deck') and deck_id is None:
            continue
        if (deck_id, _str(p.get('name'))) in presets:
            continue
        presets.add((deck_id, _str(p.get('name'))))
        db.session.add(SearchPreset(user_id=user.id, deck_id=deck_id, name=_str(p.get('name'), 60),
                                    filters=p.get('filters') if isinstance(p.get('filters'), dict) else {},
                                    is_default=False))
    have = {v.deck_id for v in db.session.scalars(sa.select(DeckViewSettings).where(DeckViewSettings.user_id == user.id))}
    for v in _list(settings.get('view_settings')):
        if not isinstance(v, dict) or not isinstance(v.get('settings'), dict):
            continue
        deck_id = deck_ids.get(_str(v.get('deck'))) if v.get('deck') else None
        if (v.get('deck') and deck_id is None) or deck_id in have:
            continue
        have.add(deck_id)
        try:
            save_settings(user.id, deck_id, v['settings'])
        except Exception:
            pass


def apply(user, data: dict, mode: str, choices: dict | None = None, confirm: str = '',
          stats_decks: bool = True) -> dict:
    """Restore the backup. ``choices`` maps a deck index to 'skip' or 'override'. ``stats_decks``: a restored new
    deck also gets a linked statistics deck (the page asks, decoupling plan 12.8). Does not commit."""
    if user.player_id is None:
        raise RestoreError(_t('Your account is not linked to a player yet.'))
    if mode not in MODES:
        raise RestoreError(_t('Unknown restore mode.'))
    if mode == 'replace' and (confirm or '').strip() != REPLACE_WORD:
        raise RestoreError(_t('To replace your data, type %(word)s in the confirmation field.', word=REPLACE_WORD))
    choices = {int(k): v for k, v in (choices or {}).items() if v in CHOICES}
    report = {'mode': mode, 'created': [], 'overridden': [], 'skipped': [], 'unknown': [], 'collection': None,
              'acquire': 0, 'snapshots_skipped': 0, 'removed': None}
    if mode == 'replace':
        report['removed'] = _clear(user)
    decks = _decks(data)
    finder = CardFinder(user.player_id)
    finder.preload(_all_line_ids(decks))
    global_tags = _global_tags(user, _list((data.get('settings') or {}).get('card_tags')))
    folders = _folders(user.player_id, data, decks)
    deck_ids = _restore_decks(user, data, mode, choices, finder, global_tags, folders, report, stats_decks)
    _restore_collection(user, data, report)
    _restore_acquire(user, data, deck_ids, finder, report)
    _restore_settings(user, data, deck_ids)
    report['packages'] = _restore_packages(user, data)
    db.session.flush()
    return report


def _restore_packages(user, data: dict) -> int:
    """Card packages (S12c) whose name the user does not have yet. Cards by oracle id, else by name."""
    from app.models import CardPackage, CardPackageLine
    from app.services.sharing_service import PACKAGE_LINES_MAX, _card_by_name
    have = {n.lower() for n in db.session.scalars(sa.select(CardPackage.name).where(CardPackage.user_id == user.id))}
    created = 0
    for p in _list(data.get('packages')):
        if not isinstance(p, dict) or not _str(p.get('name')).strip() or _str(p.get('name')).lower() in have:
            continue
        have.add(_str(p.get('name')).lower())
        package = CardPackage(user_id=user.id, name=_str(p.get('name'), 100), description=_str(p.get('description')) or None,
                              format=_str(p.get('format')) if _str(p.get('format')) in DECK_FORMATS else None,
                              public=bool(p.get('public')))
        seen = set()
        for ln in _list(p.get('lines'))[:PACKAGE_LINES_MAX]:
            if not isinstance(ln, dict):
                continue
            oracle = _str(ln.get('oracle_id'))
            if not oracle or db.session.scalar(sa.select(Card.id).where(Card.oracle_id == oracle).limit(1)) is None:
                card = _card_by_name(_str(ln.get('name')))
                oracle = card.oracle_id if card is not None else ''
            if not oracle or oracle in seen:
                continue
            seen.add(oracle)
            package.lines.append(CardPackageLine(oracle_id=oracle, name=_str(ln.get('name')) or '_',
                                                 count=_int(ln.get('count'), 1, 1, 99),
                                                 category=_str(ln.get('category'), 60) or None))
        db.session.add(package)
        created += 1
    return created
