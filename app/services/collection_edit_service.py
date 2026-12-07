"""Editing the collection (spec S10b, plan H5 to H7, H13, H16).

Edit one entry (also moving only some of its copies), bulk edit, locations, tags and the extras view.
Nothing here commits: the caller owns the transaction and rolls back on ``CollectionEditError``, so
every action is all or nothing.

The entry key is (printing, finish, condition, language, location). An edit that makes an entry equal
to another one of the same owner **merges** them: counts add up, the purchase price becomes the
average weighted by count (an unknown price does not change the average), tags are joined.

The claim rule is not touched: a deck line claims copies by printing, finish and language through the
owner's "in deck" mark. An edit that leaves a pool with fewer copies than the decks claim goes ahead
and returns the affected decks as a warning.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa

from app import db
from app.models import (Card, CollectionEntryTag, CollectionTag, Deck, DeckBoard, DeckComponent,
                        PlayerCollectionCard as E)
from app.services.collection_service import CONDITION_CHOICES, FINISH_CHOICES, LANGUAGE_CHOICES

LANGUAGES = tuple(code for code, _label in LANGUAGE_CHOICES)
LOCATION_MAX = 60
NOTES_MAX = 500
TAG_MAX = 40
TAGS_PER_ENTRY = 20
MAX_COUNT = 999
MAX_BULK = 500
MAX_ALL_MATCHING = 5000
BULK_ACTIONS = ('location', 'tag_add', 'tag_remove', 'condition', 'language', 'finish', 'remove')


class CollectionEditError(Exception):
    """A rule was broken. ``str(error)`` is a translated message fit for the user."""


class EntryNotFound(CollectionEditError):
    pass


class EntryForbidden(CollectionEditError):
    pass


@dataclass
class EditResult:
    entry: E | None
    merged: bool = False          # the copies were added to another entry
    split: bool = False           # only some copies moved (a second entry holds them)
    affected_decks: list[dict] = field(default_factory=list)


# --- cleaning ---------------------------------------------------------------------------------

def clean_location(value) -> str:
    return ' '.join(str(value or '').split())[:LOCATION_MAX]


def clean_notes(value) -> str | None:
    from app.i18n import _
    text = str(value or '').strip()
    if len(text) > NOTES_MAX:
        raise CollectionEditError(_('A note can have at most %(max)s characters.', max=NOTES_MAX))
    return text or None


def clean_price(value) -> Decimal | None:
    from app.i18n import _
    text = str(value if value is not None else '').strip().replace(',', '.')
    if not text:
        return None
    try:
        price = Decimal(text).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        raise CollectionEditError(_('The purchase price must be a number.'))
    if price < 0 or price > Decimal('100000'):
        raise CollectionEditError(_('The purchase price must be between 0 and 100000.'))
    return price


def clean_tag_names(value) -> list[str]:
    """Tag names from a comma separated string or a list; no duplicates ignoring case."""
    from app.i18n import _
    if isinstance(value, str):
        value = value.split(',')
    names, seen = [], set()
    for raw in value or []:
        name = ' '.join(str(raw).split())
        if not name or name.lower() in seen:
            continue
        if len(name) > TAG_MAX:
            raise CollectionEditError(_('A tag can have at most %(max)s characters.', max=TAG_MAX))
        seen.add(name.lower())
        names.append(name)
    if len(names) > TAGS_PER_ENTRY:
        raise CollectionEditError(_('An entry can have at most %(max)s tags.', max=TAGS_PER_ENTRY))
    return names


def _choice(value, allowed, message, normalise=lambda v: v):
    value = normalise(str(value or '').strip())
    if value not in allowed:
        raise CollectionEditError(message)
    return value


# --- finding entries ---------------------------------------------------------------------------

def get_entry(player_id: int, entry_id: int) -> E:
    from app.i18n import _
    entry = db.session.get(E, entry_id)
    if entry is None:
        raise EntryNotFound(_('Collection entry not found.'))
    if entry.player_id != player_id:
        raise EntryForbidden(_('Not allowed.'))
    return entry


def entry_key(entry: E) -> tuple:
    return (entry.scryfall_id, entry.finish, entry.condition, entry.language, entry.location or '')


def _find_same(player_id: int, key: tuple, exclude_id: int | None = None) -> E | None:
    stmt = sa.select(E).where(E.player_id == player_id, E.scryfall_id == key[0], E.finish == key[1],
                              E.condition == key[2], E.language == key[3], E.location == key[4])
    if exclude_id is not None:
        stmt = stmt.where(E.id != exclude_id)
    return db.session.scalars(stmt.limit(1)).first()


def merge_price(count_a, price_a, count_b, price_b):
    """Average weighted by count; an unknown price does not change the average."""
    if price_a is None:
        return price_b
    if price_b is None:
        return price_a
    total = (Decimal(price_a) * count_a + Decimal(price_b) * count_b) / (count_a + count_b)
    return total.quantize(Decimal('0.01'))


# --- tags --------------------------------------------------------------------------------------

def tag_names_by_entry(entry_ids) -> dict[int, list[str]]:
    ids = list(entry_ids)
    if not ids:
        return {}
    rows = db.session.execute(
        sa.select(CollectionEntryTag.entry_id, CollectionTag.name)
        .join(CollectionTag, CollectionTag.id == CollectionEntryTag.tag_id)
        .where(CollectionEntryTag.entry_id.in_(ids)).order_by(sa.func.lower(CollectionTag.name))).all()
    out: dict[int, list[str]] = {}
    for entry_id, name in rows:
        out.setdefault(entry_id, []).append(name)
    return out


def _tags_for(player_id: int, names: list[str]) -> list[CollectionTag]:
    """The owner's tags for ``names``, created when missing."""
    if not names:
        return []
    existing = {t.name.lower(): t for t in db.session.scalars(
        sa.select(CollectionTag).where(CollectionTag.player_id == player_id,
                                       sa.func.lower(CollectionTag.name).in_([n.lower() for n in names])))}
    tags = []
    for name in names:
        tag = existing.get(name.lower())
        if tag is None:
            tag = CollectionTag(player_id=player_id, name=name)
            db.session.add(tag)
            existing[name.lower()] = tag
        tags.append(tag)
    db.session.flush()
    return tags


def set_entry_tags(player_id: int, entry: E, names: list[str]) -> None:
    from app.i18n import _
    names = clean_tag_names(names)
    tags = _tags_for(player_id, names)
    db.session.execute(sa.delete(CollectionEntryTag).where(CollectionEntryTag.entry_id == entry.id))
    for tag in tags:
        db.session.add(CollectionEntryTag(entry_id=entry.id, tag_id=tag.id))
    db.session.flush()


def _add_tags(player_id: int, entry: E, names: list[str]) -> None:
    from app.i18n import _
    have = tag_names_by_entry([entry.id]).get(entry.id, [])
    merged = clean_tag_names(list(have) + list(names))
    if len(merged) > TAGS_PER_ENTRY:
        raise CollectionEditError(_('An entry can have at most %(max)s tags.', max=TAGS_PER_ENTRY))
    set_entry_tags(player_id, entry, merged)


def list_tags(player_id: int) -> list[dict]:
    rows = db.session.execute(
        sa.select(CollectionTag.id, CollectionTag.name, sa.func.count(CollectionEntryTag.entry_id),
                  sa.func.coalesce(sa.func.sum(E.count), 0))
        .outerjoin(CollectionEntryTag, CollectionEntryTag.tag_id == CollectionTag.id)
        .outerjoin(E, E.id == CollectionEntryTag.entry_id)
        .where(CollectionTag.player_id == player_id)
        .group_by(CollectionTag.id, CollectionTag.name).order_by(sa.func.lower(CollectionTag.name))).all()
    return [{'id': i, 'name': n, 'entries': int(e), 'cards': int(c)} for i, n, e, c in rows]


def _get_tag(player_id: int, tag_id: int) -> CollectionTag:
    from app.i18n import _
    tag = db.session.get(CollectionTag, tag_id)
    if tag is None or tag.player_id != player_id:
        raise CollectionEditError(_('This tag does not exist.'))
    return tag


def rename_tag(player_id: int, tag_id: int, new_name: str) -> CollectionTag:
    """Rename a tag. A name that another tag already has joins the two."""
    from app.i18n import _
    tag = _get_tag(player_id, tag_id)
    name = (clean_tag_names([new_name]) or [''])[0]
    if not name:
        raise CollectionEditError(_('A name is required.'))
    other = db.session.scalar(sa.select(CollectionTag).where(
        CollectionTag.player_id == player_id, sa.func.lower(CollectionTag.name) == name.lower(),
        CollectionTag.id != tag.id))
    if other is None:
        tag.name = name
        return tag
    already = set(db.session.scalars(sa.select(CollectionEntryTag.entry_id)
                                     .where(CollectionEntryTag.tag_id == other.id)))
    for entry_id in db.session.scalars(sa.select(CollectionEntryTag.entry_id)
                                       .where(CollectionEntryTag.tag_id == tag.id)):
        if entry_id not in already:
            db.session.add(CollectionEntryTag(entry_id=entry_id, tag_id=other.id))
    db.session.flush()
    db.session.delete(tag)
    return other


def delete_tag(player_id: int, tag_id: int) -> None:
    db.session.delete(_get_tag(player_id, tag_id))


# --- claims ------------------------------------------------------------------------------------

def _pool(card_id, finish, language) -> tuple:
    return (card_id, (finish or '').strip().lower(), (language or '').strip().lower())


def claim_overflow(player_id: int, pools: set[tuple]) -> list[dict]:
    """Decks that claim more copies of a pool than the owner still has (after the pending edit).

    A pool is (printing, finish, language). Returns ``[{'id', 'name', 'count'}]`` of the active decks
    whose "in deck" lines are affected, empty when every pool still covers its claims.
    """
    decks: dict[int, dict] = {}
    for card_id, finish, language in pools:
        if not card_id:
            continue
        owned = db.session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(E.count), 0)).where(
                E.player_id == player_id, E.card_id == card_id,
                sa.func.lower(sa.func.trim(E.finish)) == finish,
                sa.func.lower(sa.func.trim(E.language)) == language)) or 0
        rows = db.session.execute(
            sa.select(Deck.id, Deck.name, sa.func.sum(sa.func.coalesce(DeckComponent.count, 1)))
            .join(DeckComponent, DeckComponent.deck_id == Deck.id)
            .where(Deck.player_id == player_id, Deck.active.is_(True), DeckComponent.card_id == card_id,
                   DeckComponent.physical_status == 'in_deck',
                   sa.func.lower(sa.func.trim(DeckComponent.physical_finish)) == finish,
                   sa.func.lower(sa.func.trim(DeckComponent.physical_language)) == language)
            .group_by(Deck.id, Deck.name)).all()
        if sum(int(n) for _i, _n, n in rows) > owned:
            for deck_id, name, n in rows:
                decks.setdefault(deck_id, {'id': deck_id, 'name': name, 'count': 0})['count'] += int(n)
    return sorted(decks.values(), key=lambda d: d['name'].lower())


def claim_overflow_after_removal(player_id: int, entries: list) -> list[dict]:
    """Decks that would claim more copies than remain if ``entries`` were removed (nothing is changed)."""
    removed: dict[tuple, int] = {}
    for e in entries:
        removed[_pool(e.card_id, e.finish, e.language)] = removed.get(_pool(e.card_id, e.finish, e.language), 0) + e.count
    decks: dict[int, dict] = {}
    for (card_id, finish, language), gone in removed.items():
        if not card_id:
            continue
        owned = db.session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(E.count), 0)).where(
                E.player_id == player_id, E.card_id == card_id,
                sa.func.lower(sa.func.trim(E.finish)) == finish,
                sa.func.lower(sa.func.trim(E.language)) == language)) or 0
        rows = db.session.execute(
            sa.select(Deck.id, Deck.name, sa.func.sum(sa.func.coalesce(DeckComponent.count, 1)))
            .join(DeckComponent, DeckComponent.deck_id == Deck.id)
            .where(Deck.player_id == player_id, Deck.active.is_(True), DeckComponent.card_id == card_id,
                   DeckComponent.physical_status == 'in_deck',
                   sa.func.lower(sa.func.trim(DeckComponent.physical_finish)) == finish,
                   sa.func.lower(sa.func.trim(DeckComponent.physical_language)) == language)
            .group_by(Deck.id, Deck.name)).all()
        if sum(int(n) for _i, _n, n in rows) > int(owned) - gone:
            for deck_id, name, n in rows:
                decks.setdefault(deck_id, {'id': deck_id, 'name': name, 'count': 0})['count'] += int(n)
    return sorted(decks.values(), key=lambda d: d['name'].lower())


# --- one entry ---------------------------------------------------------------------------------

def _merge_into(player_id: int, target: E, source: E, copies: int, price=None) -> None:
    """Add ``copies`` of ``source`` to ``target`` (the caller removes or reduces the source)."""
    source_price = source.purchase_price if price is None else price
    target.purchase_price = merge_price(target.count, target.purchase_price, copies, source_price)
    target.count += copies
    if not target.notes and source.notes:
        target.notes = source.notes
    names = tag_names_by_entry([source.id, target.id])
    joined = clean_tag_names(names.get(target.id, []) + names.get(source.id, []))
    if joined != names.get(target.id, []):
        set_entry_tags(player_id, target, joined)


def _printing_data(card: Card) -> dict:
    return dict(card_id=card.id, scryfall_id=card.id, name=card.name, set_code=card.set_code,
                set_name=card.set_name, collector_number=card.collector_number)


def edit_entry(player_id: int, entry_id: int, form: dict) -> EditResult:
    """Apply the edit form to one entry. ``form`` has the raw values: move, finish, condition, language,
    card_id, location, notes, purchase_price, tags. Does not commit."""
    from app.i18n import _
    entry = get_entry(player_id, entry_id)
    finish = _choice(form.get('finish', entry.finish), FINISH_CHOICES, _('Unknown finish.'), str.title)
    condition = _choice(form.get('condition', entry.condition), CONDITION_CHOICES, _('Unknown condition.'),
                        str.upper)
    language = _choice(form.get('language', entry.language), LANGUAGES, _('Unknown language.'), str.upper)
    location = clean_location(form.get('location', entry.location))
    notes = clean_notes(form.get('notes', entry.notes))
    price = clean_price(form.get('purchase_price', entry.purchase_price))
    tags = clean_tag_names(form.get('tags', ''))
    try:
        move = int(str(form.get('move') or entry.count).strip())
    except ValueError:
        raise CollectionEditError(_('The number of copies must be a whole number.'))
    if not 1 <= move <= entry.count:
        raise CollectionEditError(_('The number of copies must be between 1 and %(max)s.', max=entry.count))

    printing = {}
    new_card_id = (form.get('card_id') or entry.card_id or '').strip()
    if new_card_id and new_card_id != entry.card_id:
        old = db.session.get(Card, entry.card_id) if entry.card_id else None
        new = db.session.get(Card, new_card_id)
        if new is None:
            raise CollectionEditError(_('Card not found.'))
        if old is None or old.oracle_id != new.oracle_id:
            raise CollectionEditError(_('Only another printing of the same card can be chosen.'))
        printing = _printing_data(new)

    old_pool = _pool(entry.card_id, entry.finish, entry.language)
    new_scryfall = printing.get('scryfall_id', entry.scryfall_id)
    new_key = (new_scryfall, finish, condition, language, location)
    old_key = entry_key(entry)
    if move < entry.count and new_key == old_key:
        raise CollectionEditError(_('To move some copies, change the finish, condition, language, '
                                    'location or printing.'))

    result = EditResult(entry=entry)
    target = _find_same(player_id, new_key, exclude_id=entry.id)
    if move == entry.count:
        if target is not None:
            # Merge: the edited values (note, price, tags) come along with the copies.
            entry.notes, entry.purchase_price = notes, price
            set_entry_tags(player_id, entry, tags)
            _merge_into(player_id, target, entry, move)
            db.session.delete(entry)
            result.entry, result.merged = target, True
        else:
            for name, value in printing.items():
                setattr(entry, name, value)
            entry.finish, entry.condition, entry.language, entry.location = finish, condition, language, location
            entry.notes, entry.purchase_price = notes, price
            set_entry_tags(player_id, entry, tags)
    else:
        entry.count -= move
        if target is not None:
            target.purchase_price = merge_price(target.count, target.purchase_price, move, price)
            target.count += move
            if not target.notes:
                target.notes = notes
            have = tag_names_by_entry([target.id]).get(target.id, [])
            set_entry_tags(player_id, target, clean_tag_names(have + tags))
            result.entry, result.merged = target, True
        else:
            data = dict(card_id=entry.card_id, scryfall_id=entry.scryfall_id, name=entry.name,
                        set_code=entry.set_code, set_name=entry.set_name,
                        collector_number=entry.collector_number)
            data.update(printing)
            moved = E(player_id=player_id, finish=finish, condition=condition, language=language,
                      location=location, notes=notes, purchase_price=price, count=move, **data)
            db.session.add(moved)
            db.session.flush()
            set_entry_tags(player_id, moved, tags)
            result.entry = moved
        result.split = True
    db.session.flush()
    result.affected_decks = claim_overflow(player_id, {old_pool})
    return result


# --- changing the key of an entry (bulk edit, rename of a location) ---------------------------------

def _change_key(player_id: int, entry: E, **changes) -> E:
    """Set key fields of an entry; when the result equals another entry the two merge. Returns the entry
    that holds the copies now."""
    # Look for the entry the new values would equal BEFORE setting them: setting them first would hit the
    # unique key at the next automatic flush.
    key = dict(zip(('scryfall_id', 'finish', 'condition', 'language', 'location'), entry_key(entry)))
    key.update(changes)
    target = _find_same(player_id, tuple(key[k] for k in ('scryfall_id', 'finish', 'condition', 'language',
                                                          'location')), exclude_id=entry.id)
    if target is None:
        for name, value in changes.items():
            setattr(entry, name, value)
        return entry
    _merge_into(player_id, target, entry, entry.count)
    db.session.delete(entry)
    db.session.flush()
    return target


def bulk_apply(player_id: int, entry_ids, action: str, value=None) -> dict:
    """One action on many entries, all or nothing. Returns counts and the decks that lose copies."""
    from app.i18n import _
    if action not in BULK_ACTIONS:
        raise CollectionEditError(_('Unknown action.'))
    ids = sorted({int(i) for i in entry_ids})
    if not ids:
        raise CollectionEditError(_('No entries selected.'))
    if len(ids) > MAX_ALL_MATCHING:
        raise CollectionEditError(_('At most %(max)s entries can be changed at once.', max=MAX_ALL_MATCHING))
    entries = list(db.session.scalars(sa.select(E).where(E.id.in_(ids), E.player_id == player_id)))
    if len(entries) != len(ids):
        raise CollectionEditError(_('Collection entry not found.'))

    pools = {_pool(e.card_id, e.finish, e.language) for e in entries}
    cards = sum(e.count for e in entries)
    if action == 'remove':
        for entry in entries:
            db.session.delete(entry)
        db.session.flush()
        return {'entries': len(entries), 'cards': cards, 'affected_decks': claim_overflow(player_id, pools)}

    if action == 'location':
        value = clean_location(value)
    elif action == 'finish':
        value = _choice(value, FINISH_CHOICES, _('Unknown finish.'), str.title)
    elif action == 'condition':
        value = _choice(value, CONDITION_CHOICES, _('Unknown condition.'), str.upper)
    elif action == 'language':
        value = _choice(value, LANGUAGES, _('Unknown language.'), str.upper)
    elif action in ('tag_add', 'tag_remove'):
        value = clean_tag_names(value)
        if not value:
            raise CollectionEditError(_('A tag is required.'))

    for entry in entries:
        if action in ('location', 'finish', 'condition', 'language'):
            _change_key(player_id, entry, **{action: value})
        elif action == 'tag_add':
            _add_tags(player_id, entry, value)
        else:
            have = tag_names_by_entry([entry.id]).get(entry.id, [])
            drop = {v.lower() for v in value}
            set_entry_tags(player_id, entry, [n for n in have if n.lower() not in drop])
    db.session.flush()
    return {'entries': len(entries), 'cards': cards,
            'affected_decks': claim_overflow(player_id, pools) if action in ('finish', 'language') else []}


# --- locations ---------------------------------------------------------------------------------

def list_locations(player_id: int) -> list[dict]:
    from app.services.collection_browse_service import unit_price
    price = unit_price()
    rows = db.session.execute(
        sa.select(E.location, sa.func.count(E.id), sa.func.sum(E.count), sa.func.sum(price * E.count))
        .outerjoin(Card, Card.id == E.card_id).where(E.player_id == player_id)
        .group_by(E.location).order_by(sa.func.lower(E.location))).all()
    return [{'name': name or '', 'entries': int(n), 'cards': int(c),
             'value': round(float(v), 2) if v is not None else None} for name, n, c, v in rows]


def rename_location(player_id: int, old: str, new: str) -> dict:
    """Rename a location for all its entries. A name that exists merges the two (entries that become equal
    are merged too)."""
    from app.i18n import _
    old, new = clean_location(old), clean_location(new)
    if old == new:
        raise CollectionEditError(_('The new name is the same.'))
    entries = list(db.session.scalars(sa.select(E).where(E.player_id == player_id, E.location == old)
                                      .order_by(E.id)))
    if not entries:
        raise CollectionEditError(_('This location does not exist.'))
    merged = 0
    for entry in entries:
        if _change_key(player_id, entry, location=new) is not entry:
            merged += 1
    return {'entries': len(entries), 'merged': merged}


# --- extras (H16) ------------------------------------------------------------------------------

def extras(player_id: int) -> list[dict]:
    """Cards of which the owner has more copies than the active decks use, all printings together.

    "Used" is the sum of the lines on counted boards of the owner's active decks, whatever the printing
    and whatever the "in deck" mark says.
    """
    from app.services.collection_browse_service import unit_price
    price = unit_price()
    owned = db.session.execute(
        sa.select(Card.oracle_id, sa.func.min(E.name), sa.func.sum(E.count), sa.func.sum(price * E.count),
                  sa.func.sum(sa.case((price.is_(None), 0), else_=E.count)))
        .join(E, E.card_id == Card.id).where(E.player_id == player_id, Card.oracle_id.is_not(None))
        .group_by(Card.oracle_id)).all()
    used = dict(db.session.execute(
        sa.select(Card.oracle_id, sa.func.sum(sa.func.coalesce(DeckComponent.count, 1)))
        .join(DeckComponent, DeckComponent.card_id == Card.id)
        .join(Deck, Deck.id == DeckComponent.deck_id)
        .join(DeckBoard, DeckBoard.id == DeckComponent.board_id)
        .where(Deck.player_id == player_id, Deck.active.is_(True), DeckBoard.counts_deck.is_(True))
        .group_by(Card.oracle_id)).all())
    rows = []
    for oracle_id, name, count, value, priced_count in owned:
        in_decks = int(used.get(oracle_id, 0))
        spare = int(count) - in_decks
        if spare <= 0:
            continue
        average = (float(value) / int(priced_count)) if value is not None and priced_count else None
        rows.append({'oracle_id': oracle_id, 'name': name, 'owned': int(count), 'used': in_decks, 'extras': spare,
                     'value': round(average * spare, 2) if average is not None else None})
    return rows
