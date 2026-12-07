"""Design pass: the deck Settings tab has the look of the other deck pages and keeps every field and action."""
import pytest
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import AuditLog, ColorIdentity, Deck, DeckBoard, DeckEvent, Player, User

MODELS = (AuditLog, DeckEvent, DeckBoard, Deck, User, Player, ColorIdentity)


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()
        user = User(id=1, username='alice', email='a@e.com', player_id=1, active=True, role='user')
        user.set_password('pw')
        _db.session.add_all([user, Player(id=1, name='Alice'), ColorIdentity(name='G', amount=1)])
        _db.session.flush()
        _db.session.add(Deck(id=1, name='Elves', commander='Leader', player_id=1, active=True, color_identity='G',
                             format='Commander'))
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in MODELS:
            _db.session.query(m).delete()
        _db.session.commit()


def _page(app):
    app.test_client_class = FlaskLoginClient
    client = app.test_client(user=_db.session.get(User, 1))
    r = client.get('/decks/1/edit')
    assert r.status_code == 200
    return r.get_data(as_text=True)


def test_the_page_has_the_new_look(app, base):
    html = _page(app)
    assert 'id="ds-page"' in html and 'css/deck_settings.css' in html and 'css/gamead.css' not in html
    assert 'Settings of Elves' in html and 'info-tooltip' not in html


def test_every_field_and_action_is_still_there(app, base):
    html = _page(app)
    for name in ('name', 'decklist', 'visibility', 'status', 'format', 'budget_eur', 'notes', 'primer',
                 'version_comment', 'keep_played_version', 'version_reworked', 'version_patched',
                 'version_changed', 'archive_button', 'confirm_name'):
        assert f'name="{name}"' in html, name
    assert '/decks/1/clone' in html and '/decks/1/delete' in html and '/decks/1/new-commander' not in html
    assert 'id="ds-stats-deck"' in html                  # the statistics deck card (decoupling plan 12.8)
    assert 'class="ds-input"' in html and 'ds-btn ds-primary' in html
