"""Pages that are built but switched off in config.py: set completion, locations, extras, the wishlist and the
acquire lists. They answer 404, and nothing links to them."""
from contextlib import contextmanager

from tests.test_collection_browse import _client, base  # noqa: F401  (the collection test data)

PARKED_GET = ('/collection/sets', '/collection/locations', '/collection/extras', '/collection/acquire',
              '/collection/acquire/export')
PARKED_POST = ('/collection/locations/rename', '/collection/acquire/add', '/collection/acquire/1',
               '/collection/acquire/selected', '/decks/1/missing/add')


@contextmanager
def parked(app):
    """The pages switched off the way the app ships them (the test data of the other tests switches them on)."""
    before = (app.config.get('ENABLE_COLLECTION_EXTRAS'), app.config.get('ENABLE_ACQUIRE'))
    app.config['ENABLE_COLLECTION_EXTRAS'] = False
    app.config['ENABLE_ACQUIRE'] = False
    try:
        yield
    finally:
        app.config['ENABLE_COLLECTION_EXTRAS'], app.config['ENABLE_ACQUIRE'] = before


def test_parked_pages_answer_404(app, base):
    with parked(app):
        client = _client(app, 1)
        for url in PARKED_GET:
            assert client.get(url).status_code == 404, url
        for url in PARKED_POST:
            assert client.post(url, data={}).status_code == 404, url


def test_the_tags_page_and_the_rest_of_the_collection_stay(app, base):
    with parked(app):
        client = _client(app, 1)
        for url in ('/collection', '/collection/tags', '/collection/export'):
            assert client.get(url).status_code == 200, url


def test_no_link_leads_to_a_parked_page_and_there_is_no_location_filter(app, base):
    with parked(app):
        client = _client(app, 1)
        body = client.get('/collection').data.decode()
        for url in ('/collection/sets', '/collection/locations', '/collection/extras', '/collection/acquire'):
            assert url not in body, url
        rail = body.split('id="cl-rail"')[1].split('</aside>')[0]
        assert 'name="location"' not in rail and 'Location' not in rail
        assert 'Add to wishlist' not in client.get('/decks/1/cards/edit?s=1&name=bolt').data.decode()
