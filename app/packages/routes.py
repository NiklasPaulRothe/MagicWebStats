"""Card packages (spec S12c): named collections of cards, added to decks and shared with every logged-in user.

Every route needs a login. Others see a package only when it is public (else 404); only the owner changes it.
"""
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db, limiter
from app.i18n import _
from app.models import DECK_FORMATS, OFFERED_DECK_FORMATS, Deck, offered_formats
from app.packages import bp
from app.services import sharing_service as svc
from app.services.audit import write_audit_log


def _package(package_id, *, edit=False):
    try:
        return svc.get_package(package_id, current_user, edit=edit)
    except svc.NotVisible:
        abort(404)
    except svc.NotAllowed:
        abort(403)


def _run(package_id, action, message=None):
    package = _package(package_id, edit=True)
    try:
        result = action(package)
        write_audit_log('package_edit', 'CardPackage', package.id, f'Changed package {package.name}')
        db.session.commit()
    except svc.SharingError as error:
        db.session.rollback()
        flash(str(error), 'error')
        return redirect(url_for('packages.show', package_id=package_id))
    if message:
        flash(message(result) if callable(message) else message, 'success')
    return redirect(url_for('packages.show', package_id=package_id))


@bp.route('/', methods=['GET'], strict_slashes=False)
@login_required
def index():
    """Tiles like My Decks: my packages and the public ones of others."""
    import sqlalchemy as sa
    from app.models import CardPackage
    from app.services.package_view_service import tiles
    own = list(db.session.scalars(sa.select(CardPackage).where(CardPackage.user_id == current_user.id)
                                  .order_by(sa.func.lower(CardPackage.name))))
    public = list(db.session.scalars(sa.select(CardPackage).where(
        CardPackage.public.is_(True), CardPackage.user_id != current_user.id).order_by(sa.func.lower(CardPackage.name))))
    all_tiles = tiles(own + public, current_user)
    # The offered formats for a new package and the filter; a format an existing package still has stays a filter.
    in_use = [p.format for p in own + public if p.format and p.format not in OFFERED_DECK_FORMATS]
    filters = OFFERED_DECK_FORMATS + tuple(f for f in DECK_FORMATS if f in in_use)
    return render_template('packages/index.html', own=all_tiles[:len(own)], public=all_tiles[len(own):],
                           formats=OFFERED_DECK_FORMATS, filter_formats=filters, decks=_own_decks())


def _own_decks():
    if current_user.player_id is None:
        return []
    return list(db.session.scalars(
        db.select(Deck).where(Deck.player_id == current_user.player_id, Deck.active.is_(True)).order_by(Deck.name)))


@bp.route('/card-suggest', methods=['GET'], strict_slashes=False)
@login_required
@limiter.limit('240/minute')
def card_suggest():
    """Card names for the "add a card" box of a package (typo-tolerant, as on the deck page)."""
    from flask import jsonify
    from app.services.card_name_index import suggest
    return jsonify({'ok': True, 'names': suggest(request.args.get('q', ''), 10)})


@bp.route('/new', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('30/hour')
def create():
    try:
        package = svc.create_package(current_user, request.form.get('name'), request.form.get('description'),
                                     request.form.get('format'), request.form.get('public') == '1')
        write_audit_log('package_create', 'CardPackage', package.id, f'Created package {package.name}')
        db.session.commit()
    except svc.SharingError as error:
        db.session.rollback()
        flash(str(error), 'error')
        return redirect(url_for('packages.index'))
    return redirect(url_for('packages.show', package_id=package.id))


VIEWS = ('stacks', 'table', 'list')
GROUPS = ('category', 'type')


@bp.route('/<int:package_id>', methods=['GET'], strict_slashes=False)
@login_required
def show(package_id):
    """The package like a deck's cards page: stacks, table or list, grouped by category or type."""
    from app.services.package_view_service import package_view
    package = _package(package_id)
    own = package.user_id == current_user.id
    view = request.args.get('view') if request.args.get('view') in VIEWS else 'stacks'
    group = request.args.get('group') if request.args.get('group') in GROUPS else 'category'
    data = package_view(package, current_user)
    return render_template('packages/show.html', package=package, summary=svc.package_summary(package), own=own,
                           formats=offered_formats(package.format), decks=_own_decks(), data=data, view=view, group=group,
                           groups=_groups(data['entries'], group))


def _groups(entries, group):
    """Stacks: by category (uncategorized last) or by type group (the deck page's order)."""
    from app.services.deck_view_service import TYPE_GROUP_ORDER
    stacks: dict[str, list] = {}
    for e in entries:
        key = (e['categories'][0] if e['categories'] else '') if group == 'category' else e['type_group']
        stacks.setdefault(key, []).append(e)
    if group == 'category':
        order = sorted(stacks, key=lambda k: (k == '', k.casefold()))
    else:
        rank = {t: i for i, t in enumerate(TYPE_GROUP_ORDER)}
        order = sorted(stacks, key=lambda k: (rank.get(k, 99), k))
    out = []
    for key in order:
        cards = sorted(stacks[key], key=lambda e: (e['cmc'] or 0, e['name'].casefold()))
        out.append({'key': key, 'cards': cards, 'count': sum(e['count'] for e in cards),
                    'price': round(sum(e['price_total'] or 0 for e in cards), 2)})
    return out


@bp.route('/<int:package_id>/preview', methods=['GET'], strict_slashes=False)
@login_required
def preview(package_id):
    """What adding the package to one of my decks would do, and the boards it can go to (JSON)."""
    from flask import jsonify
    from app.services.deck_board_service import deck_boards
    from app.services.deck_edit_service import can_edit
    from app.services.package_view_service import add_preview
    package = _package(package_id)
    deck = db.session.get(Deck, request.args.get('deck_id', type=int) or 0)
    if deck is None or not can_edit(deck, current_user):
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403
    from app.services.deck_card_service import is_linked
    from app.services.deck_board_service import board_label
    boards = [{'id': b.id, 'name': board_label(b), 'kind': b.kind} for b in deck_boards(deck.id)
              if b.kind != 'commander']
    return jsonify({'ok': True, 'linked': is_linked(deck), 'boards': boards, **add_preview(package, deck, current_user)})


@bp.route('/<int:package_id>/export', methods=['GET'], strict_slashes=False)
@login_required
def export(package_id):
    """The package as a text list ("2 Rampant Growth [Ramp]"), which can be pasted into a package or a deck."""
    from flask import Response
    from app.services.package_view_service import export_text
    package = _package(package_id)
    filename = ''.join(ch if ch.isalnum() or ch in ' -_' else '_' for ch in package.name).strip() or 'package'
    return Response(export_text(package), mimetype='text/plain; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{filename}.txt"'})


@bp.route('/<int:package_id>/lines/<int:line_id>/step', methods=['POST'], strict_slashes=False)
@login_required
def step(package_id, line_id):
    """One copy more or less of a card (the − / + on a card); at zero the card leaves the package."""
    def action(p):
        line = next((ln for ln in p.lines if ln.id == line_id), None)
        if line is None:
            raise svc.SharingError(_('Card not found in this package.'))
        count = line.count + (1 if request.form.get('delta') == '1' else -1)
        if count <= 0:
            svc.remove_line(p, current_user, line_id)
        else:
            svc.set_line_count(p, current_user, line_id, count)
    response = _run(package_id, action)
    back = request.form.get('back') or ''
    if back.startswith(f'/packages/{package_id}') and not back.startswith('//'):
        return redirect(back)
    return response


@bp.route('/<int:package_id>/edit', methods=['POST'], strict_slashes=False)
@login_required
def edit(package_id):
    return _run(package_id, lambda p: svc.update_package(
        p, current_user, request.form.get('name'), request.form.get('description'), request.form.get('format'),
        request.form.get('public') == '1'), _('The package was saved.'))


@bp.route('/<int:package_id>/delete', methods=['POST'], strict_slashes=False)
@login_required
def delete(package_id):
    package = _package(package_id, edit=True)
    name = package.name
    svc.delete_package(package, current_user)
    write_audit_log('package_delete', 'CardPackage', package_id, f'Deleted package {name}')
    db.session.commit()
    flash(_('The package "%(name)s" was deleted.', name=name), 'success')
    return redirect(url_for('packages.index'))


@bp.route('/<int:package_id>/lines', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('120/hour')
def add_line(package_id):
    return _run(package_id, lambda p: svc.add_line(p, current_user, request.form.get('name'),
                                                   request.form.get('count', 1), request.form.get('category')))


@bp.route('/<int:package_id>/paste', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('60/hour')
def add_list(package_id):
    def message(result):
        text = _('%(n)s cards added.', n=result['added'])
        if result['unknown']:
            text += ' ' + _('Not recognised: %(lines)s', lines=', '.join(u['raw'].strip() for u in result['unknown'][:20]))
        return text
    return _run(package_id, lambda p: svc.add_list(p, current_user, request.form.get('text')), message)


@bp.route('/<int:package_id>/lines/<int:line_id>/count', methods=['POST'], strict_slashes=False)
@login_required
def set_count(package_id, line_id):
    return _run(package_id, lambda p: svc.set_line_count(p, current_user, line_id, request.form.get('count')))


@bp.route('/<int:package_id>/lines/<int:line_id>/delete', methods=['POST'], strict_slashes=False)
@login_required
def remove_line(package_id, line_id):
    return _run(package_id, lambda p: svc.remove_line(p, current_user, line_id))


@bp.route('/<int:package_id>/copy', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('30/hour')
def copy(package_id):
    package = _package(package_id)
    created = svc.copy_package(package, current_user)
    write_audit_log('package_copy', 'CardPackage', created.id, f'Copied package {package.name}')
    db.session.commit()
    flash(_('The package was copied to your packages as "%(name)s".', name=created.name), 'success')
    return redirect(url_for('packages.show', package_id=created.id))


@bp.route('/to-deck', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('60/hour')
def to_deck_chosen():
    """The card edit page's form: the package is a form field."""
    return to_deck(request.form.get('package', type=int) or 0)


@bp.route('/<int:package_id>/to-deck', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('60/hour')
def to_deck(package_id):
    """Add the package's cards to one of the user's decks (one undoable event)."""
    from app.services.deck_board_service import get_board
    from app.services.deck_edit_service import DeckEditError
    package = _package(package_id)
    deck = db.get_or_404(Deck, request.form.get('deck_id', type=int) or 0)
    # From the package page the owner goes to the deck's cards (the overview); from the card edit page back there.
    back = (url_for('decks.deck_overview', deck_id=deck.id) if request.form.get('next') == 'overview'
            else url_for('decks.deck_cards_edit', deck_id=deck.id))
    try:
        board_id = request.form.get('board_id', type=int)
        board = get_board(deck, board_id) if board_id else None
        result = svc.add_package_to_deck(package, deck, current_user, board)
        write_audit_log('package_to_deck', 'Deck', deck.id, f'Added package {package.name} to {deck.name}')
        db.session.commit()
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error), 'error')
        return redirect(back)
    flash(_('Package added: %(added)s new lines, %(merged)s added to existing lines, %(missing)s cards not found.',
            **result), 'success')
    return redirect(back)
