"""Tests for app/services/token_service.py (spec S1, tasks 7.2 and 7.3).

Runs on the SQLite test database from tests/conftest.py. Every test builds its
own small card set inside a nested transaction that is rolled back.
"""
import datetime as dt
import itertools

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.models import Card, CardColor, CardFace, CardTokenLink
from app.services.token_service import get_tokens_for_cards
from scripts.card_extract import token_identity

_ids = itertools.count(1)


def _card(session, name, layout='normal', type_line='Creature', oracle=None, colors=(),
          power=None, toughness=None, text='', released='2020-01-01', faces=None, card_id=None):
    card_id = card_id or f'c{next(_ids)}'
    card = Card(
        id=card_id, oracle_id=oracle or f'o-{card_id}', name=name, cmc=0, type_line=type_line,
        oracle_text=text, layout=layout, set_code='tst', set_name='Test', rarity='common',
        released_at=dt.date.fromisoformat(released), power=power, toughness=toughness,
    )
    if layout in ('token', 'double_faced_token', 'emblem'):
        source = {'layout': layout, 'name': name, 'colors': list(colors), 'power': power,
                  'toughness': toughness, 'oracle_text': text}
        if faces:
            source['card_faces'] = [{'name': f[0], 'colors': list(colors), 'power': f[1],
                                     'toughness': f[2], 'oracle_text': ''} for f in faces]
        card.token_identity = token_identity(source)
    session.add(card)
    for c in colors:
        session.add(CardColor(card_id=card_id, color=c))
    for i, face in enumerate(faces or [(name, power, toughness)]):
        session.add(CardFace(card_id=card_id, face_index=i, name=face[0],
                             image_uri=f'https://img/{card_id}/{i}.jpg', power=face[1], toughness=face[2]))
    session.flush()
    return card


def _link(session, source, token=None, token_card_id=None, name=None):
    session.add(CardTokenLink(
        source_card_id=source.id,
        token_card_id=token_card_id or (token.id if token else 'missing'),
        token_name=name or (token.name if token else 'Missing'),
        token_type_line=token.type_line if token else None,
        resolved_token_card_id=token.id if token else None,
    ))
    session.flush()


def test_empty_input_gives_empty_list(db_session):
    assert get_tokens_for_cards([]) == []
    assert get_tokens_for_cards([None, '']) == []


def test_two_treasure_printings_give_one_entry_with_both_sources(db_session):
    t1 = _card(db_session, 'Treasure', 'token', 'Token Artifact — Treasure', text='Sac: add one mana.',
               released='2019-01-01')
    t2 = _card(db_session, 'Treasure', 'token', 'Token Artifact — Treasure', text='Sac: add one mana.',
               released='2023-01-01')
    a = _card(db_session, 'Pitiless Plunderer')
    b = _card(db_session, 'Tireless Provisioner')
    _link(db_session, a, t1)
    _link(db_session, b, t2)

    tokens = get_tokens_for_cards([a.id, b.id])
    assert len(tokens) == 1
    assert tokens[0]['name'] == 'Treasure'
    assert tokens[0]['representative_card_id'] == t2.id          # newest printing
    assert [s['name'] for s in tokens[0]['sources']] == ['Pitiless Plunderer', 'Tireless Provisioner']
    assert tokens[0]['image_front'] == f'https://img/{t2.id}/0.jpg'
    assert tokens[0]['image_back'] is None


def test_zombie_with_and_without_decayed_are_two_tokens(db_session):
    plain = _card(db_session, 'Zombie', 'token', 'Token Creature — Zombie', colors='B', power='2', toughness='2')
    decayed = _card(db_session, 'Zombie', 'token', 'Token Creature — Zombie', colors='B', power='2',
                    toughness='2', text='Decayed')
    titan = _card(db_session, 'Grave Titan')
    other = _card(db_session, 'Jadar')
    _link(db_session, titan, plain)
    _link(db_session, other, decayed)

    tokens = get_tokens_for_cards([titan.id, other.id])
    assert len(tokens) == 2
    assert {t['colors'] for t in tokens} == {'B'}
    assert {(t['power'], t['toughness']) for t in tokens} == {('2', '2')}


def test_two_printings_of_one_source_card_show_once(db_session):
    token = _card(db_session, 'Food', 'token', 'Token Artifact — Food', text='Gain 3 life.')
    p1 = _card(db_session, 'Gilded Goose', oracle='goose')
    p2 = _card(db_session, 'Gilded Goose', oracle='goose')
    _link(db_session, p1, token)
    _link(db_session, p2, token)
    tokens = get_tokens_for_cards([p1.id, p2.id])
    assert len(tokens) == 1 and len(tokens[0]['sources']) == 1


def test_emblems_excluded_by_default_and_included_on_request(db_session):
    emblem = _card(db_session, 'Elspeth Emblem', 'emblem', 'Emblem — Elspeth', text='Creatures get +3/+3.')
    walker = _card(db_session, 'Elspeth, Knight-Errant', type_line='Legendary Planeswalker — Elspeth')
    _link(db_session, walker, emblem)
    assert get_tokens_for_cards([walker.id]) == []
    tokens = get_tokens_for_cards([walker.id], include_emblems=True)
    assert len(tokens) == 1 and tokens[0]['is_emblem'] is True


def test_unresolved_links_are_ignored(db_session):
    card = _card(db_session, 'Some Card')
    _link(db_session, card, token=None, token_card_id='gone', name='Unknown Token')
    assert get_tokens_for_cards([card.id]) == []


def test_double_faced_token_has_front_and_back_image(db_session):
    dft = _card(db_session, 'Human // Werewolf', 'double_faced_token', 'Token Creature — Human // Werewolf',
                faces=[('Human', '1', '1'), ('Werewolf', '2', '2')])
    source = _card(db_session, 'Village Rites')
    _link(db_session, source, dft)
    [token] = get_tokens_for_cards([source.id])
    assert token['image_front'].endswith('/0.jpg') and token['image_back'].endswith('/1.jpg')
    assert (token['power'], token['toughness']) == ('1', '1')


def test_only_given_cards_count_as_sources(db_session):
    token = _card(db_session, 'Clue', 'token', 'Token Artifact — Clue', text='Draw a card.')
    mine = _card(db_session, 'Tireless Tracker')
    not_mine = _card(db_session, 'Thraben Inspector')
    _link(db_session, mine, token)
    _link(db_session, not_mine, token)
    [clue] = get_tokens_for_cards([mine.id])
    assert [s['name'] for s in clue['sources']] == ['Tireless Tracker']


# ---------------------------------------------------------------------------
# Property 6: Token listing lists each token once
# Validates: Requirements 5.4, 5.6
# ---------------------------------------------------------------------------

TOKEN_KINDS = [  # (name, colors, power, toughness, text)
    ('Treasure', '', None, None, 'Sac: add one mana.'),
    ('Zombie', 'B', '2', '2', ''),
    ('Zombie', 'B', '2', '2', 'Decayed'),
    ('Soldier', 'W', '1', '1', ''),
    ('Food', '', None, None, 'Gain 3 life.'),
]


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    printings=st.lists(st.sampled_from(range(len(TOKEN_KINDS))), min_size=1, max_size=8),
    links=st.lists(st.tuples(st.integers(0, 5), st.integers(0, 7)), max_size=15),
    chosen=st.sets(st.integers(0, 5)),
)
def test_property_6_token_listing_lists_each_token_once(app, printings, links, chosen):
    from app import db
    with app.app_context():
        db.session.begin_nested()
        try:
            tokens = []
            for kind in printings:
                name, colors, p, t, text = TOKEN_KINDS[kind]
                tokens.append((kind, _card(db.session, name, 'token', f'Token — {name}', colors=colors,
                                           power=p, toughness=t, text=text)))
            sources = [_card(db.session, f'Source {i}') for i in range(6)]
            linked = set()
            for s_idx, t_idx in links:
                kind, tok = tokens[t_idx % len(tokens)]
                key = (s_idx, tok.id)
                if key in linked:
                    continue
                linked.add(key)
                _link(db.session, sources[s_idx], tok)

            result = get_tokens_for_cards([sources[i].id for i in chosen])

            identities = [r['identity'] for r in result]
            assert len(identities) == len(set(identities))
            expected = {}
            for s_idx, token_id in linked:
                if s_idx not in chosen:
                    continue
                kind = next(k for k, tok in tokens if tok.id == token_id)
                ident = next(tok.token_identity for k, tok in tokens if tok.id == token_id)
                expected.setdefault(ident, set()).add(sources[s_idx].id)
            assert {r['identity']: {s['card_id'] for s in r['sources']} for r in result} == expected
        finally:
            db.session.rollback()
