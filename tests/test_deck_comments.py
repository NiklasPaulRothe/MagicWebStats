"""Spec S12b: comments on decks with replies, the badge for the deck owner, and the primer."""
from datetime import date, datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from flask_login import FlaskLoginClient

from app import db as _db
from app.models import AuditLog, Card, ColorIdentity, Deck, DeckBoard, DeckComment, DeckEvent, Player, User
from app.services import deck_comment_service as svc
from app.services import primer_service

MODELS = (AuditLog, DeckEvent, DeckComment, DeckBoard, Deck, Card, User, Player, ColorIdentity)


def _wipe():
    for m in MODELS:
        _db.session.query(m).delete()
    _db.session.commit()


@pytest.fixture()
def base(app):
    """Alice owns the site-wide deck 1 and the private deck 2; Bob and Carol comment; Root is an admin."""
    with app.app_context():
        _wipe()
        for uid, name, pid, role in ((1, 'alice', 1, 'user'), (2, 'bob', 2, 'user'), (3, 'carol', 3, 'user'),
                                     (4, 'root', None, 'admin')):
            user = User(id=uid, username=name, email=f'{name}@e.com', player_id=pid, active=True, role=role)
            user.set_password('pw')
            _db.session.add(user)
        _db.session.add_all([Player(id=1, name='Alice'), Player(id=2, name='Bob'), Player(id=3, name='Carol'),
                             ColorIdentity(name='G', amount=1)])
        _db.session.add(Card(id='bolt', oracle_id='o-bolt', name='Lightning Bolt', type_line='Instant', layout='normal',
                             set_code='x', set_name='X', rarity='common', released_at=date(2020, 1, 1), lang='en'))
        _db.session.add_all([
            Deck(id=1, name='Elves', commander='Leader', player_id=1, active=True, color_identity='G'),
            Deck(id=2, name='Secret', commander='Leader', player_id=1, active=True, color_identity='G',
                 visibility='private')])
        _db.session.commit()
        yield
        _db.session.rollback()
        _wipe()


def _user(uid):
    return _db.session.get(User, uid)


def _deck(did=1):
    return _db.session.get(Deck, did)


def _client(app, uid=None):
    app.test_client_class = FlaskLoginClient
    return app.test_client() if uid is None else app.test_client(user=_user(uid))


# --- writing -------------------------------------------------------------------------------------

def test_a_viewer_comments_and_replies(app, base):
    first = svc.add_comment(_deck(), _user(2), '  Nice deck!  ')
    reply = svc.add_comment(_deck(), _user(1), 'Thanks', parent_id=first.id)
    nested = svc.add_comment(_deck(), _user(3), 'Agreed', parent_id=reply.id)
    _db.session.commit()
    assert first.body == 'Nice deck!' and reply.parent_id == first.id
    assert nested.parent_id == first.id                  # a reply to a reply joins the thread
    threads = svc.threads(_deck(), _user(2))
    assert len(threads) == 1 and [r['body'] for r in threads[0]['replies']] == ['Thanks', 'Agreed']
    assert threads[0]['author'] == 'bob'


@pytest.mark.parametrize('text', ['', '   ', 'x' * 2001])
def test_empty_and_too_long_comments_are_refused(app, base, text):
    with pytest.raises(svc.CommentError):
        svc.add_comment(_deck(), _user(2), text)


def test_a_reply_must_be_to_a_comment_of_the_same_deck(app, base):
    _db.session.add(Deck(id=3, name='Other', commander='Leader', player_id=1, active=True, color_identity='G'))
    _db.session.commit()
    other = svc.add_comment(_deck(3), _user(2), 'there')
    with pytest.raises(svc.CommentError):
        svc.add_comment(_deck(), _user(2), 'here', parent_id=other.id)
    with pytest.raises(svc.CommentError):
        svc.add_comment(_deck(), _user(2), 'here', parent_id='abc')


def test_nobody_but_the_owner_comments_on_a_private_deck(app, base):
    with pytest.raises(svc.CommentForbidden):
        svc.add_comment(_deck(2), _user(2), 'Hello')
    assert svc.add_comment(_deck(2), _user(1), 'Note to self').id


# --- editing and deleting ------------------------------------------------------------------------

def test_only_the_author_edits(app, base):
    comment = svc.add_comment(_deck(), _user(2), 'first')
    svc.edit_comment(_deck(), _user(2), comment.id, 'second')
    assert comment.body == 'second' and comment.edited_at is not None
    with pytest.raises(svc.CommentForbidden):
        svc.edit_comment(_deck(), _user(1), comment.id, 'owner may not edit')


@pytest.mark.parametrize('deleter', [2, 1, 4])        # the author, the deck owner, an admin
def test_who_may_delete(app, base, deleter):
    comment = svc.add_comment(_deck(), _user(2), 'bye')
    _db.session.commit()
    svc.delete_comment(_deck(), _user(deleter), comment.id)
    _db.session.commit()
    assert _db.session.get(DeckComment, comment.id) is None


def test_another_user_may_not_delete(app, base):
    comment = svc.add_comment(_deck(), _user(2), 'mine')
    with pytest.raises(svc.CommentForbidden):
        svc.delete_comment(_deck(), _user(3), comment.id)


def test_a_deleted_comment_with_replies_stays_as_deleted(app, base):
    first = svc.add_comment(_deck(), _user(2), 'question')
    reply = svc.add_comment(_deck(), _user(1), 'answer', parent_id=first.id)
    _db.session.commit()
    svc.delete_comment(_deck(), _user(2), first.id)
    _db.session.commit()
    view = svc.threads(_deck(), _user(1))[0]
    assert view['deleted'] and view['body'] == '' and view['replies'][0]['body'] == 'answer'
    svc.delete_comment(_deck(), _user(1), reply.id)          # the last reply goes: the empty thread goes too
    _db.session.commit()
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckComment)) == 0


def test_a_deleted_user_is_shown_as_deleted_user(app, base):
    comment = svc.add_comment(_deck(), _user(2), 'old')
    comment.user_id = None                                   # what ON DELETE SET NULL does
    _db.session.commit()
    view = svc.threads(_deck(), _user(1))[0]
    assert view['deleted_user'] and view['author'] is None


# --- the badge -----------------------------------------------------------------------------------

def test_the_badge_counts_comments_of_others_on_own_decks(app, base):
    svc.add_comment(_deck(), _user(2), 'one')
    svc.add_comment(_deck(), _user(3), 'two')
    svc.add_comment(_deck(), _user(1), 'my own')
    _db.session.commit()
    assert svc.unread_count(_user(1)) == 2
    assert svc.unread_count(_user(2)) == 0                   # Bob owns no deck: no badge for replies
    svc.mark_seen(_user(1))
    _db.session.commit()
    assert svc.unread_count(_user(1)) == 0
    later = svc.add_comment(_deck(), _user(2), 'three')
    later.created_at = datetime.now(timezone.utc) + timedelta(seconds=5)
    _db.session.commit()
    assert svc.unread_count(_user(1)) == 1


def test_deleted_comments_do_not_count(app, base):
    comment = svc.add_comment(_deck(), _user(2), 'gone soon')
    svc.add_comment(_deck(), _user(1), 'reply', parent_id=comment.id)
    _db.session.commit()
    svc.delete_comment(_deck(), _user(2), comment.id)
    _db.session.commit()
    assert svc.unread_count(_user(1)) == 0


# --- the primer ----------------------------------------------------------------------------------

def test_the_primer_renders_a_markdown_subset_and_card_links(app, base):
    html = str(primer_service.render('# Plan\n\n**Turn 1** ramp, then [[Lightning Bolt]] and [[No Such Card]].\n\n'
                                     '- one\n- two\n\n[site](https://example.com)'))
    assert '<h1>Plan</h1>' in html and '<strong>Turn 1</strong>' in html and '<li>one</li>' in html
    assert 'data-card-id="bolt"' in html and 'stack-card-btn' in html
    assert 'No Such Card' in html and html.count('data-card-id') == 1
    assert 'href="https://example.com"' in html and 'noopener' in html


@pytest.mark.parametrize('evil', ['<script>alert(1)</script>', '[x](javascript:alert(1))',
                                  '<img src=x onerror=alert(1)>', '<a href="#" onclick="x()">a</a>'])
def test_the_primer_removes_unsafe_html(app, base, evil):
    html = str(primer_service.render(evil))
    assert '<script' not in html and 'javascript:' not in html and 'onerror' not in html and 'onclick' not in html


def test_the_primer_length_is_limited():
    assert primer_service.clean_primer('  ') is None
    with pytest.raises(primer_service.PrimerError):
        primer_service.clean_primer('x' * (primer_service.MAX_PRIMER + 1))


# --- pages ---------------------------------------------------------------------------------------

def test_the_deck_page_shows_the_primer_but_not_the_comments(app, base):
    _deck().primer = 'Play [[Lightning Bolt]]'
    svc.add_comment(_deck(), _user(2), '<b>not bold</b>')
    _db.session.commit()
    html = _client(app, 3).get('/decks/overview/1').get_data(as_text=True)
    assert 'id="primer"' in html and 'data-card-id="bolt"' in html and 'id="card-modal"' in html
    # The comments are hidden for now (owner decision); they are kept in the database.
    assert 'id="comments"' not in html and 'not bold' not in html
    assert len(svc.threads(_deck(), _user(2))) == 1


def test_a_private_deck_shows_no_comments_to_others(app, base):
    for page in ('/decks/2', '/decks/overview/2'):
        html = _client(app, 2).get(page).get_data(as_text=True)
        assert 'id="comments"' not in html


def test_posting_a_comment_and_a_reply(app, base):
    client = _client(app, 2)
    r = client.post('/decks/1/comments', data={'body': 'Hello'})
    assert r.status_code == 302 and r.headers['Location'].endswith('#comments')
    first = _db.session.scalar(sa.select(DeckComment))
    client.post('/decks/1/comments', data={'body': 'Again', 'parent_id': str(first.id)})
    assert _db.session.scalar(sa.select(sa.func.count()).select_from(DeckComment)
                              .where(DeckComment.parent_id == first.id)) == 1


def test_posting_on_a_private_deck_of_another_user_is_refused(app, base):
    assert _client(app, 2).post('/decks/2/comments', data={'body': 'Hi'}).status_code == 403


def test_editing_and_deleting_through_the_pages(app, base):
    comment = svc.add_comment(_deck(), _user(2), 'typo')
    _db.session.commit()
    client = _client(app, 2)
    client.post(f'/decks/1/comments/{comment.id}/edit', data={'body': 'fixed'})
    assert _db.session.get(DeckComment, comment.id).body == 'fixed'
    client.post(f'/decks/1/comments/{comment.id}/delete')
    assert _db.session.get(DeckComment, comment.id) is None


def test_another_user_cannot_delete_through_the_page(app, base):
    comment = svc.add_comment(_deck(), _user(2), 'mine')
    _db.session.commit()
    assert _client(app, 3).post(f'/decks/1/comments/{comment.id}/delete').status_code == 403


def test_the_comments_page_marks_comments_as_read(app, base):
    svc.add_comment(_deck(), _user(2), 'Hello Alice')
    _db.session.commit()
    client = _client(app, 1)
    menu = client.get('/decks/1').get_data(as_text=True)
    assert 'id="comments-badge"' not in menu and 'id="nav-comments"' not in menu   # hidden for now
    html = client.get('/decks/comments').get_data(as_text=True)                   # the page still works
    assert 'Hello Alice' in html and 'my-comments' in html
    assert svc.unread_count(_user(1)) == 0


def test_the_comment_routes_need_a_login(app, base):
    for method, url in (('get', '/decks/comments'), ('post', '/decks/1/comments')):
        r = getattr(_client(app), method)(url)
        assert r.status_code in (301, 302) and '/login' in r.headers['Location']


def test_the_owner_saves_the_primer_on_the_edit_page(app, base):
    r = _client(app, 1).post('/decks/1/edit', data={'name': 'Elves', 'current_name': 'Elves',
                                                    'primer': '## How to play', 'submit': 'x'})
    assert r.status_code == 302 and _deck().primer == '## How to play'
