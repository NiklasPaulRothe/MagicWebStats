import os
from dotenv import load_dotenv

basedir = os.path.abspath(os.path.dirname(__file__))
load_dotenv(dotenv_path=os.path.join(basedir, '.env'))


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY')
    if not SECRET_KEY:
        raise RuntimeError(
            "SECRET_KEY environment variable is not set. "
            "The application cannot start without a secret key."
        )
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL', '').replace(
        'postgres://', 'postgresql://')
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,
        'pool_size': 5,
        'pool_recycle': 300,
    }
    SESSION_COOKIE_DOMAIN = False
    PERSONAL_STATS_USERNAME = os.environ.get('PERSONAL_STATS_USERNAME', 'Niklas')
    DB_SCHEMA = os.environ.get('DB_SCHEMA', 'magic_stats_owner')
    # Deck comments are hidden for now (owner decision); True shows them and the menu entry again.
    SHOW_COMMENTS = False
    # Trading (S13 trade lists) is built but parked until it is refined (docs/deckbuilder-planned-later.md).
    # False: the /trade pages answer 404 and every link to them is hidden; the data stays.
    ENABLE_TRADING = False
    # Collection pages that are built but not needed for now (owner decision, design pass): set completion,
    # locations and extras (ENABLE_COLLECTION_EXTRAS), the wishlist and the acquire lists (ENABLE_ACQUIRE).
    # False: their pages and actions answer 404 and every link to them is hidden; code and data stay.
    ENABLE_COLLECTION_EXTRAS = False
    ENABLE_ACQUIRE = False


class TestingConfig:
    """Configuration for testing and local development (SQLite in-memory)."""

    TESTING = True
    SECRET_KEY = "test-secret-key"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    WTF_CSRF_ENABLED = False
    SESSION_COOKIE_DOMAIN = False
    PERSONAL_STATS_USERNAME = 'Niklas'
    DB_SCHEMA = 'magic_stats_owner'
