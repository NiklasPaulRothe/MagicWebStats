import logging
from collections import defaultdict

from flask import render_template, flash, redirect, url_for, request, abort, jsonify
from flask_login import login_required, current_user
import sqlalchemy as sa

logger = logging.getLogger(__name__)

from app import db, limiter, models
from app.auth import min_role_required, is_maintainer, ROLE_ADMIN
from app.decks import bp
from app.decks.forms import DeckCreateForm, DeckEditForm
from app.decks.legacy import deck_id_for_name, redirect_to
from app.models import Deck, Player, User, Game, Participant, DeckFolder, StatsDeck
from app.services.audit import write_audit_log
from app.services.deck_edit_service import (
    DeckEditError, can_edit, can_view_cards, clone_deck, create_deck, delete_deck, detach_deck,
    game_count, set_budget, update_details, visibility_of,
)
from app.services.deck_history import record_event, version_changes
from app.services.deck_link_service import rated_elo
from app.services.deck_version_service import results_per_version
from app.services.deck_service import (
    dearchive_deck, update_decklist,
    build_game_history,
)
from app.services.elo_service import recalculate_all_elo, DECK_OWNER_OVERRIDE_PLAYER_ID
from app.services.stats_service import (
    compute_participant_averages,
    compute_deck_performance,
    compute_deck_removal_stats,
)
from app.i18n import _, N_, ngettext
from app.formatting import format_date

# --- CSRF Audit (Requirement 16.1) ---
# All POST endpoints in this module are protected by Flask-WTF CSRFProtect (init'd in app/__init__.py).
# - deck_edit: WTForms (auto CSRF token)
# - set_commander_image: HTML form POST (CSRFProtect validates hidden token)
# - set_achievement_progress: JSON API (CSRF via X-CSRFToken header from JS)
# - delete_achievement: JSON API (CSRF via X-CSRFToken header from JS)
# - add_achievement: JSON/form (CSRF via X-CSRFToken header or form hidden token)
# - dearchive: HTML form POST (CSRFProtect validates hidden token)
# - move_folder: JSON API (CSRF via X-CSRFToken header from JS)
# - create_folder: JSON API (CSRF via X-CSRFToken header from JS)
# - move_deck_to_folder: JSON API (CSRF via X-CSRFToken header from JS)
# - set_component_collection: JSON API (CSRF via X-CSRFToken header from JS)
# - reload_deck: JSON API (CSRF via X-CSRFToken header from JS)
# No exemptions are needed.
# ---


# --- Old name-based URLs (spec S3): redirect to the id routes -------------
# Kept so bookmarks and old links keep working. Each one resolves the name to
# exactly one deck (else 404) and redirects with 302 (GET) or 307 (POST).

@bp.route('/edit/<deckname>', methods=['GET', 'POST'])
@login_required
def deck_edit_by_name(deckname):
    return redirect_to('decks.deck_edit', deck_id=deck_id_for_name(deckname))


@bp.route('/choose_image/<deckname>', methods=['GET'], strict_slashes=False)
@login_required
def choose_image_by_name(deckname):
    return redirect_to('decks.choose_commander_image', deck_id=deck_id_for_name(deckname, stats=True))


@bp.route('/set_commander_image/<deckname>', methods=['POST'])
@login_required
def set_image_by_name(deckname):
    return redirect_to('decks.set_commander_image', deck_id=deck_id_for_name(deckname, stats=True))


@bp.route('/version-history/<deckname>', methods=['GET'], strict_slashes=False)
@login_required
def version_history_by_name(deckname):
    return redirect_to('decks.version_history', deck_id=deck_id_for_name(deckname))


@bp.route('/show/<deckname>', methods=['GET'], strict_slashes=False)
@login_required
def deck_show_by_name(deckname):
    return redirect_to('decks.deck_show', deck_id=deck_id_for_name(deckname, stats=True))


@bp.route('/<int:deck_id>/edit', methods=['GET', 'POST'])
@login_required
def deck_edit(deck_id):
    deck = db.get_or_404(Deck, deck_id)
    user = db.session.execute(sa.select(User).where(User.username == current_user.username)).scalar_one()
    if user.player_id is None or deck.player_id != user.player_id:
        flash(_('You are not allowed to edit this deck.'))
        return redirect(url_for('main.index'))

    form = DeckEditForm()
    form.deck = deck   # names are unique per owner (spec S5a)

    deckname = deck.name + " (" + deck.commander + ")"

    # Where to go after a successful edit/version action. When the edit modal
    # on the deck overview submits, it sends next=overview so the user returns
    # to the overview instead of the My Decks list. Defaults to My Decks (the
    # standalone edit page's original behavior).
    def _after_edit_redirect():
        if (request.form.get('next') or '').strip() == 'overview':
            return redirect(url_for('decks.deck_overview', deck_id=deck.id))
        return redirect(url_for('main.user', identifier=current_user.player_id))

    # Handle version updates without full form validation
    if request.method == 'POST':
        if form.archive_button.data:
            from app.services.deck_link_service import set_archived
            # The page asks whether the statistics deck is archived too (decoupling plan 12.8).
            set_archived(deck, True, with_stats=bool(form.archive_stats.data))
            write_audit_log('deck_archive', 'Deck', deck.id, f'Archived deck: {deck.name}')
            db.session.commit()
            flash(_('Deck "%(name)s" was archived.', name=deck.name))
            # Archive always returns to My Decks — the deck has left the active
            # list, so the overview would 404/no longer be the right place.
            return redirect(url_for('main.user', identifier=current_user.player_id))

        kind = None
        if form.version_changed.data:
            kind = 'change'
        elif form.version_patched.data:
            kind = 'patch'
        elif form.version_reworked.data:
            kind = 'rework'
        if kind is not None:
            from app.services import deck_link_service
            comment = form.version_comment.data.strip() if form.version_comment.data else None
            # The new version is the played one, unless the owner ticked "don't play the new version yet".
            keep = bool(form.keep_played_version.data)
            new_version, played_before = deck_link_service.new_version(deck, kind, comment, keep_played=keep)
            keep = keep and played_before is not None
            write_audit_log('deck_version', 'Deck', deck.id, f'Version {kind}: {deck.name} → {new_version}')
            db.session.commit()
            flash(_('Deck version updated to %(version)s.', version=new_version))
            if keep:
                flash(_('You keep playing version %(version)s. Mark another one on the History tab.',
                        version=played_before))
            return _after_edit_redirect()

    if not form.validate_on_submit():
        logger.debug("Form validation errors: %s", form.errors)

    if form.validate_on_submit():
            # Only fields the form actually sent are applied: a missing field gets
            # the form default and must not reset a private deck or its status.
            def _sent(field):
                return getattr(form, field).data if field in request.form else None
            try:
                update_details(deck, user, name=form.name.data, status=_sent('status'),
                               format=_sent('format'), notes=_sent('notes'),
                               visibility=_sent('visibility'))
                if 'budget_eur' in request.form:
                    set_budget(deck, user, form.budget_eur.data)
                if 'primer' in request.form:
                    from app.services.primer_service import PrimerError, clean_primer
                    try:
                        deck.primer = clean_primer(form.primer.data)
                    except PrimerError as error:
                        raise DeckEditError(str(error))
            except DeckEditError as error:
                db.session.rollback()
                flash(str(error))
                return redirect(url_for('decks.deck_edit', deck_id=deck_id))
            if (form.decklist.data != ""):
                try:
                    update_decklist(deck, form.decklist.data)
                except Exception:
                    flash(_('Cards for this deck could not be loaded correctly.'))
            write_audit_log('deck_edit', 'Deck', deck.id, f'Edited deck: {deck.name}')
            db.session.commit()
            return _after_edit_redirect()

    form.name.default = deck.name
    form.decklist.default = deck.decklist
    form.current_name.default = deck.name
    form.visibility.default = deck.visibility
    form.status.default = deck.status
    form.format.choices = [(f, f) for f in models.offered_formats(deck.format)]   # a deck keeps its own format
    form.format.default = deck.format
    form.notes.default = deck.notes or ''
    form.budget_eur.default = f'{deck.budget_eur:.2f}' if deck.budget_eur is not None else ''
    form.primer.default = deck.primer or ''
    form.process()

    from app.services.deck_link_service import stats_deck_of, stats_link_candidates, stats_name_clash
    from app.services.deck_version_service import current_label, played_label
    stats = stats_deck_of(deck)
    return render_template('decks/edit.html', form=form, deckname=deckname, current_version=current_label(deck),
                           played_version=played_label(deck), deck=deck, stats_deck=stats,
                           stats_games=game_count(deck.id) if stats is not None else 0,
                           stats_candidates=stats_link_candidates(deck),
                           stats_name_clash=None if stats is not None else stats_name_clash(deck))


# --- Create, clone, detach and delete (spec S6a). Every route is login-protected and
# the service checks that the user owns the deck. CSRF: the forms carry the token. ---

@bp.route('/new', methods=['GET', 'POST'], strict_slashes=False)
@login_required
def deck_new():
    form = DeckCreateForm()
    # "New deck" inside a folder of My Decks (?folder_id=): the deck goes into that folder. A folder that is not
    # the user's own, or is gone, puts the deck at the top level as before.
    from app.services.deck_organize_service import NotFound, OrganizeError, owned_folder
    try:
        folder = owned_folder(current_user.player_id, request.args.get('folder_id', type=int))
    except (NotFound, OrganizeError):
        folder = None
    if form.validate_on_submit():
        try:
            deck = create_deck(
                current_user, name=form.name.data, commander=form.commander.data,
                partner=form.partner.data, format=form.format.data, visibility=form.visibility.data,
                stats_deck=bool(form.stats_deck.data))
            if folder is not None:
                deck.folder_id = folder.id
        except DeckEditError as error:
            db.session.rollback()
            flash(str(error))
        else:
            write_audit_log('deck_create', 'Deck', deck.id, f'Created deck: {deck.name} ({deck.commander})')
            db.session.commit()
            flash(_('Deck "%(name)s" was created.', name=deck.name))
            return _fill_new_deck(deck, form)
    return render_template('decks/new.html', form=form, folder=folder)


@bp.route('/new/suggest', methods=['GET'], strict_slashes=False)
@login_required
@limiter.limit('240/minute')
def deck_new_suggest():
    """Card names for the commander and partner boxes of the new-deck page: ``?q=`` -> ``{names: [...]}``."""
    from app.services.card_name_index import suggest
    return jsonify({'ok': True, 'names': suggest(request.args.get('q', ''), 10)})


@bp.route('/new/identity', methods=['GET'], strict_slashes=False)
@login_required
@limiter.limit('240/minute')
def deck_new_identity():
    """The colour identity of the deck so far: the sum of the commander's and the partner's.

    ``?commander=&partner=`` -> ``{name, letters, imgs, unknown: [which of the two are not cards]}``."""
    from app.services.deck_edit_service import identity_of
    commander = request.args.get('commander', '')[:200]
    partner = request.args.get('partner', '')[:200]
    found = identity_of(commander, partner)
    asked = [key for key, value in (('commander', commander), ('partner', partner)) if value.strip()]
    unknown = [key for key, ok in zip(asked, found['known']) if not ok]
    return jsonify({'ok': True, 'name': found['name'], 'letters': found['letters'], 'imgs': found['imgs'],
                    'unknown': unknown})


def _fill_new_deck(deck, form):
    """Cards for a new deck (spec S8): from a link (linked or copied once) or a pasted list."""
    from app.third_party_data.deckbuilder import get_id_from_url
    link = (form.link.data or '').strip()
    if link:
        if get_id_from_url(link) is None:
            flash(_('This link is not an Archidekt, Moxfield or ManaBox deck. The deck was created empty.'))
            return redirect(url_for('decks.deck_edit', deck_id=deck.id))
        try:
            update_decklist(deck, link)          # links the deck and loads its cards (commits)
            db.session.commit()
        except Exception:
            db.session.rollback()
            flash(_('Cards for this deck could not be loaded correctly.'))
            return redirect(url_for('decks.deck_edit', deck_id=deck.id))
        if form.link_mode.data == 'copy':
            detach_deck(deck, current_user)      # a local copy: the cards stay, the link goes
            write_audit_log('deck_detach', 'Deck', deck.id, f'Copied from link, then detached: {deck.name}')
            db.session.commit()
        return redirect(url_for('decks.deck_overview', deck_id=deck.id))
    text = form.decklist.data or ''
    if text.strip():
        from app.services.decklist_import_service import build_preview
        try:
            preview = build_preview(deck, current_user, text, 'add')
        except DeckEditError as error:
            flash(str(error))
            return redirect(url_for('decks.deck_cards_edit', deck_id=deck.id))
        return render_template('decks/import_preview.html', deck=deck, preview=preview, text=text, mode='add')
    return redirect(url_for('decks.deck_overview', deck_id=deck.id))


def _own_deck_action(deck_id, action, audit_action, message):
    """Run ``action(deck, user)`` for a deck the user owns, audit it, commit, flash ``message``."""
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    try:
        result = action(deck, current_user)
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
        return deck, None
    write_audit_log(audit_action, 'Deck', deck.id, f'{audit_action}: {deck.name}')
    db.session.commit()
    flash(message(result))
    return deck, result


# --- Missing cards and the acquire list (spec S10c). Owner only, also for site-wide decks. ---

def _own_deck_for_collection(deck_id):
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user) or current_user.player_id is None:
        abort(403)
    return deck


@bp.route('/<int:deck_id>/missing', methods=['GET'], strict_slashes=False)
@login_required
def deck_missing(deck_id):
    """The lines of the deck the collection does not cover, with price and total."""
    from app.services import deck_availability_service as svc
    deck = _own_deck_for_collection(deck_id)
    result = svc.missing_cards(current_user.player_id, deck)
    on_list = {(i['card_id'], i['finish'], i['language']) for i in svc.list_items(current_user.player_id, deck.id)}
    return render_template('decks/missing.html', deck=deck, result=result, on_list=on_list)


@bp.route('/<int:deck_id>/missing/add', methods=['POST'], strict_slashes=False)
@login_required
def deck_missing_add(deck_id):
    """Put every missing line on the deck's acquire list."""
    from flask import current_app
    from app.services import deck_availability_service as svc
    if not current_app.config.get('ENABLE_ACQUIRE'):             # the acquire lists are parked (config.py)
        abort(404)
    deck = _own_deck_for_collection(deck_id)
    try:
        result = svc.add_missing(current_user.player_id, deck)
        write_audit_log('acquire_add_missing', 'Deck', deck.id, f'Added missing cards of {deck.name} to the list')
        db.session.commit()
    except svc.AcquireError as error:
        db.session.rollback()
        flash(str(error))
        return redirect(url_for('decks.deck_missing', deck_id=deck.id))
    flash(_('%(items)s items are on the acquire list of "%(name)s".', items=result['items'], name=deck.name))
    return redirect(url_for('collection.acquire_list', deck_id=deck.id))


@bp.route('/<int:deck_id>/missing/export', methods=['GET'], strict_slashes=False)
@login_required
def deck_missing_export(deck_id):
    """The missing cards as a Cardmarket wants list or CSV."""
    from flask import Response
    from app.services import deck_availability_service as svc
    deck = _own_deck_for_collection(deck_id)
    rows = [{**r, 'count': r['missing']} for r in svc.missing_cards(current_user.player_id, deck)['missing']]
    if request.args.get('format') == 'csv':
        return Response(svc.csv_text(rows), mimetype='text/csv',
                        headers={'Content-Disposition': 'attachment; filename="missing-cards.csv"'})
    return Response(svc.wants_list(rows), mimetype='text/plain',
                    headers={'Content-Disposition': 'attachment; filename="missing-cards.txt"'})


@bp.route('/<int:deck_id>/clone', methods=['POST'], strict_slashes=False)
@login_required
def deck_clone(deck_id):
    # The page asks whether the copy gets a statistics deck too (decoupling plan 12.8).
    with_stats = request.form.get('stats_deck') == 'y'
    deck, copy = _own_deck_action(
        deck_id, lambda d, u: clone_deck(d, u, stats_deck=with_stats), 'deck_clone',
        lambda c: _('Deck copied as "%(name)s".', name=c.name))
    if copy is None:
        return redirect(url_for('decks.deck_edit', deck_id=deck_id))
    return redirect(url_for('decks.deck_edit', deck_id=copy.id))


@bp.route('/<int:deck_id>/detach', methods=['POST'], strict_slashes=False)
@login_required
def deck_detach(deck_id):
    before = db.get_or_404(Deck, deck_id)
    was_linked = bool(before.decklist or before.archidekt_id)
    deck, _result = _own_deck_action(deck_id, detach_deck, 'deck_detach',
                                     lambda _r: _('The deck is no longer linked to its source.'))
    from app.services.deck_link_service import stats_deck_of
    if was_linked and not deck.decklist and not deck.archidekt_id and stats_deck_of(deck) is not None:
        # Decoupling plan 12.5: the statistics deck's link now points to this list on the site.
        flash(_('The link of its statistics deck now points to this list on the site.'))
    return redirect(url_for('decks.deck_edit', deck_id=deck_id))


@bp.route('/<int:deck_id>/delete', methods=['POST'], strict_slashes=False)
@login_required
def deck_delete(deck_id):
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    # The owner confirms by typing the deck's name.
    if (request.form.get('confirm_name') or '').strip() != deck.name:
        flash(_('The name did not match. The deck was not deleted.'))
        return redirect(url_for('decks.deck_edit', deck_id=deck_id))
    name = deck.name
    try:
        # The page asks what happens to the statistics deck: kept, archived, or deleted when it has no games.
        delete_deck(deck, current_user, stats_action=request.form.get('stats_action') or 'keep')
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
        return redirect(url_for('decks.deck_edit', deck_id=deck_id))
    write_audit_log('deck_delete', 'Deck', deck_id, f'Deleted deck: {name}')
    db.session.commit()
    flash(_('Deck "%(name)s" was deleted.', name=name))
    return redirect(url_for('main.user', identifier=current_user.player_id))


# --- The link between a decklist and its statistics deck (decoupling plan 12.8, 12.9). Owner only. ---

@bp.route('/<int:deck_id>/statistics-deck', methods=['POST'], strict_slashes=False)
@login_required
def deck_create_stats_deck(deck_id):
    """QOL: a statistics deck for a decklist that has none, so games can be recorded with it."""
    from app.services.deck_link_service import create_stats_deck, stats_deck_of
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    if stats_deck_of(deck) is not None:
        flash(_('This list already has a statistics deck.'))
        return redirect(url_for('decks.deck_edit', deck_id=deck.id))
    from app.services.deck_link_service import make_name_free, stats_name_clash
    clash = stats_name_clash(deck)
    if clash is not None:
        # An old statistics deck has this name: the owner decides what happens to it (rename it, or rename and
        # archive it). Linking it instead is the other form on the page.
        choice = request.form.get('old_action')
        if choice not in ('rename', 'archive'):
            flash(_('Another statistics deck already has the name "%(name)s". Choose what happens to it.',
                    name=deck.name))
            return redirect(url_for('decks.deck_edit', deck_id=deck.id))
        make_name_free(clash, archive=choice == 'archive')
    stats = create_stats_deck(deck)
    if stats is None:
        db.session.rollback()
        flash(_('Another statistics deck already has the name "%(name)s". Rename the list first.', name=deck.name))
        return redirect(url_for('decks.deck_edit', deck_id=deck.id))
    write_audit_log('deck_stats_create', 'StatsDeck', stats.id, f'Statistics deck for list {deck.name}')
    db.session.commit()
    flash(_('"%(name)s" now has a statistics deck: games can be recorded with it.', name=deck.name))
    return redirect(url_for('decks.deck_edit', deck_id=deck.id))


def _linked_message(old):
    if old is not None:
        flash(_('The statistics deck linked before keeps its games and is now called "%(name)s".', name=old.name))


@bp.route('/<int:deck_id>/statistics-deck/link', methods=['POST'], strict_slashes=False)
@login_required
def deck_link_stats_deck(deck_id):
    """Link the list to another statistics deck of the owner with the same commander (decoupling plan 11.2)."""
    from app.services.deck_link_service import link
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    stats_id = request.form.get('stats_id', type=int)
    stats = db.session.get(StatsDeck, stats_id) if stats_id else None
    if stats is None:
        abort(404)
    try:
        old = link(deck, stats)
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
        return redirect(url_for('decks.deck_edit', deck_id=deck.id))
    write_audit_log('deck_stats_link', 'StatsDeck', stats.id, f'List {deck.name} linked to statistics deck {stats.id}')
    db.session.commit()
    flash(_('"%(name)s" is now linked to this statistics deck: new games are recorded with it.', name=deck.name))
    _linked_message(old)
    return redirect(url_for('decks.deck_edit', deck_id=deck.id))


@bp.route('/<int:deck_id>/statistics-deck/unlink', methods=['POST'], strict_slashes=False)
@login_required
def deck_unlink_stats_deck(deck_id):
    """Remove the link between the list and its statistics deck; both stay, the games too."""
    from app.services.deck_link_service import unlink
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    stats = unlink(deck)
    if stats is not None:
        write_audit_log('deck_stats_unlink', 'StatsDeck', stats.id, f'List {deck.name} unlinked from statistics deck')
        db.session.commit()
        flash(_('The list and the statistics deck "%(name)s" are no longer linked. Both stay.', name=stats.name))
    return redirect(url_for('decks.deck_edit', deck_id=deck.id))


def _own_stats_deck(stats_id):
    deck = db.get_or_404(StatsDeck, stats_id)
    if getattr(current_user, 'player_id', None) is None or deck.player_id != current_user.player_id:
        abort(403)
    return deck


@bp.route('/<int:deck_id>/statistics/settings', methods=['GET', 'POST'], strict_slashes=False)
@login_required
def stats_deck_settings(deck_id):
    """Settings of a statistics deck (12.9): name and picture (a list's statistics deck follows its list), archive
    or reactivate, a new version with the played mark, and "Create a decklist for this deck"."""
    from app.services import deck_link_service as link
    from app.services.deck_version_service import current_label, played_after_new_version, played_label
    deck = _own_stats_deck(deck_id)
    decklist = link.decklist_of(deck)
    if request.method == 'POST':
        action = request.form.get('action') or ''
        try:
            if action == 'rename' and decklist is None:
                from app.services.deck_edit_service import _check_name_free, _clean_name
                name = _clean_name(request.form.get('name'))
                if name != deck.name:
                    _check_name_free(deck.player_id, name, stats_deck_id=deck.id)
                    deck.name = name
                    flash(_('The name is saved.'))
            elif action in ('archive', 'reactivate'):
                deck.active = action == 'reactivate'
                flash(_('The statistics deck is archived.') if action == 'archive'
                      else _('The statistics deck is active again.'))
            elif action in ('change', 'patch', 'rework'):
                comment = (request.form.get('comment') or '').strip() or None
                keep = request.form.get('keep_played_version') == 'y'
                before = played_label(deck)
                new = link.bump_stats_deck(deck, action, comment)
                played_after_new_version(deck, before, keep=keep)
                flash(_('Deck version updated to %(version)s.', version=new))
            elif action == 'link' and decklist is None:
                target = db.session.get(Deck, request.form.get('decklist_id', type=int) or 0)
                if target is None or not can_edit(target, current_user):
                    abort(404)
                _linked_message(link.link(target, deck))
                flash(_('Linked to the decklist "%(name)s".', name=target.name))
            elif action == 'unlink' and decklist is not None:
                link.unlink(decklist)
                flash(_('The list and the statistics deck "%(name)s" are no longer linked. Both stay.',
                        name=deck.name))
            elif action == 'decklist' and decklist is None:
                created = link.create_decklist_for(deck, current_user)
                write_audit_log('deck_create', 'Deck', created.id, f'Decklist for statistics deck {deck.name}')
                db.session.commit()
                flash(_('"%(name)s" now has a decklist.', name=deck.name))
                return redirect(url_for('decks.deck_overview', deck_id=created.id))
            else:
                abort(400)
        except DeckEditError as error:
            db.session.rollback()
            flash(str(error))
            return redirect(url_for('decks.stats_deck_settings', deck_id=deck.id))
        # 'StatsDeck', not 'Deck': a 'Deck' entry also writes a decklist event (deck_events.deck_id references
        # decklists), and a statistics deck's id is no decklist id. It failed with a 500 for decks without a list.
        write_audit_log('stats_deck_' + action, 'StatsDeck', deck.id, f'{action}: {deck.name}')
        db.session.commit()
        return redirect(url_for('decks.stats_deck_settings', deck_id=deck.id))
    return render_template('decks/stats_settings.html', deck=deck, deck_id=deck.id, decklist=decklist,
                           current_version=current_label(deck), played_version=played_label(deck),
                           games=link.game_count_of_stats(deck.id),
                           candidates=link.decklist_link_candidates(deck) if decklist is None else [])

def _cover_card_names(deck):
    """Names of the cards the cover may come from: the commander, the partner and every card line."""
    names = {deck.commander}
    if deck.partner:
        names.add(deck.partner)
    if isinstance(deck, models.Deck):          # a statistics deck without a list has only its commanders
        names.update(n for (n,) in db.session.execute(
            sa.select(models.DeckComponent.name).where(models.DeckComponent.deck_id == deck.id)) if n)
    return names


def _card_images(name):
    """Front-face image of every printing of the card with this name."""
    images = []
    for card in db.session.scalars(sa.select(models.Card).where(models.Card.name == name)):
        front_face = next((f for f in card.faces if f.face_index == 0), None)
        if front_face and front_face.image_uri:
            images.append(front_face.image_uri)
    return images


def _image_target(deck_id):
    """The deck whose cover is changed: the decklist with this id, else the statistics deck with this id (its
    linked decklist when it has one; the statistics deck itself for a deck without a list). 404 when neither."""
    # Both pages that link here (the statistics page and the statistics deck's settings) pass a STATISTICS deck id.
    # A decklist can have the same number (ids were equal when the tables were split), so the statistics deck
    # is looked up first; a decklist id is only used when no statistics deck has it.
    stats = db.session.get(models.StatsDeck, deck_id)
    if stats is None:
        return db.get_or_404(models.Deck, deck_id)
    deck = db.session.get(models.Deck, stats.decklist_id) if stats.decklist_id else None
    return deck or stats


def _stats_page_after_image(deck):
    """Back to the Statistics page of the deck whose cover changed (the cards page for a list without one)."""
    from app.services.deck_link_service import stats_deck_of
    stats = deck if isinstance(deck, models.StatsDeck) else stats_deck_of(deck)
    if stats is None:
        return redirect(url_for('decks.deck_overview', deck_id=deck.id))
    return redirect(url_for('decks.deck_show', deck_id=stats.id))


@bp.route('/<int:deck_id>/image', methods=['GET'], strict_slashes=False)
@login_required
def choose_commander_image(deck_id):
    deck = _image_target(deck_id)
    if not can_edit(deck, current_user):
        abort(403)

    # The cover is the commander's printing by default; ``?card=`` picks another card of the deck.
    card_names = _cover_card_names(deck)
    card = (request.args.get('card') or deck.commander).strip()
    if card not in card_names:
        abort(404)
    return render_template('decks/choose_image.html', deck_id=deck.id, deckname=deck.name,
                           commander=card, images=_card_images(card),
                           card_names=sorted(card_names, key=str.lower), current_card=card)

@bp.route('/<int:deck_id>/image', methods=['POST'])
@login_required
def set_commander_image(deck_id):
    image_uri = request.form.get('image_uri')
    deck = _image_target(deck_id)
    if not can_edit(deck, current_user):
        abort(403)

    # Only an image of a printing of a card in this deck is accepted, never a free URL.
    allowed = {uri for name in _cover_card_names(deck) for uri in _card_images(name)}
    if not image_uri or image_uri not in allowed:
        flash(_("Could not update the image."), "error")
        return _stats_page_after_image(deck)
    before_image = deck.image_uri
    deck.image_uri = image_uri          # a decklist's picture reaches its statistics deck (deck_link_service)
    if isinstance(deck, models.Deck):
        record_event(deck.id, 'cover_image', {'image_uri': image_uri, 'before_image_uri': before_image})
    write_audit_log('deck_cover_image', 'Deck' if isinstance(deck, models.Deck) else 'StatsDeck', deck.id,
                    f'Changed the cover image of {deck.name}')
    db.session.commit()

    flash(_("Commander image updated."), "success")
    return _stats_page_after_image(deck)

@bp.route('/<int:deck_id>/versions', methods=['GET'], strict_slashes=False)
@login_required
def version_history(deck_id):
    """The History tab (design pass): versions, and for the owner the snapshots and the recent changes."""
    deck = db.get_or_404(models.Deck, deck_id)
    _require_card_access(deck)
    return _history_page(deck)


def _history_page(deck):
    """Render the History tab. Everyone who may see the cards sees the versions; the owner also sees the snapshots
    and the recent changes with Undo and Redo; an admin sees the recent changes without the buttons."""
    from app.auth import is_admin
    from app.services.deck_version_service import current_label, list_versions, played_label, played_mark
    owner = can_edit(deck, current_user)
    history = db.session.scalars(
        sa.select(models.DeckVersionHistory)
        .where(models.DeckVersionHistory.deck_id == deck.id)
        .order_by(models.DeckVersionHistory.timestamp.desc(), models.DeckVersionHistory.id.desc())).all()
    changes = version_changes(history)
    current, played = current_label(deck), played_label(deck)
    rows = []
    for i, entry in enumerate(history):
        label = f'{entry.new_version}.{entry.new_patch}.{entry.new_change}'
        older = history[i + 1] if i + 1 < len(history) else None
        rows.append({'entry': entry, 'label': label,
                     'previous': f'{entry.previous_version}.{entry.previous_patch}.{entry.previous_change}',
                     'older_label': (f'{older.new_version}.{older.new_patch}.{older.new_change}'
                                     if older is not None and changes.get(older.id) is not None else None),
                     'diff': changes.get(entry.id), 'is_current': label == current, 'is_played': label == played})
    versions = list_versions(deck)
    start = next((v for v in versions if v.label == '0.0.0' and v.row is None), None)

    snapshots, counts, change_rows = [], {}, None
    if owner:
        from app.services.deck_snapshot_service import list_snapshots, snapshot_counts
        snapshots = list_snapshots(deck.id)
        counts = snapshot_counts(s.id for s in snapshots)
    if owner or is_admin(current_user):
        from app.services.deck_undo_service import change_list
        change_rows = change_list(deck.id)
    # Games per version of this list (decoupling plan 11.4 rule 4): every game recorded while this list was linked,
    # by the list's version at that time, also games of a statistics deck the list was linked to before.
    from app.services.deck_version_service import results_per_version as _per_version
    list_rows = db.session.scalars(sa.select(models.Participant).where(models.Participant.decklist_id == deck.id)).all()
    list_games = {g.id: g for g in db.session.scalars(sa.select(models.Game).where(
        models.Game.id.in_({p.game_id for p in list_rows})))} if list_rows else {}
    list_results = _per_version(list_rows, list_games, 'decklist_version') if list_rows else []
    user_ids = {e.user_id for e in history if e.user_id} | {r['user_id'] for r in (change_rows or []) if r['user_id']}
    names = {u.id: u.username for u in db.session.scalars(
        sa.select(models.User).where(models.User.id.in_(user_ids)))} if user_ids else {}
    for row in change_rows or []:
        row['user'] = names.get(row['user_id'], '')
    return render_template(
        'decks/version_history.html', deck=deck, deck_id=deck.id, rows=rows, start=start, user_names=names,
        current_version=current, played_version=played, played_marked=played_mark(deck) is not None,
        is_owner=owner, snapshots=snapshots, snapshot_counts=counts, change_rows=change_rows,
        list_results=list_results)


@bp.route('/<int:deck_id>/played-version', methods=['POST'], strict_slashes=False)
@login_required
def deck_played_version(deck_id):
    """Mark a version as currently played, or clear the mark (spec S11b). Owner only."""
    from app.services.deck_version_service import set_played_version
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    label = (request.form.get('version') or '').strip()
    try:
        changed = set_played_version(deck, current_user, label or None)
        if changed:
            write_audit_log('deck_played_version', 'Deck', deck.id,
                            f'Played version of {deck.name}: {label or "current"}')
        db.session.commit()
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
    else:
        if changed:
            flash(_('Version %(version)s is marked as currently played.', version=label) if label
                  else _('The mark is cleared. New games use the current version.'))
    return redirect(url_for('decks.version_history', deck_id=deck.id))


# --- Comments on decks (spec S12b). Any viewer of the card list may comment and reply; the author edits and
# deletes their own, the deck owner and admins delete any. CSRF via the form token. ---

def _comment_action(deck_id, action, success):
    from app.services.deck_comment_service import CommentError, CommentForbidden
    deck = db.get_or_404(Deck, deck_id)
    _require_card_access(deck)
    try:
        action(deck)
        db.session.commit()
    except CommentForbidden:
        db.session.rollback()
        abort(403)
    except CommentError as error:
        db.session.rollback()
        flash(str(error), 'error')
    else:
        if success:
            flash(success, 'success')
    return redirect(url_for('decks.deck_overview', deck_id=deck_id) + '#comments')


def _comment_threads(deck):
    from app.services.deck_comment_service import threads
    return threads(deck, current_user)


def _primer_html(deck):
    from app.services.primer_service import render
    return render(deck.primer)


def _comment_max():
    from app.services.deck_comment_service import MAX_BODY
    return MAX_BODY


@bp.route('/<int:deck_id>/comments', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('10/minute')
def deck_comment_add(deck_id):
    from app.services.deck_comment_service import add_comment
    return _comment_action(deck_id, lambda deck: add_comment(
        deck, current_user, request.form.get('body'), request.form.get('parent_id')), None)


@bp.route('/<int:deck_id>/comments/<int:comment_id>/edit', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('30/minute')
def deck_comment_edit(deck_id, comment_id):
    from app.services.deck_comment_service import edit_comment
    return _comment_action(deck_id, lambda deck: edit_comment(
        deck, current_user, comment_id, request.form.get('body')), _('The comment was changed.'))


@bp.route('/<int:deck_id>/comments/<int:comment_id>/delete', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('30/minute')
def deck_comment_delete(deck_id, comment_id):
    from app.services.deck_comment_service import delete_comment
    return _comment_action(deck_id, lambda deck: delete_comment(deck, current_user, comment_id),
                           _('The comment was deleted.'))


@bp.route('/comments', methods=['GET'], strict_slashes=False)
@login_required
def my_deck_comments():
    """The newest comments by others on my decks. Opening the page marks them as read (the badge goes)."""
    from app.services.deck_comment_service import mark_seen, recent_on_own_decks
    rows = recent_on_own_decks(current_user)
    mark_seen(current_user)
    db.session.commit()
    return render_template('decks/comments.html', rows=rows, has_player=current_user.player_id is not None)


@bp.route('/compare', methods=['GET'], strict_slashes=False)
@login_required
def deck_compare():
    """Compare two card lists: two versions of a deck, a version with the deck now, or two decks (S11b)."""
    from app.services import deck_version_service as svc
    args = request.args
    sides, deck_ids, labels = {}, {}, {}
    for key in ('a', 'b'):
        deck_ids[key] = args.get(f'{key}_deck', type=int)
        labels[key] = (args.get(f'{key}_version') or '').strip()
    error, result = None, None
    if deck_ids['a'] and deck_ids['b']:
        try:
            for key in ('a', 'b'):
                sides[key] = svc.resolve_side(deck_ids[key], labels[key], current_user)
        except svc.CompareForbidden:
            abort(403)
        except svc.CompareError as exc:
            error = str(exc)
        else:
            result = svc.compare_lists(sides['a'].lines, sides['b'].lines)
    columns = svc.compare_view(sides['a'].lines, sides['b'].lines, result) if result else None
    # Versions (and, for the owner, snapshots) of each chosen deck, for the second step of the choosers.
    version_options, snapshot_options = {}, {}
    for key in ('a', 'b'):
        deck = db.session.get(Deck, deck_ids[key]) if deck_ids[key] else None
        if deck is not None and can_view_cards(deck, current_user):
            version_options[key] = [v for v in svc.list_versions(deck) if v.has_cards]
            snapshot_options[key] = svc.snapshot_options(deck, current_user)
    # The deck to go back to (side B, else side A), and the two links "Differences" / "Everything".
    back_deck = deck_ids['b'] or deck_ids['a']
    kept = {k: v for k, v in request.args.to_dict().items() if k != 'all' and v}
    return render_template(
        'decks/compare.html', decks=svc.chooser_decks(current_user), deck_ids=deck_ids, labels=labels,
        version_options=version_options, snapshot_options=snapshot_options, sides=sides, result=result,
        columns=columns, error=error, show_all=request.args.get('all') == '1', back_deck=back_deck,
        diff_url=url_for('decks.deck_compare', **kept), all_url=url_for('decks.deck_compare', **kept, all=1))

@bp.route('/<int:deck_id>', methods=['GET'], strict_slashes=False)
@login_required
def deck_show(deck_id):
    deck = db.get_or_404(models.StatsDeck, deck_id)
    deckname = deck.name
    user = db.session.execute(sa.select(models.User).where(models.User.username == current_user.username)).scalar_one()
    is_owner = (deck.player_id == user.player_id)
    cards_visible = can_view_cards(deck, current_user)

    # Shared/community "precon" decks (owner == DECK_OWNER_OVERRIDE_PLAYER_ID) are
    # played by many different people, so their stats count EVERY game the deck
    # appears in, regardless of pilot. A normal deck still counts only the games
    # its owner piloted. The pilot of each game is surfaced separately (see
    # build_game_history / compute_deck_performance) via the deck_id match.
    is_shared_deck = (deck.player_id == DECK_OWNER_OVERRIDE_PLAYER_ID)
    participant_filter = [models.Participant.deck_id == deck.id]
    if not is_shared_deck:
        participant_filter.append(models.Participant.player_id == deck.player_id)

    participants = db.session.scalars(
        sa.select(models.Participant)
        .where(*participant_filter)
        .order_by(models.Participant.game_id.desc())
    ).all()

    game_ids = [p.game_id for p in participants]
    games = {}
    participants_by_game = defaultdict(list)
    players, decks = {}, {}

    if game_ids:
        games = {g.id: g for g in db.session.scalars(
            sa.select(models.Game).where(models.Game.id.in_(game_ids))
        ).all()}
        all_participants = db.session.scalars(
            sa.select(models.Participant).where(models.Participant.game_id.in_(game_ids))
        ).all()

        player_ids = {p.player_id for p in all_participants}
        deck_ids = {p.deck_id for p in all_participants}

        players = {p.id: p for p in db.session.scalars(
            sa.select(models.Player).where(models.Player.id.in_(player_ids))
        ).all()}
        decks = {d.id: d for d in db.session.scalars(
            sa.select(models.StatsDeck).where(models.StatsDeck.id.in_(deck_ids))
        ).all()}

        for p in all_participants:
            participants_by_game[p.game_id].append(p)

    try:
        row = build_game_history(deck, participants, games, participants_by_game, players, decks)
    except Exception:
        logger.exception("Failed to build game history for deck %s", deckname)
        db.session.rollback()
        row = []
        flash(_("An error occurred while loading the game history."))

    # === Deck performance stats via stats_service ===
    try:
        deck_performance = compute_deck_performance(deck, participants, games, participants_by_game)
    except Exception:
        logger.exception("Failed to compute deck performance for deck %s", deckname)
        db.session.rollback()
        deck_performance = {
            'games': 0, 'wins': 0, 'winrate': "\u2013",
            'last_played': None, 'avg_turns': "\u2013",
            'median_turns': "\u2013", 'min_turns': "\u2013",
            'max_turns': "\u2013", 'avg_participants': "\u2013",
            'by_size': {},
        }

    deck_stats = {
        "games": deck_performance['games'],
        "wins": deck_performance['wins'],
        "winrate": deck_performance['winrate'],
        "last_played": deck_performance['last_played'],
        "avg_turns": deck_performance['avg_turns'],
        "median_turns": deck_performance['median_turns'],
        "min_turns": deck_performance['min_turns'],
        "max_turns": deck_performance['max_turns'],
        "avg_participants": deck_performance['avg_participants'],
    }

    deck_stats_by_size = {}
    for size in (3, 4, 5):
        size_data = deck_performance['by_size'].get(str(size), {})
        deck_stats_by_size[size] = {
            "games": size_data.get('games', 0),
            "wins": size_data.get('wins', 0),
            "winrate": size_data.get('winrate', "\u2013"),
            "avg_turns": size_data.get('avg_turns', "\u2013"),
            "median_turns": size_data.get('median_turns', "\u2013"),
        }

    # Load achievements for this deck (non-functional checkboxes for now)
    achievements = db.session.scalars(
        sa.select(models.Achievement).where(models.Achievement.deck_id == deck.id)
    ).all()

    # Removal averages over the games where removal was tracked. `participants`
    # already holds every pilot's row for a shared (precon) deck.
    removal_stats = compute_deck_removal_stats(participants)

    # === Participant field averages (strictly for Player 1 and User ID 1) ===
    show_private_avgs = (deck.player_id == 1 and getattr(current_user, "id", None) == 1)
    participant_avgs = {}
    if show_private_avgs and participants:
        participant_avgs = compute_participant_averages(deck, participants, games)

    # === Private comments (Player 1 owner and User ID 1) ===
    show_private_comments = (deck.player_id == 1 and getattr(current_user, "id", None) == 1)
    private_comments = []
    if show_private_comments and participants:
        last_rework_date = getattr(deck, "last_patch")
        for p in participants:
            text = getattr(p, "comments", None)
            if not text:
                continue
            game_obj = games.get(p.game_id)
            if not game_obj:
                continue
            if game_obj.date < last_rework_date:
                continue
            private_comments.append({
                "game_id": p.game_id,
                "date": game_obj.date.isoformat() if getattr(game_obj, "date", None) else "",
                "date_display": format_date(game_obj.date) if getattr(game_obj, "date", None) else "",
                "text": text
            })
        # Sort newest first
        private_comments.sort(key=lambda x: x["date"], reverse=True)

    # For a shared "precon" deck, summarise who piloted it (name -> game count),
    # most-played first, so the overview shows the pilots at a glance.
    pilot_summary = []
    if is_shared_deck and participants:
        pilot_counts = defaultdict(int)
        for p in participants:
            pilot_counts[p.player_id] += 1
        pilot_players = {
            pl.id: pl.name for pl in db.session.scalars(
                sa.select(models.Player).where(models.Player.id.in_(pilot_counts.keys()))
            ).all()
        }
        pilot_summary = sorted(
            ({"name": pilot_players.get(pid, "Unknown"), "games": cnt}
             for pid, cnt in pilot_counts.items()),
            key=lambda x: (-x["games"], x["name"]),
        )

    # All deck tags, alphabetical (shown in full under "Last played"): the statistics deck's copy (plan 11.3).
    deck_tags = db.session.scalars(
        sa.select(models.StatsDeckTag.tag)
        .where(models.StatsDeckTag.deck_id == deck.id)
        .order_by(models.StatsDeckTag.tag)
    ).all()

    return render_template(
        'decks/show.html',
        deck_id=deck.id,
        decklist_id=deck.decklist_id,
        deckname=deck.name,
        deck_tags=list(deck_tags) if cards_visible else [],
        cards_visible=cards_visible,
        private_badge=(visibility_of(deck) == models.VISIBILITY_PRIVATE and cards_visible and not is_owner),
        deck_version=f"{deck.version}.{deck.patch}.{deck.change}",
        played_version=deck.played_version,
        version_results=results_per_version(participants, games) if participants else [],
        owner_name=deck.player_rel.name if deck.player_rel else "",
        color_identity=deck.color_identity,
        updated_on=format_date(deck.last_change) if deck.last_change else None,
        decklist_url=(deck.decklist or deck.decksite) if cards_visible else None,
        # Rating is only shown once the deck has >= 5 counted games (else unrated).
        elo=rated_elo(deck),
        elo_rd=(round(deck.elo_rd) if deck.elo_rd is not None else None),
        commander=deck.image_uri or "/static/img/default_commander.png",
        games=row,
        deck_stats=deck_stats,
        deck_stats_by_size=deck_stats_by_size,
        is_owner=is_owner,
        is_shared_deck=is_shared_deck,
        pilot_summary=pilot_summary,
        removal_stats=removal_stats,
        achievements=achievements,
        show_private_avgs=show_private_avgs,
        participant_avgs=participant_avgs,
        show_private_comments=show_private_comments,
        private_comments=private_comments,
        last_rework_date=deck.last_rework.isoformat() if deck.last_rework else None,
        last_patch_date=deck.last_patch.isoformat() if deck.last_patch else None
    )


@bp.route('/achievements/<int:achievement_id>/set', methods=['POST'])
@login_required
def set_achievement_progress(achievement_id):
    from flask import request, jsonify

    ach = db.get_or_404(models.Achievement, achievement_id)

    # Read desired value from JSON
    payload = request.get_json(silent=True) or {}
    try:
        desired = int(payload.get('achieved', 0))
    except (TypeError, ValueError):
        desired = ach.achieved or 0

    # Clamp to [0, anzahl]
    max_allowed = ach.amount or 0
    desired = max(0, min(desired, max_allowed))

    # Only write if changed
    if (ach.achieved or 0) != desired:
        ach.achieved = desired
        db.session.commit()

    return jsonify({
        "ok": True,
        "achievement_id": ach.id,
        "achieved": ach.achieved or 0,
        "max": max_allowed
    })

@bp.route('/achievements/<int:achievement_id>/delete', methods=['POST'])
@login_required
def delete_achievement(achievement_id):
    from flask import jsonify

    ach = db.get_or_404(models.Achievement, achievement_id)

    # Only the deck owner may delete an achievement
    deck = db.get_or_404(models.StatsDeck, ach.deck_id)
    user = db.session.execute(sa.select(models.User).where(models.User.username == current_user.username)).scalar_one()
    if deck.player_id != user.player_id:
        return jsonify({"ok": False, "message": _("Not allowed.")}), 403

    db.session.delete(ach)
    db.session.commit()

    return jsonify({"ok": True, "deleted_id": achievement_id})


@bp.route('/achievements/add', methods=['POST'])
@login_required
def add_achievement():
    from flask import request, jsonify

    # Accept both JSON and form submissions to improve robustness
    data = (request.get_json(silent=True) or {}) if request.is_json else (request.form or {})
    raw_deck_id = data.get('deck_id')
    deckname = (data.get('deckname') or '').strip()  # fallback for pages opened before S3
    titel = (data.get('titel') or '').strip()
    beschreibung = (data.get('beschreibung') or '').strip()
    anzahl = data.get('anzahl')

    if (raw_deck_id in (None, '') and not deckname) or not titel:
        return jsonify({"ok": False, "message": _("Deck and title are required.")}), 400

    try:
        anzahl = int(anzahl)
    except (TypeError, ValueError):
        anzahl = 1
    if anzahl < 1:
        anzahl = 1

    if raw_deck_id not in (None, ''):
        try:
            deck_id = int(raw_deck_id)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "message": _("Deck not found.")}), 404
    else:
        deck_id = deck_id_for_name(deckname, stats=True)
    deck = db.session.get(models.StatsDeck, deck_id)
    if deck is None:
        return jsonify({"ok": False, "message": _("Deck not found.")}), 404
    if deck.player_id != getattr(current_user, 'player_id', None):
        return jsonify({"ok": False, "message": _("Not allowed.")}), 403

    ach = models.Achievement(
        title=titel,
        description=beschreibung,
        amount=anzahl,
        achieved=0,
        deck_id=deck.id
    )
    db.session.add(ach)
    db.session.commit()

    return jsonify({
        "ok": True,
        "achievement": {
            "id": ach.id,
            "title": ach.title,
            "description": ach.description,
            "amount": ach.amount,
            "achieved": ach.achieved
        }
    }), 201


@bp.route('/archive/<player_name>', methods=['GET'])
@login_required
def deck_archive(player_name):
    player = db.first_or_404(sa.select(Player).where(Player.name == player_name))
    is_owner = (current_user.player_id == player.id)
    # Maintainers (and admins, who outrank them) may moderate any player's
    # archive — e.g. dearchive a deck that isn't theirs.
    can_moderate = is_maintainer(current_user)
    return render_template(
        'decks/archive.html',
        spieler=player,
        player_name=player_name,
        is_owner=is_owner,
        is_admin=can_moderate
    )


@bp.route('/dearchive/<int:deck_id>', methods=['POST'])
@login_required
def dearchive(deck_id):
    """Reactivate a statistics deck (My Deck Stats, the archive list). Its linked decklist comes back too (3a)."""
    from app.services.deck_link_service import decklist_of
    deck = db.get_or_404(StatsDeck, deck_id)
    player_name = request.form.get('player_name')
    # The deck owner may always dearchive their own deck; maintainers+ may
    # dearchive anyone's.
    if deck.player_id != current_user.player_id and not is_maintainer(current_user):
        abort(403)
    deck.active = True
    decklist = decklist_of(deck)
    if decklist is not None:
        dearchive_deck(decklist)
    db.session.commit()
    # Reactivating from My Deck Stats returns there (archived view), so the
    # user sees the remaining archived decks. Fixed whitelist value — never a
    # caller-supplied URL (no open redirect).
    if request.form.get('return_to') == 'mydeckstats':
        flash(_('"%(name)s" is active again.', name=deck.name))
        return redirect(url_for('main.user', identifier=deck.player_id, view='archived'))
    return redirect(url_for('decks.deck_archive', player_name=player_name))


@bp.route('/elo', methods=['GET'])
@min_role_required(ROLE_ADMIN)
@login_required
def calculate_elo():
    # Fetch all data needed for the rating recalculation. Games must be
    # processed chronologically so a deck's rating reflects the order it earned
    # its results (the rating is path-dependent).
    decks = db.session.scalars(sa.select(StatsDeck)).all()
    games = db.session.scalars(sa.select(Game).order_by(Game.date, Game.id)).all()

    # Build participants_by_game lookup
    all_participants = db.session.scalars(sa.select(Participant)).all()
    participants_by_game = defaultdict(list)
    for p in all_participants:
        participants_by_game[p.game_id].append(p)

    # Delegate to elo_service (bounded 0-1000 strength rating with confidence).
    results = recalculate_all_elo(decks, games, dict(participants_by_game))

    # Persist the results. decks.elo_rating holds the mean strength estimate;
    # decks.elo_rd holds the confidence/range; decks.elo_games holds the counted
    # games. Decks with fewer than 5 counted games are left unrated (NULL) so
    # they stay off the leaderboard: on the 0-1000 scale 0 is a legal rating, so
    # NULL + the elo_games gate replaces the old `0` sentinel.
    for result in results:
        deck = db.session.get(StatsDeck, result.deck_id)
        deck.elo_games = result.games_played
        if result.games_played >= 5:
            deck.elo_rating = round(result.new_rating)
            deck.elo_rd = round(result.rd)
        else:
            deck.elo_rating = None
            deck.elo_rd = None
        db.session.add(deck)

    db.session.commit()
    return redirect(url_for('main.index'), code=302)


# --- Deck overview (login required; spec S4a) ---
#
# Every page of this site requires a login; nothing is reachable anonymously
# (see .kiro/steering/authentication.md). The page embeds the deck's lines as
# JSON (app/services/deck_view_service.py) and deck_view.js groups, sorts,
# filters and renders them as stacks, a table or a compact list.

def _board_selection(deck):
    """The ``?board=`` tab: ``'counted'`` (default) or the id of one of this deck's boards (else 404)."""
    raw = request.args.get('board', 'counted')
    if raw == 'counted':
        return 'counted'
    if not raw.isdigit() or db.session.scalar(sa.select(models.DeckBoard.id).where(
            models.DeckBoard.id == int(raw), models.DeckBoard.deck_id == deck.id)) is None:
        abort(404)
    return int(raw)


def _board_tabs(deck, selected):
    """Tabs for the overview: Counted, then every visible board (the selected one always shows)."""
    from app.services.deck_board_service import board_line_counts, deck_boards as list_boards
    boards = list_boards(deck.id)
    counts = board_line_counts(deck.id)
    counted = sum(counts.get(b.id, 0) for b in boards if b.counts_deck)
    tabs = [{'key': 'counted', 'name': _('Deck'), 'count': counted}]
    # The main, commander and companion boards are part of "Deck" (the companion shows on the right of the
    # stacks); sideboard, maybeboard and custom boards are lists above the stacks (see _strip_boards). A board
    # opened by its address (?board=) still gets a tab.
    from app.services.deck_board_service import board_label
    tabs += [{'key': b.id, 'name': board_label(b), 'count': counts.get(b.id, 0)}
             for b in boards if b.id == selected]
    return tabs


_STRIP_KINDS = ('side', 'maybe', 'custom')


def _strip_boards(deck):
    """Sideboard, maybeboard and the custom boards: shown as side-scrolling lists above the stacks."""
    from app.services.deck_board_service import board_line_counts, deck_boards as list_boards
    counts = board_line_counts(deck.id)
    return [{'id': b.id, 'name': b.name, 'kind': b.kind, 'count': counts.get(b.id, 0)}
            for b in list_boards(deck.id) if b.kind in _STRIP_KINDS]


def _strip_payload(deck, viewer_player_id, strip_boards):
    """The strip lists with their cards; for the owner, custom boards also carry their rename and delete addresses."""
    from app.services.deck_view_service import build_deck_entries
    owner = can_edit(deck, current_user)
    strips = []
    for sb in strip_boards:
        item = {**sb, 'entries': build_deck_entries(deck, viewer_player_id, board=sb['id'])}
        if owner and sb['kind'] == models.BOARD_CUSTOM:
            item['rename_url'] = url_for('decks.deck_board_rename', deck_id=deck.id, board_id=sb['id'])
            item['delete_url'] = url_for('decks.deck_board_delete', deck_id=deck.id, board_id=sb['id'])
        strips.append(item)
    return strips


def _require_card_access(deck):
    """403 unless the viewer may see the deck's card list (privacy rule, spec S6a)."""
    if not can_view_cards(deck, current_user):
        abort(403)


def _viewer_player_id():
    return getattr(current_user, 'player_id', None) if current_user.is_authenticated else None


def _apply_rules(deck, entries):
    """Check the deck against its format and put each line's findings on the entry (spec S9).

    A warning only, never a block. Returns the rules result for the page.
    """
    from app.services.format_rules_service import check_deck
    rules = check_deck(deck)
    for entry in entries:
        entry['rule_notes'] = rules['by_line'].get(entry['component_id'], [])
    return rules


@bp.route('/overview/<int:deck_id>', methods=['GET'], strict_slashes=False)
@login_required
def deck_overview(deck_id):
    """Overview of a deck's cards (stacks, table or list)."""
    from app.services.deck_view_service import (
        build_deck_entries, deck_price_total, price_summary, type_order)
    from app.services.view_settings import load_settings

    deck = db.get_or_404(models.Deck, deck_id)
    _require_card_access(deck)
    viewer_player_id = _viewer_player_id()
    is_owner = viewer_player_id is not None and viewer_player_id == deck.player_id

    undo_label = redo_label = None
    if is_owner:
        from app.services.deck_undo_service import describe_event, undo_targets
        targets = undo_targets(deck.id)
        undo_label = describe_event(targets['undo']) if targets['undo'] else None
        redo_label = describe_event(targets['redo']) if targets['redo'] else None
    board = _board_selection(deck)
    entries = build_deck_entries(deck, viewer_player_id, board=board)
    rules = _apply_rules(deck, entries)
    settings, settings_source = load_settings(current_user.id, deck.id)
    board_tabs = _board_tabs(deck, board)

    # Sideboard and maybeboard travel with the page so they can be opened above the stacks at any time.
    strip_boards = _strip_boards(deck)
    strips = _strip_payload(deck, viewer_player_id, strip_boards)

    # Tokens and emblems the deck makes, each once (Requirement 9).
    from app.services.token_service import get_tokens_for_cards
    made = get_tokens_for_cards((e['card_id'] for e in entries), include_emblems=True)
    tokens = [t for t in made if not t['is_emblem']]
    emblems = [t for t in made if t['is_emblem']]

    # Owner-only extras: collection editor options and the edit-deck modal.
    finish_options = []
    language_options = []
    edit_form = None
    if is_owner:
        from app.services.collection_service import get_collection_finish_language_options
        opts = get_collection_finish_language_options(viewer_player_id)
        finish_options = opts['finishes']
        language_options = opts['languages']
        edit_form = DeckEditForm()
        edit_form.name.default = deck.name
        edit_form.decklist.default = deck.decklist
        edit_form.current_name.default = deck.name
        edit_form.visibility.default = deck.visibility
        edit_form.process()

    payload = {
        'deck_id': deck.id,
        'is_owner': is_owner,
        'has_viewer': viewer_player_id is not None,
        'type_order': type_order(),
        'entries': entries,
        'strips': strips,
        'settings': settings,
        'settings_source': settings_source,
    }

    # Drag and drop of cards: the owner of a deck that is not linked. Stacks can be arranged by every viewer.
    from app.services.deck_card_service import is_linked as _is_linked
    payload['can_drop'] = bool(is_owner and not _is_linked(deck))
    # The owner of a linked deck may try it, and is told why it does not work.
    payload['drop_locked'] = bool(is_owner and _is_linked(deck))
    payload['board_selected'] = board
    if payload['can_drop']:
        from app.services.deck_board_service import deck_boards as _list_boards
        from app.services.deck_board_service import board_label as _board_label
        payload['boards'] = [{'id': b.id, 'name': _board_label(b), 'kind': b.kind, 'counts_deck': bool(b.counts_deck)}
                             for b in _list_boards(deck.id)]

    from app.services.deck_analysis_service import budget_status
    budget = budget_status(deck_price_total(deck.id)['total'], deck.budget_eur)

    missing = None
    if is_owner:                       # the owner only (S10c): what the collection does not cover
        from app.services.deck_availability_service import missing_summary
        missing = missing_summary(viewer_player_id, deck)

    # The card search panel beside the cards (owner only, unless the deck is linked and its cards are locked).
    search = search_boards = search_last_board = None
    from app.services.deck_card_service import is_linked
    cards_locked = is_linked(deck)
    if is_owner and not cards_locked:
        from flask import session
        from app.cards.routes import search_context
        from app.services.deck_board_service import deck_boards as list_boards
        search = search_context(request.args, deck=deck, page_size=SEARCH_PANEL_SIZE)
        search_boards = list_boards(deck.id, include_hidden=False)
        search_last_board = session.get(f'search_board_{deck.id}')

    return render_template(
        'decks/overview.html',
        search=search, search_deck=deck, search_boards=search_boards, search_last_board=search_last_board,
        cards_locked=cards_locked,
        comment_threads=_comment_threads(deck), primer_html=_primer_html(deck), comment_max=_comment_max(),
        deck_id=deck.id,
        missing=missing,
        budget=budget,
        deckname=deck.name,
        commander=deck.commander,
        has_commander_zone=_has_commander_zone(deck),
        payload=payload,
        rules=rules,
        has_cards=bool(entries),
        # The lists above the stacks also show for a deck whose cards are all on other boards, or that has a
        # custom board (a new, still empty board must be visible).
        show_board=bool(entries) or any(sb['count'] or sb['kind'] == models.BOARD_CUSTOM for sb in strip_boards),
        total_cards=sum(e['count'] for e in entries if not e.get('is_companion')),
        strip_boards=strip_boards,
        prices=price_summary(entries),
        undo_label=undo_label, redo_label=redo_label,
        price_boards=deck_price_total(deck.id),
        board_tabs=board_tabs,
        board_selected=board,
        tokens=tokens,
        emblems=emblems,
        tokens_open=settings.get('tokens_open', False),
        is_owner=is_owner,
        has_viewer=viewer_player_id is not None,
        finish_options=finish_options,
        language_options=language_options,
        edit_form=edit_form,
        deck_version=f"{deck.version}.{deck.patch}.{deck.change}",
        deck_has_source=bool(deck.decksite and deck.archidekt_id),
        deck_linked=bool(deck.decklist or deck.archidekt_id),
    )


@bp.route('/<int:deck_id>/entries', methods=['GET'], strict_slashes=False)
@login_required
def deck_entries(deck_id):
    """The overview's card lines as JSON, re-fetched after a status or printing change."""
    from app.services.deck_view_service import build_deck_entries, price_summary

    deck = db.get_or_404(models.Deck, deck_id)
    _require_card_access(deck)
    viewer = _viewer_player_id()
    board = _board_selection(deck)
    entries = build_deck_entries(deck, viewer, board=board)
    rules = _apply_rules(deck, entries)
    # Sideboard and maybeboard lists and the board counts, so a drag and drop can refresh the page in place.
    strips = _strip_payload(deck, viewer, _strip_boards(deck))
    tabs = [{'key': str(t['key']), 'count': t['count']} for t in _board_tabs(deck, board)]
    # The format rules summary of the header, so a change made in place (add, drop) shows up there too.
    rules_html = render_template('decks/_rules.html', rules=rules)
    return jsonify({'ok': True, 'entries': entries, 'prices': price_summary(entries), 'strips': strips,
                    'tabs': tabs, 'rules_html': rules_html})


# --- Drag and drop on the cards page (owner, deck not linked). JSON in, JSON out; CSRF via X-CSRFToken. ---

def _drop_action(deck_id, action, audit_action):
    from app.services.deck_card_service import is_linked
    deck = db.get_or_404(models.Deck, deck_id)
    if not can_edit(deck, current_user):
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403
    if is_linked(deck):
        return jsonify({'ok': False, 'message': _(
            'This deck is linked to its source. Detach it to edit its cards.')}), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({'ok': False, 'message': _('Invalid request.')}), 400
    try:
        result = action(deck, payload)
        write_audit_log(audit_action, 'Deck', deck.id, f'{audit_action}: {deck.name}')
        db.session.commit()
    except DeckEditError as error:
        db.session.rollback()
        return jsonify({'ok': False, 'message': str(error)}), 409
    return jsonify({'ok': True, **result})


def _has_commander_zone(deck) -> bool:
    from app.services.deck_board_service import COMMANDER_FORMATS
    return deck.format in COMMANDER_FORMATS


def _int_or_none(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


@bp.route('/<int:deck_id>/cards/drop', methods=['POST'], strict_slashes=False)
@login_required
def deck_card_drop(deck_id):
    """A card line dropped on a board and/or a category stack: ``{line_id, board_id?, categories?}``."""
    from app.services.deck_drop_service import drop_line

    def action(deck, payload):
        line_id = _int_or_none(payload.get('line_id'))
        if line_id is None:
            raise DeckEditError(_('Card not found in this deck.'))
        categories = payload.get('categories')
        if categories is not None and not (isinstance(categories, list)
                                           and all(isinstance(c, str) for c in categories)):
            raise DeckEditError(_('Invalid request.'))
        changed = drop_line(deck, current_user, line_id, board_id=_int_or_none(payload.get('board_id')),
                            categories=categories)
        return {'changed': changed}

    return _drop_action(deck_id, action, 'deck_card_drop')


@bp.route('/<int:deck_id>/cards/<int:line_id>/categories', methods=['POST'], strict_slashes=False)
@login_required
def deck_card_categories(deck_id, line_id):
    """The categories of one card line from the card popup: ``{categories: [str, ...]}`` (first = main).
    Owner of a deck that is not linked; one undoable change."""
    from app.services.deck_card_service import set_line_categories

    def action(deck, payload):
        categories = payload.get('categories')
        if not (isinstance(categories, list) and all(isinstance(c, str) for c in categories)):
            raise DeckEditError(_('Invalid request.'))
        return {'changed': set_line_categories(deck, current_user, line_id, categories)}

    return _drop_action(deck_id, action, 'deck_card_categories')


@bp.route('/<int:deck_id>/cards/<int:line_id>/set-commander', methods=['POST'], strict_slashes=False)
@login_required
def deck_card_set_commander(deck_id, line_id):
    """"Set as commander" from the card popup: the line goes to the Commander board and becomes the deck's
    commander (the old one moves to the Mainboard). Owner of a deck that is not linked; one undoable change."""
    from app.services.deck_board_service import set_as_commander

    def action(deck, payload):
        changed = set_as_commander(deck, current_user, line_id)
        return {'changed': changed, 'commander': deck.commander}

    return _drop_action(deck_id, action, 'deck_card_set_commander')


@bp.route('/<int:deck_id>/cards/drop-new', methods=['POST'], strict_slashes=False)
@login_required
def deck_card_drop_new(deck_id):
    """A card dropped from the search panel, Scryfall or EDHREC: ``{card_id?, candidates?, board_id?, category?}``."""
    from app.services.deck_drop_service import drop_new_card

    def action(deck, payload):
        candidates = payload.get('candidates')
        candidates = [c for c in candidates if isinstance(c, str)] if isinstance(candidates, list) else []
        card_id = payload.get('card_id') if isinstance(payload.get('card_id'), str) else None
        category = payload.get('category') if isinstance(payload.get('category'), str) else None
        quantity = payload.get('quantity', 1)
        line = drop_new_card(deck, current_user, candidates, board_id=_int_or_none(payload.get('board_id')),
                             category=category, card_id=card_id, quantity=quantity)
        return {'name': line.name, 'line_id': line.id, 'message': _('Added %(name)s.', name=line.name)}

    return _drop_action(deck_id, action, 'deck_card_add')


@bp.route('/<int:deck_id>/cards/<int:line_id>/step', methods=['POST'], strict_slashes=False)
@login_required
def deck_card_step(deck_id, line_id):
    """One copy more or less of a line (the − / + on a card): ``{delta: 1 | -1}``. At zero the line is removed.
    Owner of a deck that is not linked; one change in the history each time."""
    from app.services import deck_card_service as cards

    def action(deck, payload):
        delta = payload.get('delta')
        if delta not in (1, -1):
            raise DeckEditError(_('Invalid request.'))
        line = db.session.get(models.DeckComponent, line_id)
        if line is None or line.deck_id != deck.id:
            raise DeckEditError(_('Card not found in this deck.'))
        count = (line.count or 1) + delta
        if count <= 0:
            name = line.name
            cards.remove_lines(deck, current_user, [line_id])
            return {'count': 0, 'removed': True, 'message': _('Removed %(name)s.', name=name)}
        cards.set_quantity(deck, current_user, line_id, count)
        return {'count': count, 'removed': False}

    return _drop_action(deck_id, action, 'deck_card_step')


# The search panel beside the cards lists the first results; "View all" opens the rest in a popup.
SEARCH_PANEL_SIZE = 15


@bp.route('/<int:deck_id>/cards/search-all', methods=['GET'], strict_slashes=False)
@login_required
@limiter.limit('60/minute')
def deck_card_search_all(deck_id):
    """The full result list of the panel's search as large tiles (an HTML fragment for the popup; owner of a
    deck that is not linked). Takes the same arguments as the panel, plus ``page``."""
    from werkzeug.datastructures import MultiDict
    from app.cards.routes import search_context
    from app.services.deck_board_service import deck_boards as list_boards
    from app.services.deck_card_service import is_linked
    deck = db.get_or_404(models.Deck, deck_id)
    if not can_edit(deck, current_user) or is_linked(deck):
        abort(403)
    args = MultiDict(request.args)
    args['s'] = '1'
    search = search_context(args, deck=deck)
    board = request.args.get('board', type=int)
    boards = list_boards(deck.id, include_hidden=False)
    target = board if any(b.id == board for b in boards) else next((b.id for b in boards if b.kind == 'main'), None)
    return render_template('decks/_search_all.html', search=search, boards=boards, target_board=target,
                           deck_id=deck.id)


@bp.route('/<int:deck_id>/cards/suggest', methods=['GET'], strict_slashes=False)
@login_required
@limiter.limit('240/minute')
def deck_card_suggest(deck_id):
    """Card names for the "add a card" box, forgiving about typos (owner only): ``?q=`` -> ``{names: [...]}``."""
    from app.services.card_name_index import suggest
    deck = db.get_or_404(models.Deck, deck_id)
    if not can_edit(deck, current_user):
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403
    return jsonify({'ok': True, 'names': suggest(request.args.get('q', ''), 10)})


@bp.route('/<int:deck_id>/analysis', methods=['GET'], strict_slashes=False)
@login_required
def deck_analysis(deck_id):
    """Curve, color symbols, mana sources, types, roles, categories and bracket facts (spec S11a). A fragment: the
    "Analysis" popup of the deck header loads it. The legality is part of the header."""
    from app.services.deck_analysis_service import analyse_deck

    deck = db.get_or_404(models.Deck, deck_id)
    _require_card_access(deck)
    return render_template('decks/_analysis.html', deck=deck, analysis=analyse_deck(deck),
                           is_owner=can_edit(deck, current_user))


# --- Saved overview settings (spec S4a, Requirement 7) ---
# Per user: every logged-in viewer of a deck has their own settings for it, so
# viewing never changes the owner's view. CSRF via the X-CSRFToken header.

@bp.route('/<int:deck_id>/view-settings', methods=['GET', 'PUT'], strict_slashes=False)
@login_required
def deck_view_settings(deck_id):
    from app.services.view_settings import load_settings, save_settings, too_large

    db.get_or_404(models.Deck, deck_id)
    if request.method == 'GET':
        settings, source = load_settings(current_user.id, deck_id)
        return jsonify({'ok': True, 'settings': settings, 'source': source})
    raw = request.get_json(silent=True)
    if not isinstance(raw, dict) or too_large(raw):
        return jsonify({'ok': False, 'message': _('Invalid view settings.')}), 400
    return jsonify({'ok': True, 'settings': save_settings(current_user.id, deck_id, raw)})


@bp.route('/view-settings/default', methods=['PUT'], strict_slashes=False)
@login_required
def default_view_settings():
    from app.services.view_settings import save_settings, too_large

    raw = request.get_json(silent=True)
    if not isinstance(raw, dict) or too_large(raw):
        return jsonify({'ok': False, 'message': _('Invalid view settings.')}), 400
    return jsonify({'ok': True, 'settings': save_settings(current_user.id, None, raw)})


# --- Card detail JSON (powers the overview's card popup) ---
# Login required, like the overview it serves: returns a card's image(s), faces with
# readable oracle text, and its rulings (by oracle_id). Rulings are empty until
# the nightly fetch populates card_rulings. This is intentionally a small JSON
# endpoint so a lightweight modal can render it now and a full card page can
# reuse the same data later.
@bp.route('/card/<card_id>', methods=['GET'], strict_slashes=False)
@login_required
def card_detail(card_id):
    from flask import jsonify

    card = db.session.get(models.Card, card_id)
    if card is None:
        return jsonify({'ok': False, 'message': _('Card not found.')}), 404

    faces = [
        {
            'name': face.name,
            'mana_cost': face.mana_cost,
            'type_line': face.type_line,
            'oracle_text': face.oracle_text,
            'image': face.image_uri,
        }
        for face in sorted(card.faces, key=lambda f: f.face_index)
    ]

    # Decks that contain this card (by oracle_id, across printings) with the
    # per-deck collection status — the same list the collection-page popup
    # shows. Scoped to the logged-in viewer's player; empty for anonymous
    # visitors. Replaces the old rulings block.
    decks = []
    viewer_player_id = getattr(current_user, 'player_id', None) if current_user.is_authenticated else None
    if viewer_player_id is not None:
        from app.services.collection_service import get_decks_containing_card
        decks = get_decks_containing_card(viewer_player_id, card.oracle_id)
        for d in decks:
            d['same_printing'] = (d['card_id'] == card_id)

    # Rulings (newest first, date as D.M.YYYY) and oracle tags, both by oracle_id
    # so they cover every printing (spec S4a, Requirement 10.1 and 10.2).
    from app.formatting import format_date
    rulings = []
    tags = []
    if card.oracle_id:
        ruling_rows = db.session.scalars(
            sa.select(models.Ruling)
            .where(models.Ruling.oracle_id == card.oracle_id)
            .order_by(models.Ruling.published_at.desc().nulls_last(), models.Ruling.id)
        ).all()
        rulings = [
            {'date': format_date(r.published_at) if r.published_at else None, 'text': r.comment}
            for r in ruling_rows
        ]
        tags = sorted(
            db.session.scalars(
                sa.select(models.OracleTag.tag).where(models.OracleTag.oracle_id == card.oracle_id)
            ).all(),
            key=str.casefold,
        )

    return jsonify({
        'ok': True,
        'id': card.id,
        'name': card.name,
        'mana_cost': card.mana_cost,
        'type_line': card.type_line,
        'oracle_text': card.oracle_text,
        'faces': faces,
        'decks': decks,
        'rulings': rulings,
        'oracle_tags': tags,
    })


def _front_image(card):
    """Front-face image_uri for a Card, or None."""
    front = next((f for f in card.faces if f.face_index == 0), None)
    return front.image_uri if front else None


# --- Printings for a card, in a deck context (powers the popup's printing
# picker). All printings share the same oracle_id; each Card row is one
# printing. (Names can differ for reversible_card layouts, so we key on
# oracle_id rather than name.) ---
@bp.route('/<int:deck_id>/card/<card_id>/printings', methods=['GET'], strict_slashes=False)
@login_required
def card_printings(deck_id, card_id):
    from flask import jsonify

    _require_card_access(db.get_or_404(models.Deck, deck_id))

    card = db.session.get(models.Card, card_id)
    if card is None:
        return jsonify({'ok': False, 'message': _('Card not found.')}), 404

    # List every printing of this card by oracle_id (shared across all
    # printings), NOT by name: reversible_card printings are stored with a
    # "Front // Back" name (e.g. "Steam Vents // Steam Vents") that differs from
    # the normal printing's name ("Steam Vents"), so a name match would hide
    # them from the picker even though they're the same card.
    printings = db.session.scalars(
        sa.select(models.Card)
        .where(models.Card.oracle_id == card.oracle_id)
        .order_by(models.Card.released_at.asc().nulls_last(), models.Card.set_code.asc())
    ).all()

    payload = [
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
        'deck_id': deck_id,
        'card_id': card_id,
        'name': card.name,
        'printings': payload,
    })


# --- Set the printing used for a card in THIS deck only. Updates the matching
# DeckComponent.card_id to the chosen printing. CSRF via X-CSRFToken header. ---
@bp.route('/<int:deck_id>/card/<card_id>/printing', methods=['POST'], strict_slashes=False)
@login_required
def set_card_printing(deck_id, card_id):
    from flask import request, jsonify

    deck = db.get_or_404(models.Deck, deck_id)

    # Only the deck owner may change its printings.
    user = db.session.execute(
        sa.select(models.User).where(models.User.username == current_user.username)
    ).scalar_one()
    if deck.player_id != user.player_id:
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403
    from app.services.deck_card_service import is_linked
    if is_linked(deck):   # S6c: a linked deck is locked for card edits until it is detached
        return jsonify({'ok': False, 'message': _(
            'This deck is linked to its source. Detach it to edit its cards.')}), 403

    payload = request.get_json(silent=True) or {}
    new_card_id = (payload.get('printing_id') or '').strip()
    if not new_card_id:
        return jsonify({'ok': False, 'message': _('printing_id is required.')}), 400

    # The component currently pointing at the old printing in this deck.
    component = db.session.scalar(
        sa.select(models.DeckComponent).where(
            models.DeckComponent.deck_id == deck.id,
            models.DeckComponent.card_id == card_id,
        )
    )
    if component is None:
        return jsonify({'ok': False, 'message': _('Card is not in this deck.')}), 404

    old_card = db.session.get(models.Card, card_id)
    new_card = db.session.get(models.Card, new_card_id)
    if new_card is None:
        return jsonify({'ok': False, 'message': _('Chosen printing not found.')}), 404

    # Guard: the new printing must be the SAME card, so we only ever swap
    # art/set, never change which card is in the deck. Compare by oracle_id
    # (shared across all printings) rather than name: reversible_card printings
    # carry a "Front // Back" name that differs from the normal printing's name,
    # so a name check would wrongly reject a valid same-card printing.
    if old_card is not None and new_card.oracle_id != old_card.oracle_id:
        return jsonify({'ok': False, 'message': _('Printing does not match the card.')}), 400

    from app.services.deck_card_service import _event_lines, _states
    before = _event_lines(_states([component]))
    component.card_id = new_card_id
    record_event(deck.id, 'printing_change', {
        'line_id': component.id, 'name': component.name, 'old_card_id': card_id,
        'new_card_id': new_card_id, 'before': before})
    db.session.commit()

    # Changing the printing changes the card's collection pool, so recompute
    # its status and return it (plus the deck-wide faulty count) so the deck
    # overview's collection marker/grouping can refresh in place.
    from app.services.collection_service import compute_deck_collection_status
    statuses = compute_deck_collection_status(user.player_id, deck.id)
    this = statuses.get(component.id, {})
    faulty_count = sum(1 for s in statuses.values() if s['status'] == 'in_deck_faulty')

    return jsonify({
        'ok': True,
        'deck_id': deck.id,
        'card_id': new_card_id,
        'image': _front_image(new_card),
        'set_code': new_card.set_code,
        'set_name': new_card.set_name,
        'component_id': component.id,
        'collection_status': this.get('status'),
        'physical_status': this.get('physical_status'),
        'finish': this.get('finish'),
        'language': this.get('language'),
        'deck_faulty_count': faulty_count,
    })


# --- Collection tracking: set a deck card's physical marker (in_deck / proxy /
# unset) and optionally its printing / finish / language, identified by the
# component id (so two copies of the same card in a deck are distinct). Owner-
# only. CSRF via X-CSRFToken header. Returns the recomputed status for the
# component plus the deck's faulty count so the UI can refresh in place. ---
@bp.route('/<int:deck_id>/component/<int:component_id>/collection',
          methods=['POST'], strict_slashes=False)
@login_required
def set_component_collection(deck_id, component_id):
    from flask import request, jsonify
    from app.services.collection_service import (
        update_deck_component_collection,
        compute_deck_collection_status,
        VALID_PHYSICAL_STATUSES,
    )

    player_id = getattr(current_user, 'player_id', None)
    payload = request.get_json(silent=True) or {}

    physical_status = payload.get('physical_status')
    if physical_status is not None and physical_status not in VALID_PHYSICAL_STATUSES:
        return jsonify({'ok': False, 'message': _('Invalid status.')}), 400

    # 'printing_id' present (even null) means "set the printing"; absent means
    # "leave it". Validate a provided printing is the same card (same oracle).
    set_card_id = 'printing_id' in payload
    new_card_id = (payload.get('printing_id') or None)
    if set_card_id:
        # Changing the printing is a card edit: locked on a linked deck (S6c). Status, finish
        # and language are collection fields and stay editable.
        from app.services.deck_card_service import is_linked
        locked_deck = db.session.get(models.Deck, deck_id)
        if locked_deck is not None and is_linked(locked_deck):
            return jsonify({'ok': False, 'message': _(
                'This deck is linked to its source. Detach it to edit its cards.')}), 403

    finish = payload.get('finish')      # None -> leave unchanged
    language = payload.get('language')  # None -> leave unchanged

    from app.services.deck_card_service import _event_lines, _states
    line_before = db.session.get(models.DeckComponent, component_id)
    before_state = (_event_lines(_states([line_before]))
                    if line_before is not None and line_before.deck_id == deck_id else None)
    try:
        if set_card_id and new_card_id is not None:
            comp = db.session.get(models.DeckComponent, component_id)
            new_card = db.session.get(models.Card, new_card_id)
            if new_card is None:
                return jsonify({'ok': False, 'message': _('Chosen printing not found.')}), 404
            old_card = db.session.get(models.Card, comp.card_id) if comp and comp.card_id else None
            if old_card is not None and new_card.oracle_id != old_card.oracle_id:
                return jsonify({'ok': False, 'message': _('Printing does not match the card.')}), 400

        update_deck_component_collection(
            player_id, deck_id, component_id,
            physical_status=physical_status,
            card_id=new_card_id,
            finish=finish,
            language=language,
            set_card_id=set_card_id,
        )
    except PermissionError:
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403
    except LookupError:
        return jsonify({'ok': False, 'message': _('Not found.')}), 404
    except ValueError as e:
        return jsonify({'ok': False, 'message': str(e)}), 400

    record_event(deck_id, 'collection_mark', {
        'component_id': component_id, 'physical_status': physical_status,
        'printing_id': new_card_id if set_card_id else None,
        'finish': finish, 'language': language, 'before': before_state})
    db.session.commit()

    # Recompute statuses for the whole deck (cheap: a couple of bulk queries)
    # so the client gets this card's new state plus the deck-wide faulty count.
    statuses = compute_deck_collection_status(player_id, deck_id)
    this = statuses.get(component_id, {})
    faulty_count = sum(1 for s in statuses.values() if s['status'] == 'in_deck_faulty')

    return jsonify({
        'ok': True,
        'component_id': component_id,
        'status': this.get('status'),
        'physical_status': this.get('physical_status'),
        'finish': this.get('finish'),
        'language': this.get('language'),
        'owned': this.get('owned'),
        'claimed': this.get('claimed'),
        'deck_faulty_count': faulty_count,
    })


# --- Reload from link (spec S8): replaced by "check for changes" with a preview (I7). The
# old endpoint stays so a cached page gets a clear answer instead of a silent reload. ---
@bp.route('/<int:deck_id>/reload', methods=['POST'], strict_slashes=False)
@login_required
def reload_deck(deck_id):
    deck = db.get_or_404(models.Deck, deck_id)
    if deck.player_id != getattr(current_user, 'player_id', None):
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403
    return jsonify({
        'ok': False,
        'message': _('Reloading without a preview is no longer possible. Use "Check for changes".'),
        'sync_url': url_for('decks.deck_sync_check', deck_id=deck.id),
    }), 410


# --- "My Decks" gallery: a responsive grid of deck cards (name + commander
# image), Archidekt-style. Each card links to the deck overview page. Scoped to
# the logged-in user's player, matching the existing My Decks semantics. ---
def _art_crop(image_uri):
    """Derive the Scryfall art-crop URL from a stored 'large' card image.

    Scryfall serves every size variant of a printing from the same CDN path
    with only the size segment changing, e.g.
      .../large/front/<a>/<b>/<id>.jpg   ->   .../art_crop/front/<a>/<b>/<id>.jpg
    So we swap the size segment to get just the illustration (no frame/text),
    without storing an extra column or re-fetching. Falls back to the original
    URL when it isn't a recognizable Scryfall image path.
    """
    if not image_uri:
        return None
    for size in ('/large/', '/normal/', '/small/', '/png/', '/border_crop/'):
        if size in image_uri:
            return image_uri.replace(size, '/art_crop/', 1)
    return image_uri


@bp.route('/mine', methods=['GET'], strict_slashes=False)
@bp.route('/mine/folder/<int:folder_id>', methods=['GET'], strict_slashes=False)
@login_required
def my_decks(folder_id=None):
    """The "My Decks" gallery, scoped to the current folder.

    Folders are shown as small cards above the deck grid; the decks shown are
    those in the current folder (``folder_id``), or the root when no folder is
    given. Everything is scoped to the logged-in user's player.
    """
    # All of the player's active decks are rendered once (spec S4b): decks of
    # other folders are hidden, and sorting, filtering and "search all
    # folders" run in the browser (my_decks.js). The data is loaded with a
    # fixed number of queries (my_decks_service).
    from app.services.my_decks_service import load_my_decks
    from app.services.view_settings import load_list_settings

    player_id = getattr(current_user, 'player_id', None)

    # Resolve the current folder (owner-scoped). A folder id that doesn't belong
    # to this player 404s so users can't peek into others' folders by id.
    current_folder = None
    if folder_id is not None:
        current_folder = db.session.get(DeckFolder, folder_id)
        if current_folder is None or current_folder.player_id != player_id:
            abort(404)

    data = load_my_decks(player_id) if player_id is not None else {
        'decks': [], 'folders': [], 'identities': [], 'tags': []}
    here = current_folder.id if current_folder else None
    folder_cards = [f for f in data['folders'] if f['parent_id'] == here]
    by_id = {f['id']: f for f in data['folders']}
    breadcrumbs = by_id[here]['path'] if here is not None else []
    list_settings = load_list_settings(current_user.id)

    return render_template(
        'decks/my_decks.html',
        deck_cards=data['decks'],
        here_count=sum(1 for d in data['decks'] if d['folder_id'] == here),
        pinned_cards=[d for d in data['decks'] if d['pinned']] if current_folder is None else [],
        folder_cards=folder_cards,
        all_folders=data['folders'],
        folder_tree=sorted(data['folders'], key=lambda f: [p['name'].lower() for p in f['path']]),
        identities=data['identities'],
        all_tags=data['tags'],
        list_settings=list_settings,
        current_folder={'id': current_folder.id, 'name': current_folder.name} if current_folder else None,
        parent_folder_id=(current_folder.parent_id if current_folder else None),
        breadcrumbs=breadcrumbs,
    )


@bp.route('/mine/settings', methods=['PUT'], strict_slashes=False)
@login_required
def save_my_decks_settings():
    """Save the My Decks sort and filter for the current user (Requirement 13.4)."""
    from app.services.view_settings import save_list_settings, too_large

    raw = request.get_json(silent=True)
    if raw is None or too_large(raw):
        return jsonify({'ok': False, 'message': _('Invalid settings.')}), 400
    return jsonify({'ok': True, 'settings': save_list_settings(current_user.id, raw)})


@bp.route('/mine/summary', methods=['GET'], strict_slashes=False)
@login_required
def my_decks_summary():
    """Folder summary (Requirement 16): ?folder_id=&sub=1&archived=0 (root when folder_id is empty)."""
    from app.services.my_decks_service import folder_summary

    player_id = getattr(current_user, 'player_id', None)
    if player_id is None:
        return jsonify({'ok': False, 'message': _('No player linked to this account.')}), 400
    folder_id = request.args.get('folder_id', type=int)
    if folder_id is not None:
        folder = db.session.get(DeckFolder, folder_id)
        if folder is None or folder.player_id != player_id:
            return jsonify({'ok': False, 'message': _('Folder not found.')}), 404
    summary = folder_summary(player_id, folder_id,
                             include_sub=request.args.get('sub', '1') != '0',
                             include_archived=request.args.get('archived', '0') == '1')
    return jsonify({'ok': True, **summary})


@bp.route('/folders', methods=['POST'], strict_slashes=False)
@login_required
def create_folder():
    """Create a new folder for the current user, optionally nested.

    JSON body: {name: str, parent_id: int|null}. Owner-scoped: a provided
    parent_id must belong to the current player. Returns the created folder.
    CSRF is enforced via the X-CSRFToken header (CSRFProtect).
    """
    player_id = getattr(current_user, 'player_id', None)
    if player_id is None:
        return jsonify({'ok': False, 'message': _('No player linked to this account.')}), 400

    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    parent_id = data.get('parent_id')

    if not name:
        return jsonify({'ok': False, 'message': _('Folder name is required.')}), 400
    if len(name) > 255:
        return jsonify({'ok': False, 'message': _('Folder name is too long.')}), 400

    if parent_id is not None:
        parent = db.session.get(DeckFolder, parent_id)
        if parent is None or parent.player_id != player_id:
            return jsonify({'ok': False, 'message': _('Parent folder not found.')}), 404

    folder = DeckFolder(player_id=player_id, name=name, parent_id=parent_id)
    db.session.add(folder)
    db.session.flush()
    write_audit_log('folder_create', 'DeckFolder', folder.id, f'Created folder: {name}')
    db.session.commit()

    return jsonify({
        'ok': True,
        'folder': {'id': folder.id, 'name': folder.name, 'parent_id': folder.parent_id, 'deck_count': 0},
    }), 201


@bp.route('/<int:deck_id>/folder', methods=['POST'], strict_slashes=False)
@login_required
def move_deck_to_folder(deck_id):
    """Move a deck into a folder (or to the root).

    JSON body: {folder_id: int|null}. null moves the deck to the root. Both the
    deck and the target folder must belong to the current player. CSRF via the
    X-CSRFToken header (CSRFProtect). Returns {ok: true}.
    """
    player_id = getattr(current_user, 'player_id', None)
    deck = db.session.get(Deck, deck_id)
    if deck is None:
        return jsonify({'ok': False, 'message': _('Deck not found.')}), 404
    if deck.player_id != player_id:
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403

    data = request.get_json(silent=True) or {}
    target_folder_id = data.get('folder_id')

    if target_folder_id is not None:
        folder = db.session.get(DeckFolder, target_folder_id)
        if folder is None or folder.player_id != player_id:
            return jsonify({'ok': False, 'message': _('Target folder not found.')}), 404

    deck.folder_id = target_folder_id
    write_audit_log('deck_move_folder', 'Deck', deck.id, f'Moved deck {deck.name} to folder {target_folder_id}')
    db.session.commit()

    return jsonify({'ok': True})


@bp.route('/folders/<int:folder_id>/parent', methods=['POST'], strict_slashes=False)
@login_required
def move_folder(folder_id):
    """Move a folder (with its contents) under another folder, or to the root.

    JSON body: {parent_id: int|null}. null makes it a top-level folder. Both the
    folder and the target must belong to the current player. A folder can't be
    moved into itself or into one of its own subfolders (that would detach the
    subtree into a cycle). CSRF via the X-CSRFToken header (CSRFProtect).
    Returns {ok: true}.
    """
    player_id = getattr(current_user, 'player_id', None)
    folder = db.session.get(DeckFolder, folder_id)
    if folder is None:
        return jsonify({'ok': False, 'message': _('Folder not found.')}), 404
    if folder.player_id != player_id:
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403

    data = request.get_json(silent=True) or {}
    target_id = data.get('parent_id')

    if target_id is not None:
        if isinstance(target_id, bool) or not isinstance(target_id, int):
            return jsonify({'ok': False, 'message': _('Invalid target folder.')}), 400
        if target_id == folder.id:
            return jsonify({'ok': False, 'message': _('A folder cannot be moved into itself.')}), 400
        target = db.session.get(DeckFolder, target_id)
        if target is None or target.player_id != player_id:
            return jsonify({'ok': False, 'message': _('Target folder not found.')}), 404
        # Cycle guard: walk up from the target; reaching the moved folder means
        # the target is one of its descendants.
        node, seen = target, set()
        while node is not None and node.id not in seen:
            if node.id == folder.id:
                return jsonify({'ok': False, 'message': _('A folder cannot be moved into its own subfolder.')}), 400
            seen.add(node.id)
            node = db.session.get(DeckFolder, node.parent_id) if node.parent_id else None

    folder.parent_id = target_id
    write_audit_log('folder_move', 'DeckFolder', folder.id, f'Moved folder {folder.name} to parent {target_id}')
    db.session.commit()

    return jsonify({'ok': True})


# --- S4b: folder rename/delete, deck tags, pins, bulk actions ---------------
# All JSON, CSRF via the X-CSRFToken header, owner-checked, audit-logged, one
# commit per request. Logic lives in app/services/deck_organize_service.py.

def _owned_deck_or_error(deck_id):
    """(deck, None) for the current player's deck, else (None, error response)."""
    deck = db.session.get(Deck, deck_id)
    if deck is None:
        return None, (jsonify({'ok': False, 'message': _('Deck not found.')}), 404)
    if deck.player_id != getattr(current_user, 'player_id', None):
        return None, (jsonify({'ok': False, 'message': _('Not allowed.')}), 403)
    return deck, None


def _owned_folder_or_error(folder_id):
    folder = db.session.get(DeckFolder, folder_id)
    if folder is None:
        return None, (jsonify({'ok': False, 'message': _('Folder not found.')}), 404)
    if folder.player_id != getattr(current_user, 'player_id', None):
        return None, (jsonify({'ok': False, 'message': _('Not allowed.')}), 403)
    return folder, None


@bp.route('/folders/<int:folder_id>/name', methods=['POST'], strict_slashes=False)
@login_required
def rename_folder(folder_id):
    """Rename a folder. JSON body: {name}. Same rules as create (1 to 255 characters)."""
    from app.services.deck_organize_service import OrganizeError, clean_name

    folder, error = _owned_folder_or_error(folder_id)
    if error:
        return error
    try:
        name = clean_name((request.get_json(silent=True) or {}).get('name'), 'name')
    except OrganizeError:
        return jsonify({'ok': False, 'message': _('Folder name must be 1 to 255 characters.')}), 400
    old = folder.name
    folder.name = name
    write_audit_log('folder_rename', 'DeckFolder', folder.id, f'Renamed folder {old} to {name}')
    db.session.commit()
    return jsonify({'ok': True, 'folder': {'id': folder.id, 'name': folder.name}})


@bp.route('/folders/<int:folder_id>/contents', methods=['GET'], strict_slashes=False)
@login_required
def folder_contents(folder_id):
    """How many decks and direct sub-folders a delete would move up (for the confirmation)."""
    from app.services.deck_organize_service import folder_contents as count_contents

    folder, error = _owned_folder_or_error(folder_id)
    if error:
        return error
    decks, subs = count_contents(folder)
    return jsonify({'ok': True, 'name': folder.name, 'decks': decks, 'folders': subs})


@bp.route('/folders/<int:folder_id>/delete', methods=['POST'], strict_slashes=False)
@login_required
def delete_folder(folder_id):
    """Delete a folder; its decks and direct sub-folders move to its parent (Requirement 11.2)."""
    from app.services.deck_organize_service import delete_folder as do_delete

    folder, error = _owned_folder_or_error(folder_id)
    if error:
        return error
    name, parent_id, fid = folder.name, folder.parent_id, folder.id
    moved_decks, moved_subs = do_delete(folder)
    write_audit_log('folder_delete', 'DeckFolder', fid,
                    f'Deleted folder {name}; moved {moved_decks} decks and {moved_subs} folders to {parent_id}')
    db.session.commit()
    return jsonify({'ok': True, 'parent_id': parent_id, 'decks': moved_decks, 'folders': moved_subs})


@bp.route('/folders/<int:folder_id>/shared', methods=['POST'], strict_slashes=False)
@login_required
def share_folder(folder_id):
    """Share a folder with every logged-in user, or stop sharing it (S12c). JSON body: {shared: bool}."""
    from app.services.sharing_service import set_folder_shared
    folder, error = _owned_folder_or_error(folder_id)
    if error:
        return error
    shared = (request.get_json(silent=True) or {}).get('shared')
    if not isinstance(shared, bool):
        return jsonify({'ok': False, 'message': _('Invalid value.')}), 400
    set_folder_shared(folder, current_user, shared)
    write_audit_log('folder_share' if shared else 'folder_unshare', 'DeckFolder', folder.id,
                    f'{"Shared" if shared else "Stopped sharing"} folder {folder.name}')
    db.session.commit()
    return jsonify({'ok': True, 'shared': folder.shared})


@bp.route('/folders/<int:folder_id>', methods=['GET'], strict_slashes=False)
@login_required
def shared_folder(folder_id):
    """A shared folder, read only: its site-wide decks and its shared sub-folders (S12c). 404 when not shared."""
    from app.services.sharing_service import NotVisible, folder_view
    try:
        view = folder_view(folder_id, current_user)
    except NotVisible:
        abort(404)
    return render_template('decks/shared_folder.html', **view)


@bp.route('/<int:deck_id>/tags', methods=['GET'], strict_slashes=False)
@login_required
def deck_tag_list(deck_id):
    """The deck's tags with source and whether each may be deleted (owner only)."""
    from app.services.deck_organize_service import deck_tags, is_linked

    deck, error = _owned_deck_or_error(deck_id)
    if error:
        return error
    return jsonify({'ok': True, 'linked': is_linked(deck), 'tags': deck_tags(deck)})


@bp.route('/<int:deck_id>/tags', methods=['POST'], strict_slashes=False)
@login_required
def add_deck_tag(deck_id):
    """Add a user tag. JSON body: {tag}. User tags survive every import."""
    from app.services.deck_organize_service import OrganizeError, add_user_tag, deck_tags

    deck, error = _owned_deck_or_error(deck_id)
    if error:
        return error
    tag = (request.get_json(silent=True) or {}).get('tag')
    try:
        added = add_user_tag(deck, tag)
    except OrganizeError:
        return jsonify({'ok': False, 'message': _('A tag must be 1 to 255 characters.')}), 400
    if added:
        write_audit_log('deck_tag_add', 'Deck', deck.id, f'Added tag {tag.strip()} to {deck.name}')
    db.session.commit()
    return jsonify({'ok': True, 'added': added, 'tags': deck_tags(deck)})


@bp.route('/<int:deck_id>/tags/delete', methods=['POST'], strict_slashes=False)
@login_required
def delete_deck_tag(deck_id):
    """Delete a tag. JSON body: {tag}. Imported tags of a linked deck are refused (400)."""
    from app.services.deck_organize_service import NotFound, OrganizeError, deck_tags, remove_tag

    deck, error = _owned_deck_or_error(deck_id)
    if error:
        return error
    tag = (request.get_json(silent=True) or {}).get('tag')
    try:
        remove_tag(deck, tag)
    except NotFound:
        return jsonify({'ok': False, 'message': _('Tag not found.')}), 404
    except OrganizeError:
        return jsonify({'ok': False, 'message': _(
            'This tag comes from the linked deck and is replaced by every import. '
            'Remove it at the source, or remove the deck link first.')}), 400
    write_audit_log('deck_tag_delete', 'Deck', deck.id, f'Deleted tag {tag.strip()} from {deck.name}')
    db.session.commit()
    return jsonify({'ok': True, 'tags': deck_tags(deck)})


@bp.route('/<int:deck_id>/pin', methods=['POST'], strict_slashes=False)
@login_required
def pin_deck(deck_id):
    """Pin or unpin a deck. JSON body: {pinned: bool}."""
    deck, error = _owned_deck_or_error(deck_id)
    if error:
        return error
    pinned = (request.get_json(silent=True) or {}).get('pinned')
    if not isinstance(pinned, bool):
        return jsonify({'ok': False, 'message': _('Invalid value.')}), 400
    deck.pinned = pinned
    write_audit_log('deck_pin' if pinned else 'deck_unpin', 'Deck', deck.id,
                    f'{"Pinned" if pinned else "Unpinned"} deck {deck.name}')
    db.session.commit()
    return jsonify({'ok': True, 'pinned': deck.pinned})


@bp.route('/bulk', methods=['POST'], strict_slashes=False)
@login_required
def bulk_decks():
    """Bulk action on the current player's decks (Requirement 14).

    JSON body: {action, deck_ids: [int], folder_id?: int|null, tag?: str}.
    Actions: move, archive, add_tag, remove_tag, pin, unpin. Every id is
    checked before anything changes; one foreign id fails the request (403).
    """
    from app.services.deck_organize_service import (
        NotFound, NotOwned, OrganizeError, bulk_apply)

    player_id = getattr(current_user, 'player_id', None)
    if player_id is None:
        return jsonify({'ok': False, 'message': _('No player linked to this account.')}), 400
    data = request.get_json(silent=True) or {}
    action = data.get('action')
    try:
        result = bulk_apply(player_id, action, data.get('deck_ids'),
                            folder_id=data.get('folder_id'), tag=data.get('tag'))
    except NotOwned:
        db.session.rollback()
        return jsonify({'ok': False, 'message': _('Not allowed.')}), 403
    except NotFound:
        db.session.rollback()
        return jsonify({'ok': False, 'message': _('Deck or folder not found.')}), 404
    except OrganizeError:
        db.session.rollback()
        return jsonify({'ok': False, 'message': _('Invalid bulk request.')}), 400

    for deck_id in result['changed']:
        write_audit_log(f'deck_bulk_{action}', 'Deck', deck_id,
                        f'Bulk {action}' + (f' {data.get("tag")}' if 'tag' in action else '')
                        + (f' to folder {data.get("folder_id")}' if action == 'move' else ''))
    db.session.commit()
    return jsonify({'ok': True, **result})


# --- Boards (spec S6b): the owner manages and fills them on one server-rendered page.
# Every route is login-protected; the service checks ownership. CSRF: the forms carry the token. ---

def _board_owner_deck(deck_id):
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    return deck


def _boards_redirect(deck_id, open_board=None):
    """Boards are created, renamed and deleted on the cards page (design pass); back there, with a new board open."""
    if open_board is not None:
        return redirect(url_for('decks.deck_overview', deck_id=deck_id, open=open_board))
    return redirect(url_for('decks.deck_overview', deck_id=deck_id))


class _StalePage(Exception):
    def __init__(self, page):
        super().__init__('stale page')
        self.page = page


def _stale_guarded(view):
    """Return the "changed elsewhere" page when _board_action finds a stale form."""
    from functools import wraps

    @wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except _StalePage as stale:
            return stale.page
    return wrapper


def _board_action(deck_id, action, audit_action, audit_text):
    """Run ``action(deck)`` for the owner (else 403); commit and audit, or flash the error. Returns the result.

    A form that posts an old ``rev`` gets the "changed elsewhere" page instead (raised as _StalePage)."""
    deck = _board_owner_deck(deck_id)
    stale = _stale_page(deck_id)
    if stale is not None:
        raise _StalePage(stale)
    try:
        result = action(deck)
        write_audit_log(audit_action, 'Deck', deck.id, audit_text(deck, result))
        db.session.commit()
        return result
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
        return None


@bp.route('/<int:deck_id>/boards', methods=['POST'], strict_slashes=False)
@login_required
@_stale_guarded
def deck_board_create(deck_id):
    """The + next to the maybeboard: a named board that works like the maybeboard."""
    from app.services.deck_board_service import create_board
    board = _board_action(deck_id, lambda deck: create_board(deck, current_user, request.form.get('name')),
                          'deck_board_create', lambda deck, b: f'Created board {b.name} on {deck.name}')
    return _boards_redirect(deck_id, board.id if board is not None else None)


@bp.route('/<int:deck_id>/boards/<int:board_id>/rename', methods=['POST'], strict_slashes=False)
@login_required
@_stale_guarded
def deck_board_rename(deck_id, board_id):
    from app.services.deck_board_service import get_board, rename_board
    _board_action(deck_id, lambda deck: rename_board(deck, current_user, get_board(deck, board_id),
                                                     request.form.get('name')),
                  'deck_board_update', lambda deck, r: f'Renamed board {board_id} on {deck.name}')
    return _boards_redirect(deck_id)


@bp.route('/<int:deck_id>/boards/<int:board_id>/delete', methods=['POST'], strict_slashes=False)
@login_required
@_stale_guarded
def deck_board_delete(deck_id, board_id):
    """Delete a custom board with its cards (one undoable change)."""
    from app.services.deck_board_service import delete_board, get_board
    _board_action(deck_id, lambda deck: delete_board(deck, current_user, get_board(deck, board_id)),
                  'deck_board_delete', lambda deck, n: f'Deleted board {board_id} and {n} card lines on {deck.name}')
    return _boards_redirect(deck_id)


# --- Card edits (spec S6c): one server-rendered page for the owner, plus an add box on the
# overview. A linked deck is locked for card edits (collection status, finish and language stay
# editable). Every route is login-protected; the service checks ownership. ---

def _cards_redirect(deck_id):
    if (request.form.get('next') or '') == 'overview':
        return redirect(url_for('decks.deck_overview', deck_id=deck_id))
    return redirect(url_for('decks.deck_cards_edit', deck_id=deck_id))


def _run_card_edit(deck_id, action, audit_action, message=None):
    """Run ``action(deck)`` for the owner; commit and audit on success, flash the error otherwise."""
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    try:
        result = action(deck)
        write_audit_log(audit_action, 'Deck', deck.id, f'{audit_action}: {deck.name}')
        db.session.commit()
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
        return None
    if message is not None:
        flash(message(result))
    return result


@bp.route('/<int:deck_id>/cards/edit', methods=['GET'], strict_slashes=False)
@login_required
def deck_cards_edit(deck_id):
    from sqlalchemy.orm import selectinload
    from app.services.deck_board_service import board_label, deck_boards as list_boards
    from app.services.deck_card_service import is_linked
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    rows = db.session.execute(
        sa.select(models.DeckComponent, models.DeckBoard, models.Card)
        .join(models.DeckBoard, models.DeckBoard.id == models.DeckComponent.board_id)
        .outerjoin(models.Card, models.Card.id == models.DeckComponent.card_id)
        .where(models.DeckComponent.deck_id == deck.id)
        .options(selectinload(models.DeckComponent.categories))
        .order_by(models.DeckBoard.position, models.DeckComponent.name, models.DeckComponent.id)).all()
    lines = [{
        'id': line.id, 'name': line.name, 'count': line.count or 1, 'board': board_label(board),
        'set_code': (card.set_code if card else '') or '', 'finish': line.physical_finish,
        'language': line.physical_language,
        'categories': ', '.join(c.category for c in sorted(line.categories, key=lambda c: c.position)),
    } for line, board, card in rows]
    all_categories = sorted({c.strip() for row in lines for c in row['categories'].split(',') if c.strip()},
                            key=str.lower)
    from app.services.card_tag_service import available_tags, tag_names_by_line
    tag_names = tag_names_by_line([row['id'] for row in lines])
    from app.services.format_rules_service import check_deck
    rules = check_deck(deck)                               # format rules, warnings only (spec S9)
    for row in lines:
        row['tags'] = ', '.join(tag_names.get(row['id'], []))
        row['notes'] = rules['by_line'].get(row['id'], [])
    from flask import session
    from app.cards.routes import search_context
    search = search_context(request.args, deck=deck)      # card search panel (spec S7)
    return render_template('decks/cards_edit.html', deck=deck, lines=lines, rules=rules, boards=list_boards(deck.id),
                           linked=is_linked(deck), categories=all_categories,
                           card_tags=available_tags(deck, current_user), search=search,
                           last_board=session.get(f'search_board_{deck.id}'),
                           packages=_packages_for(current_user))


def _packages_for(user):
    """The user's packages and the public ones of others, for "Add a card package" (S12c)."""
    from app.services.sharing_service import own_packages, public_packages
    return own_packages(user) + public_packages(user)


@bp.route('/<int:deck_id>/cards', methods=['POST'], strict_slashes=False)
@login_required
def deck_card_add(deck_id):
    from app.services.deck_board_service import get_board
    from app.services.deck_card_service import add_card
    stale = _stale_page(deck_id)
    if stale is not None:
        return stale

    def action(deck):
        board_id = request.form.get('board_id', type=int)
        board = get_board(deck, board_id) if board_id is not None else None
        line = add_card(deck, current_user, request.form.get('name'), board=board,
                        quantity=request.form.get('quantity', 1),
                        card_id=(request.form.get('card_id') or None))
        return line

    line = _run_card_edit(deck_id, action, 'deck_card_add',
                          lambda l: _('Added %(name)s.', name=l.name))
    back = request.form.get('back') or ''
    if back.startswith(f'/decks/{deck_id}/cards/edit') and not back.startswith('//'):
        # Added from the search panel (S7): remember the board for this session, stay on the results.
        from flask import session
        if line is not None:
            session[f'search_board_{deck_id}'] = line.board_id
        return redirect(back)
    return _cards_redirect(deck_id)


@bp.route('/<int:deck_id>/cards/bulk', methods=['POST'], strict_slashes=False)
@login_required
def deck_cards_bulk(deck_id):
    """Apply one action to the checked lines (or, for quantity, to every changed row)."""
    from app.services.deck_board_service import get_board, move_lines
    from app.services import deck_card_service as cards

    stale = _stale_page(deck_id)
    if stale is not None:
        return stale
    action_name = request.form.get('action', '')
    line_ids = [i for i in request.form.getlist('line_id') if i.isdigit()]

    def action(deck):
        if action_name == 'quantity':
            changed = 0
            current = {l.id: (l.count or 1) for l in db.session.scalars(
                sa.select(models.DeckComponent).where(models.DeckComponent.deck_id == deck.id))}
            for key, value in request.form.items():
                if key.startswith('qty_') and key[4:].isdigit() and int(key[4:]) in current:
                    if str(current[int(key[4:])]) != value.strip():
                        cards.set_quantity(deck, current_user, int(key[4:]), value)
                        changed += 1
            return changed
        if action_name == 'remove':
            return cards.remove_lines(deck, current_user, line_ids)
        if action_name == 'move':
            return move_lines(deck, current_user, line_ids,
                              get_board(deck, request.form.get('target_board_id', type=int)))
        if action_name == 'category':
            return cards.set_categories(deck, current_user, line_ids,
                                        [request.form.get('category', '')])
        if action_name == 'rename_category':
            return cards.rename_category(deck, current_user, request.form.get('old_category'),
                                         request.form.get('new_category'))
        if action_name == 'remove_category':
            return cards.remove_category(deck, current_user, request.form.get('old_category'))
        if action_name in ('tag_add', 'tag_remove', 'tag_rename'):
            from app.services import card_tag_service as tags
            if action_name == 'tag_add':
                return tags.add_tag(deck, current_user, line_ids, request.form.get('tag'),
                                    global_scope=request.form.get('tag_global') == 'on')
            if action_name == 'tag_remove':
                return tags.remove_tag(deck, current_user, line_ids, request.form.get('tag_id', type=int))
            tags.rename_tag(deck, current_user, request.form.get('tag_id', type=int), request.form.get('new_tag'))
            return 1
        if action_name == 'finish_language':
            return cards.set_finish_language(deck, current_user, line_ids,
                                             finish=request.form.get('finish'),
                                             language=request.form.get('language'))
        raise DeckEditError(_('Unknown action.'))

    _run_card_edit(deck_id, action, 'deck_cards_' + (action_name or 'none'),
                   lambda n: ngettext('%(num)s card changed.', '%(num)s cards changed.', n))
    return _cards_redirect(deck_id)


@bp.route('/<int:deck_id>/lines/<int:line_id>/printing', methods=['GET'], strict_slashes=False)
@login_required
def deck_line_printing(deck_id, line_id):
    """Pick the printing of ONE line (the same card on two lines keeps two printings)."""
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    line = db.session.get(models.DeckComponent, line_id)
    if line is None or line.deck_id != deck.id:
        abort(404)
    card = db.session.get(models.Card, line.card_id) if line.card_id else None
    printings = []
    if card is not None:
        printings = db.session.scalars(
            sa.select(models.Card).where(models.Card.oracle_id == card.oracle_id)
            .order_by(models.Card.released_at.desc(), models.Card.id)).all()
    from app.services.deck_card_service import is_linked
    return render_template('decks/line_printing.html', deck=deck, line=line, current=card,
                           printings=printings, linked=is_linked(deck))


@bp.route('/<int:deck_id>/lines/<int:line_id>/printing', methods=['POST'], strict_slashes=False)
@login_required
def deck_line_printing_set(deck_id, line_id):
    from app.services.deck_card_service import add_printing, change_printing
    stale = _stale_page(deck_id)
    if stale is not None:
        return stale
    mode = request.form.get('mode', 'change')
    card_id = request.form.get('card_id')

    def action(deck):
        if mode == 'add':
            return add_printing(deck, current_user, line_id, card_id)
        return change_printing(deck, current_user, line_id, card_id)

    _run_card_edit(deck_id, action, 'deck_printing_' + ('add' if mode == 'add' else 'change'),
                   lambda _r: _('Printing saved.'))
    return redirect(url_for('decks.deck_cards_edit', deck_id=deck_id))


# --- History, undo and snapshots (spec S6d). The history page is for the owner and admins only;
# every change is the owner's. A save from an outdated page asks first ("Save anyway"). ---

@bp.app_context_processor
def _deck_revision_for_templates():
    """``deck_rev(deck_id)``: the newest event id, embedded in forms so a stale save is noticed."""
    from app.services.deck_history import deck_revision
    from app.services.deck_hub_service import hub

    def deck_hub(deck_id, stats=False):
        """The header and tab data of ``decks/_hub.html``; None when the lookup fails, so no page breaks.
        ``stats``: ``deck_id`` is a statistics deck's id (the Statistics page), else a decklist's."""
        try:
            return hub(deck_id, current_user, stats=stats)
        except Exception:                                   # a header must never take a page down
            logger.exception('Deck hub failed for deck %s', deck_id)
            db.session.rollback()
            return None
    from app.services.deck_board_service import board_label
    return {'deck_rev': deck_revision, 'deck_hub': deck_hub, 'board_label': board_label}


def _stale_page(deck_id):
    """None when the save may go on; else a page that asks to reload or save anyway (K3)."""
    from app.services.deck_history import deck_revision
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    rev = request.form.get('rev', type=int)
    if rev is None or request.form.get('force') == '1' or rev >= deck_revision(deck.id):
        return None
    fields = [(k, v) for k, v in request.form.items(multi=True) if k not in ('csrf_token', 'rev', 'force')]
    return render_template('decks/stale.html', deck=deck, fields=fields, action=request.path,
                           rev=deck_revision(deck.id), back=request.referrer or url_for(
                               'decks.deck_overview', deck_id=deck.id))


def _history_redirect(deck_id):
    return redirect(url_for('decks.version_history', deck_id=deck_id))    # the History tab


@bp.route('/<int:deck_id>/history', methods=['GET'], strict_slashes=False)
@login_required
def deck_history(deck_id):
    from app.auth import is_admin
    from app.services.deck_snapshot_service import list_snapshots
    deck = db.get_or_404(Deck, deck_id)
    owner = can_edit(deck, current_user)
    if not (owner or is_admin(current_user)):
        abort(403)
    # The old "compare with now" link of a snapshot goes to the compare page.
    compare_id = request.args.get('compare', type=int)
    if compare_id is not None and owner and any(s.id == compare_id for s in list_snapshots(deck.id)):
        return redirect(url_for('decks.deck_compare', a_deck=deck.id, a_version=f's{compare_id}', b_deck=deck.id))
    # History and Versions are one tab now (design pass).
    return _history_page(deck)


def _history_action(deck_id, action, audit_action, message):
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    try:
        result = action(deck)
        write_audit_log(audit_action, 'Deck', deck.id, f'{audit_action}: {deck.name}')
        db.session.commit()
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
        return None
    flash(message(result))
    return result


def _back_after_history(deck_id):
    """Back to the page the undo/redo button was on (a local /decks/ path), else the history page."""
    target = request.form.get('next') or ''
    if target.startswith('/decks/') and not target.startswith('//'):
        return redirect(target)
    return _history_redirect(deck_id)


@bp.route('/<int:deck_id>/undo', methods=['POST'], strict_slashes=False)
@login_required
def deck_undo(deck_id):
    from app.services.deck_undo_service import undo
    stale = _stale_page(deck_id)
    if stale is not None:
        return stale
    _history_action(deck_id, lambda deck: undo(deck, current_user), 'deck_undo',
                    lambda e: _('Undone: %(what)s', what=(e.data or {}).get('label', '')))
    return _back_after_history(deck_id)


@bp.route('/<int:deck_id>/redo', methods=['POST'], strict_slashes=False)
@login_required
def deck_redo(deck_id):
    from app.services.deck_undo_service import redo
    stale = _stale_page(deck_id)
    if stale is not None:
        return stale
    _history_action(deck_id, lambda deck: redo(deck, current_user), 'deck_redo',
                    lambda e: _('Redone: %(what)s', what=(e.data or {}).get('label', '')))
    return _back_after_history(deck_id)


# --- The "Change history" popup (design pass): the latest changes with an undo button each; an undone change is
# marked as deprecated and gets a redo button. Owner only. The popup is a fragment loaded when it opens. ---

def _changes_fragment(deck):
    from app.services.deck_undo_service import change_list
    rows = change_list(deck.id)
    names = {u.id: u.username for u in db.session.scalars(
        sa.select(models.User).where(models.User.id.in_({r['user_id'] for r in rows if r['user_id']})))}
    for row in rows:
        row['user'] = names.get(row['user_id'], '')
    return render_template('decks/_changes.html', deck=deck, rows=rows)


@bp.route('/<int:deck_id>/changes', methods=['GET'], strict_slashes=False)
@login_required
def deck_changes(deck_id):
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    return _changes_fragment(deck)


def _changes_action(deck_id, action, audit_action, message):
    """Run an undo or redo from the popup and answer with JSON (the popup reloads its list)."""
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    event_id = request.form.get('event_id', type=int)
    if event_id is None:
        return jsonify({'ok': False, 'message': _('This change can no longer be undone.')}), 400
    try:
        steps = action(deck, current_user, event_id)
        write_audit_log(audit_action, 'Deck', deck.id, f'{audit_action}: {deck.name} ({steps})')
        db.session.commit()
    except DeckEditError as error:
        db.session.rollback()
        return jsonify({'ok': False, 'message': str(error)}), 409
    return jsonify({'ok': True, 'steps': steps, 'message': message(steps)})


@bp.route('/<int:deck_id>/changes/undo', methods=['POST'], strict_slashes=False)
@login_required
def deck_changes_undo(deck_id):
    from app.services.deck_undo_service import undo_single
    return _changes_action(deck_id, undo_single, 'deck_undo', lambda _n: _('The change was undone.'))


@bp.route('/<int:deck_id>/changes/redo', methods=['POST'], strict_slashes=False)
@login_required
def deck_changes_redo(deck_id):
    from app.services.deck_undo_service import redo_single
    return _changes_action(deck_id, redo_single, 'deck_redo', lambda _n: _('The change was redone.'))


@bp.route('/<int:deck_id>/history/restore/<int:event_id>', methods=['POST'], strict_slashes=False)
@login_required
def deck_restore_state(deck_id, event_id):
    from app.services.deck_undo_service import restore_to
    stale = _stale_page(deck_id)
    if stale is not None:
        return stale
    _history_action(deck_id, lambda deck: restore_to(deck, current_user, event_id), 'deck_restore_state',
                    lambda n: ngettext('%(num)s change undone.', '%(num)s changes undone.', n))
    return _history_redirect(deck_id)


@bp.route('/<int:deck_id>/snapshots', methods=['POST'], strict_slashes=False)
@login_required
def deck_snapshot_create(deck_id):
    from app.services.deck_snapshot_service import create_snapshot
    _history_action(deck_id,
                    lambda deck: create_snapshot(deck, current_user, request.form.get('name'),
                                                 request.form.get('note')),
                    'deck_snapshot_create', lambda s: _('Snapshot "%(name)s" saved.', name=s.name))
    return _history_redirect(deck_id)


@bp.route('/<int:deck_id>/snapshots/<int:snapshot_id>/rename', methods=['POST'], strict_slashes=False)
@login_required
def deck_snapshot_rename(deck_id, snapshot_id):
    from app.services.deck_snapshot_service import rename_snapshot
    _history_action(deck_id,
                    lambda deck: rename_snapshot(deck, current_user, snapshot_id, request.form.get('name'),
                                                 request.form.get('note')),
                    'deck_snapshot_rename', lambda s: _('Snapshot renamed.'))
    return _history_redirect(deck_id)


@bp.route('/<int:deck_id>/snapshots/<int:snapshot_id>/delete', methods=['POST'], strict_slashes=False)
@login_required
def deck_snapshot_delete(deck_id, snapshot_id):
    from app.services.deck_snapshot_service import delete_snapshot
    _history_action(deck_id, lambda deck: delete_snapshot(deck, current_user, snapshot_id),
                    'deck_snapshot_delete', lambda name: _('Snapshot "%(name)s" deleted.', name=name))
    return _history_redirect(deck_id)


@bp.route('/<int:deck_id>/snapshots/<int:snapshot_id>/restore', methods=['POST'], strict_slashes=False)
@login_required
def deck_snapshot_restore(deck_id, snapshot_id):
    from app.services.deck_snapshot_service import restore_snapshot
    stale = _stale_page(deck_id)
    if stale is not None:
        return stale
    _history_action(deck_id, lambda deck: restore_snapshot(deck, current_user, snapshot_id),
                    'deck_snapshot_restore',
                    lambda n: ngettext('Snapshot restored: %(num)s card line.',
                                       'Snapshot restored: %(num)s card lines.', n))
    return _history_redirect(deck_id)


# --- Import, export and sync (spec S8). Login-protected; the services check ownership and the
# privacy rule. Imports and sync checks are rate-limited (K9). ---

from app import limiter  # noqa: E402


@bp.route('/<int:deck_id>/export', methods=['GET'], strict_slashes=False)
@login_required
def deck_export(deck_id):
    """Download the card list. Marks, finish, language and tags only for the owner (answer Q3)."""
    from flask import Response
    from app.services.decklist_export_service import export_deck
    deck = db.get_or_404(Deck, deck_id)
    _require_card_access(deck)
    content, filename, mimetype = export_deck(deck, request.args.get('format', 'text'),
                                              request.args.get('boards', 'counted'),
                                              owner=can_edit(deck, current_user))
    return Response(content, mimetype=f'{mimetype}; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"'})


def _import_form_values():
    """The posted list: an uploaded text file wins over the text field. Size is checked later."""
    from app.services.decklist_import_service import MAX_TEXT_BYTES
    text = request.form.get('decklist', '')
    upload = request.files.get('file')
    if upload is not None and upload.filename:
        text = upload.read(MAX_TEXT_BYTES + 1).decode('utf-8', errors='replace')
    return {'text': text, 'mode': request.form.get('mode', 'add'),
            'snapshot': request.form.get('snapshot') == 'on'}


@bp.route('/<int:deck_id>/import/preview', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('60/hour')
def deck_import_preview(deck_id):
    from app.services.decklist_import_service import build_preview
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    values = _import_form_values()
    try:
        preview = build_preview(deck, current_user, values['text'], values['mode'])
    except DeckEditError as error:
        flash(str(error))
        return redirect(url_for('decks.deck_cards_edit', deck_id=deck_id))
    return render_template('decks/import_preview.html', deck=deck, preview=preview, text=values['text'],
                           mode=values['mode'])


@bp.route('/<int:deck_id>/import/apply', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('20/hour')
def deck_import_apply(deck_id):
    from app.services.decklist_import_service import apply_import
    stale = _stale_page(deck_id)
    if stale is not None:
        return stale
    values = _import_form_values()
    choices = {int(k[7:]): v for k, v in request.form.items() if k.startswith('choice_') and k[7:].isdigit()}
    snapshot_name = None
    if values['snapshot']:
        from app.formatting import format_date
        from datetime import date
        snapshot_name = _('Before import %(date)s', date=format_date(date.today()))

    def action(deck):
        return apply_import(deck, current_user, values['text'], values['mode'], choices, snapshot_name)

    _run_card_edit(deck_id, action, 'deck_cards_import',
                   lambda r: _('Imported: %(added)s new lines, %(merged)s changed, %(kept)s kept, '
                               '%(unknown)s not recognised.', **r))
    return redirect(url_for('decks.deck_cards_edit', deck_id=deck_id))


@bp.route('/<int:deck_id>/sync', methods=['GET'], strict_slashes=False)
@login_required
@limiter.limit('30/hour')
def deck_sync_check(deck_id):
    """Check a linked deck's source and show the difference. Nothing is saved."""
    from app.services.deck_sync_service import check
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    try:
        result = check(deck, current_user)
    except DeckEditError as error:
        flash(str(error))
        return redirect(url_for('decks.deck_overview', deck_id=deck_id))
    finally:
        db.session.rollback()            # the check resolves printings only; nothing to keep
    return render_template('decks/sync.html', deck=deck, result=result)


@bp.route('/<int:deck_id>/sync', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('30/hour')
def deck_sync_apply(deck_id):
    from app.services.deck_sync_service import apply
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    try:
        result = apply(deck, current_user)
        write_audit_log('deck_reload', 'Deck', deck.id, f'Synced deck from its link: {deck.name}')
        db.session.commit()
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
        return redirect(url_for('decks.deck_overview', deck_id=deck_id))
    diff = result['diff']
    flash(_('Synced: %(added)s added, %(removed)s removed, %(changed)s changed; %(marks)s collection marks kept.',
            added=len(diff['added']), removed=len(diff['removed']), changed=len(diff['changed']),
            marks=result['marks_restored']))
    return redirect(url_for('decks.deck_overview', deck_id=deck_id))


@bp.route('/<int:deck_id>/optimize-printings', methods=['POST'], strict_slashes=False)
@login_required
def deck_optimize_printings(deck_id):
    """Printing optimizer (owner): every unmarked card gets an owned printing, one undo step."""
    from app.services.printing_optimizer_service import optimize_printings
    deck = db.get_or_404(Deck, deck_id)
    if not can_edit(deck, current_user):
        abort(403)
    try:
        result = optimize_printings(deck, current_user)
        db.session.commit()
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
        return redirect(url_for('decks.deck_overview', deck_id=deck_id))
    if result['changed']:
        flash(_('Printings optimized: %(changed)s cards changed; %(free)s with a free copy, %(no_copy)s without a '
                'free copy, %(not_owned)s not owned.', **result))
    else:
        flash(_('Nothing to optimize: every unmarked card already has the best owned printing.'))
    return redirect(url_for('decks.deck_overview', deck_id=deck_id))
