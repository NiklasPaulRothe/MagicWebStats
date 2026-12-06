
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

    from app.i18n import babel, select_locale, js_catalog
    from app.formatting import format_date, format_datetime, format_eur
    app.config.setdefault('BABEL_DEFAULT_LOCALE', 'en')
    app.config.setdefault('BABEL_DEFAULT_TIMEZONE', 'UTC')
    babel.init_app(app, locale_selector=select_locale)
    app.add_template_filter(format_date, 'date_de')
    app.add_template_filter(format_datetime, 'datetime_de')
    app.add_template_filter(format_eur, 'eur')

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

    from app.backup import bp as backup_bp
    app.register_blueprint(backup_bp)

    from app.packages import bp as packages_bp
    app.register_blueprint(packages_bp)

    from app.trade import bp as trade_bp
    app.register_blueprint(trade_bp)

    # The decklist -> statistics deck sync listens on every session (decoupling plan 12.8, step 3a).
    from app.services import deck_link_service  # noqa: F401

    # Expose role-capability helpers to all templates so the sidebar can gate
    # the MANAGE (maintainer+) and ADMIN (admin-only) groups without each view
    # passing flags in. See app/auth for the role hierarchy.
    from app.auth import is_admin, is_maintainer

    @app.context_processor
    def inject_i18n():
        from flask_babel import get_locale
        locale = get_locale()
        return {
            'html_lang': locale.language if locale else 'en',
            'js_catalog': js_catalog,
        }

    @app.context_processor
    def inject_role_helpers():
        from flask_login import current_user
        return {
            'is_admin': is_admin(current_user),
            'is_maintainer': is_maintainer(current_user),
        }

    @app.context_processor
    def inject_comment_badge():
        """``unread_comments()``: new comments by others on the user's decks (S12b). Counted only when the
        menu is rendered; a failure shows no badge instead of breaking the page."""
        from flask_login import current_user

        def unread_comments():
            try:
                from app.services.deck_comment_service import unread_count
                return unread_count(current_user)
            except Exception:
                app.logger.exception('Counting unread comments failed')
                return 0
        return {'unread_comments': unread_comments}

    return app
