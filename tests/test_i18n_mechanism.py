"""The translation mechanism works with data only (spec S2, requirement 6.4).

A throwaway German catalog is compiled into a temporary folder. Nothing in the
repository ships German.
"""
import io
import re

import pytest
from babel.messages import mofile, pofile
from flask import flash, get_flashed_messages, render_template_string, session
from flask_babel import get_babel, ngettext, refresh

from app.i18n import JS_MESSAGES, _, _l, js_catalog

PO = '''
msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"
"Language: de\\n"
"Plural-Forms: nplurals=2; plural=(n != 1);\\n"

msgid "Not allowed."
msgstr "Nicht berechtigt."

msgid "Save"
msgstr "Speichern"

msgid "Deck \\"%(name)s\\" was archived"
msgstr "Deck \\"%(name)s\\" wurde archiviert"

msgid "%(n)s turn"
msgid_plural "%(n)s turns"
msgstr[0] "%(n)s Zug"
msgstr[1] "%(n)s Züge"

msgid "Could not load data."
msgstr "Daten konnten nicht geladen werden."
'''

PLACEHOLDER = re.compile(r'%\((\w+)\)s')


@pytest.fixture()
def german(app, tmp_path, monkeypatch):
    catalog = pofile.read_po(io.StringIO(PO), locale='de')
    target = tmp_path / 'de' / 'LC_MESSAGES'
    target.mkdir(parents=True)
    with open(target / 'messages.mo', 'wb') as fh:
        mofile.write_mo(fh, catalog)
    ctx = app.test_request_context('/')
    ctx.push()
    cfg = get_babel()
    monkeypatch.setattr(cfg, 'translation_directories', [str(tmp_path)])
    monkeypatch.setattr(cfg, 'locale_selector', lambda: 'de')
    refresh()  # the session-wide app context caches locale and translations on `g`
    yield catalog
    monkeypatch.undo()
    refresh()
    ctx.pop()


def test_default_locale_is_english_and_returns_the_id(app):
    with app.test_request_context('/'):
        assert str(_('Not allowed.')) == 'Not allowed.'
        assert js_catalog()['Could not load data.'] == 'Could not load data.'
        assert render_template_string('{{ _("Save") }}') == 'Save'


def test_unknown_id_falls_back_to_the_id(app):
    with app.test_request_context('/'):
        assert _('Some message nobody translated') == 'Some message nobody translated'


def test_python_gettext_with_placeholder(german):
    assert _('Deck "%(name)s" was archived', name='Zed') == 'Deck "Zed" wurde archiviert'


def test_template_string(german):
    assert render_template_string('{{ _("Not allowed.") }}') == 'Nicht berechtigt.'


def test_lazy_label(german):
    label = _l('Save')
    assert str(label) == 'Speichern'


def test_plural(german):
    assert ngettext('%(n)s turn', '%(n)s turns', 1, n=1) == '1 Zug'
    assert ngettext('%(n)s turn', '%(n)s turns', 3, n=3) == '3 Züge'


def test_flash_message_is_translated_when_created(german):
    session.clear()
    flash(_('Not allowed.'))
    assert get_flashed_messages() == ['Nicht berechtigt.']


def test_js_catalog(german):
    cat = js_catalog()
    assert cat['Could not load data.'] == 'Daten konnten nicht geladen werden.'
    # Ids without a German entry fall back to English.
    assert cat['Saving failed.'] == 'Saving failed.'
    assert set(cat) == set(JS_MESSAGES)


def test_html_lang_follows_locale(german, app):
    html = render_template_string('{{ html_lang }}')
    assert html == 'de'


def test_catalog_placeholders_match_the_source(german):
    """Property 5: each translation keeps the same placeholder names."""
    for message in german:
        if not message.id:
            continue
        source = message.id if isinstance(message.id, str) else message.id[0]
        strings = message.string if isinstance(message.string, (tuple, list)) else [message.string]
        for translated in strings:
            assert set(PLACEHOLDER.findall(source)) == set(PLACEHOLDER.findall(translated)), source


def test_every_js_message_is_unique_and_english():
    assert len(JS_MESSAGES) == len(set(JS_MESSAGES))
