"""Comments on decks (spec S12b).

Any logged-in user who may see a deck's card list may comment on it and reply to a comment. The author edits
and deletes their own comment; the deck owner and admins delete any comment on the deck. A deleted comment with
replies is kept as "deleted comment" so the thread stays readable. Only the deck owner gets the badge: comments by
other users on their decks since ``users.comments_seen_at``. Nothing here commits.
"""
from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa

from app import db
from app.auth import is_admin
from app.models import Deck, DeckComment, User
from app.services.deck_edit_service import can_edit, can_view_cards

MAX_BODY = 2000
RECENT_LIMIT = 100


def _t(message, **kw):
    from app.i18n import _
    return _(message, **kw)


class CommentError(Exception):
    """``str(error)`` is a translated message fit for the user."""


class CommentForbidden(CommentError):
    """The user may not do this (HTTP 403)."""


def now() -> datetime:
    return datetime.now(timezone.utc)


def clean_body(text) -> str:
    body = (text or '').replace('\r\n', '\n').strip()
    if not body:
        raise CommentError(_t('A comment cannot be empty.'))
    if len(body) > MAX_BODY:
        raise CommentError(_t('A comment can have at most %(max)s characters.', max=MAX_BODY))
    return body


def get_comment(deck: Deck, comment_id: int) -> DeckComment:
    comment = db.session.get(DeckComment, comment_id)
    if comment is None or comment.deck_id != deck.id:
        raise CommentError(_t('This comment does not exist.'))
    return comment


def add_comment(deck: Deck, user, text, parent_id=None) -> DeckComment:
    """A new comment, or a reply when ``parent_id`` names a comment of the same deck."""
    if not can_view_cards(deck, user):
        raise CommentForbidden(_t('You may not comment on this deck.'))
    body = clean_body(text)
    parent = None
    if parent_id not in (None, ''):
        try:
            parent = get_comment(deck, int(parent_id))
        except (TypeError, ValueError):
            raise CommentError(_t('This comment does not exist.'))
        if parent.parent_id is not None:              # one thread level: a reply to a reply joins the thread
            parent = db.session.get(DeckComment, parent.parent_id) or parent
    comment = DeckComment(deck_id=deck.id, user_id=user.id, parent_id=parent.id if parent else None, body=body,
                          created_at=now())
    db.session.add(comment)
    db.session.flush()
    return comment


def edit_comment(deck: Deck, user, comment_id: int, text) -> DeckComment:
    comment = get_comment(deck, comment_id)
    if comment.user_id != user.id or comment.deleted_at is not None:
        raise CommentForbidden(_t('Only the author can edit a comment.'))
    body = clean_body(text)
    if body != comment.body:
        comment.body = body
        comment.edited_at = now()
    return comment


def may_delete(deck: Deck, user, comment: DeckComment) -> bool:
    return comment.user_id == user.id or can_edit(deck, user) or is_admin(user)


def _has_replies(comment_id: int) -> bool:
    return db.session.scalar(sa.select(DeckComment.id).where(DeckComment.parent_id == comment_id).limit(1)) is not None


def delete_comment(deck: Deck, user, comment_id: int) -> None:
    """Remove a comment. One with replies stays as "deleted comment"; an empty deleted thread goes completely."""
    comment = get_comment(deck, comment_id)
    if not may_delete(deck, user, comment):
        raise CommentForbidden(_t('You may not delete this comment.'))
    parent_id = comment.parent_id
    if _has_replies(comment.id):
        comment.body = ''
        comment.deleted_at = now()
        return
    db.session.delete(comment)
    db.session.flush()
    if parent_id is not None:
        parent = db.session.get(DeckComment, parent_id)
        if parent is not None and parent.deleted_at is not None and not _has_replies(parent.id):
            db.session.delete(parent)
            db.session.flush()


# --- reading ---------------------------------------------------------------------------------------

def _names(user_ids) -> dict[int, str]:
    ids = {i for i in user_ids if i}
    if not ids:
        return {}
    return dict(db.session.execute(sa.select(User.id, User.username).where(User.id.in_(ids))).all())


def _view(comment: DeckComment, names: dict, deck: Deck, viewer) -> dict:
    deleted = comment.deleted_at is not None
    return {
        'id': comment.id, 'parent_id': comment.parent_id, 'body': '' if deleted else comment.body,
        'author': names.get(comment.user_id) if comment.user_id else None, 'deleted_user': comment.user_id is None,
        'deleted': deleted, 'created_at': comment.created_at, 'edited': comment.edited_at is not None,
        'can_edit': not deleted and viewer is not None and comment.user_id == viewer.id,
        'can_delete': not deleted and viewer is not None and may_delete(deck, viewer, comment),
        'replies': [],
    }


def threads(deck: Deck, viewer) -> list[dict]:
    """Top-level comments oldest first, each with its replies oldest first."""
    rows = list(db.session.scalars(sa.select(DeckComment).where(DeckComment.deck_id == deck.id)
                                   .order_by(DeckComment.created_at, DeckComment.id)))
    names = _names(c.user_id for c in rows)
    views = {c.id: _view(c, names, deck, viewer) for c in rows}
    top = []
    for c in rows:
        if c.parent_id is not None and c.parent_id in views:
            views[c.parent_id]['replies'].append(views[c.id])
        else:
            top.append(views[c.id])
    return top


def comment_count(deck_id: int) -> int:
    return db.session.scalar(sa.select(sa.func.count()).select_from(DeckComment).where(
        DeckComment.deck_id == deck_id, DeckComment.deleted_at.is_(None))) or 0


def _on_own_decks(user):
    """Comments by others on the decks of the user's player (the badge rule)."""
    return (sa.select(DeckComment, Deck.name)
            .join(Deck, Deck.id == DeckComment.deck_id)
            .where(Deck.player_id == user.player_id, DeckComment.deleted_at.is_(None),
                   sa.or_(DeckComment.user_id.is_(None), DeckComment.user_id != user.id)))


def unread_count(user) -> int:
    """The number on the badge. Only deck owners get one."""
    if user is None or not getattr(user, 'is_authenticated', False) or getattr(user, 'player_id', None) is None:
        return 0
    stmt = _on_own_decks(user).with_only_columns(sa.func.count(DeckComment.id))
    if user.comments_seen_at is not None:
        stmt = stmt.where(DeckComment.created_at > user.comments_seen_at)
    return db.session.scalar(stmt) or 0


def recent_on_own_decks(user) -> list[dict]:
    """The newest comments by others on the user's decks, with an "unread" flag."""
    if getattr(user, 'player_id', None) is None:
        return []
    seen = user.comments_seen_at
    rows = db.session.execute(_on_own_decks(user).order_by(DeckComment.created_at.desc(), DeckComment.id.desc())
                              .limit(RECENT_LIMIT)).all()
    names = _names(c.user_id for c, _n in rows)
    out = []
    for comment, deck_name in rows:
        created = comment.created_at
        unread = seen is None or _aware(created) > _aware(seen)
        out.append({'id': comment.id, 'deck_id': comment.deck_id, 'deck': deck_name, 'body': comment.body,
                    'author': names.get(comment.user_id) if comment.user_id else None,
                    'deleted_user': comment.user_id is None, 'created_at': created,
                    'is_reply': comment.parent_id is not None, 'unread': unread})
    return out


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def mark_seen(user) -> None:
    user.comments_seen_at = now()
