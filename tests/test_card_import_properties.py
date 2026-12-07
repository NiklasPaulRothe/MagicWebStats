"""Property tests for scripts/card_extract.py (spec S1 deckbuilder-card-data).

Properties 2, 3, 4 and 5 from design.md "Correctness Properties".
"""
from hypothesis import given, settings
from hypothesis import strategies as st

from scripts.card_extract import (
    CARD_COLUMNS,
    card_oracle_id,
    card_row,
    face_rows,
    frame_effect_rows,
    produced_mana_rows,
    promo_type_rows,
    select_printings,
    token_identity,
    token_link_rows,
)

# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

text = st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=0x2FF), max_size=12)
maybe_text = st.one_of(st.none(), text)
colors = st.lists(st.sampled_from(list('WUBRG')), unique=True, max_size=5)
pt = st.one_of(st.none(), st.sampled_from(['0', '1', '2', '3', '*', '1+*', 'X']))

FULL_CARD = {
    'id': 'card-1', 'oracle_id': 'oracle-1', 'name': 'Sample', 'lang': 'en',
    'released_at': '2020-01-01', 'layout': 'normal', 'mana_cost': '{1}{G}', 'cmc': 2.0,
    'type_line': 'Creature — Elf', 'oracle_text': 'Text', 'power': '1', 'toughness': '1',
    'colors': ['G'], 'games': ['paper'], 'finishes': ['nonfoil', 'foil', 'etched'],
    'promo': False, 'reprint': False, 'booster': True, 'full_art': False, 'oversized': False,
    'set': 'abc', 'set_name': 'ABC', 'set_type': 'expansion', 'collector_number': '12',
    'rarity': 'common', 'border_color': 'black', 'frame': '2015', 'security_stamp': 'oval',
    'promo_types': ['boosterfun'], 'frame_effects': ['showcase'], 'produced_mana': ['G'],
    'game_changer': False, 'edhrec_rank': 100,
    'image_uris': {'large': 'https://img/x.jpg'},
    'prices': {'eur': '1.00', 'eur_foil': '2.00', 'eur_etched': '3.00',
               'usd': '1.10', 'usd_foil': '2.10', 'usd_etched': '3.10'},
    'all_parts': [{'id': 'tok', 'component': 'token', 'name': 'Elf', 'type_line': 'Token Creature — Elf'}],
    'card_faces': [
        {'name': 'Sample', 'type_line': 'Creature — Elf', 'power': '1', 'toughness': '1',
         'image_uris': {'large': 'https://img/f.jpg'}},
    ],
}
OPTIONAL_KEYS = sorted(k for k in FULL_CARD if k != 'id')

# A field present but set to junk of the wrong type must not crash either.
junk = st.one_of(st.none(), st.just(''), st.just([]), st.just({}), st.integers(), text)


# ---------------------------------------------------------------------------
# Property 4: Extraction never fails on missing fields
# Validates: Requirements 1.2, 4.3, 6.4, 8.4
# ---------------------------------------------------------------------------

@settings(max_examples=300, deadline=None)
@given(removed=st.sets(st.sampled_from(OPTIONAL_KEYS)))
def test_property_4_extraction_never_fails_on_missing_fields(removed):
    card = {k: v for k, v in FULL_CARD.items() if k not in removed}
    row = card_row(card)
    assert len(row) == len(CARD_COLUMNS)
    values = dict(zip(CARD_COLUMNS, row))
    for key in ('price_eur', 'price_eur_foil', 'price_eur_etched', 'price_usd',
                'price_usd_foil', 'price_usd_etched'):
        assert values[key] is None or float(values[key]) > 0   # never a fake 0
    assert isinstance(face_rows(card), list) and face_rows(card)
    for fn in (promo_type_rows, frame_effect_rows, produced_mana_rows, token_link_rows):
        assert isinstance(fn(card), list)


@settings(max_examples=300, deadline=None)
@given(key=st.sampled_from(OPTIONAL_KEYS), value=junk)
def test_property_4_wrong_typed_list_fields_do_not_crash(key, value):
    card = {**FULL_CARD, key: value}
    if key in ('card_faces',) and not isinstance(value, list):
        card.pop('card_faces')
    if key == 'prices' and not isinstance(value, dict):
        card['prices'] = None
    if key == 'image_uris' and not isinstance(value, dict):
        card['image_uris'] = None
    card_row(card)
    face_rows(card)
    promo_type_rows(card)
    frame_effect_rows(card)
    produced_mana_rows(card)
    token_link_rows(card)


# ---------------------------------------------------------------------------
# Properties 2 and 3: token identity
# Validates: Requirements 5.3, 5.4
# ---------------------------------------------------------------------------

token_strategy = st.fixed_dictionaries({
    'id': text, 'name': text, 'oracle_text': maybe_text, 'power': pt, 'toughness': pt,
    'colors': colors, 'set': text, 'collector_number': text,
    'layout': st.sampled_from(['token', 'emblem']),
    'image_uris': st.fixed_dictionaries({'large': text}),
})


@settings(max_examples=300, deadline=None)
@given(token=token_strategy, new_id=text, new_set=text, new_number=text, new_image=text)
def test_property_2_token_identity_ignores_the_printing(token, new_id, new_set, new_number, new_image):
    other = {**token, 'id': new_id, 'set': new_set, 'collector_number': new_number,
             'image_uris': {'large': new_image}}
    assert token_identity(other) == token_identity(token)


def _norm(s):
    return ' '.join((s or '').split()).casefold()


@settings(max_examples=300, deadline=None)
@given(token=token_strategy, data=st.data())
def test_property_3_token_identity_follows_the_game_attributes(token, data):
    field = data.draw(st.sampled_from(['name', 'oracle_text', 'power', 'toughness', 'colors']))
    if field == 'colors':
        new = data.draw(colors)
        changed = set(new) != set(token['colors'])
    elif field in ('power', 'toughness'):
        new = data.draw(pt)
        changed = (new or '') != (token[field] or '')
    else:
        new = data.draw(text)
        changed = _norm(new) != _norm(token[field])
    other = {**token, field: new}
    if changed:
        assert token_identity(other) != token_identity(token)
    else:
        assert token_identity(other) == token_identity(token)


# ---------------------------------------------------------------------------
# Property 5: Language and paper rule
# Validates: Requirements 9.2, 9.3, 10.1
# ---------------------------------------------------------------------------

printing = st.fixed_dictionaries({
    'oracle_id': st.sampled_from(['o1', 'o2', 'o3', 'o4']),
    'lang': st.sampled_from(['en', 'de', 'ja', 'fr', 'ph']),
    'games': st.sampled_from([['paper'], ['paper', 'mtgo'], ['arena'], ['mtgo']]),
    'set': st.sampled_from(['s1', 's2']),
    'collector_number': st.sampled_from(['1', '2']),
    'type_line': st.just('Instant'),
    'layout': st.just('normal'),
})


@settings(max_examples=400, deadline=None)
@given(raw=st.lists(printing, max_size=25))
def test_property_5_language_and_paper_rule(raw):
    cards = [{**c, 'id': f'id{i}'} for i, c in enumerate(raw)]
    kept = select_printings(cards)

    assert all('paper' in c['games'] for c in kept)
    english_paper = {c['oracle_id'] for c in cards if c['lang'] == 'en' and 'paper' in c['games']}
    for c in kept:
        if c['oracle_id'] in english_paper:
            assert c['lang'] == 'en'
    for oracle in {c['oracle_id'] for c in cards if 'paper' in c['games']} - english_paper:
        assert any(c['oracle_id'] == oracle for c in kept)
    # At most one language per card, set and collector number.
    pass2 = [c for c in kept if c['lang'] != 'en']
    keys = [(c['oracle_id'], c['set'], c['collector_number']) for c in pass2]
    assert len(keys) == len(set(keys))
    assert all(card_oracle_id(c) for c in kept)


# ---------------------------------------------------------------------------
# Property 1: First print is unique and earliest
# Validates: Requirements 2.1, 2.2, 2.3
# ---------------------------------------------------------------------------

from datetime import date as _date  # noqa: E402

from scripts.card_extract import choose_first_prints  # noqa: E402

first_print_row = st.fixed_dictionaries({
    'oracle_id': st.sampled_from(['o1', 'o2', 'o3']),
    'released_at': st.one_of(st.none(), st.dates(min_value=_date(1993, 1, 1), max_value=_date(2030, 1, 1))),
    'reprint': st.one_of(st.none(), st.booleans()),
    'promo': st.one_of(st.none(), st.booleans()),
    'booster': st.one_of(st.none(), st.booleans()),
    'set_type': st.sampled_from(['core', 'expansion', 'masters', 'commander', 'promo', None]),
    'collector_number': st.one_of(st.none(), st.from_regex(r'[0-9]{1,3}[a-z★]?', fullmatch=True)),
})


@settings(max_examples=400, deadline=None)
@given(raw=st.lists(first_print_row, max_size=20), shuffle=st.randoms())
def test_property_1_first_print_is_unique_and_earliest(raw, shuffle):
    rows = [{**r, 'id': f'id{i}'} for i, r in enumerate(raw)]
    winners = choose_first_prints(rows)

    by_oracle = {}
    for r in rows:
        by_oracle.setdefault(r['oracle_id'], []).append(r)
    winners_per_oracle = {o: [r for r in rs if r['id'] in winners] for o, rs in by_oracle.items()}
    assert all(len(w) == 1 for w in winners_per_oracle.values())
    assert len(winners) == len(by_oracle)
    for oracle, rs in by_oracle.items():
        dated = [r['released_at'] for r in rs if r['released_at'] is not None]
        if dated:
            assert winners_per_oracle[oracle][0]['released_at'] == min(dated)

    # The result does not depend on input order.
    shuffled = list(rows)
    shuffle.shuffle(shuffled)
    assert choose_first_prints(shuffled) == winners

    # Adding an older printing moves the flag to it (Requirement 2.3).
    if rows:
        oracle = rows[0]['oracle_id']
        older = {**rows[0], 'id': 'older', 'released_at': _date(1990, 1, 1)}
        assert 'older' in choose_first_prints(rows + [older])
        assert len([r for r in rows + [older]
                    if r['oracle_id'] == oracle and r['id'] in choose_first_prints(rows + [older])]) == 1
