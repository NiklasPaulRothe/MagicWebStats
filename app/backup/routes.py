"""Backup and restore of a user's own data (spec S12a). Every route needs a login.

The uploaded backup waits in a temporary file, keyed by the user, until it is confirmed or cancelled
(the pattern of the collection import, S10b). It is deleted after use and after an hour.
"""
import json
import logging
import os
import re
import time
import uuid

from flask import Response, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db, limiter
from app.auth import ROLE_ADMIN, min_role_required
from app.backup import bp
from app.i18n import _
from app.models import User
from app.services import backup_service, restore_service
from app.services.audit import write_audit_log

logger = logging.getLogger(__name__)
RESTORE_TTL_SECONDS = 3600


def _restore_dir() -> str:
    base = current_app.config.get('COLLECTION_IMPORT_DIR') or os.path.join(
        current_app.instance_path, 'collection_imports')
    path = os.path.join(base, 'restores')
    os.makedirs(path, exist_ok=True)
    return path


def _restore_path(token: str) -> str:
    if not re.fullmatch(r'[0-9a-f]{32}', token or ''):
        abort(404)
    return os.path.join(_restore_dir(), token + '.json')


def _store(text: str, mode: str) -> str:
    directory = _restore_dir()
    now = time.time()
    for name in os.listdir(directory):
        full = os.path.join(directory, name)
        try:
            if now - os.path.getmtime(full) > RESTORE_TTL_SECONDS:
                os.remove(full)
        except OSError:
            pass
    token = uuid.uuid4().hex
    with open(_restore_path(token), 'w', encoding='utf-8') as handle:
        json.dump({'user_id': current_user.id, 'mode': mode, 'text': text}, handle)
    return token


def _load(token: str) -> dict:
    path = _restore_path(token)
    if not os.path.exists(path):
        flash(_('This restore has expired. Please upload the file again.'), 'error')
        abort(redirect(url_for('backup.index')))
    with open(path, encoding='utf-8') as handle:
        stored = json.load(handle)
    if stored.get('user_id') != current_user.id:
        abort(404)
    return stored


def _drop(token: str) -> None:
    try:
        os.remove(_restore_path(token))
    except OSError:
        pass


def _download(user, kind: str, deck_format: str) -> Response:
    if kind == 'zip':
        body = backup_service.build_zip(user, deck_format)
        return Response(body, mimetype='application/zip', headers={
            'Content-Disposition': f'attachment; filename="{backup_service.backup_filename(user, "zip")}"'})
    return Response(backup_service.backup_json(user), mimetype='application/json; charset=utf-8', headers={
        'Content-Disposition': f'attachment; filename="{backup_service.backup_filename(user, "json")}"'})


@bp.route('/', methods=['GET'], strict_slashes=False)
@login_required
def index():
    """Download a backup, or upload one to restore."""
    return render_template('backup/index.html', deck_formats=backup_service.DECK_FILE_FORMATS,
                           has_player=current_user.player_id is not None, max_mb=restore_service.MAX_BYTES // 2 ** 20)


@bp.route('/download', methods=['GET'], strict_slashes=False)
@login_required
@limiter.limit('20/hour')
def download():
    kind = request.args.get('kind', 'json')
    write_audit_log('backup_download', 'User', current_user.id, f'Backup download ({kind})')
    db.session.commit()
    return _download(current_user, kind, request.args.get('deck_format', 'text'))


@bp.route('/user/<int:user_id>/download', methods=['GET'], strict_slashes=False)
@login_required
@min_role_required(ROLE_ADMIN)
@limiter.limit('20/hour')
def download_for_user(user_id):
    """The fallback for an admin: the backup of any user (read only)."""
    user = db.get_or_404(User, user_id)
    kind = request.args.get('kind', 'json')
    write_audit_log('backup_download_admin', 'User', user.id, f'Admin backup download of {user.username} ({kind})')
    db.session.commit()
    return _download(user, kind, request.args.get('deck_format', 'text'))


@bp.route('/restore', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('30/hour')
def restore_upload():
    if current_user.player_id is None:
        flash(_('Your account is not linked to a player yet.'), 'error')
        return redirect(url_for('backup.index'))
    upload = request.files.get('file')
    if upload is None or not upload.filename:
        flash(_('Please choose a backup file.'), 'error')
        return redirect(url_for('backup.index'))
    raw = upload.read(restore_service.MAX_BYTES + 1)
    mode = request.form.get('mode', 'merge')
    try:
        if len(raw) > restore_service.MAX_BYTES:
            raise restore_service.RestoreError(_('The file is too large (at most %(mb)s MB).',
                                                 mb=restore_service.MAX_BYTES // 2 ** 20))
        text = raw.decode('utf-8-sig')
        restore_service.parse(text)
        if mode not in restore_service.MODES:
            raise restore_service.RestoreError(_('Unknown restore mode.'))
    except UnicodeDecodeError:
        flash(_('This file is not a backup of this site.'), 'error')
        return redirect(url_for('backup.index'))
    except restore_service.RestoreError as error:
        flash(str(error), 'error')
        return redirect(url_for('backup.index'))
    return redirect(url_for('backup.restore_preview', token=_store(text, mode)))


@bp.route('/restore/<token>', methods=['GET'], strict_slashes=False)
@login_required
def restore_preview(token):
    stored = _load(token)
    try:
        data = restore_service.parse(stored['text'])
        result = restore_service.preview(current_user, data, stored['mode'])
        db.session.rollback()          # a preview changes nothing
    except restore_service.RestoreError as error:
        _drop(token)
        flash(str(error), 'error')
        return redirect(url_for('backup.index'))
    return render_template('backup/preview.html', token=token, result=result,
                           replace_word=restore_service.REPLACE_WORD)


@bp.route('/restore/<token>/apply', methods=['POST'], strict_slashes=False)
@login_required
@limiter.limit('10/hour')
def restore_apply(token):
    stored = _load(token)
    choices = {k[5:]: v for k, v in request.form.items() if k.startswith('deck_') and k[5:].isdigit()}
    try:
        data = restore_service.parse(stored['text'])
        report = restore_service.apply(current_user, data, stored['mode'], choices, request.form.get('confirm', ''),
                                       stats_decks=request.form.get('stats_decks') == 'y')
        write_audit_log('backup_restore', 'User', current_user.id,
                        f'Restore ({stored["mode"]}): {len(report["created"])} decks new, '
                        f'{len(report["overridden"])} overridden, {len(report["skipped"])} skipped')
        db.session.commit()
    except restore_service.RestoreError as error:
        db.session.rollback()
        flash(str(error), 'error')
        return redirect(url_for('backup.restore_preview', token=token))
    except Exception:
        db.session.rollback()
        logger.exception('Restore failed for user %s', current_user.id)
        flash(_('The restore failed. No changes were saved.'), 'error')
        return redirect(url_for('backup.restore_preview', token=token))
    _drop(token)
    return render_template('backup/done.html', report=report)


@bp.route('/restore/<token>/cancel', methods=['POST'], strict_slashes=False)
@login_required
def restore_cancel(token):
    _load(token)
    _drop(token)
    flash(_('Restore cancelled. Nothing was changed.'), 'success')
    return redirect(url_for('backup.index'))
