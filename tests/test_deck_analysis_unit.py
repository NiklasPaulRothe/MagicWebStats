"""Spec S11a: the pure part of the deck analysis (no database)."""
import pytest

from app.services.deck_analysis_service import (
    AnalysisLine, analyse, budget_status, count_pips, mana_value, roles)


def L(name='Card', count=1, **kw):
    return AnalysisLine(name=name, count=count, **kw)


def land(name='Forest', count=1, **kw):
    return L(name, count, type_line='Basic Land — Forest', **kw)


def spell(name='Spell', count=1, cost='{1}{G}', mv=2, type_line='Sorcery', **kw):
    return L(name, count, type_line=type_line, front_cost=cost, mv=mv, **kw)


# --- mana cost helpers ---------------------------------------------------------------------------

def test_mana_value_counts_x_as_zero_and_hybrid_as_one():
    assert mana_value('{X}{R}') == 1
    assert mana_value('{2/W}{W/U}{G/P}{C}{S}') == 6
    assert mana_value('') == 0
    assert mana_value(None) == 0


def test_mana_value_of_a_split_cost_is_the_front_face():
    assert mana_value('{1}{R} // {1}{U}{U}') == 2


def test_pips_hybrid_counts_for_each_colour_and_phyrexian_for_its_colour():
    p = count_pips('{2/W}{W/U}{G/P}{C}{S}{X}{3}')
    assert (p['W'], p['U'], p['B'], p['R'], p['G']) == (2, 1, 0, 0, 1)
    assert p['colorless'] == 1
    assert p['generic'] == 4          # {S} and {3}


def test_pips_of_a_two_face_cost_use_the_front_face():
    assert count_pips('{R} // {U}{U}')['U'] == 0


# --- curve ---------------------------------------------------------------------------------------

def test_curve_buckets_average_and_exclusions():
    lines = [land(count=10),
             spell('Free', 2, cost='', mv=0),
             spell('X spell', 1, cost='{X}{R}', mv=1, type_line='Instant'),
             spell('Big', 1, cost='{9}', mv=9, type_line='Creature'),
             spell('Mid', 3, cost='{2}{G}', mv=3, type_line='Creature')]
    curve = analyse(lines)['curve']
    counts = {b['label']: b['count'] for b in curve['buckets']}
    assert counts == {'0': 2, '1': 1, '2': 0, '3': 3, '4': 0, '5': 0, '6': 0, '7+': 1}
    assert curve['nonland'] == 7
    assert curve['average'] == round((0 + 1 + 9 + 9) / 7, 2)


def test_curve_of_a_deck_without_nonland_cards_has_no_average():
    curve = analyse([land(count=5)])['curve']
    assert curve['average'] is None and curve['nonland'] == 0


# --- pips, types, lands --------------------------------------------------------------------------

def test_pips_are_counted_per_copy_and_lands_are_ignored():
    lines = [spell('A', 3, cost='{G}{G}'), spell('B', 1, cost='{R/G}'), land(count=4)]
    p = analyse(lines)['pips']
    by = {c['color']: c for c in p['colors']}
    assert by['G']['count'] == 7 and by['R']['count'] == 1
    assert p['coloured'] == 8 and by['G']['share'] == 88


def test_types_and_land_count():
    lines = [land(count=3), spell('Bolt', 2, type_line='Instant'),
             spell('Bear', 1, type_line='Creature — Bear'), spell('Rock', 1, type_line='Artifact')]
    result = analyse(lines)
    counts = {t['key']: t['count'] for t in result['types']}
    assert counts['Land'] == 3 and counts['Instant'] == 2 and counts['Creature'] == 1 and counts['Artifact'] == 1
    assert result['roles']['lands'] == 3


def test_a_modal_card_with_a_nonland_front_is_not_a_land():
    mdfc = L('Spell // Land', type_line='Sorcery // Land', front_cost='{1}{R}', mv=2)
    assert not mdfc.is_land
    assert analyse([mdfc])['roles']['lands'] == 0


# --- production ----------------------------------------------------------------------------------

def test_production_splits_lands_and_other_cards():
    lines = [land('Forest', 4, produced=frozenset('G')),
             L('Rock', 2, type_line='Artifact', produced=frozenset('C')),
             L('Elf', 1, type_line='Creature', produced=frozenset('G')),
             L('Cradle', 1, type_line='Land', produced=frozenset('GU'))]
    rows = {r['color']: r for r in analyse(lines)['production']}
    assert (rows['G']['lands'], rows['G']['others'], rows['G']['total']) == (5, 1, 6)
    assert (rows['U']['lands'], rows['U']['total']) == (1, 1)
    assert rows['C']['others'] == 2 and rows['C']['source_share'] is None
    assert rows['G']['source_share'] == 86 and rows['U']['source_share'] == 14


# --- roles ---------------------------------------------------------------------------------------

def test_role_counts_use_the_approved_tags_once_per_card():
    lines = [spell('A', 2, tags=frozenset({'ramp', 'mana rock'})),
             spell('B', 1, tags=frozenset({'pure draw', 'draw matters'})),
             spell('C', 1, tags=frozenset({'spot removal', 'removal-creature'})),
             spell('D', 1, tags=frozenset({'sweeper-one-sided'})),
             spell('E', 1, tags=frozenset({'sweeper'}))]
    r = roles(lines)
    assert (r['ramp'], r['draw'], r['removal'], r['wipes']) == (2, 1, 1, 1)
    assert r['tag_data'] is True


def test_roles_report_missing_tag_data():
    assert roles([spell('A'), land()])['tag_data'] is False


# --- bracket -------------------------------------------------------------------------------------

def _bracket(lines, cedh=False, fmt='Commander'):
    return analyse(lines, fmt=fmt, cedh=cedh)['bracket']


def test_bracket_is_only_for_commander():
    assert _bracket([spell()], fmt='Modern') is None


@pytest.mark.parametrize('gc_cards, mld, cedh, expected', [
    (0, False, False, '1-2'),
    (1, False, False, '3'),
    (3, False, False, '3'),
    (4, False, False, '4'),
    (0, True, False, '4'),
    (1, True, False, '4'),
    (0, False, True, '5'),
    (5, True, True, '5'),
])
def test_bracket_rules(gc_cards, mld, cedh, expected):
    lines = [spell(f'GC {i}', game_changer=True) for i in range(gc_cards)]
    if mld:
        lines.append(spell('Armageddon', tags=frozenset({'mass land denial'})))
    assert _bracket(lines, cedh=cedh)['value'] == expected


def test_game_changer_copies_count():
    assert _bracket([spell('GC', 4, game_changer=True)])['value'] == '4'


def test_bracket_facts_do_not_change_the_number():
    lines = [spell('Time Warp', tags=frozenset({'extra turn'})),
             spell('Demonic', 2, tags=frozenset({'tutor-to-hand'})),
             spell('Rampant', tags=frozenset({'tutor-land-basic'}))]
    b = _bracket(lines)
    assert b['value'] == '1-2'
    assert b['extra_turns'] == ['Time Warp'] and b['tutor_count'] == 2 and b['tutors'] == ['Demonic']


def test_companion_and_unselected_boards_are_not_the_deck():
    lines = [spell('GC', game_changer=True, board_kind='companion'),
             spell('Maybe', game_changer=True, counts_deck=False)]
    assert _bracket(lines)['value'] == '1-2'
    assert analyse(lines)['cards'] == 0


# --- prices and budget ---------------------------------------------------------------------------

def test_prices_per_board_total_and_top_list():
    lines = [spell('Cheap', 2, board_id=1, board_name='Main', price_each=1.5),
             spell('Dear', 1, board_id=1, board_name='Main', price_each=40.0),
             spell('Unknown', 1, board_id=1, board_name='Main', price_each=None),
             spell('Side', 1, board_id=2, board_name='Side', board_kind='side', board_position=1,
                   counts_price=False, price_each=99.0)]
    p = analyse(lines)['prices']
    assert [b['name'] for b in p['boards']] == ['Deck', 'Side']        # the main board shows as "Deck"
    assert p['boards'][0]['price'] == 43.0 and p['boards'][0]['missing'] == 1
    assert p['total'] == 43.0 and p['missing'] == 1
    assert [c['name'] for c in p['top']] == ['Dear', 'Cheap']           # the side board does not count
    assert p['top'][1]['price'] == 3.0


def test_top_list_has_at_most_ten_cards():
    lines = [spell(f'C{i}', price_each=float(i + 1)) for i in range(15)]
    top = analyse(lines)['prices']['top']
    assert len(top) == 10 and top[0]['name'] == 'C14'


def test_budget_status():
    assert budget_status(50, None) is None
    over = budget_status(50.0, 40)
    assert over['over'] and over['difference'] == 10.0
    assert not budget_status(40.0, 40)['over']


def test_an_empty_deck_has_an_analysis():
    result = analyse([])
    assert result['cards'] == 0 and result['curve']['average'] is None
    assert result['prices']['total'] == 0 and result['budget'] is None


def test_the_curve_is_split_by_the_color_of_the_spells():
    lines = [spell('A', cost='{1}{G}'), spell('B', cost='{1}{R}'), spell('C', cost='{G}{U}'),
             spell('D', cost='{4}', mv=4)]
    buckets = {b['label']: b for b in analyse(lines)['curve']['buckets']}
    assert buckets['2']['count'] == 3 and buckets['2']['colors'] == {'G': 1, 'R': 1, 'M': 1}
    assert buckets['4']['colors'] == {'C': 1}                              # no colored symbol: colorless
