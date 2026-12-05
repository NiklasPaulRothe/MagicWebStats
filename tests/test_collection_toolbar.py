"""Collection toolbar (rail on the left, bar above the cards, chips, bulk strip)."""
from urllib.parse import parse_qs, urlsplit

from app.services.collection_browse_service import clean_filters, filter_chips
from tests.test_collection_browse import _client, base  # noqa: F401  (the fixture)


def test_a_chip_per_active_filter_and_what_goes_when_it_is_removed():
    filters = clean_filters({'rarity': ['mythic', 'rare'], 'colors': ['U', 'R'], 'colors_mode': 'exactly',
                             'status': 'spare', 'price_min': '1', 'price_max': '5', 'count_min': '2',
                             'location': '-', 'tag': ['staple'], 'tag_mode': 'all', 'name': 'bolt'})
    chips = {c['label']: c for c in filter_chips(filters)}
    assert chips['Rarity']['value'] == 'rare, mythic' and chips['Rarity']['drop'] == ['rarity']   # the order of RARITIES
    assert chips['Colors']['value'] == 'UR' and chips['Colors']['drop'] == ['colors', 'colors_mode']
    assert chips['Status']['value'] == 'free copy'
    assert chips['Price']['value'] == '1\u20135 \u20ac' and chips['Count']['value'] == '\u2265 2'
    assert chips['Location']['value'] == 'no location'
    assert chips['Tags']['drop'] == ['tag', 'tag_mode'] and chips['Name']['value'] == 'bolt'
    assert filter_chips({}) == []


def test_the_page_has_the_rail_the_bar_and_the_chips(app, base):
    body = _client(app, 1).get('/collection?rarity=mythic&colors=U&view=table').data.decode()
    assert 'id="cl-rail"' in body and 'id="cl-rail-toggle"' in body and 'id="collection-filters"' in body
    assert 'name="name" form="collection-filters"' in body          # the bar's search belongs to the filter form
    assert 'id="collection-chips"' in body and 'Rarity: mythic' in body and 'Colors: U' in body
    assert 'cl-tabs' not in body                                      # the row of tabs is gone
    for gone in ('/collection/sets', '/collection/locations', '/collection/extras', '/collection/acquire',
                 '/collection/tags'):
        assert gone not in body, gone
    assert 'id="ca-open"' in body
    # The bulk strip belongs to a list with rows (and not to one row per card).
    listed = _client(app, 1).get('/collection?view=table').data.decode()
    assert 'id="cb-strip"' in listed and 'data-cb-action="remove"' in listed


def test_a_chip_removes_only_its_own_filter(app, base):
    import re
    client = _client(app, 1)
    body = client.get('/collection?rarity=mythic&colors=U&colors_mode=including&view=table&sort=price').data.decode()
    urls = re.findall(r'<a class="cl-chip" href="([^"]+)"', body.replace('&amp;', '&'))
    assert len(urls) == 2
    kept = [parse_qs(urlsplit(u).query) for u in urls]
    without_rarity = next(q for q in kept if 'rarity' not in q)
    assert without_rarity['colors'] == ['U'] and without_rarity['view'] == ['table'] and without_rarity['sort'] == ['price']
    without_colors = next(q for q in kept if 'colors' not in q)
    assert 'colors_mode' not in without_colors and without_colors['rarity'] == ['mythic']
    assert client.get(urls[0]).status_code == 200


def test_there_is_no_one_row_per_card_checkbox_but_the_setting_is_kept(app, base):
    client = _client(app, 1)
    plain = client.get('/collection').data.decode()
    assert 'One row per card' not in plain and 'type="checkbox" name="group"' not in plain
    assert 'name="group" value="1" form="collection-filters"' not in plain
    grouped = client.get('/collection?group=1').data.decode()
    assert 'One row per card' not in grouped
    assert '<input type="hidden" name="group" value="1" form="collection-filters">' in grouped


def test_the_table_views_sit_in_a_scrolling_wrapper(app, base):
    client = _client(app, 1)
    for query in ('?view=table', '?group=1'):
        body = client.get('/collection' + query).data.decode()
        assert '<div class="cl-tablewrap">' in body and 'id="collection-grid"' in body, query


def test_a_table_row_stays_a_table_row():
    import os
    css = open(os.path.join(os.path.dirname(__file__), '..', 'app', 'static', 'css', 'collection_toolbar.css'),
               encoding='utf-8').read()
    assert 'table.collection-table tr.collection-card { display: table-row; }' in css


def test_no_chips_without_filters(app, base):
    body = _client(app, 1).get('/collection?view=grid').data.decode()
    assert 'id="collection-chips"' not in body
