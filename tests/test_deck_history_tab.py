"""History tab (design pass): versions, snapshots and recent changes in one tab, and the compare page in the style of
Archidekt (three columns grouped by type, snapshots as a side)."""
import sqlalchemy as sa

from app import db as _db
from app.models import DeckSnapshot
from tests.test_deck_undo import _add, _client, base  # noqa: F401  (the fixture)


def test_one_history_tab_and_no_change_history_button(app, base):
    html = _client(app, 1).get('/decks/1/versions').get_data(as_text=True)
    hub = html.split('class="hub-tabs"')[1].split('</nav>')[0]
    assert '>History</a>' in hub and '>Versions<' not in hub and 'hub-changes-open' not in hub
    assert 'hub-tab is-active" href="/decks/1/versions"' in hub
    assert 'id="hp-versions"' in html and 'id="snapshots"' in html and 'id="hp-changes"' in html
    # Recent changes are closed by default.
    assert '<details class="hp-card hp-changes" id="hp-changes"' in html and 'hp-changes" open' not in html


def test_a_snapshot_is_a_side_of_the_compare_page(app, base):
    client = _client(app, 1)
    _add()
    assert client.post('/decks/1/snapshots', data={'name': 'Before'}).status_code == 302
    snap = _db.session.scalar(sa.select(DeckSnapshot))
    _add('Lightning Bolt')
    html = client.get(f'/decks/compare?a_deck=1&a_version=s{snap.id}&b_deck=1').get_data(as_text=True)
    assert 'id="dc-result"' in html and 'class="dc-columns"' in html
    only_b = html.split('dc-col dc-col-b')[1]
    assert 'Lightning Bolt' in only_b                               # added since the snapshot
    assert f'value="s{snap.id}" selected' in html                     # the snapshot is offered and chosen
    assert 'Before' in html


def test_snapshots_are_for_the_owner_only(app, base):
    # Flask-Login keeps the first user of a test, so the owner's snapshot is made without a client.
    from app.services.deck_snapshot_service import create_snapshot
    from tests.test_deck_undo import _deck, _u
    snap = create_snapshot(_deck(), _u(1), 'Mine', None)
    _db.session.commit()
    # An admin may see the cards, but not compare the owner's snapshots.
    assert _client(app, 4).get(f'/decks/compare?a_deck=1&a_version=s{snap.id}&b_deck=1').status_code == 403
    assert f'value="s{snap.id}"' not in _client(app, 4).get('/decks/compare?a_deck=1&b_deck=1').get_data(as_text=True)


def test_the_compare_page_has_the_summary_and_the_switch(app, base):
    _add()
    html = _client(app, 1).get('/decks/compare?a_deck=1&b_deck=1').get_data(as_text=True)
    assert 'id="dc-price"' in html and 'id="dc-identical"' in html and 'class="dc-seg"' in html
    assert 'class="dc-same"' in html and 'class="dc-same" open' not in html      # the same cards are folded
    assert 'class="dc-same" open' in _client(app, 1).get('/decks/compare?a_deck=1&b_deck=1&all=1').get_data(as_text=True)


def test_the_columns_list_their_cards(app, base):
    """A group's cards were called ``items``, which a template reads as the dict's own method (500 error)."""
    client = _client(app, 1)
    client.post('/decks/1/snapshots', data={'name': 'Empty'})
    snap = _db.session.scalar(sa.select(DeckSnapshot))
    _add()
    _add('Lightning Bolt')
    r = client.get(f'/decks/compare?a_deck=1&a_version=s{snap.id}&b_deck=1&all=1')
    assert r.status_code == 200
    only_b = r.get_data(as_text=True).split('dc-col dc-col-b')[1]
    assert only_b.count('<li class="dc-card"') == 2 and 'Forest' in only_b and 'Lightning Bolt' in only_b
