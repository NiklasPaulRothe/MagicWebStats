"""Demo data for the trading pages, in the LOCAL database only.

    .venv\\Scripts\\python.exe scripts\\dev\\seed_trade_demo.py           # add (or renew) the demo data
    .venv\\Scripts\\python.exe scripts\\dev\\seed_trade_demo.py --undo    # remove it again

Who gets data: Niklas (the user or player named Niklas) and the two next users that have a player. When fewer
than two such users exist, two demo users are created ("demo_mara", "demo_jonas", no usable password).

What is added, all of it marked so --undo finds it:
- collection entries in the location "Trade binder (demo)" with copies for trade (several conditions,
  finishes and languages; one card Niklas also plays in a deck, to show the deck warning);
- wishlist items whose note starts with "[demo]" (one of Niklas's is not offered, to show hidden items);
- "trade lists visible" switched on for the three users (the old values are saved and restored by --undo).
The lists are built so that each pair of users has matches in both directions.

Safety: refuses to run unless LOCAL_DATABASE_URL points to localhost; the app is started on that database only.
One transaction; nothing is changed when an error occurs. Writes the outcome to backups/trade_demo.txt.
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
from app.models import AcquireItem, Card, Player, PlayerCollectionCard, User  # noqa: E402

LOCATION = 'Trade binder (demo)'
MARK = '[demo]'
STATE = os.path.join(ROOT, 'backups', 'trade_demo_state.json')
REPORT = os.path.join(ROOT, 'backups', 'trade_demo.txt')

# (card name, copies for trade, finish, condition, language)
TRADES = {
    'niklas': [('Fierce Guardianship', 1, 'Normal', 'NM', 'EN'), ('Deadly Rollick', 1, 'Normal', 'NM', 'EN'),
               ('Anointed Procession', 1, 'Normal', 'LP', 'EN'), ('Craterhoof Behemoth', 1, 'Foil', 'NM', 'EN'),
               ('Jeweled Lotus', 1, 'Normal', 'NM', 'EN'), ('Sol Ring', 2, 'Normal', 'LP', 'EN'),
               ('Heroic Intervention', 1, 'Normal', 'NM', 'DE'), ('Toxic Deluge', 1, 'Normal', 'NM', 'EN'),
               ('Blasphemous Act', 2, 'Normal', 'MP', 'EN'), ('Rampant Growth', 4, 'Normal', 'NM', 'EN'),
               ('Skullclamp', 1, 'Normal', 'NM', 'EN')],
    'a': [('Rhystic Study', 1, 'Normal', 'NM', 'EN'), ('Smothering Tithe', 1, 'Foil', 'NM', 'EN'),
          ('Cyclonic Rift', 1, 'Normal', 'LP', 'EN'), ('Esper Sentinel', 1, 'Normal', 'NM', 'EN'),
          ('Swords to Plowshares', 2, 'Normal', 'NM', 'EN'), ('Arcane Signet', 3, 'Normal', 'NM', 'EN'),
          ('Command Tower', 2, 'Normal', 'NM', 'EN'), ('Cultivate', 4, 'Normal', 'LP', 'EN'),
          ('Beast Within', 2, 'Normal', 'NM', 'EN'), ('Ancient Tomb', 1, 'Normal', 'MP', 'EN'),
          ('Mystic Remora', 1, 'Normal', 'NM', 'EN'), ('Counterspell', 3, 'Normal', 'NM', 'DE')],
    'b': [('Demonic Tutor', 1, 'Normal', 'LP', 'EN'), ('Vampiric Tutor', 1, 'Normal', 'MP', 'EN'),
          ("Teferi's Protection", 1, 'Normal', 'NM', 'EN'), ('The One Ring', 1, 'Normal', 'NM', 'EN'),
          ('Lightning Greaves', 2, 'Normal', 'NM', 'EN'), ('Swiftfoot Boots', 2, 'Normal', 'NM', 'EN'),
          ('Birds of Paradise', 1, 'Normal', 'NM', 'EN'), ('Llanowar Elves', 4, 'Normal', 'NM', 'EN'),
          ('Chaos Warp', 1, 'Normal', 'NM', 'EN'), ('Path to Exile', 2, 'Foil', 'NM', 'EN'),
          ('Doubling Season', 1, 'Normal', 'LP', 'EN'), ('Exotic Orchard', 2, 'Normal', 'NM', 'EN'),
          ("Kodama's Reach", 3, 'Normal', 'NM', 'EN')],
}
# (card name, count, finish, language, note, offered)
WANTS = {
    'niklas': [('Rhystic Study', 1, 'Normal', 'EN', 'for my blue decks', True),
               ('Cyclonic Rift', 1, 'Normal', 'EN', '', True),
               ('Demonic Tutor', 1, 'Normal', 'EN', '', True),
               ("Teferi's Protection", 1, 'Normal', 'EN', '', True),
               ('Path to Exile', 2, 'Foil', 'EN', 'foil only', True),
               ('Counterspell', 2, 'Normal', 'EN', '', True),
               ('Doubling Season', 1, 'Normal', 'EN', '', True),
               ('Mana Crypt', 1, 'Normal', 'EN', 'nobody trades it yet', True),
               ("Gaea's Cradle", 1, 'Normal', 'EN', 'not shown to others', False)],
    'a': [('Fierce Guardianship', 1, 'Normal', 'EN', '', True), ('Toxic Deluge', 1, 'Normal', 'EN', '', True),
          ('Craterhoof Behemoth', 1, 'Normal', 'EN', '', True), ('Lightning Greaves', 1, 'Normal', 'EN', '', True),
          ('Llanowar Elves', 2, 'Normal', 'EN', '', True)],
    'b': [('Jeweled Lotus', 1, 'Normal', 'EN', '', True), ('Anointed Procession', 1, 'Normal', 'EN', '', True),
          ('Sol Ring', 2, 'Normal', 'EN', '', True), ('Esper Sentinel', 1, 'Normal', 'EN', '', True),
          ('Ancient Tomb', 1, 'Normal', 'EN', '', True), ('Skullclamp', 1, 'Normal', 'EN', '', True)],
}
DEMO_USERS = [('demo_mara', 'Mara (demo)'), ('demo_jonas', 'Jonas (demo)')]

out: list[str] = []


def printing(name: str) -> Card | None:
    """An English, non-promo printing with a price (newest first), else any printing of the card."""
    cards = db.session.scalars(sa.select(Card).where(sa.func.lower(Card.name) == name.lower())).all()
    if not cards:
        cards = db.session.scalars(sa.select(Card).where(sa.func.lower(Card.name).like(name.lower() + ' // %'))).all()
    if not cards:
        return None

    def rank(c):
        return ((c.lang or 'en') == 'en', not c.promo, c.price_eur is not None,
                c.released_at is not None, c.released_at or 0)
    return max(cards, key=rank)


def remove_demo() -> dict:
    n_coll = db.session.execute(sa.delete(PlayerCollectionCard).where(
        PlayerCollectionCard.location == LOCATION, PlayerCollectionCard.notes.like(MARK + '%'))).rowcount
    n_want = db.session.execute(sa.delete(AcquireItem).where(
        AcquireItem.deck_id.is_(None), AcquireItem.note.like(MARK + '%'))).rowcount
    return {'collection': n_coll, 'wishlist': n_want}


def find_users(state: dict) -> dict:
    users = db.session.scalars(sa.select(User).where(User.player_id.is_not(None)).order_by(User.id)).all()
    players = {p.id: p.name for p in db.session.scalars(sa.select(Player))}
    niklas = next((u for u in users if u.username.lower() == 'niklas'
                   or (players.get(u.player_id) or '').lower() == 'niklas'), None)
    if niklas is None:
        raise SystemExit('No user named Niklas with a player was found: nothing done.')
    others = [u for u in users if u.id != niklas.id and not u.username.startswith('demo_')]
    created = []
    demo = [u for u in users if u.username.startswith('demo_')]
    while len(others) + len(demo) < 2:
        username, player_name = DEMO_USERS[len(demo)]
        player = Player(name=player_name)
        db.session.add(player)
        db.session.flush()
        user = User(username=username, email=f'{username}@example.invalid', player_id=player.id, active=True,
                    role='user')
        user.set_password(os.urandom(24).hex())       # nobody knows it: a demo account only
        db.session.add(user)
        db.session.flush()
        demo.append(user)
        created.append({'user_id': user.id, 'player_id': player.id, 'username': username})
    state.setdefault('created', []).extend(created)
    picked = (others + demo)[:2]
    return {'niklas': niklas, 'a': picked[0], 'b': picked[1]}


def mark_deck_copy(player_id: int, state: dict) -> str | None:
    """Put one of the player's own copies of a card his decks need on the trade list, so the trade page shows
    the "used in a deck" warning. The old value is saved; --undo puts it back. Returns the card name."""
    from app.services.trade_service import deck_use
    use = deck_use(player_id)
    owned: dict[str, int] = {}
    entries = db.session.execute(
        sa.select(PlayerCollectionCard, Card).join(Card, Card.id == PlayerCollectionCard.card_id)
        .where(PlayerCollectionCard.player_id == player_id, PlayerCollectionCard.location != LOCATION)
        .order_by(Card.name)).all()
    for entry, card in entries:
        owned[card.oracle_id] = owned.get(card.oracle_id, 0) + int(entry.count)
    for entry, card in entries:
        used = use.get(card.oracle_id, (0, []))[0]
        if used and owned[card.oracle_id] <= used and not entry.for_trade_count and 'Basic' not in card.type_line:
            state.setdefault('for_trade', {})[str(entry.id)] = int(entry.for_trade_count or 0)
            entry.for_trade_count = 1
            return card.name
    return None


def seed() -> None:
    state = json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {}
    removed = remove_demo()
    out.append(f'old demo rows removed: {removed}')
    for entry_id, value in state.pop('for_trade', {}).items():      # a renewed run marks afresh
        entry = db.session.get(PlayerCollectionCard, int(entry_id))
        if entry is not None:
            entry.for_trade_count = value
    people = find_users(state)
    visible = state.setdefault('trade_visible', {})
    for key, user in people.items():
        visible.setdefault(str(user.id), bool(user.trade_visible))     # the first value seen is restored by --undo
        user.trade_visible = True
        out.append(f'{key}: user {user.username} (id {user.id}, player {user.player_id}), trade lists visible')

    missing = set()
    for key, rows in TRADES.items():
        player_id = people[key].player_id
        if key == 'niklas':
            warned = mark_deck_copy(player_id, state)
            out.append(f'niklas: own copy of {warned} put on the trade list (shows the deck warning)' if warned
                       else 'niklas: no own copy that a deck needs was found (no deck warning shown)')
        for name, n, finish, condition, language in rows:
            card = printing(name)
            if card is None:
                missing.add(name)
                continue
            db.session.add(PlayerCollectionCard(
                player_id=player_id, card_id=card.id, scryfall_id=card.id, finish=finish, condition=condition,
                language=language, name=card.name, set_code=card.set_code, set_name=card.set_name,
                collector_number=card.collector_number, count=n, for_trade_count=n, location=LOCATION,
                notes=f'{MARK} trade demo'))
        db.session.flush()
        out.append(f'{key}: {sum(1 for r in rows if r[0] not in missing)} demo trade lines')

    for key, rows in WANTS.items():
        player_id = people[key].player_id
        added = 0
        for name, n, finish, language, note, offered in rows:
            card = printing(name)
            if card is None:
                missing.add(name)
                continue
            exists = db.session.scalar(sa.select(AcquireItem.id).where(
                AcquireItem.player_id == player_id, AcquireItem.deck_id.is_(None), AcquireItem.card_id == card.id,
                AcquireItem.finish == finish, AcquireItem.language == language))
            if exists:
                continue                                  # the player already wants this printing
            db.session.add(AcquireItem(player_id=player_id, deck_id=None, card_id=card.id, finish=finish,
                                       language=language, count=n, note=f'{MARK} {note}'.strip(), offered=offered))
            added += 1
        db.session.flush()
        out.append(f'{key}: {added} wishlist items')
    if missing:
        out.append(f'not in the card data (skipped): {", ".join(sorted(missing))}')

    from app.services.trade_service import matches
    for key, user in people.items():
        found = matches(user)
        out.append(f'matches for {user.username}: ' + ', '.join(
            f"{m['name']} (they have {len(m['they_have'])}, I have {len(m['i_have'])})" for m in found))
    db.session.commit()
    json.dump(state, open(STATE, 'w', encoding='utf-8'), indent=1)
    out.append('committed.')


def undo() -> None:
    state = json.load(open(STATE, encoding='utf-8')) if os.path.exists(STATE) else {}
    out.append(f'demo rows removed: {remove_demo()}')
    for entry_id, value in state.get('for_trade', {}).items():
        entry = db.session.get(PlayerCollectionCard, int(entry_id))
        if entry is not None:
            entry.for_trade_count = value
    for user_id, value in state.get('trade_visible', {}).items():
        user = db.session.get(User, int(user_id))
        if user is not None:
            user.trade_visible = value
    for c in state.get('created', []):
        db.session.execute(sa.delete(AcquireItem).where(AcquireItem.player_id == c['player_id']))
        db.session.execute(sa.delete(PlayerCollectionCard).where(PlayerCollectionCard.player_id == c['player_id']))
        db.session.execute(sa.delete(User).where(User.id == c['user_id']))
        db.session.execute(sa.delete(Player).where(Player.id == c['player_id']))
        out.append(f"demo user {c['username']} removed")
    db.session.commit()
    if os.path.exists(STATE):
        os.remove(STATE)
    out.append('trade visibility restored; committed.')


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
