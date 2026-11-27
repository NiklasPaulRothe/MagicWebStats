"""Pin how printings are resolved for collections and deck imports (spec S1).

- Requirement 9.5: a collection entry in another language keeps resolving to
  the English printing whose Scryfall id it carries, and keeps its language.
- Requirement 10.3: a deck line whose Scryfall id is not stored (for example a
  digital-only printing, which the import skips) falls back to a stored paper
  printing of the same name, and is unresolved when none exists.
"""
import datetime as dt
import io

from app.models import Card, PlayerCollectionCard
from app.services.collection_service import import_player_collection
from app.third_party_data.deckbuilder import resolve_card_id


def _card(session, card_id, name, set_code='tst'):
    session.add(Card(id=card_id, oracle_id=f'o-{name}', name=name, cmc=1, type_line='Instant',
                     layout='normal', set_code=set_code, set_name='Test', rarity='common',
                     released_at=dt.date(2020, 1, 1), lang='en', collector_number='1'))
    session.flush()


CSV_HEADER = 'Quantity,Name,Finish,Condition,Language,Edition Name,Edition Code,Scryfall ID,Collector Number\n'


def test_german_collection_entry_resolves_to_english_printing_and_keeps_language(db_session):
    _card(db_session, 'en-sol-ring', 'Sol Ring', 'cmm')
    csv = CSV_HEADER + '2,Sol Ring,Normal,NM,DE,Commander Masters,cmm,en-sol-ring,400\n'

    result = import_player_collection(9001, io.StringIO(csv), replace=True)
    db_session.flush()

    assert result.imported == 1
    entry = db_session.query(PlayerCollectionCard).filter_by(player_id=9001).one()
    assert entry.card_id == 'en-sol-ring'
    assert entry.language == 'DE'
    assert entry.count == 2


def test_collection_entry_with_unknown_id_is_not_rewritten(db_session):
    _card(db_session, 'en-bolt', 'Lightning Bolt')
    csv = CSV_HEADER + '1,Lightning Bolt,Normal,NM,DE,Some Set,xxx,de-only-id,1\n'

    result = import_player_collection(9002, io.StringIO(csv), replace=True)
    db_session.flush()

    assert result.imported == 0
    assert len(result.unimported) == 1
    assert db_session.query(PlayerCollectionCard).filter_by(player_id=9002).count() == 0


def test_deck_line_with_stored_id_keeps_its_printing(db_session):
    _card(db_session, 'paper-1', 'Opt')
    assert resolve_card_id('paper-1', 'Opt') == 'paper-1'


def test_deck_line_with_digital_only_id_falls_back_to_paper_printing_by_name(db_session):
    _card(db_session, 'paper-2', 'Consider')
    # 'arena-only-id' is a printing the import never stores (not in paper).
    assert resolve_card_id('arena-only-id', 'Consider') == 'paper-2'


def test_deck_line_without_any_stored_printing_is_unresolved(db_session):
    assert resolve_card_id('arena-only-id', 'A Card That Only Exists On Arena') is None
