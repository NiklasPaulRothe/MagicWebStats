"""Edit one collection entry (design pass): picture and form in groups, your tags to click, no location while
locations are parked."""
import sqlalchemy as sa

from app import db as _db
from app.models import CollectionTag, PlayerCollectionCard
from tests.test_collection_browse import _client, base  # noqa: F401  (the collection test data)


def _bolt():
    return _db.session.scalar(sa.select(PlayerCollectionCard).where(PlayerCollectionCard.name == 'Lightning Bolt'))


def test_the_page_shows_the_card_and_the_form(app, base):
    _db.session.add(CollectionTag(player_id=1, name='Staple'))
    _db.session.commit()
    entry = _bolt()
    html = _client(app, 1).get(f'/collection/entry/{entry.id}/edit').get_data(as_text=True)
    assert 'id="ce2-page"' in html and 'id="ce2-image"' in html and 'https://img/bolt.jpg' in html
    assert '1.00 &euro; each' in html                                         # the current price of one copy
    for field in ('name="move"', 'name="card_id"', 'name="finish"', 'name="condition"', 'name="language"',
                  'name="purchase_price"', 'name="tags"', 'name="notes"'):
        assert field in html, field
    assert 'data-tag="Staple"' in html and 'js/collection_entry.js' in html


def test_no_location_field_while_locations_are_parked_and_the_location_stays(app, base):
    entry = _bolt()
    entry.location = 'Box 3'
    _db.session.commit()
    app.config['ENABLE_COLLECTION_EXTRAS'] = False
    try:
        client = _client(app, 1)
        assert 'name="location"' not in client.get(f'/collection/entry/{entry.id}/edit').get_data(as_text=True)
        r = client.post(f'/collection/entry/{entry.id}/edit', data={
            'move': str(entry.count), 'finish': entry.finish, 'condition': entry.condition,
            'language': entry.language, 'card_id': entry.card_id, 'notes': 'n', 'purchase_price': '',
            'tags': ''})
        assert r.status_code == 302
        _db.session.expire_all()
        assert _db.session.get(PlayerCollectionCard, entry.id).location == 'Box 3'   # kept, not emptied
    finally:
        app.config['ENABLE_COLLECTION_EXTRAS'] = True


def _selected(html, name):
    """The value of the selected option of the select called ``name``."""
    import re
    block = html.split(f'<select name="{name}"')[1].split('</select>')[0]
    return re.findall(r'<option value="([^"]*)"[^>]*\sselected>', block)


def test_every_select_starts_at_the_current_value(app, base):
    elf = _db.session.scalar(sa.select(PlayerCollectionCard).where(PlayerCollectionCard.language == 'DE'))
    html = _client(app, 1).get(f'/collection/entry/{elf.id}/edit').get_data(as_text=True)
    assert 'autocomplete="off"' in html                         # no values put back by the browser
    assert _selected(html, 'finish') == ['Etched'] and _selected(html, 'language') == ['DE']
    assert _selected(html, 'condition') == ['NM'] and _selected(html, 'card_id') == [elf.card_id]


def test_a_value_in_another_case_or_unknown_to_the_list_is_kept(app, base):
    entry = _bolt()
    entry.finish, entry.condition = 'foil', 'Excellent'          # not as the lists write them
    _db.session.commit()
    html = _client(app, 1).get(f'/collection/entry/{entry.id}/edit').get_data(as_text=True)
    assert _selected(html, 'finish') == ['Foil']                  # matched without regard to case
    assert _selected(html, 'condition') == ['Excellent']          # shown as its own option, not swapped for NM
