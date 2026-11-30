from flask_wtf import FlaskForm
from wtforms.fields.choices import SelectField
from wtforms.fields.simple import StringField, SubmitField, HiddenField, BooleanField, TextAreaField
from wtforms.validators import DataRequired, Optional, ValidationError
import sqlalchemy as sa

from app import db
from app.models import Deck, VISIBILITY_PRIVATE, VISIBILITY_SITE
from app.i18n import _, _l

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