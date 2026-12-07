import io
import logging
import re

from flask import render_template, redirect, url_for, request, flash, abort, jsonify, current_app
import sqlalchemy as sa
from flask_login import login_required, current_user

from app import db, limiter
from app import models
from app.collection import bp
from app.services import collection_import_service as import_service
from app.services.audit import write_audit_log
from app.services.collection_service import (
    import_player_collection,
    get_player_collection,
    get_collection_statuses,
    get_decks_containing_card,
    get_card_printings,
    add_single_card,
    remove_collection_entry,
    COLL_STATUS_SPARE,
    FINISH_CHOICES,
    LANGUAGE_CHOICES,
    MAX_SINGLE_ADD_COUNT,
)
from app.i18n import _, ngettext

logger = logging.getLogger(__name__)

# Only accept .csv uploads; keep the limit modest — a collection export is text.
MAX_CSV_BYTES = 10 * 1024 * 1024  # 10 MB

# Parked pages: built, switched off in config.py until they are wanted again. Endpoint -> config switch.
_PARKED = {
    'collection.collection_sets': 'ENABLE_COLLECTION_EXTRAS',
    'collection.collection_locations': 'ENABLE_COLLECTION_EXTRAS',
    'collection.collection_location_rename': 'ENABLE_COLLECTION_EXTRAS',
    'collection.collection_extras': 'ENABLE_COLLECTION_EXTRAS',
    'collection.acquire_list': 'ENABLE_ACQUIRE',
    'collection.acquire_add': 'ENABLE_ACQUIRE',
    'collection.acquire_item_action': 'ENABLE_ACQUIRE',
    'collection.acquire_selected': 'ENABLE_ACQUIRE',
    'collection.acquire_export': 'ENABLE_ACQUIRE',
}


@bp.before_request
def _parked():
    """A parked page answers 404 (config ENABLE_COLLECTION_EXTRAS / ENABLE_ACQUIRE, both off)."""
    switch = _PARKED.get(request.endpoint)
    if switch and not current_app.config.get(switch):
        abort(404)


@bp.route('/collection', methods=['GET'])
@login_required
def collection():
    """The current user's card collection: import form + card image gallery."""
    from urllib.parse import urlencode
    from app.services import collection_browse_service as browse_service
    from app.services import collection_edit_service as edit_service
    player_id = current_user.player_id
    context = {}
    if player_id is not None:
        raw = browse_service.request_values(request.args)
        if not request.args:                      # no arguments: the saved default view, if any
            saved = browse_service.default_settings(current_user)
            if saved:
                raw = {**saved.get('filters', {}), **saved.get('options', {})}
        filters = browse_service.clean_filters(raw)
        options = browse_service.clean_options(raw)
        data = browse_service.browse(player_id, filters, options)
        options['page'] = data['page']
        whole = browse_service.collection_totals(player_id) if filters else None

        def page_url(number):
            values = [(k, v) for k in request.args.keys() if k != 'page' for v in request.args.getlist(k)]
            if not request.args:      # the default view was applied: keep it in the links
                values = [(k, v) for k, vs in raw.items() for v in (vs if isinstance(vs, list) else [vs])
                          if k != 'page']
            return url_for('collection.collection') + '?' + urlencode(values + [('page', number)])

        def chip_url(drop):
            """The page without the filter keys in ``drop`` (a chip's ×)."""
            values = []
            for key, value in {**filters, **options}.items():
                if key in drop or key == 'page' or value in ('', None, False):
                    continue
                for item in (value if isinstance(value, list) else [value]):
                    values.append((key, '1' if item is True else item))
            return url_for('collection.collection') + ('?' + urlencode(values) if values else '')

        chips = [{**chip, 'url': chip_url(chip['drop'])} for chip in browse_service.filter_chips(filters)]

        context = dict(
            data=data, filters=filters, options=options, whole=whole, chips=chips,
            prev_url=page_url(data['page'] - 1) if data['page'] > 1 else None,
            next_url=page_url(data['page'] + 1) if data['page'] < data['pages'] else None,
            views=browse_service.list_views(current_user),
            rarities=browse_service.RARITIES, conditions=browse_service.CONDITION_CHOICES,
            sorts=browse_service.SORTS, page_sizes=browse_service.PAGE_SIZES,
            status_filters=tuple(browse_service.STATUS_FILTERS),
            locations=[row['name'] for row in edit_service.list_locations(player_id)],
            tag_names=[tag['name'] for tag in edit_service.list_tags(player_id)],
        )

    return render_template(
        'collection/collection.html',
        has_player=player_id is not None,
        finish_choices=FINISH_CHOICES,
        language_choices=LANGUAGE_CHOICES,
        max_add_count=MAX_SINGLE_ADD_COUNT,
        **context,
    )


# --- Collection visibility (spec S12c). Private by default; when visible, every logged-in user sees a read-only
# page without locations, notes and prices paid. ---

@bp.route('/collection/visibility', methods=['POST'])
@login_required
def collection_visibility():
    from app.services.sharing_service import set_collection_visible
    _own_player()
    visible = request.form.get('visible') == '1'
    set_collection_visible(current_user, visible)
    write_audit_log('collection_visibility', 'User', current_user.id,
                    f'Collection visible to others: {"yes" if visible else "no"}')
    db.session.commit()
    flash(_('Every logged-in user can now see your collection.') if visible
          else _('Only you can see your collection now.'), 'success')
    return redirect(url_for('collection.collection'))


@bp.route('/collection/of/<int:player_id>', methods=['GET'])
@login_required
def collection_of(player_id):
    """Another player's collection, read only (404 unless they made it visible; admins see every one)."""
    from urllib.parse import urlencode
    from app.services import collection_browse_service as browse_service
    from app.services.sharing_service import may_see_collection, user_of_player
    player = db.session.get(models.Player, player_id)
    owner = user_of_player(player_id) if player is not None else None
    if player is None or not may_see_collection(owner, current_user):
        abort(404)
    raw = browse_service.request_values(request.args)
    raw.pop('location', None)                     # locations stay private
    raw.pop('tag', None)
    filters = browse_service.clean_filters(raw)
    options = browse_service.clean_options(raw)
    if options.get('sort') == 'location':
        options['sort'] = 'name'
    data = browse_service.browse(player_id, filters, options)

    def page_url(number):
        values = [(k, v) for k in request.args.keys() if k != 'page' for v in request.args.getlist(k)]
        return url_for('collection.collection_of', player_id=player_id) + '?' + urlencode(values + [('page', number)])

    return render_template(
        'collection/public.html', player=player, data=data, filters=filters, options=options,
        whole=browse_service.collection_totals(player_id),
        sets=browse_service.set_completion(player_id) if request.args.get('sets') == '1' else None,
        prev_url=page_url(data['page'] - 1) if data['page'] > 1 else None,
        next_url=page_url(data['page'] + 1) if data['page'] < data['pages'] else None,
        rarities=browse_service.RARITIES, page_sizes=browse_service.PAGE_SIZES,
        sorts=[s for s in browse_service.SORTS if s not in ('location', 'availability')],
        admin_view=owner is not None and owner.id != current_user.id and not owner.collection_visible)


# --- Saved views and set completion (spec S10a). Every route is login-protected and works on the
# current user's own data only. ---

@bp.route('/collection/views', methods=['POST'])
@login_required
def collection_view_save():
    """Save the current filters, sort and view of the form under a name."""
    from app.services import collection_browse_service as svc
    from app.services.collection_browse_service import CollectionViewError
    args = request.form
    raw = svc.request_values(args)
    try:
        svc.save_view(current_user, args.get('view_name'), svc.clean_filters(raw), svc.clean_options(raw),
                      make_default=args.get('make_default') == '1')
        db.session.commit()
        flash(_('View saved.'), 'success')
    except CollectionViewError as error:
        db.session.rollback()
        flash(str(error), 'error')
    back = args.get('back') or ''
    return redirect(back if back.startswith('/collection') and not back.startswith('//')
                    else url_for('collection.collection'))


@bp.route('/collection/views/<int:view_id>', methods=['POST'])
@login_required
def collection_view_action(view_id):
    """Apply, make default, remove the default, or delete one saved view (form field ``action``)."""
    from urllib.parse import urlencode
    from app.services import collection_browse_service as svc
    from app.services.collection_browse_service import CollectionViewError
    action = request.form.get('action')
    try:
        view = svc.get_view(current_user, view_id)
        if action == 'apply':
            settings = view.settings or {}
            values = {**settings.get('filters', {}), **settings.get('options', {})}
            pairs = [(k, v) for k, vs in values.items() for v in (vs if isinstance(vs, list) else [vs])
                     if k != 'page' and vs not in ('', None, False)]
            return redirect(url_for('collection.collection') + '?' + urlencode(pairs or [('view', 'grid')]))
        if action == 'default':
            svc.set_default(current_user, view_id)
        elif action == 'no_default':
            svc.clear_default(current_user)
        elif action == 'delete':
            svc.delete_view(current_user, view_id)
        else:
            abort(400)
        db.session.commit()
    except CollectionViewError as error:
        db.session.rollback()
        flash(str(error), 'error')
    return redirect(url_for('collection.collection', view='grid'))


@bp.route('/collection/sets', methods=['GET'])
@login_required
def collection_sets():
    """Set completion: owned out of all cards of each set the user owns something from."""
    from app.services.collection_browse_service import set_completion
    player_id = current_user.player_id
    return render_template('collection/sets.html', has_player=player_id is not None,
                           sets=set_completion(player_id) if player_id is not None else [])


# --- Editing (spec S10b). Every route is login-protected and works on the current user's own entries. ---

def _own_player():
    player_id = current_user.player_id
    if player_id is None:
        abort(400)
    return player_id


def _back(default='collection.collection'):
    back = request.form.get('back') or request.args.get('back') or ''
    if back.startswith('/collection') and not back.startswith('//'):
        return back
    return url_for(default)


@bp.route('/collection/entry/<int:entry_id>/edit', methods=['GET', 'POST'])
@login_required
def collection_edit_entry(entry_id):
    """Edit one entry: copies to move, finish, condition, language, printing, location, note, price, tags."""
    from app.services import collection_edit_service as svc
    player_id = _own_player()
    try:
        entry = svc.get_entry(player_id, entry_id)
    except svc.EntryNotFound:
        abort(404)
    except svc.EntryForbidden:
        abort(403)
    if request.method == 'POST':
        try:
            result = svc.edit_entry(player_id, entry_id, request.form)
            write_audit_log('collection_edit', 'PlayerCollectionCard', entry_id,
                            f'Edited {entry.name} ({entry.finish}, {entry.condition}, {entry.language}): '
                            f'{"merged" if result.merged else "changed"}{" (some copies)" if result.split else ""}')
            db.session.commit()
        except svc.CollectionEditError as error:
            db.session.rollback()
            flash(str(error), 'error')
        else:
            flash(_('Saved.') + (' ' + _('The copies were added to an entry that already had the same values.')
                                 if result.merged else ''), 'success')
            if result.affected_decks:
                flash(_('These decks now claim more copies than you own: %(decks)s. They show the card as '
                        'missing a copy.', decks=', '.join(d['name'] for d in result.affected_decks)), 'warning')
            return redirect(_back())
        entry = db.session.get(models.PlayerCollectionCard, entry_id)
    printings, card = [], None
    if entry.card_id:
        card = db.session.get(models.Card, entry.card_id)
        if card is not None:
            printings = db.session.scalars(
                sa.select(models.Card).where(models.Card.oracle_id == card.oracle_id)
                .order_by(models.Card.released_at.desc().nulls_last(), models.Card.set_name)).all()
    price = None                     # the current price of one copy, by finish (as on the collection page)
    if card is not None:
        finish = (entry.finish or '').lower()
        price = card.price_eur_foil if finish == 'foil' else (card.price_eur_etched if finish == 'etched' else None)
        price = price if price is not None else card.price_eur
    entry_tags = svc.tag_names_by_entry([entry.id]).get(entry.id, [])
    return render_template('collection/edit_entry.html', entry=entry, printings=printings,
                           printing_images={p.id: _front_image(p) for p in printings},
                           image=_front_image(card) if card is not None else None, card=card,
                           price=float(price) if price is not None else None,
                           tags=', '.join(entry_tags),
                           all_tags=[t['name'] for t in svc.list_tags(player_id)],
                           finish_pairs=[(x, x) for x in FINISH_CHOICES],
                           condition_pairs=[(x, x) for x in svc.CONDITION_CHOICES],
                           language_pairs=[(code, f'{label} ({code})') for code, label in LANGUAGE_CHOICES],
                           back=_back())


@bp.route('/collection/bulk', methods=['POST'])
@login_required
def collection_bulk():
    """One action on the selected entries, or on everything matching the filters. Removing asks first."""
    from app.services import collection_browse_service as browse_service
    from app.services import collection_edit_service as svc
    player_id = _own_player()
    action = request.form.get('action', '')
    value = request.form.get('value', '')
    if action == 'tag_add' or action == 'tag_remove':
        value = request.form.get('tag_value', '')
    elif action == 'location':
        value = request.form.get('location_value', '')
    elif action in ('finish', 'condition', 'language'):
        value = request.form.get(f'{action}_value', '')
    try:
        if request.form.get('all_matching') == '1':
            raw = browse_service.request_values(request.form)
            ids = browse_service.matching_ids(player_id, browse_service.clean_filters(raw), svc.MAX_ALL_MATCHING)
            if len(ids) > svc.MAX_ALL_MATCHING:
                raise svc.CollectionEditError(
                    _('More than %(max)s entries match. Narrow the filters first.', max=svc.MAX_ALL_MATCHING))
        else:
            ids = [int(i) for i in request.form.getlist('entry_id') if i.isdigit()]
            if len(ids) > svc.MAX_BULK:
                raise svc.CollectionEditError(_('At most %(max)s entries can be selected.', max=svc.MAX_BULK))
        if action == 'remove' and request.form.get('confirm') != '1':
            return _confirm_remove(player_id, ids)
        result = svc.bulk_apply(player_id, ids, action, value)
        write_audit_log('collection_bulk', 'Player', player_id,
                        f'Bulk {action}: {result["entries"]} entries, {result["cards"]} cards')
        db.session.commit()
    except svc.CollectionEditError as error:
        db.session.rollback()
        flash(str(error), 'error')
        return redirect(_back())
    flash(_('Done: %(entries)s entries (%(cards)s cards).', entries=result['entries'], cards=result['cards']),
          'success')
    if result['affected_decks']:
        flash(_('These decks now claim more copies than you own: %(decks)s. They show the card as '
                'missing a copy.', decks=', '.join(d['name'] for d in result['affected_decks'])), 'warning')
    return redirect(_back())


def _confirm_remove(player_id, ids):
    """The confirmation page of a bulk remove: counts, claimed copies, and a way to save a backup first."""
    from app.services import collection_edit_service as svc
    entries = db.session.scalars(sa.select(models.PlayerCollectionCard).where(
        models.PlayerCollectionCard.id.in_(ids), models.PlayerCollectionCard.player_id == player_id)).all()
    if not ids or len(entries) != len(set(ids)):
        flash(_('Collection entry not found.'), 'error')
        return redirect(_back())
    decks = svc.claim_overflow_after_removal(player_id, entries)
    return render_template('collection/confirm_remove.html', ids=ids, entries=len(entries),
                           cards=sum(e.count for e in entries), decks=decks, back=_back())


@bp.route('/collection/locations', methods=['GET'])
@login_required
def collection_locations():
    from app.services import collection_edit_service as svc
    player_id = _own_player()
    return render_template('collection/locations.html', locations=svc.list_locations(player_id))


@bp.route('/collection/locations/rename', methods=['POST'])
@login_required
def collection_location_rename():
    from app.services import collection_edit_service as svc
    player_id = _own_player()
    try:
        result = svc.rename_location(player_id, request.form.get('old', ''), request.form.get('new', ''))
        write_audit_log('collection_location_rename', 'Player', player_id,
                        f'Renamed location "{request.form.get("old", "")}" to "{request.form.get("new", "")}"')
        db.session.commit()
    except svc.CollectionEditError as error:
        db.session.rollback()
        flash(str(error), 'error')
    else:
        flash(_('Renamed: %(entries)s entries, %(merged)s merged into existing entries.',
                entries=result['entries'], merged=result['merged']), 'success')
    return redirect(url_for('collection.collection_locations'))


@bp.route('/collection/tags', methods=['GET'])
@login_required
def collection_tags():
    from app.services import collection_edit_service as svc
    return render_template('collection/tags.html', tags=svc.list_tags(_own_player()))


@bp.route('/collection/tags/<int:tag_id>', methods=['POST'])
@login_required
def collection_tag_action(tag_id):
    from app.services import collection_edit_service as svc
    player_id = _own_player()
    action = request.form.get('action')
    try:
        if action == 'rename':
            svc.rename_tag(player_id, tag_id, request.form.get('name', ''))
        elif action == 'delete':
            svc.delete_tag(player_id, tag_id)
        else:
            abort(400)
        write_audit_log('collection_tag', 'Player', player_id, f'Tag {action} (id {tag_id})')
        db.session.commit()
    except svc.CollectionEditError as error:
        db.session.rollback()
        flash(str(error), 'error')
    return redirect(url_for('collection.collection_tags'))


@bp.route('/collection/extras', methods=['GET'])
@login_required
def collection_extras():
    """Cards of which the owner has more copies than the active decks use."""
    from app.services import collection_edit_service as svc
    rows = svc.extras(_own_player())
    sort = request.args.get('sort') if request.args.get('sort') in ('extras', 'value', 'name') else 'extras'
    if sort == 'name':
        rows.sort(key=lambda r: r['name'].lower())
    elif sort == 'value':
        rows.sort(key=lambda r: (r['value'] is None, -(r['value'] or 0), r['name'].lower()))
    else:
        rows.sort(key=lambda r: (-r['extras'], r['name'].lower()))
    total_value = round(sum(r['value'] for r in rows if r['value'] is not None), 2)
    return render_template('collection/extras.html', rows=rows, sort=sort, total_value=total_value)


@bp.route('/collection/export', methods=['GET'])
@login_required
@limiter.limit('30/hour')
def collection_export():
    """The export form; with ``download=1`` the CSV itself (all entries, or those matching the filters)."""
    from flask import Response
    from app.services import collection_browse_service as browse_service
    from app.services import collection_export_service as export_service
    player_id = _own_player()
    raw = browse_service.request_values(request.args)
    filters = browse_service.clean_filters(raw)
    if request.args.get('download') != '1':
        return render_template('collection/export.html', columns=export_service.COLUMNS,
                               defaults=export_service.DEFAULT_COLUMNS, filters=filters,
                               query=request.query_string.decode('utf-8', 'ignore'))
    preset = request.args.get('preset') if request.args.get('preset') in export_service.PRESETS else None
    write_audit_log('collection_export', 'Player', player_id, f'Collection export ({preset or "columns"})')
    db.session.commit()
    body = export_service.export_csv(player_id, filters, preset=preset, columns=request.args.getlist('col'))
    return Response(body, mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="collection.csv"'})


# --- The acquire list and the wishlist (spec S10c). The owner's own lists only. ---

@bp.route('/collection/acquire', methods=['GET'])
@login_required
def acquire_list():
    """One list (the wishlist, or the acquire list of a deck with ``deck_id``) and an overview of all lists."""
    from app.services import deck_availability_service as svc
    player_id = _own_player()
    deck_id = request.args.get('deck_id', type=int)
    deck = None
    if deck_id is not None:
        deck = db.session.get(models.Deck, deck_id)
        if deck is None or deck.player_id != player_id:
            abort(404)
    rows = svc.list_items(player_id, deck_id)
    return render_template('collection/acquire.html', deck=deck, rows=rows, totals=svc.totals(rows),
                           lists=svc.list_summary(player_id), finish_choices=FINISH_CHOICES,
                           language_choices=LANGUAGE_CHOICES, condition_choices=('NM', 'LP', 'MP', 'HP', 'D'))


@bp.route('/collection/acquire/add', methods=['POST'])
@login_required
def acquire_add():
    """Add one printing (card_id) or a card by name to a list. deck_id empty = the wishlist."""
    from app.services import deck_availability_service as svc
    from app.services.deck_card_service import choose_default_printing
    player_id = _own_player()
    deck_id = request.form.get('deck_id', type=int)
    try:
        card_id = (request.form.get('card_id') or '').strip()
        if not card_id:
            name = (request.form.get('name') or '').strip()
            printings = db.session.scalars(
                sa.select(models.Card).where(sa.func.lower(models.Card.name) == name.lower())).all() if name else []
            if not printings:
                raise svc.AcquireError(_('This card does not exist in the database.'))
            card_id = choose_default_printing(player_id, list(printings)).id
        item = svc.add_item(player_id, deck_id, card_id, request.form.get('finish', 'Normal'),
                            request.form.get('language', 'EN'), request.form.get('count', 1),
                            request.form.get('note'))
        write_audit_log('acquire_add', 'Player', player_id, f'Added {item.card_id} to the acquire list')
        db.session.commit()
    except svc.AcquireError as error:
        db.session.rollback()
        flash(str(error), 'error')
    else:
        flash(_('Added to the list.'), 'success')
    return redirect(_back_to('collection.acquire_list', deck_id=deck_id))


def _back_to(endpoint, **values):
    back = request.form.get('back') or ''
    if back.startswith('/') and not back.startswith('//'):
        return back
    return url_for(endpoint, **{k: v for k, v in values.items() if v is not None})


@bp.route('/collection/acquire/<int:item_id>', methods=['POST'])
@login_required
def acquire_item_action(item_id):
    """Change the count and note of an item (action update), or remove it (action remove)."""
    from app.services import deck_availability_service as svc
    player_id = _own_player()
    action = request.form.get('action')
    deck_id = None
    try:
        item = svc.get_item(player_id, item_id)
        deck_id = item.deck_id
        if action == 'update':
            svc.update_item(player_id, item_id, request.form.get('count'), request.form.get('note'))
        elif action == 'remove':
            svc.remove_items(player_id, [item_id])
        else:
            abort(400)
        write_audit_log('acquire_item', 'Player', player_id, f'Acquire item {action} (id {item_id})')
        db.session.commit()
    except svc.AcquireError as error:
        db.session.rollback()
        flash(str(error), 'error')
    return redirect(url_for('collection.acquire_list', deck_id=deck_id))


@bp.route('/collection/acquire/selected', methods=['POST'])
@login_required
def acquire_selected():
    """The chosen items: bought (they move into the collection) or removed."""
    from app.services import deck_availability_service as svc
    player_id = _own_player()
    action = request.form.get('action')
    ids = [int(i) for i in request.form.getlist('item_id') if i.isdigit()]
    deck_id = request.form.get('deck_id', type=int)
    try:
        if action == 'bought':
            result = svc.mark_bought(player_id, ids, request.form.get('condition', 'NM'),
                                     request.form.get('location', ''), request.form.get('price_each'))
            write_audit_log('acquire_bought', 'Player', player_id,
                            f'Marked {result["items"]} items as bought ({result["copies"]} cards)')
            flash(_('%(copies)s cards are in your collection now.', copies=result['copies']), 'success')
        elif action == 'remove':
            removed = svc.remove_items(player_id, ids)
            write_audit_log('acquire_remove', 'Player', player_id, f'Removed {removed} items from the list')
            flash(_('Removed %(n)s items.', n=removed), 'success')
        else:
            abort(400)
        db.session.commit()
    except svc.AcquireError as error:
        db.session.rollback()
        flash(str(error), 'error')
    return redirect(url_for('collection.acquire_list', deck_id=deck_id))


@bp.route('/collection/acquire/export', methods=['GET'])
@login_required
def acquire_export():
    """A list as a Cardmarket wants list or CSV."""
    from flask import Response
    from app.services import deck_availability_service as svc
    player_id = _own_player()
    deck_id = request.args.get('deck_id', type=int)
    if deck_id is not None:
        deck = db.session.get(models.Deck, deck_id)
        if deck is None or deck.player_id != player_id:
            abort(404)
    rows = svc.list_items(player_id, deck_id)
    if request.args.get('format') == 'csv':
        return Response(svc.csv_text(rows), mimetype='text/csv',
                        headers={'Content-Disposition': 'attachment; filename="acquire-list.csv"'})
    return Response(svc.wants_list(rows), mimetype='text/plain',
                    headers={'Content-Disposition': 'attachment; filename="acquire-list.txt"'})


@bp.route('/collection/import', methods=['POST'])
@login_required
@limiter.limit('60/hour')
def import_collection():
    """Start a collection import: store the uploaded CSV and show what it would do (spec S10b).

    Nothing is saved here. Form fields: `csv_file`, `mode` ('add' by default, or 'replace') and
    `format` ('auto', archidekt, manabox, moxfield, deckbox or generic). The preview page asks for
    the confirmation.
    """
    mode = request.form.get('mode', 'add')
    if mode not in ('replace', 'add'):
        flash(_('Unknown import mode.'), 'error')
        return redirect(url_for('collection.collection'))
    player_id = current_user.player_id
    if player_id is None:
        flash(_('Your account is not linked to a player, so a collection '
                'cannot be imported.'), 'error')
        return redirect(url_for('collection.collection'))

    file = request.files.get('csv_file')
    if file is None or not file.filename:
        flash(_('Please choose a CSV file to import.'), 'error')
        return redirect(url_for('collection.collection'))

    if not file.filename.lower().endswith('.csv'):
        flash(_('The collection import expects a .csv file.'), 'error')
        return redirect(url_for('collection.collection'))

    raw = file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        flash(_('That file is too large (limit 10 MB).'), 'error')
        return redirect(url_for('collection.collection'))

    # Decode as UTF-8 (BOM-tolerant, matching the CLI importer).
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        flash(_('The file could not be read as UTF-8 text.'), 'error')
        return redirect(url_for('collection.collection'))

    fmt = request.form.get('format', 'auto')
    if fmt != 'auto' and fmt not in import_service.FORMATS:
        flash(_('Unknown file format.'), 'error')
        return redirect(url_for('collection.collection'))
    token = _store_import(player_id, text, mode, fmt)
    return redirect(url_for('collection.import_preview', token=token))


# --- Collection import with a preview (spec S10b). The uploaded text waits in a per-owner temporary file
# until the owner confirms or cancels it; it is deleted after use and after an hour. ---

IMPORT_TTL_SECONDS = 3600


def _import_dir() -> str:
    import os
    from flask import current_app
    # COLLECTION_IMPORT_DIR lets the tests keep these files out of the real instance folder.
    path = current_app.config.get('COLLECTION_IMPORT_DIR') or os.path.join(
        current_app.instance_path, 'collection_imports')
    os.makedirs(path, exist_ok=True)
    return path


def _import_path(token: str) -> str:
    import os
    if not re.fullmatch(r'[0-9a-f]{32}', token or ''):
        abort(404)
    return os.path.join(_import_dir(), token + '.json')


def _store_import(player_id: int, text: str, mode: str, fmt: str, mapping=None, token=None) -> str:
    import json
    import os
    import time
    import uuid
    directory = _import_dir()
    now = time.time()
    for name in os.listdir(directory):                      # forget old uploads
        full = os.path.join(directory, name)
        try:
            if now - os.path.getmtime(full) > IMPORT_TTL_SECONDS:
                os.remove(full)
        except OSError:
            pass
    token = token or uuid.uuid4().hex
    with open(_import_path(token), 'w', encoding='utf-8') as handle:
        json.dump({'player_id': player_id, 'text': text, 'mode': mode, 'format': fmt, 'mapping': mapping or {}},
                  handle)
    return token


def _load_import(token: str) -> dict:
    import json
    import os
    path = _import_path(token)
    if not os.path.exists(path):
        flash(_('This import has expired. Please upload the file again.'), 'error')
        abort(redirect(url_for('collection.collection')))
    with open(path, encoding='utf-8') as handle:
        data = json.load(handle)
    if data.get('player_id') != current_user.player_id:
        abort(404)
    return data


def _drop_import(token: str) -> None:
    import os
    try:
        os.remove(_import_path(token))
    except OSError:
        pass


@bp.route('/collection/import/<token>', methods=['GET'])
@login_required
def import_preview(token):
    """What the stored file would do. For a generic file, first the column mapping."""
    data = _load_import(token)
    try:
        headers, _rows = import_service.read_table(data['text'])
        fmt = data['format']
        if fmt == 'auto':
            fmt = import_service.detect_format(headers)
        if fmt == 'generic' and not data['mapping']:
            return render_template('collection/import_map.html', token=token, headers=headers,
                                   guess=import_service.guess_mapping(headers), fields=import_service.FIELDS)
        rows, fmt = import_service.parse(data['text'], fmt, data['mapping'])
        result = import_service.preview(data_player(), rows, data['mode'])
        db.session.rollback()          # a preview changes nothing
    except import_service.ImportError_ as error:
        _drop_import(token)
        flash(str(error), 'error')
        return redirect(url_for('collection.collection'))
    return render_template('collection/import_preview.html', token=token, result=result, fmt=fmt,
                           mode=data['mode'], sample=result['problems'][:50])


def data_player() -> int:
    return current_user.player_id


@bp.route('/collection/import/<token>/map', methods=['POST'])
@login_required
def import_map(token):
    """Save the column mapping the owner chose for a generic file, then show the preview."""
    data = _load_import(token)
    mapping = {f: request.form.get(f'map_{f}', '') for f in import_service.FIELDS}
    _store_import(data['player_id'], data['text'], data['mode'], 'generic', mapping, token=token)
    return redirect(url_for('collection.import_preview', token=token))


@bp.route('/collection/import/<token>/apply', methods=['POST'])
@login_required
@limiter.limit('20/hour')
def import_apply(token):
    data = _load_import(token)
    player_id = data_player()
    try:
        rows, _fmt = import_service.parse(data['text'], data['format'], data['mapping'])
        result = import_service.apply(player_id, rows, data['mode'])
        write_audit_log('collection_import', 'Player', player_id,
                        f'Collection import ({data["mode"]}): {result["created"]} new, {result["merged"]} merged, '
                        f'{result["cards"]} cards, {result["skipped"]} lines skipped')
        db.session.commit()
    except import_service.ImportError_ as error:
        db.session.rollback()
        flash(str(error), 'error')
        return redirect(url_for('collection.import_preview', token=token))
    except Exception:
        db.session.rollback()
        logger.exception('Collection import failed for player %s', player_id)
        flash(_('The collection import failed. No changes were saved.'), 'error')
        return redirect(url_for('collection.collection'))
    _drop_import(token)
    flash(_('Import done: %(new)s new entries, %(merged)s added to existing entries, %(cards)s cards. '
            '%(skipped)s lines were skipped.', new=result['created'], merged=result['merged'],
            cards=result['cards'], skipped=result['skipped']), 'success')
    return redirect(url_for('collection.collection'))


@bp.route('/collection/import/<token>/cancel', methods=['POST'])
@login_required
def import_cancel(token):
    _load_import(token)
    _drop_import(token)
    flash(_('Import cancelled. Nothing was changed.'), 'success')
    return redirect(url_for('collection.collection'))


# --- Single-card add (3-step dialog on the collection page) ---------------
# Step 1 uses the shared name autocomplete (/api/cards/autocomplete). Step 2
# lists the printings of the chosen name; step 3 posts the chosen printing with
# amount/finish/language. JSON endpoints; CSRF via the X-CSRFToken header.

@bp.route('/collection/printings', methods=['GET'])
@login_required
def collection_printings():
    """Printings of a card by exact name: [{id, set_code, set_name, released_at, image}]."""
    name = (request.args.get('name') or '').strip()
    if not name:
        return jsonify({'ok': False, 'message': _('Card name is required.')}), 400
    printings = get_card_printings(name)
    if not printings:
        return jsonify({'ok': False, 'message': _('No card named "%(name)s" was found.', name=name)}), 404
    return jsonify({'ok': True, 'name': printings[0]['name'], 'printings': printings})


@bp.route('/collection/add', methods=['POST'])
@login_required
def collection_add_card():
    """Add copies of one printing: JSON {card_id, count, finish, language}."""
    player_id = current_user.player_id
    if player_id is None:
        return jsonify({'ok': False, 'message': _('No player linked to this account.')}), 400

    data = request.get_json(silent=True) or {}
    try:
        entry, created = add_single_card(
            player_id,
            data.get('card_id'),
            data.get('count'),
            data.get('finish'),
            data.get('language'),
        )
        db.session.commit()
    except LookupError as exc:
        db.session.rollback()
        return jsonify({'ok': False, 'message': str(exc)}), 404
    except ValueError as exc:
        db.session.rollback()
        return jsonify({'ok': False, 'message': str(exc)}), 400
    except Exception:
        db.session.rollback()
        logger.exception('Single-card add failed for player %s', player_id)
        return jsonify({'ok': False, 'message': _('The card could not be added.')}), 500

    added = data.get('count')
    if created:
        message = _('Added %(added)s\u00d7 %(name)s (%(set)s, %(finish)s, %(language)s).',
                    added=added, name=entry.name, set=entry.set_name,
                    finish=entry.finish, language=entry.language)
    else:
        message = _('Added %(added)s\u00d7 %(name)s (%(set)s, %(finish)s, %(language)s) \u2014 you now have %(total)s.',
                    added=added, name=entry.name, set=entry.set_name,
                    finish=entry.finish, language=entry.language, total=entry.count)
    flash(message, 'success')
    return jsonify({'ok': True, 'created': created, 'count': entry.count})


@bp.route('/collection/entry/<int:entry_id>/remove', methods=['POST'])
@login_required
def collection_remove_entry(entry_id):
    """Remove one copy or the whole stack: JSON {amount: 'one'|'all'}.

    Owner-only (403 for another player's entry). Returns {ok, remaining}.
    """
    player_id = current_user.player_id
    if player_id is None:
        return jsonify({'ok': False, 'message': _('No player linked to this account.')}), 400

    data = request.get_json(silent=True) or {}
    amount = data.get('amount')
    entry = db.session.get(models.PlayerCollectionCard, entry_id)
    label = f'{entry.name} ({entry.set_name or entry.set_code or "?"}, {entry.finish}, {entry.language})' if entry else ''
    try:
        remaining = remove_collection_entry(player_id, entry_id, amount)
        db.session.commit()
    except LookupError as exc:
        db.session.rollback()
        return jsonify({'ok': False, 'message': str(exc)}), 404
    except PermissionError:
        db.session.rollback()
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403
    except ValueError as exc:
        db.session.rollback()
        return jsonify({'ok': False, 'message': str(exc)}), 400
    except Exception:
        db.session.rollback()
        logger.exception('Collection remove failed for entry %s', entry_id)
        return jsonify({'ok': False, 'message': _('The card could not be removed.')}), 500

    if remaining:
        flash(_('Removed 1\u00d7 %(label)s \u2014 %(remaining)s left.', label=label, remaining=remaining), 'success')
    else:
        flash(_('Removed %(label)s from your collection.', label=label), 'success')
    return jsonify({'ok': True, 'remaining': remaining})


def _front_image(card):
    """Front-face (face_index == 0) image_uri for a Card, or None.

    Falls back to the first face with any image when face 0 has none, so a
    double-faced card still gets a thumbnail even if its front image is missing.
    """
    faces = sorted(card.faces, key=lambda f: f.face_index)
    front = next((f for f in faces if f.face_index == 0), None)
    if front and front.image_uri:
        return front.image_uri
    return next((f.image_uri for f in faces if f.image_uri), None)


def _back_image(card):
    """The picture of the other side for a card whose faces have their own pictures (modal double-faced and
    transform cards), else None. Adventure, split, flip and prepare cards are one picture with several faces."""
    faces = sorted(card.faces, key=lambda f: f.face_index)
    front = _front_image(card)
    for face in faces[1:]:
        if face.image_uri and face.image_uri != front:
            return face.image_uri
    return None


def _card_faces_payload(card):
    """Faces for the popup: each face's name, type, oracle text, and image.

    For a single-face card this is one entry; for a double-faced card it's both
    faces in order, so the popup can show both sides' text.
    """
    return [
        {
            'name': f.name,
            'mana_cost': f.mana_cost,
            'type_line': f.type_line,
            'oracle_text': f.oracle_text,
            'image': f.image_uri,
        }
        for f in sorted(card.faces, key=lambda f: f.face_index)
    ]


# --- Collection card popup data: for a clicked collection card, return its
# detail, every deck of the player that contains the card (any printing) with
# the per-deck collection status, and all printings of the card so the popup
# can offer a read-only printing slider that flags a non-clicked printing.
# Read-only and scoped to the current user's player. ---
@bp.route('/collection/card/<card_id>', methods=['GET'], strict_slashes=False)
@login_required
def collection_card(card_id):
    player_id = current_user.player_id
    if player_id is None:
        return jsonify({'ok': False, 'message': _('No player linked to this account.')}), 400

    card = db.session.get(models.Card, card_id)
    if card is None:
        return jsonify({'ok': False, 'message': _('Card not found.')}), 404

    # Decks that contain this card (by oracle_id, across printings), each with
    # its computed per-deck collection status. Mark which deck entries use the
    # exact printing the user clicked.
    decks = get_decks_containing_card(player_id, card.oracle_id)
    for d in decks:
        d['same_printing'] = (d['card_id'] == card_id)

    # All printings of this card (shared oracle_id), oldest-first. Each carries
    # its front image so the slider can show it; 'current' marks the clicked
    # printing so the UI can flag "different printing" clearly.
    printings = db.session.scalars(
        sa.select(models.Card)
        .where(models.Card.oracle_id == card.oracle_id)
        .order_by(models.Card.released_at.asc().nulls_last(), models.Card.set_code.asc())
    ).all()
    printings_payload = [
        {
            'id': p.id,
            'set_code': p.set_code,
            'set_name': p.set_name,
            'image': _front_image(p),
            'back': _back_image(p),
            'current': (p.id == card_id),
        }
        for p in printings
    ]

    return jsonify({
        'ok': True,
        'id': card.id,
        'name': card.name,
        'type_line': card.type_line,
        'image': _front_image(card),
        'faces': _card_faces_payload(card),
        'decks': decks,
        'printings': printings_payload,
    })
