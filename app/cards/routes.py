from urllib.parse import urlencode

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import and_, or_

from app import db, limiter
from app.cards import bp
from app.models import Deck, Player
from app.services.deck_edit_service import visible_deck_ids_clause
from app.services.stats_service import get_card_usage_counts

# --- CSRF Audit (Requirement 16.1) ---
# This module has no POST endpoints. No CSRF concerns.
# ---


@bp.route('/cardmeta', methods=['GET'])
@login_required
def card_meta():
    cards = get_card_usage_counts(current_user)

    # Deck list for the sidebar: active decks with a loaded decklist
    # (Archidekt-, Moxfield- or ManaBox-sourced)
    rows = (
        db.session.query(Deck.name, Deck.commander, Player.name)
        .join(Player, Player.id == Deck.player_id)
        .filter(and_(
            or_(Deck.decksite.contains('archidekt'), Deck.decksite.contains('moxfield'),
                Deck.decksite.contains('manabox')),
            Deck.active == True,  # noqa: E712
            visible_deck_ids_clause(current_user),
        ))
        .all()
    )
    deck_list = [
        {'name': name, 'commander': commander, 'player': player_name}
        for name, commander, player_name in rows
    ]
    deck_count = len(deck_list)

    return render_template('cards/show.html', cards=cards, decks=deck_list, count=deck_count)


# --- Card search (spec S7). Every route is login-protected; searches are rate-limited (K9). ---

def page_urls(path, args, page, pages):
    """(previous, next) URLs of a result list, keeping every other argument."""
    def url(number):
        values = {k: v for k, v in args.lists() if k != 'page'}
        values['page'] = [str(number)]
        return path + '?' + urlencode(values, doseq=True)
    return (url(page - 1) if page > 1 else None, url(page + 1) if page < pages else None)


def search_context(args, *, deck=None, page_size=None):
    """Filters, options and (when the form was sent) one page of results for templates.

    The name field may use the search syntax (``t:creature c:g mv<=3``); ``query`` is the line as typed,
    ``filters`` what it means. ``page_size`` shortens the list (the panel beside the deck's cards)."""
    from app.services.card_search_service import (PAGE_SIZE, clean_filters, clean_options, expand_query,
                                                  request_values, search)
    from app.services.search_preset_service import default_filters, list_presets
    from app.services.search_preset_service import get_preset
    from app.services.deck_edit_service import DeckEditError
    sent = args.get('s') == '1'
    values = request_values(args)
    query = values.get('name') if isinstance(values.get('name'), str) else ''
    filters = clean_filters(expand_query(values)) if sent else default_filters(current_user, deck)
    # What the filter fields show: only what was set in them (the search line's keys stay in the line).
    form_filters = clean_filters(values) if sent else filters
    preset_id = args.get('preset', type=int)
    if preset_id is not None:          # "apply this preset": its filters, searched right away
        try:
            filters, sent = clean_filters(expand_query(get_preset(current_user, preset_id).filters)), True
        except DeckEditError:
            abort(404)
        form_filters = filters
        query = filters.get('name', '')
    if not sent:
        query = filters.get('name', '')
    options = clean_options(values)
    result = None
    prev_url = next_url = None
    if sent:
        result = search(filters, options, player_id=getattr(current_user, 'player_id', None), deck=deck,
                        page_size=page_size or PAGE_SIZE)
        prev_url, next_url = page_urls(request.path, args, result['page'], result['pages'])
    return {'filters': filters, 'options': options, 'result': result, 'prev_url': prev_url,
            'next_url': next_url, 'presets': list_presets(current_user, deck), 'query': query,
            'form_filters': form_filters,
            'has_player': getattr(current_user, 'player_id', None) is not None,
            'search_deck': deck, 'here': request.full_path.rstrip('?')}


@bp.route('/cards/search', methods=['GET'])
@login_required
@limiter.limit('60/minute')
def card_search():
    deck = None
    deck_id = request.args.get('deck_id', type=int)
    if deck_id is not None:
        deck = db.get_or_404(Deck, deck_id)
        if deck.player_id != getattr(current_user, 'player_id', None):
            abort(403)          # the deck context (warnings, presets) is the owner's
    return render_template('cards/search.html', **search_context(request.args, deck=deck))


def _preset_deck():
    deck_id = request.form.get('deck_id', type=int)
    if deck_id is None:
        return None
    deck = db.get_or_404(Deck, deck_id)
    if deck.player_id != getattr(current_user, 'player_id', None):
        abort(403)
    return deck


def _back(default):
    target = request.form.get('back') or ''
    if (target.startswith('/cards/search') or target.startswith('/decks/')) and not target.startswith('//'):
        return redirect(target)
    return redirect(default)


@bp.route('/cards/search/presets', methods=['POST'])
@login_required
def card_search_preset_save():
    from app.i18n import _
    from app.services.card_search_service import expand_query, request_values
    from app.services.deck_edit_service import DeckEditError
    from app.services.search_preset_service import save_preset
    deck = _preset_deck() if request.form.get('scope') == 'deck' else None
    try:
        preset = save_preset(current_user, request.form.get('preset_name'),
                             expand_query(request_values(request.form)),
                             deck=deck, make_default=request.form.get('make_default') == 'on')
        db.session.commit()
        flash(_('Preset "%(name)s" saved.', name=preset.name))
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
    return _back(url_for('cards.card_search'))


@bp.route('/cards/search/presets/<int:preset_id>/default', methods=['POST'])
@login_required
def card_search_preset_default(preset_id):
    from app.i18n import _
    from app.services.deck_edit_service import DeckEditError
    from app.services.search_preset_service import set_default
    try:
        preset = set_default(current_user, preset_id, on=request.form.get('on') != '0')
        db.session.commit()
        flash(_('Default preset changed.') if preset.is_default else _('Default preset cleared.'))
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
    return _back(url_for('cards.card_search'))


@bp.route('/cards/search/presets/<int:preset_id>/delete', methods=['POST'])
@login_required
def card_search_preset_delete(preset_id):
    from app.i18n import _
    from app.services.deck_edit_service import DeckEditError
    from app.services.search_preset_service import delete_preset
    try:
        name = delete_preset(current_user, preset_id)
        db.session.commit()
        flash(_('Preset "%(name)s" deleted.', name=name))
    except DeckEditError as error:
        db.session.rollback()
        flash(str(error))
    return _back(url_for('cards.card_search'))
