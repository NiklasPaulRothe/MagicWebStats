from flask_wtf import FlaskForm
from wtforms.fields.simple import StringField, SubmitField, HiddenField, BooleanField, TextAreaField
from wtforms.validators import DataRequired, Optional, ValidationError
import sqlalchemy as sa

from app import db
from app.models import Deck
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

    def validate_name(self, name):
        deckname = db.session.scalar(sa.select(Deck).where(
            Deck.name == name.data))
        if deckname is not None and deckname.name != self.current_name.data:
            raise ValidationError(_('A deck with this name already exists.'))