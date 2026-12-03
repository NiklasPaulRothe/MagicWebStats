"""Demo card packages for the redesigned package pages, in the LOCAL database only.

    .venv\\Scripts\\python.exe scripts\\dev\\seed_package_demo.py           # add (or renew) the demo packages
    .venv\\Scripts\\python.exe scripts\\dev\\seed_package_demo.py --undo    # remove them again

Niklas gets six packages (a legal Commander one, one with problems, colourless, any format, a two-colour land
package and a Modern one); the next two users with a player get public packages that Niklas can copy.
The ids are kept in backups/package_demo_state.json, so --undo removes exactly these packages.

Safety: refuses to run unless LOCAL_DATABASE_URL points to localhost. One transaction. The outcome is written
to backups/package_demo.txt.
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
from app.models import CardPackage, Player, User  # noqa: E402
from app.services import sharing_service as svc  # noqa: E402

STATE = os.path.join(ROOT, 'backups', 'package_demo_state.json')
REPORT = os.path.join(ROOT, 'backups', 'package_demo.txt')

# (name, description, format, public, [(card, copies, category)])
NIKLAS = [
    ('Green ramp', 'Mana in the first three turns for any green Commander deck.', 'Commander', False, [
        ('Rampant Growth', 1, 'Ramp'), ('Cultivate', 1, 'Ramp'), ("Kodama's Reach", 1, 'Ramp'),
        ('Farseek', 1, 'Ramp'), ('Nature\'s Lore', 1, 'Ramp'), ('Three Visits', 1, 'Ramp'),
        ('Skyshroud Claim', 1, 'Ramp'), ('Birds of Paradise', 1, 'Dorks'), ('Llanowar Elves', 1, 'Dorks'),
        ('Elvish Mystic', 1, 'Dorks'), ('Fyndhorn Elves', 1, 'Dorks'), ('Beast Within', 1, 'Removal'),
        ('Heroic Intervention', 1, 'Protection')]),
    ('Black removal suite', 'Spot removal and sweepers. Has two problems on purpose.', 'Commander', False, [
        ('Toxic Deluge', 1, 'Sweepers'), ('Damnation', 1, 'Sweepers'), ('Blasphemous Act', 1, 'Sweepers'),
        ('Go for the Throat', 1, 'Spot removal'), ('Doom Blade', 1, 'Spot removal'),
        ('Vampiric Tutor', 2, 'Tutors'), ('Demonic Tutor', 1, 'Tutors'), ('Mana Crypt', 1, 'Rocks'),
        ('Swamp', 6, None)]),
    ('Mana rocks', 'Colourless acceleration that fits every deck.', 'Commander', False, [
        ('Sol Ring', 1, None), ('Arcane Signet', 1, None), ('Mind Stone', 1, None), ('Fellwar Stone', 1, None),
        ('Thought Vessel', 1, None), ('Commander\'s Sphere', 1, None), ('Talisman of Dominance', 1, None),
        ('Skullclamp', 1, 'Draw')]),
    ('Counter magic', 'Counterspells in any format, no check.', None, False, [
        ('Counterspell', 4, None), ('Mana Leak', 4, None), ('Negate', 3, None), ('Swan Song', 2, None),
        ('Fierce Guardianship', 1, None), ('Cyclonic Rift', 1, None), ('Rhystic Study', 1, None)]),
    ('Gruul lands', 'Lands for red-green decks.', 'Commander', False, [
        ('Command Tower', 1, None), ('Exotic Orchard', 1, None), ('Stomping Ground', 1, None),
        ('Rugged Prairie', 1, None), ('Forest', 8, None), ('Mountain', 7, None)]),
    ('Modern burn', 'The red core of a Modern burn deck.', 'Modern', False, [
        ('Lightning Bolt', 4, 'Burn'), ('Lava Spike', 4, 'Burn'), ('Rift Bolt', 4, 'Burn'),
        ('Boros Charm', 4, 'Burn'), ('Skullcrack', 3, 'Burn'), ('Goblin Guide', 4, 'Creatures'),
        ('Monastery Swiftspear', 4, 'Creatures'), ('Eidolon of the Great Revel', 2, 'Creatures'),
        ('Mountain', 10, None)]),
]
OTHERS = [
    [('Blue card draw', 'Draw spells for blue decks.', 'Commander', True, [
        ('Rhystic Study', 1, None), ('Mystic Remora', 1, None), ('Brainstorm', 1, None), ('Ponder', 1, None),
        ('Preordain', 1, None), ("Jace's Archivist", 1, None)])],
    [('White protection', 'Keep your commander alive.', 'Commander', True, [
        ("Teferi's Protection", 1, None), ('Swords to Plowshares', 1, None), ('Path to Exile', 1, None),
        ('Smothering Tithe', 1, None), ('Esper Sentinel', 1, None)]),
     ('Burn for everyone', 'A pile of red instants, format not set.', None, True, [
         ('Lightning Bolt', 4, None), ('Chain Lightning', 2, None), ('Chaos Warp', 1, None)])],
]

out: list[str] = []


def remove(ids: list[int]) -> int:
    n = 0
    for pid in ids:
        package = db.session.get(CardPackage, pid)
        if package is not None:
            db.session.delete(package)
            n += 1
    db.session.flush()
    return n


def find_users() -> list:
    users = db.session.scalars(sa.select(User).where(User.player_id.is_not(None)).order_by(User.id)).all()
    players = {p.id: p.name for p in db.session.scalars(sa.select(Player))}
    niklas = next((u for u in users if u.username.lower() == 'niklas'
                   or (players.get(u.player_id) or '').lower() == 'niklas'), None)
    if niklas is None:
        raise SystemExit('No user named Niklas with a player was found: nothing done.')
    others = [u for u in users if u.id != niklas.id and not u.username.startswith('demo_')][:2]
    return [niklas] + others


def build(user, specs, ids: list[int]) -> None:
    for name, description, fmt, public, cards in specs:
        package = svc.create_package(user, name, description, fmt, public)
        ids.append(package.id)
        missing = []
        for card, count, category in cards:
            try:
                svc.add_line(package, user, card, count, category)
            except svc.SharingError:
                missing.append(card)
        db.session.flush()
        out.append(f'{user.username}: "{name}" ({fmt or "any format"}, {"public" if public else "private"}), '
                   f'{len(package.lines)} lines' + (f'; not in the card data: {", ".join(missing)}' if missing else ''))


def seed() -> None:
    state = json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {}
    out.append(f'old demo packages removed: {remove(state.get("ids", []))}')
    ids: list[int] = []
    users = find_users()
    build(users[0], NIKLAS, ids)
    for user, specs in zip(users[1:], OTHERS):
        build(user, specs, ids)
    from app.services.package_view_service import tiles
    packages = [db.session.get(CardPackage, i) for i in ids]
    for t in tiles(packages, users[0]):
        out.append(f"check {t['name']}: {t['problems']} problem(s)" + ''.join(f'\n    {m}' for m in t['findings']))
    db.session.commit()
    json.dump({'ids': ids}, open(STATE, 'w', encoding='utf-8'))
    out.append('committed.')


def undo() -> None:
    state = json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {}
    out.append(f'demo packages removed: {remove(state.get("ids", []))}')
    db.session.commit()
    if os.path.exists(STATE):
        os.remove(STATE)
    out.append('committed.')


if __name__ == '__main__':
    app = create_app()
    with app.app_context():
        assert urlsplit(str(db.engine.url)).hostname in ('localhost', '127.0.0.1'), 'not the local database'
        try:
            undo() if '--undo' in sys.argv else seed()
        except BaseException as error:              # noqa: BLE001 - report, roll back, exit
            db.session.rollback()
            out.append(f'ERROR, nothing changed: {error!r}')
            raise
        finally:
            open(REPORT, 'w', encoding='utf-8').write('\n'.join(out) + '\n')
