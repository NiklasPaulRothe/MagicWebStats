import io
import logging

from flask import render_template, redirect, url_for, request, flash, abort, jsonify
import sqlalchemy as sa
from flask_login import login_required, current_user

from app import db
from app import models
from app.collection import bp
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


@bp.route('/collection', methods=['GET'])
@login_required
def collection():
    """The current user's card collection: import form + card image gallery."""
    from urllib.parse import urlencode
    from app.services import collection_browse_service as browse_service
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

        context = dict(
            data=data, filters=filters, options=options, whole=whole,
            prev_url=page_url(data['page'] - 1) if data['page'] > 1 else None,
            next_url=page_url(data['page'] + 1) if data['page'] < data['pages'] else None,
            views=browse_service.list_views(current_user),
            rarities=browse_service.RARITIES, conditions=browse_service.CONDITION_CHOICES,
            sorts=browse_service.SORTS, page_sizes=browse_service.PAGE_SIZES,
            status_filters=tuple(browse_service.STATUS_FILTERS),
        )

    return render_template(
        'collection/collection.html',
        has_player=player_id is not None,
        finish_choices=FINISH_CHOICES,
        language_choices=LANGUAGE_CHOICES,
        max_add_count=MAX_SINGLE_ADD_COUNT,
        **context,
    )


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


@bp.route('/collection/import', methods=['POST'])
@login_required
def import_collection():
    """Import a collection CSV (standard or ManaBox) for the current player.

    Form field `mode`: 'replace' (default — the file becomes the whole
    collection) or 'add' (merge: counts are added to matching entries).
    """
    mode = request.form.get('mode', 'replace')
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

    try:
        result = import_player_collection(
            player_id, io.StringIO(text), replace=(mode == 'replace')
        )
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
        return redirect(url_for('collection.collection'))
    except Exception:
        db.session.rollback()
        logger.exception('Collection import failed for player %s', player_id)
        flash(_('The collection import failed. No changes were saved.'), 'error')
        return redirect(url_for('collection.collection'))

    if mode == 'add':
        summary = ngettext(
            'Added %(n)s card entry (%(total)s cards total).',
            'Added %(n)s card entries (%(total)s cards total).',
            result.imported, n=result.imported, total=result.total_quantity,
        )
    else:
        summary = ngettext(
            'Imported %(n)s card entry (%(total)s cards total).',
            'Imported %(n)s card entries (%(total)s cards total).',
            result.imported, n=result.imported, total=result.total_quantity,
        )
    flash(summary, 'success')
    if result.unimported:
        # Surface the cards that were skipped because their exact printing
        # isn't in our database yet — never silently substituted.
        preview = ', '.join(
            f'{e.name} [{e.set_code or "?"}#{e.collector_number or "?"}]'
            for e in result.unimported[:10]
        )
        more = '' if len(result.unimported) <= 10 else ' ' + _(
            '(+%(n)s more)', n=len(result.unimported) - 10)
        count = len(result.unimported)
        flash(
            ngettext(
                '%(n)s entry could not be matched to a known printing and was skipped: %(preview)s%(more)s.',
                '%(n)s entries could not be matched to a known printing and were skipped: %(preview)s%(more)s.',
                count, n=count, preview=preview, more=more,
            ),
            'warning',
        )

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
