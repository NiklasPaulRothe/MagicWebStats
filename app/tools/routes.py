"""Small helper tools for the playgroup (nav group "Tools").

Every route requires login. The tools only read data.
"""

from flask import jsonify, render_template, request
from flask_login import login_required

from app.services.pod_balancer import PodBalancerError
from app.services.pod_builder_service import get_pod_builder_data, suggest_pods
from app.tools import bp
from app.i18n import _

# --- CSRF Audit ---
# ``pod_suggest`` is a POST that only reads data. It still goes through the
# app-wide CSRFProtect: the page sends the token in the X-CSRFToken header.
# ---


@bp.route('/pods', methods=['GET'])
@login_required
def pod_builder():
    return render_template('tools/pod_builder.html')


@bp.route('/pods/data', methods=['GET'])
@login_required
def pod_data():
    return jsonify(get_pod_builder_data())


@bp.route('/pods/suggest', methods=['POST'])
@login_required
def pod_suggest():
    """Body: {"players": [id, ...], "fixed": {"<player id>": deck_id}, "top_n": 3,
    "preference": "low" | "balanced" | "high"}."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error=_('Invalid request.')), 400
    try:
        player_ids = [int(i) for i in body.get('players', [])]
        raw_fixed = body.get('fixed') or {}
        if not isinstance(raw_fixed, dict):
            raise ValueError
        fixed = {int(k): int(v) for k, v in raw_fixed.items()}
        top_n = int(body.get('top_n', 3))
        preference = body.get('preference') or 'balanced'
        if not isinstance(preference, str):
            raise ValueError
    except (TypeError, ValueError):
        return jsonify(error=_('Invalid request.')), 400

    try:
        pods = suggest_pods(player_ids, fixed, top_n, preference)
    except PodBalancerError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(pods=pods)
