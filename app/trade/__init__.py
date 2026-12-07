from flask import Blueprint

bp = Blueprint('trade', __name__, url_prefix='/trade')

from app.trade import routes  # noqa: E402,F401
