"""Format rules (spec S9, Requirement 10): the pure rules engine, no database."""
import itertools

import pytest

from app.services.format_rules_service import (
    Context, Line, can_be_commander, copies_allowed, evaluate, pair_allowed)

_ids = itertools.count(1)


def L(name, count=1, board='main', counts=True, type_line='Creature — Elf', text='', cmc=2,
      ident='', status='legal', oracle=None, mana='', power='1'):
    return Line(component_id=next(_ids), name=name, count=count, board_kind=board, counts_deck=counts,
                oracle_id=oracle or name.lower(), type_line=type_line, oracle_text=text, mana_cost=mana,
                cmc=cmc, power=power, identity=frozenset(ident), status=status)


def lands(n, name='Forest'):
    return L(name, n, type_line='Basic Land — Forest', cmc=0, power=None)


def codes(result):
    return [f['code'] for f in result['findings']]


@pytest.fixture(autouse=True)
def _ctx(app):
    with app.app_context():
        yield


def commander_deck(extra=(), commander=None, size=100):
    cmd = commander or L('Leader', board='commander', counts=True, type_line='Legendary Creature — Elf')
    rest = size - cmd.count
    return [cmd, lands(rest)] + list(extra)


CTX = Context(format='Commander', letters={'G'}, deck_commander='Leader')


# --- Commander ----------------------------------------------------------------------------------

def test_valid_commander_deck_has_no_findings():
    assert codes(evaluate('Commander', commander_deck(), CTX)) == []


def test_commander_deck_size():
    result = evaluate('Commander', commander_deck(size=99), CTX)
    assert codes(result) == ['deck_size']


def test_singleton_flags_a_card_on_two_lines_but_not_basic_lands():
    deck = commander_deck(size=98) + [L('Bolt', 1, oracle='bolt'), L('Bolt', 1, oracle='bolt')]
    result = evaluate('Commander', deck, CTX)
    assert codes(result) == ['copies']
    assert len(result['findings'][0]['lines']) == 2


def test_any_number_and_up_to_cards_are_allowed_more_copies():
    rats = L('Relentless Rats', 30, text='A deck can have any number of cards named Relentless Rats.')
    dwarves = L('Seven Dwarves', 7, text='A deck can have up to seven cards named Seven Dwarves.')
    deck = commander_deck(size=100 - 37) + [rats, dwarves]
    assert codes(evaluate('Commander', deck, CTX)) == []
    deck = commander_deck(size=100 - 8) + [L('Seven Dwarves', 8, text=dwarves.oracle_text)]
    assert codes(evaluate('Commander', deck, CTX)) == ['copies']


def test_snow_basics_are_basic_lands_too():
    snow = L('Snow-Covered Forest', 10, type_line='Basic Snow Land — Forest', cmc=0)
    assert copies_allowed(snow, 1) is None


def test_outside_colour_identity_is_flagged_and_unknown_identity_is_not():
    red = L('Bolt', ident='R')
    deck = commander_deck(size=99) + [red]
    assert codes(evaluate('Commander', deck, CTX)) == ['outside_identity']
    unknown = Context(format='Commander', letters=None, deck_commander='Leader')
    assert codes(evaluate('Commander', deck, unknown)) == []


def test_banned_and_not_legal_cards_are_flagged_by_their_own_printing():
    deck = commander_deck(size=98) + [L('Lotus', status='banned'), L('Silver', status='not_legal')]
    assert sorted(codes(evaluate('Commander', deck, CTX))) == ['banned', 'not_legal']


def test_restricted_counts_as_legal_in_value_vintage():
    deck = [L('Ancestral', 1, status='restricted')] + [lands(59)]
    assert 'banned' not in codes(evaluate('Value Vintage', deck, Context(format='Value Vintage')))


def test_commander_validity():
    plain = L('Bear', board='commander', type_line='Creature — Bear')
    result = evaluate('Commander', commander_deck(commander=plain), Context(format='Commander', deck_commander='Bear'))
    assert 'commander_invalid' in codes(result)
    assert can_be_commander(L('Vehicle', type_line='Legendary Artifact — Vehicle', power='4'))
    assert can_be_commander(L('Spell', type_line='Legendary Planeswalker', text='X can be your commander.'))


def test_commander_board_must_match_the_deck_names():
    result = evaluate('Commander', commander_deck(), Context(format='Commander', letters={'G'}, deck_commander='Other'))
    assert codes(result) == ['commander_sync']
    no_board = [lands(100)]
    assert codes(evaluate('Commander', no_board, CTX)) == ['commander_sync']


def test_a_partner_deck_is_not_out_of_sync():
    a = L('A', board='commander', type_line='Legendary Creature — Elf', text='Partner')
    b = L('B', board='commander', type_line='Legendary Creature — Elf', text='Partner')
    ctx = Context(format='Commander', letters={'G'}, deck_commander='A', deck_partner='B')
    both = commander_deck(commander=a) + [b]
    assert 'commander_sync' not in codes(evaluate('Commander', both, ctx))
    # Only the commander is on the board so far: the partner is not a mismatch.
    assert 'commander_sync' not in codes(evaluate('Commander', commander_deck(commander=a), ctx))
    # A card on the board that is neither commander nor partner still is.
    other = L('Z', board='commander', type_line='Legendary Creature — Elf', text='Partner')
    assert 'commander_sync' in codes(evaluate('Commander', commander_deck(commander=a) + [other], ctx))


def test_partner_pairs():
    a = L('A', board='commander', type_line='Legendary Creature — Elf', text='Partner')
    b = L('B', board='commander', type_line='Legendary Creature — Elf', text='Partner')
    c = L('C', board='commander', type_line='Legendary Creature — Elf')
    assert pair_allowed(a, b)
    assert not pair_allowed(a, c)
    w1 = L('Pir', type_line='Legendary Creature', text='Partner with Toothy, Imaginary Friend')
    w2 = L('Toothy, Imaginary Friend', type_line='Legendary Creature', text='Partner with Pir')
    w1.oracle_text = 'Partner with Toothy, Imaginary Friend'
    w2.oracle_text = 'Partner with Pir'
    w1.name = 'Pir'
    assert pair_allowed(w1, w2)
    ff1 = L('F1', text='Friends forever')
    ff2 = L('F2', text='Friends forever')
    assert pair_allowed(ff1, ff2)
    bg = L('Bg', type_line='Legendary Enchantment — Background')
    chooser = L('Ch', text='Choose a Background')
    assert pair_allowed(chooser, bg) and not pair_allowed(chooser, a)
    doc = L('Doc', type_line='Legendary Creature — Time Lord Doctor')
    companion = L('Comp', text="Doctor's companion")
    assert pair_allowed(doc, companion)
    survivors1 = L('S1', text='Partner—Survivors')
    survivors2 = L('S2', text='Partner—Survivors')
    father = L('F', text='Partner—Father & Son')
    assert pair_allowed(survivors1, survivors2) and not pair_allowed(survivors1, father)


def test_a_background_commander_pair_is_valid():
    chooser = L('Ch', board='commander', type_line='Legendary Creature — Elf', text='Choose a Background')
    bg = L('Bg', board='commander', type_line='Legendary Enchantment — Background')
    deck = [chooser, bg, lands(98)]
    result = evaluate('Commander', deck, Context(format='Commander', letters={'G'}, deck_commander='Ch', deck_partner='Bg'))
    assert codes(result) == []


def test_hidden_board_and_sideboard_in_commander():
    side = L('Extra', board='side', counts=False)
    result = evaluate('Commander', commander_deck() + [side], CTX)
    assert codes(result) == ['sideboard_ignored']
    assert result['findings'][0]['severity'] == 'note'
    assert result['problems'] == 0


def test_empty_deck():
    assert 'deck_size' in codes(evaluate('Commander', [], Context(format='Commander')))


# --- companions -----------------------------------------------------------------------------------

def _companion(name):
    return L(name, board='companion', text='Companion — something', type_line='Legendary Creature — Dog')


def test_lurrus_needs_cheap_permanents():
    deck = commander_deck(size=98) + [L('Big', cmc=5)] + [_companion('Lurrus of the Dream-Den')]
    assert 'companion_condition' in codes(evaluate('Commander', deck, CTX))
    ok = commander_deck(size=98) + [L('Small', cmc=2)] + [_companion('Lurrus of the Dream-Den')]
    assert 'companion_condition' not in codes(evaluate('Commander', ok, CTX))


def test_lutri_needs_singleton_nonland_cards():
    deck = [L('Mountain Goat', 2), lands(58), _companion('Lutri, the Spellchaser')]
    assert 'companion_condition' in codes(evaluate('Modern', deck, Context(format='Modern')))


def test_even_odd_and_cost_companions():
    base = [lands(59)]
    even = base + [L('Odd', cmc=3), _companion('Gyruda, Doom of Depths')]
    assert 'companion_condition' in codes(evaluate('Modern', even, Context(format='Modern')))
    odd = base + [L('Even', cmc=2), _companion('Obosh, the Preypiercer')]
    assert 'companion_condition' in codes(evaluate('Modern', odd, Context(format='Modern')))
    keruga = base + [L('Cheap', cmc=2), _companion('Keruga, the Macrocosm')]
    assert 'companion_condition' in codes(evaluate('Modern', keruga, Context(format='Modern')))


def test_jegantha_and_umori_and_kaheera():
    twice = [lands(59), L('Double', mana='{R}{R}', cmc=2), _companion('Jegantha, the Wellspring')]
    assert 'companion_condition' in codes(evaluate('Modern', twice, Context(format='Modern')))
    mixed = [lands(59), L('Elf', type_line='Creature — Elf'), L('Spell', type_line='Sorcery'),
             _companion('Umori, the Collector')]
    assert 'companion_condition' in codes(evaluate('Modern', mixed, Context(format='Modern')))
    kaheera = [lands(59), L('Elf', type_line='Creature — Elf'), _companion('Kaheera, the Orphanguard')]
    assert 'companion_condition' in codes(evaluate('Modern', kaheera, Context(format='Modern')))


def test_zirda_needs_activated_abilities():
    deck = [lands(59), L('Vanilla', type_line='Creature — Elf'), _companion('Zirda, the Dawnwaker')]
    assert 'companion_condition' in codes(evaluate('Modern', deck, Context(format='Modern')))
    ok = [L('Tapper', type_line='Creature — Elf', text='{T}: Draw a card.'), _companion('Zirda, the Dawnwaker')]
    assert 'companion_condition' not in codes(evaluate('Modern', ok, Context(format='Modern')))


def test_yorion_needs_twenty_extra_cards():
    deck = [lands(60), _companion('Yorion, Sky Nomad')]
    assert 'companion_condition' in codes(evaluate('Modern', deck, Context(format='Modern')))
    assert 'companion_condition' not in codes(evaluate('Modern', [lands(80), _companion('Yorion, Sky Nomad')],
                                                       Context(format='Modern')))


def test_a_non_companion_card_on_the_companion_board_and_two_companions():
    bad = L('Bear', board='companion')
    assert 'not_companion' in codes(evaluate('Commander', commander_deck() + [bad], CTX))
    two = [_companion('Lurrus of the Dream-Den'), _companion('Obosh, the Preypiercer')]
    assert 'companion_count' in codes(evaluate('Commander', commander_deck() + two, CTX))


def test_companion_outside_commander_colours():
    comp = _companion('Lurrus of the Dream-Den')
    comp.identity = frozenset('W')
    assert 'outside_identity' in codes(evaluate('Commander', commander_deck(size=99) + [L('Small', cmc=1), comp][:1] + [comp], CTX))


# --- constructed formats -----------------------------------------------------------------------------

def test_constructed_sizes_and_copies():
    ctx = Context(format='Pauper')
    assert codes(evaluate('Pauper', [lands(60)], ctx)) == []
    assert codes(evaluate('Pauper', [lands(59)], ctx)) == ['deck_size']
    deck = [lands(56), L('Bolt', 5)]
    assert codes(evaluate('Pauper', deck, ctx)) == ['copies']
    side = [lands(60), L('Side', 16, board='side', counts=False)]
    assert 'sideboard_size' in codes(evaluate('Pauper', side, ctx))


def test_copies_are_summed_across_deck_and_sideboard():
    deck = [lands(57), L('Bolt', 3), L('Bolt', 2, board='side', counts=False)]
    assert 'copies' in codes(evaluate('Modern', deck, Context(format='Modern')))


def test_restricted_card_is_limited_to_one_in_value_vintage():
    deck = [lands(58), L('Ancestral', 2, status='restricted')]
    ctx = Context(format='Value Vintage', cheapest={'ancestral': 1.0})
    assert 'copies' in codes(evaluate('Value Vintage', deck, ctx))


# --- Value Vintage ----------------------------------------------------------------------------------------

def test_value_vintage_budget_and_free_basics_and_missing_prices():
    deck = [lands(40), L('Snow', 4, type_line='Basic Snow Land — Forest', cmc=0, oracle='snow'),
            L('Card A', 4, oracle='a'), L('Card B', 4, oracle='b'), L('No Price', 4, oracle='np'),
            L('Card C', 4, oracle='c')]
    ctx = Context(format='Value Vintage', cheapest={'snow': 0.5, 'a': 2.0, 'b': 3.0, 'c': 1.0})
    result = evaluate('Value Vintage', deck, ctx)
    assert result['budget']['used'] == 4 * (0.5 + 2.0 + 3.0 + 1.0)
    assert result['budget']['missing'] == ['No Price']
    assert result['budget']['free_basics'] == 40
    assert 'budget' in codes(evaluate('Value Vintage', deck, Context(
        format='Value Vintage', cheapest={'snow': 0.5, 'a': 5.0, 'b': 3.0, 'c': 1.0})))


def test_value_vintage_budget_includes_the_sideboard_and_ignores_the_printing_on_the_line():
    deck = [lands(56), L('Pricey', 4, oracle='p'), L('Side', 4, board='side', counts=False, oracle='s')]
    ctx = Context(format='Value Vintage', cheapest={'p': 2.0, 's': 1.0})
    assert evaluate('Value Vintage', deck, ctx)['budget']['used'] == 12.0


def test_value_vintage_community_ban():
    deck = [lands(59), L('Nadu, Winged Wisdom')]
    ctx = Context(format='Value Vintage', bans={'nadu, winged wisdom'}, cheapest={'nadu, winged wisdom': 1})
    assert 'banned' in codes(evaluate('Value Vintage', deck, ctx))


# --- Canadian Highlander -------------------------------------------------------------------------------------

def test_canadian_highlander_points_and_sideboard():
    deck = [lands(90), L('Sol Ring', type_line='Artifact', oracle='sol'), L('Mana Crypt', type_line='Artifact', oracle='mc'),
            L('Time Walk', type_line='Sorcery', oracle='tw'), L('Mox Pearl', type_line='Artifact', oracle='mp'),
            L('Plain', oracle='pl'), L('Plain 2', oracle='pl2'), L('Plain 3', oracle='pl3'),
            L('Plain 4', oracle='pl4'), L('Plain 5', oracle='pl5'), L('Plain 6', oracle='pl6')]
    ctx = Context(format='Canadian Highlander', points={'sol ring': 3, 'mana crypt': 5, 'time walk': 5, 'mox pearl': 3})
    result = evaluate('Canadian Highlander', deck, ctx)
    assert result['points']['used'] == 16
    assert 'points' in codes(result)
    ok = evaluate('Canadian Highlander', deck[:-3] + [L('x', oracle='x'), L('y', oracle='y'), L('z', oracle='z')],
                  Context(format='Canadian Highlander', points={'sol ring': 3, 'mana crypt': 5}))
    assert ok['points']['used'] == 8 and 'points' not in codes(ok)
    with_side = deck + [L('Side', board='side', counts=False)]
    assert 'sideboard_ignored' in codes(evaluate('Canadian Highlander', with_side, ctx))


def test_points_match_the_front_face_of_a_double_faced_card():
    deck = [lands(98), L('Front // Back', oracle='fb'), L('Other', oracle='o')]
    ctx = Context(format='Canadian Highlander', points={'front': 2})
    assert evaluate('Canadian Highlander', deck, ctx)['points']['used'] == 2


# --- other formats ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize('fmt', ['Other', 'Brawl'])
def test_formats_without_rules_have_no_findings(fmt):
    result = evaluate(fmt, [L('Bolt', 9, status='banned')], Context(format=fmt))
    assert result['has_rules'] is False and result['findings'] == []


def test_findings_never_have_a_blocking_flag_and_line_marks_are_listed():
    deck = commander_deck(size=99) + [L('Lotus', status='banned')]
    result = evaluate('Commander', deck, CTX)
    banned = [f for f in result['findings'] if f['code'] == 'banned'][0]
    assert banned['lines'][0] in result['by_line']
    assert result['problems'] == 1
