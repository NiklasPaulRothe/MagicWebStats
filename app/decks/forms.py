from flask_wtf import FlaskForm
from wtforms.fields.choices import SelectField
from wtforms.fields.simple import StringField, SubmitField, HiddenField, BooleanField, TextAreaField
from wtforms.validators import DataRequired, Optional, ValidationError
import sqlalchemy as sa

from app import db
from app.models import (
    DECK_FORMAT_COMMANDER, DECK_FORMATS, DECK_STATUS_BUILDING, DECK_STATUSES, ColorIdentity, Deck,
    VISIBILITY_PRIVATE, VISIBILITY_SITE,
)
from app.i18n import _, _l, N_

# Status names are marked for translation here and translated when shown.
DECK_STATUS_LABELS = {
    'building': N_('Building'),
    'finished': N_('Finished'),
    'retired': N_('Retired'),
    'on_shelf': N_('On the shelf'),
}

# NOTE: DB queries in form validators is an intentional WTForms pattern.
# Uniqueness checks run during validation to provide immediate user feedback.


class DeckEditForm(FlaskForm):
    current_name = HiddenField()
    name = StringField(_l('Name'), validators=[DataRequired()])
    decklist = StringField(_l('Link'), validators=[Optional()])
    version_comment = TextAreaField(_l('Version Change Comment'), validators=[Optional()])
    submit = SubmitField(_l('Change Deck'))
    archive_button = SubmitField(_l('Archive'))
    version_changed = SubmitField(_l('Deck Changed'))
    version_patched = SubmitField(_l('Deck Patched'))
    version_reworked = SubmitField(_l('Deck Reworked'))

    visibility = SelectField(
        _l('Visibility'),
        choices=[(VISIBILITY_SITE, _l('Everyone who is logged in')),
                 (VISIBILITY_PRIVATE, _l('Only me'))],
        default=VISIBILITY_SITE,
        # Not every form that posts here shows the field; the route applies a
        # value only when it is one of the allowed choices.
        validate_choice=False,
    )

    # Deck details (S6a). Applied only when the posting form shows them; the
    # service validates the values.
    status = SelectField(_l('Status'), choices=[(s, _l(DECK_STATUS_LABELS[s])) for s in DECK_STATUSES],
                         default=DECK_STATUS_BUILDING, validate_choice=False)
    format = SelectField(_l('Format'), choices=[(f, f) for f in DECK_FORMATS],
                         default=DECK_FORMAT_COMMANDER, validate_choice=False)
    notes = TextAreaField(_l('Notes'), validators=[Optional()])
    # Optional budget in EUR (S11a); empty clears it. The service parses and checks the value.
    budget_eur = StringField(_l('Budget in EUR (optional)'), validators=[Optional()])
    # The primer everyone who may see the cards reads on the deck page (S12b). The service checks the length.
    primer = TextAreaField(_l('Primer (shown to everyone who can see the deck)'), validators=[Optional()])

    # The deck being edited. Set by the route before validation; names are
    # unique per player (spec S5a), so only this owner's other decks count.
    deck = None

    def validate_name(self, name):
        if self.deck is not None:
            clash = db.session.scalar(
                sa.select(Deck.id).where(
                    Deck.name == name.data,
                    Deck.player_id == self.deck.player_id,
                    Deck.id != self.deck.id,
                )
            )
            if clash is not None:
                raise ValidationError(_('You already have a deck with this name.'))
            return
        # Fallback without a deck: any other deck with this name blocks it.
        deckname = db.session.scalar(sa.select(Deck).where(
            Deck.name == name.data))
        if deckname is not None and deckname.name != self.current_name.data:
            raise ValidationError(_('A deck with this name already exists.'))


class DeckNewCommanderForm(FlaskForm):
    """A new deck with another commander (spec S9). The service validates every value."""

    commander = StringField(_l('New commander'), validators=[DataRequired()])
    partner = StringField(_l('Partner'), validators=[Optional()])
    color_identity = SelectField(_l('Color identity'), validate_choice=False)
    confirm = BooleanField(_l('I understand that this creates a new deck'), validators=[DataRequired()])
    submit = SubmitField(_l('Create the new deck'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.color_identity.choices = [
            (name, name) for (name,) in db.session.execute(
                sa.select(ColorIdentity.name).order_by(ColorIdentity.name))]


class DeckCreateForm(FlaskForm):
    """Create an empty deck on the site (spec S6a). The service validates every value."""

    name = StringField(_l('Name'), validators=[DataRequired()])
    commander = StringField(_l('Commander'), validators=[DataRequired()])
    partner = StringField(_l('Partner'), validators=[Optional()])
    color_identity = SelectField(_l('Color identity'), validate_choice=False)
    format = SelectField(_l('Format'), choices=[(f, f) for f in DECK_FORMATS],
                         default=DECK_FORMAT_COMMANDER, validate_choice=False)
    visibility = SelectField(
        _l('Visibility'),
        choices=[(VISIBILITY_SITE, _l('Everyone who is logged in')),
                 (VISIBILITY_PRIVATE, _l('Only me'))],
        default=VISIBILITY_SITE, validate_choice=False)
    # Where the cards come from (spec S8): nothing, a pasted list (with a preview), or a link that
    # is either kept (the source stays the editor) or copied once.
    link = StringField(_l('Link (Archidekt, Moxfield, ManaBox)'), validators=[Optional()])
    link_mode = SelectField(_l('Use the link'),
                            choices=[('link', _l('keep it linked (edit the deck there)')),
                                     ('copy', _l('copy the cards once (edit the deck here)'))],
                            default='link', validate_choice=False)
    decklist = TextAreaField(_l('Or paste a list'), validators=[Optional()])
    submit = SubmitField(_l('Create deck'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.color_identity.choices = [
            (name, name) for (name,) in db.session.execute(
                sa.select(ColorIdentity.name).order_by(ColorIdentity.name))]
