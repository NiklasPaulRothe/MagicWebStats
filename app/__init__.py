
import logging

from flask import Flask
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFProtect

from config import Config
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager

db = SQLAlchemy()
login = LoginManager()
login.login_view = 'auth.login'
limiter = Limiter(key_func=get_remote_address)
csrf = CSRFProtect()


def create_app(config_class=Config):
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)
    login.init_app(app)
    limiter.init_app(app)
    csrf.init_app(app)

    from app.main import bp as main_bp
    app.register_blueprint(main_bp)

    from app.errors import bp as errors_bp
    app.register_blueprint(errors_bp)

    from app.auth import bp as auth_bp
    app.register_blueprint(auth_bp, url_prefix='/auth')

    from app.stats import bp as stats_bp
    app.register_blueprint(stats_bp)

    from app.api import bp as api_bp
    app.register_blueprint(api_bp, url_prefix='/api')

    from app.decks import bp as decks_bp
    app.register_blueprint(decks_bp, url_prefix='/decks')

    from app.third_party_data import bp as third_party_bp
    app.register_blueprint(third_party_bp)

    from app.cards import bp as cards_bp
    app.register_blueprint(cards_bp)

    from app.collection import bp as collection_bp
    app.register_blueprint(collection_bp)

    from app.tools import bp as tools_bp
    app.register_blueprint(tools_bp)

    # Expose role-capability helpers to all templates so the sidebar can gate
    # the MANAGE (maintainer+) and ADMIN (admin-only) groups without each view
    # passing flags in. See app/auth for the role hierarchy.
    from app.auth import is_admin, is_maintainer

    @app.context_processor
    def inject_role_helpers():
        from flask_login import current_user
        return {
            'is_admin': is_admin(current_user),
            'is_maintainer': is_maintainer(current_user),
        }

    return app
