"""The formats the site offers for now (owner decision 7.12.2026): Commander (EDH), EDH Lingen, Pauper, Value Vintage
and Canadian Highlander. The other formats stay valid; a deck or package that has one keeps it."""
from app.models import DECK_FORMATS, OFFERED_DECK_FORMATS, offered_formats

OFFERED = ('Commander', 'EDH Lingen', 'Pauper', 'Value Vintage', 'Canadian Highlander')


def test_offered_formats_are_the_five():
    assert OFFERED_DECK_FORMATS == OFFERED
    assert set(OFFERED) <= set(DECK_FORMATS)             # still valid formats
    assert {'Brawl', 'Modern', 'Standard', 'Other'} <= set(DECK_FORMATS)   # kept for later


def test_an_existing_other_format_is_kept_in_the_choice():
    assert offered_formats('Brawl') == OFFERED + ('Brawl',)
    assert offered_formats('Pauper') == OFFERED
    assert offered_formats(None) == OFFERED


def test_new_deck_and_settings_forms_offer_only_the_five(app):
    from app.decks.forms import DeckCreateForm, DeckEditForm
    with app.test_request_context():
        assert [v for v, _label in DeckCreateForm().format.choices] == list(OFFERED)
        assert [v for v, _label in DeckEditForm().format.choices] == list(OFFERED)
