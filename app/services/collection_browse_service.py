"""The collection page on the server (spec S10a, plan H1 to H4, H9, H12).

Filters, sorting by two keys, paging, one row per card, value and set completion all run in the
database, so a page costs a few queries however large the collection is. Nothing here changes an
entry or a mark.

Status rule (the same as ``collection_service.get_collection_statuses``): a copy is claimed by an
"in deck" mark on an ACTIVE deck, matched on printing, finish and language (condition ignored).
Price rule: the unit price follows the finish (Normal, Foil, Etched). A missing price stays missing,
it is never replaced by another finish's price and never counted as 0.
"""
from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from app import db
from app.models import (Card, CardColor, CardColorIdentity, CardFace, CardSet, CollectionEntryTag, CollectionTag,
                        CollectionView, Deck, DeckComponent, PlayerCollectionCard as E)
from app.services.card_search_service import (COLOR_MODES, RARITIES, _color_condition, _colors, _float, _int,
                                              _text)
from app.services.collection_service import (COLL_STATUS_IN_DECK, COLL_STATUS_NO_COPY, COLL_STATUS_SPARE,
                                             CONDITION_CHOICES, FINISH_CHOICES, LANGUAGE_CHOICES)

PAGE_SIZES = (50, 100, 150)
DEFAULT_PAGE_SIZE = 50
VIEWS = ('grid', 'table')
MAX_VIEWS = 30
NOT_COUNTED_LAYOUTS = ('token', 'double_faced_token', 'emblem', 'art_series')

STATUS_FILTERS = {'in_deck': COLL_STATUS_IN_DECK, 'spare': COLL_STATUS_SPARE, 'no_copy': COLL_STATUS_NO_COPY}
STATUS_RANK = {COLL_STATUS_SPARE: 0, COLL_STATUS_IN_DECK: 1, COLL_STATUS_NO_COPY: 2}
SORTS = ('name', 'price', 'set', 'type', 'count', 'added', 'availability', 'location')
NO_LOCATION = '-'        # the location filter value for "no location"
LANGUAGES = tuple(code for code, _label in LANGUAGE_CHOICES)
MULTI = ('colors', 'identity', 'rarity', 'finish', 'language', 'condition', 'status', 'tag')


# --- cleaning untrusted input -----------------------------------------------------------------

def _pick(value, allowed, normalise=lambda v: v) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    picked = {normalise(str(v)) for v in value}
    return [a for a in allowed if a in picked]


def clean_filters(raw: Any) -> dict:
    """A small, valid filter dict from untrusted ``raw`` (request args or a stored view)."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    for key in ('name', 'type', 'set'):
        value = _text(raw.get(key))
        if value:
            out[key] = value
    for key in ('colors', 'identity'):
        picked = _colors(raw.get(key))
        if picked:
            out[key] = picked
            mode = raw.get(f'{key}_mode')
            out[f'{key}_mode'] = mode if mode in COLOR_MODES else 'including'
    for key, allowed, norm in (('rarity', RARITIES, str.lower),
                               ('finish', FINISH_CHOICES, str.title),
                               ('language', LANGUAGES, str.upper),
                               ('condition', CONDITION_CHOICES, str.upper),
                               ('status', tuple(STATUS_FILTERS), str.lower)):
        picked = _pick(raw.get(key), allowed, norm)
        if picked:
            out[key] = picked
    location = _text(raw.get('location'))
    if location:
        out['location'] = location[:60]
    tags = raw.get('tag')
    if isinstance(tags, str):
        tags = [tags]
    if isinstance(tags, (list, tuple)):
        picked = []
        for tag in tags:
            name = _text(tag)
            if name and name[:40].lower() not in [p.lower() for p in picked]:
                picked.append(name[:40])
        if picked:
            out['tag'] = picked[:20]
            out['tag_mode'] = 'all' if raw.get('tag_mode') == 'all' else 'any'
    for key in ('price_min', 'price_max'):
        value = _float(raw.get(key))
        if value is not None:
            out[key] = value
    for key in ('count_min', 'count_max'):
        value = _int(raw.get(key), 1, 100000)
        if value is not None:
            out[key] = value
    return out


def filter_chips(filters: dict) -> list[dict]:
    """One removable chip per active filter: ``{'label', 'value', 'drop'}``; ``drop`` lists the keys that go when the
    chip is removed (a mode key goes with its list)."""
    from app.i18n import _
    chips: list[dict] = []

    def add(label, value, *keys):
        chips.append({'label': label, 'value': value, 'drop': list(keys)})

    for key, label in (('name', _('Name')), ('type', _('Type')), ('set', _('Set'))):
        if key in filters:
            add(label, filters[key], key)
    if 'location' in filters:
        add(_('Location'), _('no location') if filters['location'] == NO_LOCATION else filters['location'],
            'location')
    for key, label in (('colors', _('Colors')), ('identity', _('Color identity'))):
        if key in filters:
            add(label, ''.join(filters[key]), key, f'{key}_mode')
    status_labels = {'spare': _('free copy'), 'in_deck': _('in a deck'), 'no_copy': _('no free copy')}
    for key, label in (('rarity', _('Rarity')), ('finish', _('Finish')), ('condition', _('Condition')),
                       ('language', _('Language')), ('status', _('Status'))):
        if key in filters:
            values = [status_labels.get(v, v) for v in filters[key]] if key == 'status' else filters[key]
            add(label, ', '.join(values), key)
    if 'tag' in filters:
        add(_('Tags'), ', '.join(filters['tag']), 'tag', 'tag_mode')
    if 'price_min' in filters or 'price_max' in filters:
        low, high = filters.get('price_min'), filters.get('price_max')
        if low is not None and high is not None:
            text = f'{low:g}\u2013{high:g} \u20ac'
        else:
            text = f'\u2265 {low:g} \u20ac' if low is not None else f'\u2264 {high:g} \u20ac'
        add(_('Price'), text, 'price_min', 'price_max')
    if 'count_min' in filters or 'count_max' in filters:
        low, high = filters.get('count_min'), filters.get('count_max')
        add(_('Count'), f'{low}\u2013{high}' if low is not None and high is not None else
            (f'\u2265 {low}' if low is not None else f'\u2264 {high}'), 'count_min', 'count_max')
    return chips


def clean_options(raw: Any) -> dict:
    """View, grouping, two sort keys, page size and page."""
    raw = raw if isinstance(raw, dict) else {}
    per = _int(raw.get('per'), 1, 1000)
    return {
        'view': raw.get('view') if raw.get('view') in VIEWS else 'grid',
        'group': raw.get('group') in ('1', 1, True, 'on'),
        'sort': raw.get('sort') if raw.get('sort') in SORTS else 'name',
        'dir': 'desc' if raw.get('dir') == 'desc' else 'asc',
        'sort2': raw.get('sort2') if raw.get('sort2') in SORTS else '',
        'dir2': 'desc' if raw.get('dir2') == 'desc' else 'asc',
        'per': per if per in PAGE_SIZES else DEFAULT_PAGE_SIZE,
        'page': _int(raw.get('page'), 1, 100000) or 1,
    }


def request_values(args) -> dict:
    """Flatten a Werkzeug MultiDict: a list for multi-value keys, else the last value."""
    out = {}
    for key in args.keys():
        values = args.getlist(key)
        out[key] = values if key in MULTI else values[-1]
    return out


# --- the query ----------------------------------------------------------------------------------

def _key(column):
    return sa.func.lower(sa.func.trim(column))


def _pools(player_id: int):
    owned = (sa.select(E.card_id.label('card_id'), _key(E.finish).label('fk'), _key(E.language).label('lk'),
                       sa.func.sum(E.count).label('n'))
             .where(E.player_id == player_id, E.card_id.is_not(None))
             .group_by(E.card_id, _key(E.finish), _key(E.language)).subquery('owned'))
    claimed = (sa.select(DeckComponent.card_id.label('card_id'), _key(DeckComponent.physical_finish).label('fk'),
                         _key(DeckComponent.physical_language).label('lk'),
                         sa.func.sum(sa.func.coalesce(DeckComponent.count, 1)).label('n'))
               .join(Deck, Deck.id == DeckComponent.deck_id)
               .where(Deck.player_id == player_id, Deck.active.is_(True),
                      DeckComponent.physical_status == 'in_deck', DeckComponent.card_id.is_not(None))
               .group_by(DeckComponent.card_id, _key(DeckComponent.physical_finish),
                         _key(DeckComponent.physical_language)).subquery('claimed'))
    return owned, claimed


def unit_price():
    finish = _key(E.finish)
    return sa.case((finish == 'foil', Card.price_eur_foil), (finish == 'etched', Card.price_eur_etched),
                   else_=Card.price_eur)


class Parts:
    """The SQL pieces of one request: the two pools, the status, its rank and the unit price.

    Built once per request and shared by every statement of it, so each statement joins the same
    subqueries.
    """

    def __init__(self, player_id: int):
        self.owned, self.claimed = _pools(player_id)
        self.status = sa.case(
            (E.card_id.is_(None), COLL_STATUS_SPARE),
            (sa.func.coalesce(self.claimed.c.n, 0) <= 0, COLL_STATUS_SPARE),
            (self.owned.c.n > self.claimed.c.n, COLL_STATUS_SPARE),
            (self.owned.c.n == self.claimed.c.n, COLL_STATUS_IN_DECK),
            else_=COLL_STATUS_NO_COPY)
        self.rank = sa.case((self.status == COLL_STATUS_SPARE, 0), (self.status == COLL_STATUS_IN_DECK, 1),
                            else_=2)
        self.price = unit_price()


def _statement(parts: Parts, player_id: int, f: dict, *columns):
    """SELECT ``columns`` FROM the player's entries with the card, the pools and the filters applied."""
    owned, claimed, status, price = parts.owned, parts.claimed, parts.status, parts.price
    stmt = (sa.select(*columns)
            .select_from(E)
            .outerjoin(Card, Card.id == E.card_id)
            .outerjoin(owned, sa.and_(owned.c.card_id == E.card_id, owned.c.fk == _key(E.finish),
                                      owned.c.lk == _key(E.language)))
            .outerjoin(claimed, sa.and_(claimed.c.card_id == E.card_id, claimed.c.fk == _key(E.finish),
                                        claimed.c.lk == _key(E.language)))
            .where(E.player_id == player_id))
    for word in (f.get('name') or '').split():
        stmt = stmt.where(E.name.ilike(f'%{word}%'))
    for word in (f.get('type') or '').split():
        stmt = stmt.where(Card.type_line.ilike(f'%{word}%'))
    if f.get('set'):
        wanted = f['set']
        stmt = stmt.where(sa.or_(sa.func.lower(E.set_code) == wanted.lower(), E.set_name.ilike(f'%{wanted}%')))
    if f.get('rarity'):
        stmt = stmt.where(Card.rarity.in_(f['rarity']))
    if f.get('colors'):
        stmt = stmt.where(_color_condition(CardColor, f['colors'], f.get('colors_mode', 'including')))
    if f.get('identity'):
        stmt = stmt.where(_color_condition(CardColorIdentity, f['identity'], f.get('identity_mode', 'including')))
    if f.get('finish'):
        stmt = stmt.where(_key(E.finish).in_([v.lower() for v in f['finish']]))
    if f.get('language'):
        stmt = stmt.where(sa.func.upper(sa.func.trim(E.language)).in_(f['language']))
    if f.get('condition'):
        stmt = stmt.where(sa.func.upper(sa.func.trim(E.condition)).in_(f['condition']))
    if 'count_min' in f:
        stmt = stmt.where(E.count >= f['count_min'])
    if 'count_max' in f:
        stmt = stmt.where(E.count <= f['count_max'])
    if 'price_min' in f:
        stmt = stmt.where(price >= f['price_min'])
    if 'price_max' in f:
        stmt = stmt.where(price <= f['price_max'])
    if f.get('status'):
        stmt = stmt.where(status.in_([STATUS_FILTERS[s] for s in f['status']]))
    if f.get('location'):
        stmt = stmt.where(E.location == ('' if f['location'] == NO_LOCATION else f['location']))
    if f.get('tag'):
        wanted = [t.lower() for t in f['tag']]
        tagged = (sa.select(CollectionEntryTag.entry_id)
                  .join(CollectionTag, CollectionTag.id == CollectionEntryTag.tag_id)
                  .where(CollectionTag.player_id == player_id, sa.func.lower(CollectionTag.name).in_(wanted))
                  .group_by(CollectionEntryTag.entry_id))
        if f.get('tag_mode') == 'all':
            tagged = tagged.having(sa.func.count(sa.distinct(sa.func.lower(CollectionTag.name))) == len(wanted))
        stmt = stmt.where(E.id.in_(tagged))
    return stmt


def _order(options: dict, status_rank, price):
    expressions = {
        'name': sa.func.lower(E.name), 'price': price, 'set': Card.released_at, 'type': Card.type_line,
        'count': E.count, 'added': E.created_at, 'availability': status_rank,
        'location': sa.func.lower(E.location),
    }
    order = []
    for key, direction in ((options['sort'], options['dir']), (options['sort2'], options['dir2'])):
        if not key:
            continue
        expression = expressions[key]
        order.append((expression.desc() if direction == 'desc' else expression.asc()).nulls_last())
    # Ties fall back to a fixed order so pages never overlap or skip.
    order += [sa.func.lower(E.name), E.set_code, E.finish, E.id]
    return order


def _money(value) -> float | None:
    return round(float(value), 2) if value is not None else None


def _totals(parts: Parts, player_id: int, filters: dict) -> tuple:
    price = parts.price
    return tuple(db.session.execute(_statement(
        parts, player_id, filters,
        sa.func.count(E.id),
        sa.func.coalesce(sa.func.sum(E.count), 0),
        sa.func.sum(price * E.count),
        sa.func.coalesce(sa.func.sum(sa.case((price.is_(None), 1), else_=0)), 0),
        sa.func.sum(E.purchase_price * E.count),
    )).one())


def collection_totals(player_id: int) -> dict:
    """Entries, cards, value, entries without a price and the total paid of the whole collection."""
    entries, cards, value, unpriced, paid = _totals(Parts(player_id), player_id, {})
    return {'entries': int(entries), 'cards': int(cards), 'value': _money(value), 'unpriced': int(unpriced),
            'paid': _money(paid)}


def matching_ids(player_id: int, filters: dict, limit: int) -> list[int]:
    """Ids of the entries matching the filters (for "apply to everything that matches"), at most ``limit``+1."""
    parts = Parts(player_id)
    stmt = _statement(parts, player_id, filters, E.id).order_by(E.id).limit(limit + 1)
    return list(db.session.scalars(stmt))


def browse(player_id: int, filters: dict, options: dict) -> dict:
    """One page of the collection plus the totals of everything that matches the filters."""
    parts = Parts(player_id)
    entries, cards, value, unpriced, paid = _totals(parts, player_id, filters)
    per, group = options['per'], options['group']

    if group:
        rows, total_rows, page = _grouped_page(parts, player_id, filters, options)
    else:
        total_rows = int(entries)
        page = min(options['page'], max(1, (total_rows + per - 1) // per))   # a page past the end shows the last
        rows = _entry_page(parts, player_id, filters, {**options, 'page': page})
    pages = max(1, (total_rows + per - 1) // per)
    return {'rows': rows, 'entries': int(entries), 'cards': int(cards), 'value': _money(value),
            'paid': _money(paid), 'unpriced': int(unpriced), 'total_rows': total_rows, 'page': page,
            'pages': pages, 'per': per, 'group': group}


def _entry_page(parts: Parts, player_id: int, filters: dict, options: dict) -> list[dict]:
    per = options['per']
    page = options['page']
    stmt = _statement(parts, player_id, filters, E, Card.type_line, Card.rarity, Card.oracle_id,
                      parts.status.label('status'), parts.price.label('price'))
    stmt = stmt.order_by(*_order(options, parts.rank, parts.price)).offset((page - 1) * per).limit(per)
    result = db.session.execute(stmt).all()
    card_ids = {r[0].card_id for r in result if r[0].card_id}
    images = {}
    if card_ids:
        images = dict(db.session.execute(sa.select(CardFace.card_id, CardFace.image_uri)
                                         .where(CardFace.card_id.in_(card_ids), CardFace.face_index == 0)).all())
    from app.services.collection_edit_service import tag_names_by_entry
    tags = tag_names_by_entry([r[0].id for r in result])
    rows = []
    for entry, type_line, rarity, oracle_id, status_value, price_value in result:
        unit = _money(price_value)
        rows.append({
            'location': entry.location or '', 'notes': entry.notes, 'tags': tags.get(entry.id, []),
            'purchase_price': float(entry.purchase_price) if entry.purchase_price is not None else None,
            'id': entry.id, 'name': entry.name, 'set_code': entry.set_code, 'set_name': entry.set_name,
            'collector_number': entry.collector_number, 'finish': entry.finish, 'condition': entry.condition,
            'language': entry.language, 'count': entry.count, 'image': images.get(entry.card_id),
            'price': unit, 'line': round(unit * entry.count, 2) if unit is not None else None,
            'type_line': type_line, 'rarity': rarity, 'scryfall_id': entry.scryfall_id,
            'card_id': entry.card_id, 'status': status_value or COLL_STATUS_SPARE,
        })
    return rows


def _grouped_page(parts: Parts, player_id: int, filters: dict, options: dict) -> tuple[list[dict], int, int]:
    """One row per card (oracle id; an entry without a card is its own group): totals over its entries."""
    per, page = options['per'], options['page']
    price = parts.price
    group_key = sa.func.coalesce(Card.oracle_id, E.name)
    columns = (group_key.label('gk'), sa.func.min(E.name).label('name'), sa.func.sum(E.count).label('count'),
               sa.func.count(E.id).label('printings'), sa.func.sum(price * E.count).label('value'),
               sa.func.min(Card.type_line).label('type_line'), sa.func.min(E.card_id).label('card_id'))
    stmt = _statement(parts, player_id, filters, *columns).group_by(group_key)
    grouped = stmt.subquery('groups')
    total = db.session.scalar(sa.select(sa.func.count()).select_from(grouped)) or 0
    page = min(page, max(1, (total + per - 1) // per))
    sort = options['sort'] if options['sort'] in ('name', 'price', 'count', 'type') else 'name'
    expression = {'name': sa.func.lower(grouped.c.name), 'price': grouped.c.value, 'count': grouped.c.count,
                  'type': grouped.c.type_line}[sort]
    ordered = (expression.desc() if options['dir'] == 'desc' else expression.asc()).nulls_last()
    result = db.session.execute(
        sa.select(grouped).order_by(ordered, sa.func.lower(grouped.c.name), grouped.c.gk)
        .offset((page - 1) * per).limit(per)).all()
    card_ids = {r.card_id for r in result if r.card_id}
    images = {}
    if card_ids:
        images = dict(db.session.execute(sa.select(CardFace.card_id, CardFace.image_uri)
                                         .where(CardFace.card_id.in_(card_ids), CardFace.face_index == 0)).all())
    rows = [{'name': r.name, 'count': int(r.count), 'printings': int(r.printings), 'value': _money(r.value),
             'type_line': r.type_line, 'card_id': r.card_id, 'image': images.get(r.card_id)} for r in result]
    return rows, int(total), page


# --- saved views (H3) ---------------------------------------------------------------------------

class CollectionViewError(Exception):
    """A rule about saved views was broken; ``str(error)`` is fit for the user."""


def settings_of(filters: dict, options: dict) -> dict:
    keep = {k: v for k, v in options.items() if k != 'page'}
    return {'filters': filters, 'options': keep}


def list_views(user) -> list[CollectionView]:
    return list(db.session.scalars(sa.select(CollectionView).where(CollectionView.user_id == user.id)
                                   .order_by(sa.func.lower(CollectionView.name), CollectionView.id)))


def get_view(user, view_id: int) -> CollectionView:
    from app.i18n import _
    view = db.session.get(CollectionView, view_id)
    if view is None or view.user_id != user.id:
        raise CollectionViewError(_('This view does not exist.'))
    return view


def default_settings(user) -> dict | None:
    view = db.session.scalar(sa.select(CollectionView).where(CollectionView.user_id == user.id,
                                                             CollectionView.is_default.is_(True)))
    return view.settings if view else None


def save_view(user, name: str, filters: dict, options: dict, make_default: bool = False) -> CollectionView:
    """Save the current settings under a name (a name already used is replaced). Does not commit."""
    from app.i18n import _
    name = ' '.join((name or '').split())[:60]
    if not name:
        raise CollectionViewError(_('A name is required.'))
    settings = settings_of(clean_filters(filters), clean_options(options))
    view = db.session.scalar(sa.select(CollectionView).where(
        CollectionView.user_id == user.id, sa.func.lower(CollectionView.name) == name.lower()))
    if view is None:
        count = db.session.scalar(sa.select(sa.func.count()).select_from(CollectionView)
                                  .where(CollectionView.user_id == user.id)) or 0
        if count >= MAX_VIEWS:
            raise CollectionViewError(_('You can save at most %(max)s views.', max=MAX_VIEWS))
        view = CollectionView(user_id=user.id, name=name, settings=settings, is_default=False)
        db.session.add(view)
    else:
        view.settings = settings
    db.session.flush()
    if make_default:
        set_default(user, view.id)
    return view


def set_default(user, view_id: int) -> None:
    view = get_view(user, view_id)
    db.session.execute(sa.update(CollectionView).where(CollectionView.user_id == user.id)
                       .values(is_default=False))
    view.is_default = True


def clear_default(user) -> None:
    db.session.execute(sa.update(CollectionView).where(CollectionView.user_id == user.id)
                       .values(is_default=False))


def delete_view(user, view_id: int) -> None:
    db.session.delete(get_view(user, view_id))


# --- set completion (H12) -------------------------------------------------------------------------

def set_completion(player_id: int) -> list[dict]:
    """Sets of which the player owns at least one card: owned and total distinct cards, by rarity.

    A card is one collector number of a set; tokens, emblems and art cards are not counted, and
    neither are digital sets.
    """
    number = sa.func.coalesce(Card.collector_number, Card.oracle_id)
    owned_rows = db.session.execute(
        sa.select(Card.set_code, Card.rarity, sa.func.count(sa.distinct(number)))
        .join(E, E.card_id == Card.id)
        .where(E.player_id == player_id, Card.layout.not_in(NOT_COUNTED_LAYOUTS))
        .group_by(Card.set_code, Card.rarity)).all()
    if not owned_rows:
        return []
    codes = sorted({code for code, _r, _n in owned_rows if code})
    total_rows = db.session.execute(
        sa.select(Card.set_code, Card.rarity, sa.func.count(sa.distinct(number)))
        .where(Card.set_code.in_(codes), Card.layout.not_in(NOT_COUNTED_LAYOUTS))
        .group_by(Card.set_code, Card.rarity)).all()
    names = {s.code: s for s in db.session.scalars(sa.select(CardSet).where(CardSet.code.in_(codes)))}
    card_names = dict(db.session.execute(
        sa.select(Card.set_code, sa.func.min(Card.set_name)).where(Card.set_code.in_(codes))
        .group_by(Card.set_code)).all())
    sets: dict[str, dict] = {}
    for code, rarity, n in total_rows:
        entry = sets.setdefault(code, {'code': code, 'owned': 0, 'total': 0, 'by_rarity': {}})
        entry['total'] += n
        entry['by_rarity'].setdefault(rarity or 'other', [0, 0])[1] += n
    for code, rarity, n in owned_rows:
        entry = sets.setdefault(code, {'code': code, 'owned': 0, 'total': 0, 'by_rarity': {}})
        entry['owned'] += n
        entry['by_rarity'].setdefault(rarity or 'other', [0, 0])[0] += n
    result = []
    for code, entry in sets.items():
        card_set = names.get(code)
        if card_set is not None and card_set.digital:
            continue
        entry['name'] = (card_set.name if card_set else None) or card_names.get(code) or code.upper()
        entry['released_at'] = card_set.released_at if card_set else None
        entry['percent'] = round(100 * entry['owned'] / entry['total']) if entry['total'] else 0
        order = {r: i for i, r in enumerate(RARITIES)}
        entry['by_rarity'] = sorted(((r, o, t) for r, (o, t) in entry['by_rarity'].items()),
                                    key=lambda x: order.get(x[0], 99))
        result.append(entry)
    result.sort(key=lambda e: (e['released_at'] is None, e['released_at'] and -e['released_at'].toordinal(),
                               e['name']))
    return result
