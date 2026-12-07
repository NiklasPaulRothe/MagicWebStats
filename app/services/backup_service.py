"""A user's own backup (spec S12a): one JSON file, or a zip that can be read without the site.

The backup holds the decks of the user's player (details, boards, card lines with their marks, categories and
card tags, deck tags, achievements, version history with card lists, named snapshots), the folders, the
collection, the acquire lists and the wishlist, and the user's settings. Games, ratings and the undo history are
not part of it. Cards are named by Scryfall id and name. Read only.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal

import sqlalchemy as sa

from app import db
from app.models import (
    AcquireItem, Achievement, BoardTemplate, CardPackage, CardTag, CollectionEntryTag, CollectionTag, CollectionView, Deck,
    DeckBoard, DeckComponent, DeckComponentTag, DeckFolder, DeckSnapshot, DeckTag, DeckVersionHistory,
    DeckViewSettings, PlayerCollectionCard, SearchPreset, User)

FORMAT = 'magicwebstats-backup'
VERSION = 1
DECK_FILE_FORMATS = ('text', 'moxfield', 'archidekt')
ARCHIVED_FOLDER = 'Archived'


def _iso(value):
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _money(value):
    return None if value is None else str(Decimal(str(value)).quantize(Decimal('0.01')))


# --- folders -------------------------------------------------------------------------------------

def folder_paths(player_id: int) -> dict[int, list[str]]:
    """Every folder of the player as its path of names from the top."""
    folders = {f.id: f for f in db.session.scalars(sa.select(DeckFolder).where(DeckFolder.player_id == player_id))}
    paths: dict[int, list[str]] = {}

    def path(folder_id, seen=()):
        if folder_id in paths:
            return paths[folder_id]
        folder = folders.get(folder_id)
        if folder is None or folder_id in seen:          # a broken or circular tree ends here
            return []
        parent = path(folder.parent_id, seen + (folder_id,)) if folder.parent_id else []
        paths[folder_id] = parent + [folder.name]
        return paths[folder_id]

    for folder_id in folders:
        path(folder_id)
    return paths


# --- decks ---------------------------------------------------------------------------------------

def _lines_by_deck(deck_ids) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {i: [] for i in deck_ids}
    if not deck_ids:
        return out
    tag_rows = db.session.execute(
        sa.select(DeckComponentTag.deck_component_id, CardTag.name)
        .join(CardTag, CardTag.id == DeckComponentTag.tag_id)
        .join(DeckComponent, DeckComponent.id == DeckComponentTag.deck_component_id)
        .where(DeckComponent.deck_id.in_(deck_ids))).all()
    tags: dict[int, list[str]] = {}
    for line_id, name in tag_rows:
        tags.setdefault(line_id, []).append(name)
    rows = db.session.execute(
        sa.select(DeckComponent, DeckBoard.name)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(DeckComponent.deck_id.in_(deck_ids))
        .order_by(DeckComponent.deck_id, DeckBoard.position, DeckComponent.name, DeckComponent.id)).all()
    for line, board_name in rows:
        out[line.deck_id].append({
            'board': board_name, 'scryfall_id': line.card_id, 'name': line.name or '', 'count': line.count or 1,
            'finish': line.physical_finish or 'Normal', 'language': line.physical_language or 'EN',
            'status': line.physical_status or 'unset',
            'categories': [c.category for c in sorted(line.categories, key=lambda c: c.position)],
            'tags': sorted(tags.get(line.id, []), key=str.lower)})
    return out


def _deck_dict(deck: Deck, folder: list[str] | None, lines: list[dict], tag_names: dict[int, str]) -> dict:
    boards = db.session.scalars(sa.select(DeckBoard).where(DeckBoard.deck_id == deck.id)
                                .order_by(DeckBoard.position, DeckBoard.id)).all()
    versions = db.session.scalars(sa.select(DeckVersionHistory).where(DeckVersionHistory.deck_id == deck.id)
                                  .order_by(DeckVersionHistory.id)).all()
    snapshots = db.session.scalars(sa.select(DeckSnapshot).where(DeckSnapshot.deck_id == deck.id)
                                   .order_by(DeckSnapshot.id)).all()
    # The played mark and the achievements belong to the linked statistics deck (decoupling plan 11.4, 12.5).
    from app.services.deck_link_service import stats_deck_of
    stats = stats_deck_of(deck)
    achievements = db.session.scalars(sa.select(Achievement).where(Achievement.deck_id == stats.id)
                                      .order_by(Achievement.id)).all() if stats is not None else []
    return {
        'name': deck.name, 'commander': deck.commander, 'partner': deck.partner,
        'color_identity': deck.color_identity, 'format': deck.format, 'status': deck.status,
        'visibility': deck.visibility, 'notes': deck.notes, 'primer': deck.primer,
        'budget_eur': _money(deck.budget_eur),
        'image_uri': deck.image_uri, 'decklist': deck.decklist, 'decksite': deck.decksite,
        'archidekt_id': deck.archidekt_id, 'pinned': bool(deck.pinned),
        'active': bool(deck.active), 'version': [deck.version or 0, deck.patch or 0, deck.change or 0],
        'played_version': stats.played_version if stats is not None else None, 'folder': folder or [],
        'tags': [{'tag': t.tag, 'source': t.source} for t in db.session.scalars(
            sa.select(DeckTag).where(DeckTag.deck_id == deck.id).order_by(DeckTag.tag))],
        'card_tags': sorted(db.session.scalars(sa.select(CardTag.name).where(CardTag.deck_id == deck.id)),
                            key=str.lower),
        'boards': [{'name': b.name, 'kind': b.kind, 'position': b.position, 'hidden': bool(b.hidden),
                    'counts_deck': bool(b.counts_deck), 'counts_price': bool(b.counts_price)} for b in boards],
        'lines': lines,
        'achievements': [{'title': a.title, 'description': a.description, 'amount': a.amount,
                          'achieved': a.achieved} for a in achievements],
        'versions': [{
            'change_type': v.change_type, 'comment': v.comment, 'timestamp': _iso(v.timestamp),
            'previous': [v.previous_version, v.previous_patch, v.previous_change],
            'new': [v.new_version, v.new_patch, v.new_change],
            'cards': [{'board_kind': c.board_kind, 'board_name': c.board_name, 'scryfall_id': c.card_id,
                       'name': c.name, 'count': c.count, 'finish': c.finish, 'language': c.language}
                      for c in v.cards]} for v in versions],
        'snapshots': [{
            'name': s.name, 'note': s.note, 'created_at': _iso(s.created_at),
            'boards': [{'name': b.name, 'kind': b.kind, 'position': b.position, 'hidden': bool(b.hidden),
                        'counts_deck': bool(b.counts_deck), 'counts_price': bool(b.counts_price)} for b in s.boards],
            'lines': [{'board': ln.board_name, 'scryfall_id': ln.card_id, 'name': ln.name, 'count': ln.count,
                       'finish': ln.finish, 'language': ln.language, 'categories': list(ln.categories or []),
                       'tags': sorted({tag_names[t] for t in (ln.tags or []) if t in tag_names}, key=str.lower)}
                      for ln in s.lines]} for s in snapshots],
    }


# --- the whole backup ----------------------------------------------------------------------------

def build_backup(user: User) -> dict:
    """Everything of the user as a JSON-ready dict."""
    player_id = user.player_id
    paths = folder_paths(player_id) if player_id is not None else {}
    decks = db.session.scalars(sa.select(Deck).where(Deck.player_id == player_id)
                               .order_by(Deck.name, Deck.id)).all() if player_id is not None else []
    deck_names = {d.id: d.name for d in decks}
    tag_names = {t.id: t.name for t in db.session.scalars(sa.select(CardTag).where(CardTag.user_id == user.id))}
    lines = _lines_by_deck([d.id for d in decks])

    entries = []
    if player_id is not None:
        entry_tags: dict[int, list[str]] = {}
        for entry_id, name in db.session.execute(
                sa.select(CollectionEntryTag.entry_id, CollectionTag.name)
                .join(CollectionTag, CollectionTag.id == CollectionEntryTag.tag_id)
                .where(CollectionTag.player_id == player_id)):
            entry_tags.setdefault(entry_id, []).append(name)
        for e in db.session.scalars(sa.select(PlayerCollectionCard).where(PlayerCollectionCard.player_id == player_id)
                                    .order_by(sa.func.lower(PlayerCollectionCard.name), PlayerCollectionCard.id)):
            entries.append({
                'scryfall_id': e.scryfall_id, 'name': e.name, 'set_code': e.set_code, 'set_name': e.set_name,
                'collector_number': e.collector_number, 'finish': e.finish, 'condition': e.condition,
                'language': e.language, 'location': e.location or '', 'count': e.count, 'notes': e.notes,
                'purchase_price': _money(e.purchase_price),
                'for_trade': max(0, min(int(e.for_trade_count or 0), int(e.count))),
                'tags': sorted(entry_tags.get(e.id, []), key=str.lower)})

    acquire = [{'deck': deck_names.get(a.deck_id) if a.deck_id else None, 'scryfall_id': a.card_id,
                'finish': a.finish, 'language': a.language, 'count': a.count, 'note': a.note,
                'offered': bool(a.offered)}
               for a in db.session.scalars(sa.select(AcquireItem).where(AcquireItem.player_id == player_id)
                                           .order_by(AcquireItem.id))] if player_id is not None else []
    names = {a.card_id for a in db.session.scalars(sa.select(AcquireItem).where(AcquireItem.player_id == player_id))}
    if names:
        from app.models import Card
        card_names = dict(db.session.execute(sa.select(Card.id, Card.name).where(Card.id.in_(names))).all())
        for item in acquire:
            item['name'] = card_names.get(item['scryfall_id'], '')

    return {
        'format': FORMAT, 'version': VERSION, 'created_at': datetime.now().isoformat(timespec='seconds'),
        'user': user.username,
        'folders': sorted((p for p in paths.values()), key=lambda p: [x.lower() for x in p]),
        'decks': [_deck_dict(d, paths.get(d.folder_id), lines[d.id], tag_names) for d in decks],
        'collection': {
            'entries': entries,
            'tags': sorted(db.session.scalars(sa.select(CollectionTag.name).where(
                CollectionTag.player_id == player_id)), key=str.lower) if player_id is not None else [],
            'views': [{'name': v.name, 'settings': v.settings, 'is_default': bool(v.is_default)}
                      for v in db.session.scalars(sa.select(CollectionView).where(CollectionView.user_id == user.id)
                                                  .order_by(CollectionView.id))],
        },
        'acquire': acquire,
        'packages': [{'name': p.name, 'description': p.description, 'format': p.format, 'public': bool(p.public),
                      'lines': [{'oracle_id': ln.oracle_id, 'name': ln.name, 'count': ln.count,
                                 'category': ln.category} for ln in p.lines]}
                     for p in db.session.scalars(sa.select(CardPackage).where(CardPackage.user_id == user.id)
                                                 .order_by(CardPackage.id))],
        'settings': {
            'board_templates': [{'name': t.name, 'position': t.position, 'hidden': bool(t.hidden),
                                 'counts_deck': bool(t.counts_deck), 'counts_price': bool(t.counts_price)}
                                for t in db.session.scalars(sa.select(BoardTemplate).where(
                                    BoardTemplate.user_id == user.id).order_by(BoardTemplate.position,
                                                                                BoardTemplate.id))],
            'card_tags': sorted(db.session.scalars(sa.select(CardTag.name).where(
                CardTag.user_id == user.id, CardTag.deck_id.is_(None))), key=str.lower),
            'view_settings': [{'deck': deck_names.get(v.deck_id) if v.deck_id else None, 'settings': v.settings}
                              for v in db.session.scalars(sa.select(DeckViewSettings).where(
                                  DeckViewSettings.user_id == user.id).order_by(DeckViewSettings.id))
                              if v.deck_id is None or v.deck_id in deck_names],
            'search_presets': [{'deck': deck_names.get(p.deck_id) if p.deck_id else None, 'name': p.name,
                                'filters': p.filters, 'is_default': bool(p.is_default)}
                               for p in db.session.scalars(sa.select(SearchPreset).where(
                                   SearchPreset.user_id == user.id).order_by(SearchPreset.id))
                               if p.deck_id is None or p.deck_id in deck_names],
        },
    }


def backup_json(user: User) -> str:
    return json.dumps(build_backup(user), ensure_ascii=False, indent=1)


def backup_filename(user: User, extension: str) -> str:
    base = re.sub(r'[^A-Za-z0-9_-]+', '_', user.username or 'user').strip('_')[:40] or 'user'
    return f'backup_{base}_{date.today().isoformat()}.{extension}'


# --- the readable zip ----------------------------------------------------------------------------

def _safe_part(text: str) -> str:
    part = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', text or '').strip(' .')
    return part[:80] or '_'


def build_zip(user: User, deck_format: str = 'text') -> bytes:
    """The JSON backup, one file per deck in the chosen format, and the collection as CSV."""
    from app.services.collection_export_service import export_csv
    from app.services.decklist_export_service import export_deck
    deck_format = deck_format if deck_format in DECK_FILE_FORMATS else 'text'
    player_id = user.player_id
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('backup.json', backup_json(user))
        if player_id is not None:
            paths = folder_paths(player_id)
            used: set[str] = set()
            for deck in db.session.scalars(sa.select(Deck).where(Deck.player_id == player_id).order_by(Deck.name)):
                content, _name, _mime = export_deck(deck, deck_format, 'all', owner=True)
                parts = [ARCHIVED_FOLDER] if not deck.active else []
                parts += [_safe_part(p) for p in paths.get(deck.folder_id, [])]
                path = 'decks/' + '/'.join(parts + [_safe_part(deck.name)])
                if path.lower() in used:
                    path = f'{path} ({deck.id})'
                used.add(path.lower())
                archive.writestr(f'{path}.txt', content)
            archive.writestr('collection.csv', ''.join(export_csv(player_id, {}, preset='site')))
    return buffer.getvalue()
