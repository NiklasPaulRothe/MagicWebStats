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
    N_('This card is not in any of your decks.'),
    N_('This deck uses a different printing'),
    N_('Card not found'),
    N_('Could not load card'),
    N_('No printings available.'),
    N_('Loading printings…'),
    N_('Could not load printings'),
    N_('Could not change printing'),
    N_('Please enter a card name.'),
    N_('Could not load printings.'),
    N_('Choose the printing of %(name)s (%(count)s)'),
    N_('Amount must be a whole number between 1 and %(max)s.'),
    N_('The card could not be added.'),
    N_('Replace your whole collection (%(total)s cards) with this file?'),
    N_('Choose "Add to collection" to keep your current cards.'),
    N_('In deck — a real copy is allocated'),
    N_('In deck — not enough matching copies in your collection'),
    N_('Proxy'),
    N_('Available — you own a free matching copy'),
    N_('Owned, but every matching copy is used in a deck'),
    N_('Owned in a different printing'),
    N_('Not owned'),
    N_('Remove whole stack (×%(count)s)'),
    N_('Remove whole stack'),
    N_('Remove all %(count)s copies of this stack from your collection?'),
    N_('Unexpected server response (HTTP %(status)s).'),
    N_('Likelihood of Appearance (%)'),
    N_('Average per Table'),
    N_('Average Decks per Table'),
    N_('Deck Usage (%)'),
    N_('Decks Using Color (%)'),
    N_('Games per Turn Count'),
    N_('Games by Turn Count'),
    N_('Turn Count'),
    N_('Number of Games'),
    N_('Turn of First Ko'),
    N_('Turn of First KO'),
    N_('KO Turn Count'),
    N_('Final Blow Distribution'),
    N_('First KO Distribution'),
    N_('Please enter a folder name.'),
    N_('Could not create folder.'),
    N_('Folder'),
    N_('No other folders on this page.'),
    N_('Hide personal details'),
    N_('Show personal details'),
    N_('Hide personal details for %(date)s'),
    N_('Show personal details for %(date)s'),
    N_('No data'),
    N_('Error'),
    N_('Update failed'),
    N_('Deselect All'),
    N_('Select All'),
    N_('Showing %(shown)s of %(total)s decks (page %(page)s of %(pages)s)'),
    N_('— no decks —'),
    N_('No archived decks'),
    N_('No active decks'),
    N_('%(num)s archived deck'),
    N_('%(num)s archived decks'),
    N_('%(num)s active deck'),
    N_('%(num)s active decks'),
    N_('%(num)s game'),
    N_('%(num)s games'),
    N_('%(num)s win'),
    N_('%(num)s wins'),
    N_('%(rate)s% winrate'),
    N_('last game %(date)s'),
    N_('Edit deck'),
    N_('Edit %(name)s'),
    N_('%(share)s of games'),
    N_('Last played %(date)s'),
    N_('Not played yet'),
    N_('No decks match your search.'),
    N_('No archived decks.'),
    N_('No active decks yet.'),
    N_('Descending'),
    N_('Ascending'),
    N_('Fetching the latest card list from the deck link…'),
    N_('Your session expired or you are not allowed to reload this deck. Reload the page and sign in again.'),
    N_('The server returned an unexpected response (HTTP %(status)s). The deck was not reloaded.'),
    N_('White'),
    N_('Blue'),
    N_('Black'),
    N_('Red'),
    N_('Green'),
    N_('Name is required'),
    N_('Error adding player'),
    N_('Network error'),
    N_('Name, Commander, Player, and Color Identity are required'),
    N_('Error adding deck'),
    N_('%(num)s pod'),
    N_('%(num)s pods'),
    N_('Could not load the players. Reload the page to try again.'),
    N_('Player %(num)s'),
    N_('Player %(num)s…'),
    N_('Remove this player'),
    N_('Remove player %(num)s'),
    N_('Deck (optional)'),
    N_('+ Add player (%(num)s seat left)'),
    N_('+ Add player (%(num)s seats left)'),
    N_('All seats taken'),
    N_('Specific deck for %(name)s'),
    N_('Auto: best fit from their pool'),
    N_('Own decks'),
    N_('Borrow from %(name)s'),
    N_('Borrowed · %(name)s'),
    N_('Back to auto'),
    N_('Clear chosen deck'),
    N_('⚠ Chosen decks differ by %(diff)s Elo.'),
    N_('%(high)s %(highRating)s vs %(low)s %(lowRating)s'),
    N_('Something went wrong.'),
    N_('Could not reach the server.'),
    N_('No pods could be built from these choices.'),
    N_('Spread %(spread)s · out of range'),
    N_('Spread %(spread)s'),
    N_('Pod %(num)s'),
    N_('mean %(mean)s'),
    N_('· borrowed'),
    N_('Pod %(num)s (spread %(spread)s, mean %(mean)s)'),
    N_('[borrowed from %(name)s]'),
    N_('Copied'),
    N_('Copy as text'),
    N_('Reactivate'),
    N_('Unrated: fewer than 5 counted games'),
    N_('Current deck Elo'),
    N_('Elo'),
]


def js_catalog() -> dict[str, str]:
    """Translated JavaScript messages, keyed by their English id."""
    return {m: gettext(m) for m in JS_MESSAGES}
