from flask_wtf import FlaskForm
from wtforms import StringField, SubmitField, IntegerField, BooleanField, TextAreaField, FieldList, DateField, FormField, Form, HiddenField
from wtforms.fields.choices import SelectField
from wtforms.validators import ValidationError, DataRequired, NumberRange, Optional
import sqlalchemy as sa
from app import db
from app.models import Player, Deck, Card
from app.i18n import _, _l

# NOTE: DB queries in form validators is an intentional WTForms pattern.
# Uniqueness checks run during validation to provide immediate user feedback.


class PlayerAddForm(FlaskForm):
    name = StringField(_l('Name'), validators=[DataRequired()])
    submit = SubmitField(_l('Add Player'))

    def validate_name(self, name):
        player = db.session.scalar(sa.select(Player).where(
            Player.name == name.data))
        if player is not None:
            raise ValidationError(_('A user with this name already exists.'))

class DeckAddForm(FlaskForm):
    name = StringField(_l('Name'), validators=[DataRequired()])
    commander = StringField(_l('Commander'), validators=[DataRequired()])
    player = SelectField(_l('Player'), choices=[])
    color_identity = SelectField(_l('Color Identity'), choices=[])
    cedh = BooleanField(_l('Cedh'), default=False)
    partner = StringField(_l('Partner'))
    submit = SubmitField(_l('Add Deck'))

    def validate_name(self, name):
        # Names are unique per player (spec S5a): only the chosen player's
        # decks count.
        existing = db.session.scalar(
            sa.select(Deck.id)
            .join(Player, Player.id == Deck.player_id)
            .where(Deck.name == name.data, Player.name == self.player.data)
        )
        if existing is not None:
            raise ValidationError(_('This player already has a deck with this name.'))

    def validate_commander(self, commander):
        commander = db.session.scalar(sa.select(Card).where(Card.name == commander.data))
        if commander is None:
            raise ValidationError(_('The commander does not exist.'))

# Define a subform for Player-related fields
class PlayerForm(Form):
    player = SelectField(_l('Player'), validate_choice=False)
    deck = SelectField(_l('Deck'), validate_choice=False)
    seat = IntegerField(_l('Seat'), validators=[Optional()])
    borrowed = BooleanField(_l('Borrowed'), default=False)
    lender = SelectField(_l('Borrowed from'), validate_choice=False)
    early_fast_mana = BooleanField(_l('Early Fast Mana'), default=False)
    removal_played = IntegerField(_l('Removal Played'), validators=[Optional()])
    targeted_by_removal = IntegerField(_l('Targeted by Removal'), validators=[Optional()])
    protection_played = IntegerField(_l('Protection Played'), validators=[Optional()])

# Main GameAddForm
class GameAddForm(FlaskForm):
    winner = SelectField(_l('Winner'), choices=[])
    seats_not_tracked = BooleanField(_l('Seats not tracked'), default=False)
    turns = IntegerField(_l('Turns'), validators=[Optional()])
    final_blow = StringField(_l('Final Blow'), validators=[Optional()])
    first_ko_turn = IntegerField(_l('First KO in Turn'), validators=[Optional()])
    first_ko_by = StringField(_l('First KO by'), validators=[Optional()])
    mulligan = IntegerField(_l('Mulligan'), validators=[Optional(), NumberRange(min=0, max=7)])
    landdrops = IntegerField(_l('Lands found'), validators=[Optional()])
    lands = IntegerField(_l('Total Lands'), validators=[Optional()])
    comment = TextAreaField(_l('Comment'), validators=[Optional()])
    date = DateField(_l('Date'), format='%Y-%m-%d', validators=[DataRequired()])
    enough_mana = BooleanField(_l('Enough Mana'), default=False)
    enough_gas = BooleanField(_l('Enough Options'), default=False)
    deckplan = BooleanField(_l('Deck Plan Executed'), default=False)
    unanswered_threats = BooleanField(_l('Unanswered Threats'), default=False)
    loss_without_answer = BooleanField(_l('Lockout/Loss Without Answer'), default=False)
    selfmade_win = BooleanField(_l('Self-Made Win'), default=False)
    fun_moments = BooleanField(_l('Fun Moments'), default=False)
    planechase = BooleanField(_l('Planechase'), default=False)
    cedh = BooleanField(_l('Cedh'), default=False)

    # Repeating fields for players, decks, and early fast mana
    players = FieldList(FormField(PlayerForm), min_entries=3, max_entries=5)

    # Submit button
    submit = SubmitField(_l('Submit'))

    # Add another player button (for dynamically adding players)
    add_player = SubmitField(_l('Add another player'))

    # Remove last player button (for dynamically removing players)
    remove_player = SubmitField(_l('Remove last player'))


class ParticipantEditSubForm(Form):
    """Subform for editing a single participant's data within GameEditForm.

    player_id is stored as a hidden field and never rendered as editable.
    player_name is rendered read-only via the 'readonly' attribute in the template.
    """
    player_id = HiddenField()
    player_name = StringField()
    seat = IntegerField(_l('Seat'), validators=[Optional(), NumberRange(min=1)])
    deck = SelectField(_l('Deck'), validate_choice=False)
    # Version of the deck that was played (S11b). The route fills the choices; '' means not recorded.
    deck_version = SelectField(_l('Deck version'), validate_choice=False)
    borrowed = BooleanField(_l('Borrowed'), default=False)
    lender = SelectField(_l('Borrowed from'), validate_choice=False)
    early_fast_mana = BooleanField(_l('Early Fast Mana'), default=False)
    removal_played = IntegerField(_l('Removal Played'), validators=[Optional()])
    targeted_by_removal = IntegerField(_l('Targeted by Removal'), validators=[Optional()])
    protection_played = IntegerField(_l('Protection Played'), validators=[Optional()])


class NiklasParticipantForm(Form):
    """Subform for personal 'My Game' stats fields.

    Rendered only when has_personal_stats_access(current_user) is True and the user is a participant.
    """
    mulligans = IntegerField(_l('Mulligan'), validators=[Optional(), NumberRange(min=0, max=7)])
    landdrops = IntegerField(_l('Lands found'), validators=[Optional()])
    enough_mana = BooleanField(_l('Enough Mana'))
    enough_gas = BooleanField(_l('Enough Options'))
    deckplan = BooleanField(_l('Deck Plan Executed'))
    unanswered_threats = BooleanField(_l('Unanswered Threats'))
    loss_without_answer = BooleanField(_l('Lockout/Loss Without Answer'))
    selfmade_win = BooleanField(_l('Self-Made Win'))
    fun_moments = BooleanField(_l('Fun Moments'))
    comment = TextAreaField(_l('Comment'), validators=[Optional()])


class GameEditForm(FlaskForm):
    """Main form for editing an existing game record.

    Game-level fields mirror GameAddForm. The participants FieldList holds one
    ParticipantEditSubForm per existing participant (player roster is fixed).
    The my_game FormField is populated only for Niklas.
    """
    date = DateField(_l('Date'), validators=[DataRequired()])
    winner = SelectField(_l('Winner'), choices=[])
    turns = IntegerField(_l('Turns'), validators=[Optional()])
    final_blow = StringField(_l('Final Blow'), validators=[Optional()])
    first_ko_turn = IntegerField(_l('First KO in Turn'), validators=[Optional()])
    first_ko_by = StringField(_l('First KO by'), validators=[Optional()])
    cedh = BooleanField(_l('Cedh'), default=False)
    participants = FieldList(FormField(ParticipantEditSubForm))
    my_game = FormField(NiklasParticipantForm)
    submit = SubmitField(_l('Save Changes'))