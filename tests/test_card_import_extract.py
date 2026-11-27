"""Unit tests for scripts/card_extract.py (spec S1 deckbuilder-card-data, task 4.2).

Sample cards are trimmed copies of real Scryfall card objects (Banish from
Edoras, Grave Titan, a Zombie token) plus small variations.
"""
import copy

import pytest

from scripts.card_extract import (
    CARD_COLUMNS,
    card_row,
    choose_first_prints,
    face_rows,
    finish_flags,
    frame_effect_rows,
    is_universes_beyond,
    keep_in_pass1,
    keep_in_pass2,
    language_rank,
    price,
    produced_mana_rows,
    promo_type_rows,
    select_printings,
    token_identity,
    token_link_rows,
)

BANISH = {
    'id': 'a4410076', 'oracle_id': 'e4508afd', 'name': 'Banish from Edoras', 'lang': 'en',
    'released_at': '2023-06-23', 'layout': 'normal', 'mana_cost': '{4}{W}', 'cmc': 5.0,
    'type_line': 'Sorcery', 'oracle_text': 'Exile target creature.', 'colors': ['W'],
    'games': ['paper', 'arena', 'mtgo'], 'game_changer': False, 'finishes': ['nonfoil', 'foil'],
    'oversized': False, 'promo': False, 'reprint': False, 'set': 'ltr',
    'set_name': 'The Lord of the Rings: Tales of Middle-earth', 'set_type': 'draft_innovation',
    'collector_number': '1', 'rarity': 'common', 'border_color': 'black', 'frame': '2015',
    'security_stamp': 'triangle', 'full_art': False, 'booster': True,
    'promo_types': ['universesbeyond'], 'edhrec_rank': 19507,
    'image_uris': {'large': 'https://img/banish.jpg'},
    'prices': {'usd': '0.12', 'usd_foil': '0.20', 'usd_etched': None, 'eur': '0.05', 'eur_foil': '0.08'},
}

GRAVE_TITAN = {
    'id': '3b4faa6e', 'oracle_id': 'f3abd4d1', 'name': 'Grave Titan', 'lang': 'en',
    'released_at': '2026-01-23', 'layout': 'normal', 'type_line': 'Creature — Giant',
    'oracle_text': 'Deathtouch\nWhenever this creature enters or attacks, create two 2/2 black Zombie creature tokens.',
    'power': '6', 'toughness': '6', 'colors': ['B'], 'games': ['paper', 'mtgo'],
    'set': 'ecc', 'set_name': 'Lorwyn Eclipsed Commander', 'collector_number': '74', 'rarity': 'mythic',
    'security_stamp': 'oval', 'reprint': True, 'finishes': ['nonfoil'],
    'image_uris': {'large': 'https://img/titan.jpg'},
    'all_parts': [
        {'object': 'related_card', 'id': '17f001ab', 'component': 'token', 'name': 'Zombie',
         'type_line': 'Token Creature — Zombie'},
        {'object': 'related_card', 'id': '3b4faa6e', 'component': 'combo_piece', 'name': 'Grave Titan',
         'type_line': 'Creature — Giant'},
    ],
}

ZOMBIE = {
    'id': '17f001ab', 'oracle_id': 'ddc8c973', 'name': 'Zombie', 'lang': 'en', 'layout': 'token',
    'type_line': 'Token Creature — Zombie', 'oracle_text': '', 'power': '2', 'toughness': '2',
    'colors': ['B'], 'games': ['paper'], 'set': 'tecc', 'set_name': 'Lorwyn Eclipsed Commander Tokens',
    'collector_number': '3', 'rarity': 'common', 'released_at': '2026-01-23',
    'image_uris': {'large': 'https://img/zombie.jpg'},
}


def row_dict(card):
    return dict(zip(CARD_COLUMNS, card_row(card)))


# --- card_row: every new field --------------------------------------------

def test_card_row_has_one_value_per_column():
    assert len(card_row(BANISH)) == len(CARD_COLUMNS)


def test_card_row_maps_all_new_fields():
    r = row_dict(BANISH)
    assert r['collector_number'] == '1'
    assert r['lang'] == 'en'
    assert r['set_type'] == 'draft_innovation'
    assert r['border_color'] == 'black'
    assert r['frame'] == '2015'
    assert r['security_stamp'] == 'triangle'
    assert r['promo'] is False and r['full_art'] is False and r['oversized'] is False
    assert r['reprint'] is False and r['booster'] is True
    assert (r['has_nonfoil'], r['has_foil'], r['has_etched']) == (True, True, False)
    assert r['is_universes_beyond'] is True
    assert r['game_changer'] is False
    assert r['edhrec_rank'] == 19507
    assert r['price_eur'] == '0.05' and r['price_eur_foil'] == '0.08'
    assert r['price_usd'] == '0.12' and r['price_usd_foil'] == '0.20'
    assert r['price_usd_etched'] is None and r['price_eur_etched'] is None
    assert r['token_identity'] is None


def test_card_row_keeps_existing_columns():
    r = row_dict(BANISH)
    assert r['id'] == 'a4410076' and r['oracle_id'] == 'e4508afd'
    assert r['set_code'] == 'ltr' and r['type_line'] == 'Sorcery' and r['cmc'] == 5.0


@pytest.mark.parametrize('field', [
    'collector_number', 'lang', 'set_type', 'border_color', 'frame', 'security_stamp',
    'promo', 'full_art', 'oversized', 'reprint', 'booster', 'finishes', 'promo_types',
    'game_changer', 'edhrec_rank', 'power', 'toughness', 'prices', 'image_uris', 'cmc',
])
def test_card_row_survives_a_missing_field(field):
    card = copy.deepcopy(BANISH)
    card.pop(field, None)
    r = row_dict(card)
    assert len(r) == len(CARD_COLUMNS)


def test_missing_optional_fields_become_none_or_false():
    r = row_dict({'id': 'x', 'oracle_id': 'o', 'name': 'X', 'type_line': 'Instant'})
    assert r['collector_number'] is None and r['promo'] is None and r['edhrec_rank'] is None
    assert (r['has_nonfoil'], r['has_foil'], r['has_etched']) == (False, False, False)
    assert r['is_universes_beyond'] is False
    assert r['price_eur'] is None and r['price_usd'] is None
    assert r['cmc'] == 0


def test_bad_edhrec_rank_is_none():
    assert row_dict({**BANISH, 'edhrec_rank': 'n/a'})['edhrec_rank'] is None


# --- prices ----------------------------------------------------------------

@pytest.mark.parametrize('prices,expected', [
    ({'eur_etched': '3.10'}, '3.10'),
    ({'eur_etched': None}, None),
    ({'eur_etched': ''}, None),
    ({}, None),
    (None, None),
])
def test_price_missing_is_none_never_zero(prices, expected):
    assert price({'prices': prices}, 'eur_etched') == expected


def test_price_zero_string_is_kept():
    assert price({'prices': {'eur': '0.00'}}, 'eur') == '0.00'


def test_finish_flags():
    assert finish_flags({'finishes': ['etched']}) == (False, False, True)
    assert finish_flags({}) == (False, False, False)


# --- Universes Beyond -----------------------------------------------------

def test_ub_from_promo_types():
    assert is_universes_beyond({'promo_types': ['universesbeyond'], 'security_stamp': 'oval'})


def test_ub_from_triangle_stamp():
    assert is_universes_beyond({'security_stamp': 'triangle'})


def test_not_ub():
    assert not is_universes_beyond(GRAVE_TITAN)
    assert not is_universes_beyond({})


# --- child rows -----------------------------------------------------------

def test_promo_and_frame_rows_dedupe():
    card = {'id': 'c', 'promo_types': ['boosterfun', 'boosterfun'], 'frame_effects': ['showcase', None]}
    assert promo_type_rows(card) == [('c', 'boosterfun')]
    assert frame_effect_rows(card) == [('c', 'showcase')]


def test_produced_mana_includes_colorless_and_drops_unknown():
    card = {'id': 'sol', 'produced_mana': ['C', 'G', 'X']}
    assert produced_mana_rows(card) == [('sol', 'C'), ('sol', 'G')]
    assert produced_mana_rows({'id': 'x'}) == []


# --- faces ----------------------------------------------------------------

def test_single_face_row_has_power_toughness_and_image():
    assert face_rows(GRAVE_TITAN) == [(
        '3b4faa6e', 0, 'Grave Titan', None, 'Creature — Giant', GRAVE_TITAN['oracle_text'],
        'https://img/titan.jpg', '6', '6')]


def test_transform_faces_use_their_own_images():
    card = {'id': 't', 'name': 'A // B', 'card_faces': [
        {'name': 'A', 'type_line': 'Creature', 'power': '1', 'toughness': '1',
         'image_uris': {'large': 'https://img/a.jpg'}},
        {'name': 'B', 'type_line': 'Creature', 'power': '3', 'toughness': '3',
         'image_uris': {'large': 'https://img/b.jpg'}},
    ]}
    rows = face_rows(card)
    assert [(r[1], r[2], r[6], r[7], r[8]) for r in rows] == [
        (0, 'A', 'https://img/a.jpg', '1', '1'), (1, 'B', 'https://img/b.jpg', '3', '3')]


def test_split_card_faces_fall_back_to_card_image():
    card = {'id': 's', 'name': 'Fire // Ice', 'image_uris': {'large': 'https://img/fireice.jpg'},
            'card_faces': [{'name': 'Fire'}, {'name': 'Ice'}]}
    assert [r[6] for r in face_rows(card)] == ['https://img/fireice.jpg'] * 2


def test_face_without_any_image_is_none():
    assert face_rows({'id': 'n', 'name': 'N'})[0][6] is None


def test_double_faced_token_faces():
    card = {'id': 'dft', 'name': 'Human // Werewolf', 'layout': 'double_faced_token', 'card_faces': [
        {'name': 'Human', 'power': '1', 'toughness': '1', 'colors': ['W'], 'image_uris': {'large': 'h'}},
        {'name': 'Werewolf', 'power': '2', 'toughness': '2', 'colors': ['G'], 'image_uris': {'large': 'w'}},
    ]}
    assert [(r[2], r[6], r[7]) for r in face_rows(card)] == [('Human', 'h', '1'), ('Werewolf', 'w', '2')]


# --- token identity -------------------------------------------------------

def test_token_identity_of_vanilla_token():
    assert token_identity(ZOMBIE) == 'zombie|B|2|2|'


def test_token_identity_ignores_printing():
    other = {**ZOMBIE, 'id': 'zzz', 'set': 'm21', 'collector_number': '9',
             'image_uris': {'large': 'other'}}
    assert token_identity(other) == token_identity(ZOMBIE)


def test_token_identity_differs_by_ability():
    decayed = {**ZOMBIE, 'oracle_text': 'Decayed'}
    assert token_identity(decayed) != token_identity(ZOMBIE)


def test_token_identity_normalises_name_and_text_spacing():
    a = {**ZOMBIE, 'name': ' Zombie ', 'oracle_text': 'Decayed  (It can\'t block.)'}
    b = {**ZOMBIE, 'name': 'zombie', 'oracle_text': 'decayed (it can\'t block.)'}
    assert token_identity(a) == token_identity(b)


def test_token_identity_color_order_is_canonical():
    a = {**ZOMBIE, 'colors': ['G', 'W']}
    b = {**ZOMBIE, 'colors': ['W', 'G']}
    assert token_identity(a) == token_identity(b) == 'zombie|WG|2|2|'


def test_emblem_has_identity_non_token_has_none():
    emblem = {'id': 'e', 'layout': 'emblem', 'name': 'Elspeth Emblem', 'oracle_text': 'Creatures you control get +3/+3.'}
    assert token_identity(emblem) is not None
    assert token_identity(GRAVE_TITAN) is None


# --- token links ----------------------------------------------------------

def test_token_links_keep_tokens_and_skip_self_reference():
    assert token_link_rows(GRAVE_TITAN) == [('3b4faa6e', '17f001ab', 'Zombie', 'Token Creature — Zombie')]


def test_emblem_listed_as_combo_piece_is_linked():
    card = {'id': 'pw', 'all_parts': [
        {'id': 'em', 'component': 'combo_piece', 'name': 'Elspeth Emblem', 'type_line': 'Emblem — Elspeth'}]}
    assert token_link_rows(card) == [('pw', 'em', 'Elspeth Emblem', 'Emblem — Elspeth')]


def test_combo_piece_non_emblem_is_ignored_and_duplicates_collapse():
    card = {'id': 'c', 'all_parts': [
        {'id': 'x', 'component': 'combo_piece', 'name': 'Other', 'type_line': 'Creature'},
        {'id': 't', 'component': 'token', 'name': 'Treasure', 'type_line': 'Token Artifact — Treasure'},
        {'id': 't', 'component': 'token', 'name': 'Treasure', 'type_line': 'Token Artifact — Treasure'},
        'not a dict', {'component': 'token'}]}
    assert token_link_rows(card) == [('c', 't', 'Treasure', 'Token Artifact — Treasure')]


def test_no_all_parts_gives_no_links():
    assert token_link_rows(BANISH) == []


# --- skip rules and language rule ------------------------------------------

def test_pass1_keeps_english_paper():
    assert keep_in_pass1(BANISH)
    assert keep_in_pass1(ZOMBIE)


@pytest.mark.parametrize('change', [
    {'games': ['arena']},                      # digital only
    {'games': []},
    {'layout': 'art_series'},
    {'type_line': 'Card // Card'},
    {'lang': 'de'},                            # non-English not in pass 1
    {'oracle_id': None},
    {'type_line': None},
])
def test_pass1_rejects(change):
    assert not keep_in_pass1({**BANISH, **change})


def test_pass2_keeps_non_english_only_card():
    jp_only = {**BANISH, 'id': 'jp', 'oracle_id': 'only-jp', 'lang': 'ja'}
    assert keep_in_pass2(jp_only, english_oracles={'e4508afd'})


def test_pass2_rejects_card_with_english_printing_and_digital_and_english():
    de = {**BANISH, 'id': 'de', 'lang': 'de'}
    assert not keep_in_pass2(de, english_oracles={'e4508afd'})
    assert not keep_in_pass2({**de, 'oracle_id': 'x', 'games': ['mtgo']}, english_oracles=set())
    assert not keep_in_pass2({**BANISH, 'oracle_id': 'x'}, english_oracles=set())


def test_language_rank_order():
    langs = ['zht', 'ph', 'de', 'ja', 'fr', 'ar']
    assert sorted(langs, key=language_rank) == ['ja', 'de', 'fr', 'zht', 'ar', 'ph']


def test_select_printings_one_language_per_set_and_number():
    en = BANISH
    de_of_en = {**BANISH, 'id': 'de1', 'lang': 'de'}
    only_de = {**BANISH, 'id': 'x-de', 'oracle_id': 'only', 'lang': 'de', 'set': 'abc', 'collector_number': '7'}
    only_ja = {**only_de, 'id': 'x-ja', 'lang': 'ja'}
    only_ja_other_number = {**only_de, 'id': 'x-ja-8', 'lang': 'ja', 'collector_number': '8'}
    kept = {c['id'] for c in select_printings([en, de_of_en, only_de, only_ja, only_ja_other_number])}
    assert kept == {'a4410076', 'x-ja', 'x-ja-8'}


# --- first print ----------------------------------------------------------

def test_first_print_earliest_date_wins():
    rows = [
        {'id': 'new', 'oracle_id': 'o', 'released_at': '2020-01-01'},
        {'id': 'old', 'oracle_id': 'o', 'released_at': '1995-01-01', 'reprint': True},
        {'id': 'other', 'oracle_id': 'p', 'released_at': '2001-01-01'},
    ]
    assert choose_first_prints(rows) == {'old', 'other'}


def test_first_print_ties_prefer_non_reprint_non_promo_booster_and_low_number():
    base = {'oracle_id': 'o', 'released_at': '2020-01-01', 'set_type': 'expansion'}
    rows = [
        {**base, 'id': 'promo', 'promo': True, 'booster': True, 'collector_number': '1'},
        {**base, 'id': 'showcase', 'booster': True, 'collector_number': '300'},
        {**base, 'id': 'normal', 'booster': True, 'collector_number': '25'},
        {**base, 'id': 'nobooster', 'booster': False, 'collector_number': '2'},
    ]
    assert choose_first_prints(rows) == {'normal'}


def test_first_print_is_deterministic_on_full_tie():
    rows = [{'id': 'b', 'oracle_id': 'o'}, {'id': 'a', 'oracle_id': 'o'}]
    assert choose_first_prints(rows) == {'a'}
    assert choose_first_prints(list(reversed(rows))) == {'a'}
