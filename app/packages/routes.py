"""Card packages (spec S12c): named collections of cards, added to decks and shared with every logged-in user.

Every route needs a login. Others see a package only when it is public (else 404); only the owner changes it.
"""
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db, limiter
from app.i18n import _
from app.models import DECK_FORMATS, Deck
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
    return render_template('packages/index.html', own=svc.own_packages(current_user),
                           public=svc.public_packages(current_user), formats=DECK_FORMATS)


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


@bp.route('/<int:package_id>', methods=['GET'], strict_slashes=False)
@login_required
def show(package_id):
    package = _package(package_id)
    own = package.user_id == current_user.id
    decks = []
    if current_user.player_id is not None:
        decks = [d for d in db.session.scalars(
            db.select(Deck).where(Deck.player_id == current_user.player_id, Deck.active.is_(True)).order_by(Deck.name))]
    return render_template('packages/show.html', package=package, summary=svc.package_summary(package), own=own,
                           formats=DECK_FORMATS, decks=decks)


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
    back = url_for('decks.deck_cards_edit', deck_id=deck.id)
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
