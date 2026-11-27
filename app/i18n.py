"""Translation support (spec S2).

* ``babel`` is the Flask-Babel extension, initialised in ``create_app``.
* ``select_locale`` is the single place that decides the language. It returns
  English for every request today; a user setting or Accept-Language handling
  would change only this function.
* ``JS_MESSAGES`` lists every message id that scripts may look up with
  ``t('...')``. ``js_catalog()`` translates them for ``window.I18N``.

Message ids are the English sentences. Without a catalog entry the id is shown.
"""
from __future__ import annotations

from flask_babel import Babel, gettext, lazy_gettext, ngettext

babel = Babel()

DEFAULT_LOCALE = 'en'

# Re-exported so modules import everything translation related from one place.
_ = gettext
_l = lazy_gettext
__all__ = ['babel', 'select_locale', 'N_', 'JS_MESSAGES', 'js_catalog', 'gettext', 'ngettext',
           'lazy_gettext', '_', '_l', 'DEFAULT_LOCALE']


def select_locale() -> str:
    return DEFAULT_LOCALE


def N_(message: str) -> str:
    """Mark a string for extraction without translating it now."""
    return message


JS_MESSAGES = [
    N_('Could not load data.'),
    N_('Not allowed.'),
    N_('Saving failed.'),
    N_('Error while saving.'),
    N_('Deleting failed.'),
    N_('Error while deleting.'),
    N_('Delete this achievement?'),
    N_('No achievements yet.'),
    N_('Delete achievement'),
    N_('achieved'),
    N_('open'),
]


def js_catalog() -> dict[str, str]:
    """Translated JavaScript messages, keyed by their English id."""
    return {m: gettext(m) for m in JS_MESSAGES}
