"""The sidebar menu: Playgroup (Dashboard …), Personal stats, Deckbuilding, Manage (Backup for everyone; games for
maintainers and admins)."""
import re

import pytest
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import Player, User


@pytest.fixture()
def base(app):
    with app.app_context():
        for m in (User, Player):
            _db.session.query(m).delete()
        _db.session.add_all([Player(id=1, name="Alice"), Player(id=2, name="Mia")])
        for uid, name, role, player in ((1, "alice", "user", 1), (2, "mia", "maintainer", 2),
                                        (3, "noplayer", "user", None)):
            user = User(id=uid, username=name, email=f"{name}@e.com", player_id=player, active=True, role=role)
            user.set_password("pw")
            _db.session.add(user)
        _db.session.commit()
        yield
        _db.session.rollback()
        for m in (User, Player):
            _db.session.query(m).delete()
        _db.session.commit()


def _menu(app, uid):
    app.test_client_class = FlaskLoginClient
    html = app.test_client(user=_db.session.get(User, uid)).get("/backup/").get_data(as_text=True)
    return html[html.index('id="sidebar"'):html.index('class="sidebar__account"')]


def _group(menu, gid):
    start = menu.index(f'id="nav-group-{gid}"')
    end = menu.find('class="nav-group"', start + 1)
    part = menu[start:end if end != -1 else len(menu)]
    label = re.search(r'nav-group__label">([^<]+)<', part).group(1)
    links = re.findall(r'nav-link__text">([^<]+)<', part)
    return label, links


def test_a_user_sees_the_new_groups(app, base):
    menu = _menu(app, 1)
    assert _group(menu, "playgroup") == ("Playgroup", ["Dashboard", "Players", "Colors", "Decks"])
    assert _group(menu, "stats") == ("Personal stats", ["Profile", "Deck stats"])
    # Trading is parked (ENABLE_TRADING off) until it is refined.
    assert _group(menu, "deckbuilding") == ("Deckbuilding", ["Decks", "Collection", "Card packages"])
    assert _group(menu, "manage") == ("Manage", ["Backup"])
    assert "Yours" not in menu and "My Decks" not in menu and "My Deck Stats" not in menu


def test_a_maintainer_also_manages_the_games(app, base):
    assert _group(_menu(app, 2), "manage") == ("Manage", ["Backup", "Games", "Add Game"])


def test_an_account_without_a_player_has_no_stats_group(app, base):
    menu = _menu(app, 3)
    assert 'id="nav-group-stats"' not in menu and 'id="nav-group-deckbuilding"' in menu
