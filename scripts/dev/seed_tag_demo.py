"""Demo collection tags, in the LOCAL database only.

    .venv\\Scripts\\python.exe scripts\\dev\\seed_tag_demo.py           # add (or renew) the demo tags
    .venv\\Scripts\\python.exe scripts\\dev\\seed_tag_demo.py --undo    # remove them again

Niklas (the user or player named Niklas) gets ten tags of different sizes on entries of his own collection, picked by
simple rules (foils, staples by name, cheap commons, expensive mythics, a few precon sets, a hand-picked few), so
the tag list and the tag filter show something close to a lived-in collection. Some entries carry several tags.
No collection entry itself is changed. The ids of the created tags are kept in backups/tag_demo_state.json, so --undo
removes exactly these tags (their links go with them). A tag that already exists under the same name is left alone.

Safety: refuses to run unless LOCAL_DATABASE_URL points to localhost. One transaction. The outcome is written to
backups/tag_demo.txt.
"""
from __future__ import annotations

import json
import os
import sys
from urllib.parse import urlsplit

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, ROOT)
from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(ROOT, '.env'))
LOCAL = os.environ.get('LOCAL_DATABASE_URL', '')
if urlsplit(LOCAL.replace('postgres://', 'postgresql://')).hostname not in ('localhost', '127.0.0.1'):
    raise SystemExit('LOCAL_DATABASE_URL does not point to localhost: nothing done.')
os.environ['DATABASE_URL'] = LOCAL          # the app must use the local database only

import sqlalchemy as sa  # noqa: E402

from app import create_app, db  # noqa: E402
from app.models import Card, CollectionEntryTag, CollectionTag, Player, PlayerCollectionCard as E, User  # noqa: E402

STATE = os.path.join(ROOT, 'backups', 'tag_demo_state.json')
REPORT = os.path.join(ROOT, 'backups', 'tag_demo.txt')

STAPLES = ('Sol Ring', 'Command Tower', 'Arcane Signet', 'Cultivate', "Kodama's Reach", 'Rampant Growth',
           'Swords to Plowshares', 'Path to Exile', 'Counterspell', 'Lightning Greaves', 'Swiftfoot Boots',
           'Skullclamp', 'Rhystic Study', 'Cyclonic Rift', 'Toxic Deluge', 'Beast Within', 'Chaos Warp',
           'Smothering Tithe', 'Mystic Remora', 'Demonic Tutor', 'Birds of Paradise', 'Llanowar Elves',
           'Exotic Orchard', 'Fellwar Stone', 'Mind Stone', 'Thought Vessel', 'Blasphemous Act', 'Heroic Intervention')

out: list[str] = []


def entries(*conditions, limit=None, join_card=True):
    """Ids of Niklas's entries that match, oldest first."""
    stmt = sa.select(E.id).select_from(E).outerjoin(Card, Card.id == E.card_id).where(E.player_id == PLAYER, *conditions)
    stmt = stmt.order_by(E.id)
    if limit:
        stmt = stmt.limit(limit)
    return list(db.session.scalars(stmt))


def rules() -> list[tuple[str, list[int]]]:
    return [
        ('Commander staples', entries(E.name.in_(STAPLES))),
        ('Foils', entries(sa.func.lower(E.finish).in_(('foil', 'etched')), limit=400)),
        ('Cheap upgrades', entries(Card.price_eur.is_not(None), Card.price_eur < 1, Card.rarity.in_(('uncommon', 'rare')),
                                   E.id % 13 == 0, limit=160)),
        ('Cube', entries(E.id % 47 == 0, limit=120)),
        ('Bulk', entries(Card.rarity.in_(('common', 'uncommon')), Card.price_eur < 0.2, E.id % 11 == 0, limit=300)),
        ('Display binder', entries(Card.rarity == 'mythic', Card.price_eur > 8, limit=36)),
        ('Precon leftovers', entries(Card.set_code.in_(('c21', 'c20', 'c19', 'c18', 'cmr')), E.id % 5 == 0, limit=140)),
        ('Needs new sleeves', entries(E.condition == 'NM', Card.rarity.in_(('rare', 'mythic')), E.id % 29 == 0, limit=25)),
        ('Signed or altered', entries(Card.rarity.in_(('rare', 'mythic')), E.id % 389 == 0, limit=6)),
        ('Gift', entries(E.id % 997 == 0, limit=8)),
    ]


def remove(ids: list[int]) -> int:
    n = 0
    for tag_id in ids:
        tag = db.session.get(CollectionTag, tag_id)
        if tag is not None:
            db.session.execute(sa.delete(CollectionEntryTag).where(CollectionEntryTag.tag_id == tag_id))
            db.session.delete(tag)
            n += 1
    db.session.flush()
    return n


def find_player() -> int:
    users = db.session.scalars(sa.select(User).where(User.player_id.is_not(None))).all()
    players = {p.id: p.name for p in db.session.scalars(sa.select(Player))}
    niklas = next((u for u in users if u.username.lower() == 'niklas'
                   or (players.get(u.player_id) or '').lower() == 'niklas'), None)
    if niklas is None:
        raise SystemExit('No user named Niklas with a player was found: nothing done.')
    return niklas.player_id


def seed() -> None:
    state = json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {}
    out.append(f'old demo tags removed: {remove(state.get("ids", []))}')
    created: list[int] = []
    have = {t.name.lower() for t in db.session.scalars(sa.select(CollectionTag).where(CollectionTag.player_id == PLAYER))}
    for name, ids in rules():
        if name.lower() in have:
            out.append(f'"{name}": a tag with this name exists already, left alone')
            continue
        if not ids:
            out.append(f'"{name}": no entry matched, not created')
            continue
        tag = CollectionTag(player_id=PLAYER, name=name)
        db.session.add(tag)
        db.session.flush()
        created.append(tag.id)
        db.session.add_all([CollectionEntryTag(entry_id=i, tag_id=tag.id) for i in ids])
        db.session.flush()
        out.append(f'"{name}": {len(ids)} entries')
    from app.services.collection_edit_service import list_tags
    out.append('the tag list now:')
    for t in list_tags(PLAYER):
        out.append(f"    {t['name']}: {t['entries']} entries, {t['cards']} cards")
    db.session.commit()
    json.dump({'ids': created}, open(STATE, 'w', encoding='utf-8'))
    out.append('committed.')


def undo() -> None:
    state = json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {}
    out.append(f'demo tags removed: {remove(state.get("ids", []))}')
    db.session.commit()
    if os.path.exists(STATE):
        os.remove(STATE)
    out.append('committed.')


if __name__ == '__main__':
    app = create_app()
    with app.app_context():
        assert urlsplit(str(db.engine.url)).hostname in ('localhost', '127.0.0.1'), 'not the local database'
        try:
            PLAYER = find_player()
            undo() if '--undo' in sys.argv else seed()
        except BaseException as error:              # noqa: BLE001 - report, roll back, exit
            db.session.rollback()
            out.append(f'ERROR, nothing changed: {error!r}')
            raise
        finally:
            open(REPORT, 'w', encoding='utf-8').write('\n'.join(out) + '\n')
