"""Trade lists (spec S13). Every route needs a login; other users' lists answer 404 unless they are visible."""
from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db, limiter
from app.i18n import _
from app.models import Player
from app.services import trade_service as svc
from app.services.audit import write_audit_log
from app.trade import bp


@bp.before_request
def _parked():
    """Trading is parked until it is refined (config ENABLE_TRADING, off): every trade page answers 404."""
    if not current_app.config.get('ENABLE_TRADING'):
        abort(404)


def _own_player():
    if current_user.player_id is None:
        abort(400)
    return current_user.player_id


def _back(default='trade.index'):
    back = request.form.get('back') or ''
    if back.startswith('/') and not back.startswith('//'):
        return back
    return url_for(default)


def _run(action, success, audit=None):
    """Run one change; commit and flash ``success`` or roll back and flash the error."""
    try:
        result = action()
        if audit:
            write_audit_log(*audit(result))
        db.session.commit()
    except svc.TradeError as error:
        db.session.rollback()
        flash(str(error), 'error')
    else:
        flash(success(result) if callable(success) else success, 'success')


@bp.route('/', methods=['GET'], strict_slashes=False)
@login_required
def index():
    """The owner's trade list and want list, the visibility switch, and the lists of other users."""
    player_id = _own_player()
    rows = svc.trade_rows(player_id, owner=True)
    wants = svc.want_rows(player_id, owner=True)
    return render_template('trade/index.html', rows=rows, totals=svc.totals(rows), wants=wants,
                           others=svc.visible_users(current_user), max_lines=svc.TRADE_LINES_MAX)


@bp.route('/visibility', methods=['POST'])
@login_required
def visibility():
    visible = request.form.get('visible') == '1'
    svc.set_visible(current_user, visible)
    write_audit_log('trade_visibility', 'User', current_user.id,
                    'Trade lists visible to other users' if visible else 'Trade lists hidden')
    db.session.commit()
    flash(_('Your trade list and offered want list are now visible to every logged-in user.') if visible
          else _('Your trade list and want list are now private.'), 'success')
    return redirect(_back())


@bp.route('/entry/<int:entry_id>', methods=['POST'])
@login_required
def set_count(entry_id):
    """Offer a number of the entry's copies for trade (0 removes it from the list)."""
    player_id = _own_player()
    _run(lambda: svc.set_for_trade(player_id, entry_id, request.form.get('count')),
         _('The trade list was saved.'),
         lambda entry: ('trade_set', 'PlayerCollectionCard', entry.id,
                        f'{entry.name}: {svc.effective(entry)} for trade'))
    return redirect(_back())


@bp.route('/entry/<int:entry_id>/traded', methods=['POST'])
@login_required
@limiter.limit('120/hour')
def traded(entry_id):
    """Copies were traded away: they leave the collection and the trade list."""
    player_id = _own_player()
    _run(lambda: svc.traded_away(player_id, entry_id, request.form.get('count')),
         lambda r: _('%(n)s copies of %(name)s were removed from your collection.', n=r['copies'], name=r['name']),
         lambda r: ('trade_traded_away', 'PlayerCollectionCard', entry_id, f"{r['name']}: {r['copies']} traded away"))
    return redirect(_back())


@bp.route('/extras', methods=['GET'])
@login_required
def extras():
    """Preview of the extras that would go on the trade list; the owner removes rows before saving."""
    return render_template('trade/extras.html', plan=svc.extras_plan(_own_player()))


@bp.route('/extras', methods=['POST'])
@login_required
@limiter.limit('30/hour')
def extras_apply():
    player_id = _own_player()
    chosen = request.form.getlist('oracle_id')
    if not chosen:
        flash(_('Nothing was selected.'), 'error')
        return redirect(url_for('trade.extras'))
    _run(lambda: svc.apply_extras(player_id, chosen),
         lambda r: _('%(copies)s copies of %(cards)s cards were put on your trade list.',
                     copies=r['copies'], cards=r['cards']),
         lambda r: ('trade_extras', 'Player', player_id, f"{r['cards']} cards, {r['copies']} copies"))
    return redirect(url_for('trade.index'))


@bp.route('/offered', methods=['POST'])
@login_required
def offered():
    """Which wishlist items other users see: the checked ones are offered, the others of the list are not."""
    player_id = _own_player()
    shown = request.form.getlist('shown_id')
    checked = set(request.form.getlist('offered_id'))
    on = [i for i in shown if i in checked]
    off = [i for i in shown if i not in checked]
    svc.set_offered(player_id, on, True)
    svc.set_offered(player_id, off, False)
    write_audit_log('trade_offered', 'Player', player_id, f'{len(on)} offered, {len(off)} hidden')
    db.session.commit()
    flash(_('The want list was saved.'), 'success')
    return redirect(url_for('trade.index'))


@bp.route('/of/<int:player_id>', methods=['GET'])
@login_required
def of(player_id):
    """Another player's trade list and offered want list, read only. 404 unless they made them visible."""
    owner = svc.user_of_player(player_id)
    if not svc.may_see(owner, current_user):
        abort(404)
    own = owner.id == current_user.id
    if own:
        return redirect(url_for('trade.index'))
    player = db.session.get(Player, player_id)
    rows = svc.trade_rows(player_id, owner=False)
    return render_template('trade/of.html', player=player, owner=owner, rows=rows, totals=svc.totals(rows),
                           wants=svc.want_rows(player_id, owner=False), hidden=not owner.trade_visible)


@bp.route('/matches', methods=['GET'])
@login_required
def matches():
    return render_template('trade/matches.html', matches=svc.matches(current_user))
