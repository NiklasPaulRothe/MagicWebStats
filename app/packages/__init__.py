from flask import Blueprint

bp = Blueprint('packages', __name__, url_prefix='/packages')

from app.packages import routes  # noqa: E402,F401
