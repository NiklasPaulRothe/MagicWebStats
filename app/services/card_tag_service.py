"""Tags per card line (S6e, C7).

A tag is either GLOBAL (``deck_id`` NULL): it belongs to the user and is shared by all their decks,
so renaming it renames it everywhere; or a DECK tag that exists in one deck only (owner answer Q2).
Adding a name uses an existing global tag of that name first, then an existing tag of this deck,
and only then creates a new one with the chosen scope.

Card tags are card edits: owner only, and locked while the deck is linked to a source. Every
change writes an undoable event with the before-state of the touched lines. Nothing commits.
"""

from __future__ import annotations

import sqlalchemy as sa

from app import db
from app.models import CardTag, DeckComponentTag
from app.services.deck_card_service import (_event_lines, _get_lines, _states, check_cards_editable,
                                            line_tag_ids)
from app.services.deck_edit_service import DeckEditError
from app.services.deck_history import record_event

TAG_MAX_LENGTH = 40
MAX_TAGS_PER_LINE = 20


def clean_tag_name(name) -> str:
    from app.i18n import _
    name = ' '.join((name or '').split())
    if not name:
        raise DeckEditError(_('Name is required.'))
    if len(name) > TAG_MAX_LENGTH:
        raise DeckEditError(_('A tag can have at most %(max)s characters.', max=TAG_MAX_LENGTH))
    return name


def available_tags(deck, user) -> list[CardTag]:
    """Tags usable in this deck: the user's global tags and the deck's own tags, by name."""
    return list(db.session.scalars(
        sa.select(CardTag).where(sa.or_(
            sa.and_(CardTag.user_id == user.id, CardTag.deck_id.is_(None)),
            CardTag.deck_id == deck.id))
        .order_by(sa.func.lower(CardTag.name), CardTag.deck_id.is_(None).desc())))


def get_usable_tag(deck, user, tag_id) -> CardTag:
    from app.i18n import _
    tag = db.session.get(CardTag, tag_id) if tag_id is not None else None
    if tag is None or not (tag.deck_id == deck.id or (tag.deck_id is None and tag.user_id == user.id)):
        raise DeckEditError(_('Tag not found.'))
    return tag


def _find(deck, user, name, *, global_scope):
    lowered = name.lower()
    if global_scope:
        return db.session.scalar(sa.select(CardTag).where(
            CardTag.user_id == user.id, CardTag.deck_id.is_(None), sa.func.lower(CardTag.name) == lowered))
    return db.session.scalar(sa.select(CardTag).where(
        CardTag.deck_id == deck.id, sa.func.lower(CardTag.name) == lowered))


def resolve_tag(deck, user, name, *, global_scope=False) -> CardTag:
    """The tag for ``name`` in this deck: an existing global tag, else an existing deck tag, else a
    new tag with the chosen scope. Does not commit."""
    name = clean_tag_name(name)
    tag = _find(deck, user, name, global_scope=True) or _find(deck, user, name, global_scope=False)
    if tag is None:
        tag = CardTag(user_id=user.id, deck_id=None if global_scope else deck.id, name=name)
        db.session.add(tag)
        db.session.flush()
    return tag


def add_tag(deck, user, line_ids, name, *, global_scope=False) -> int:
    """Put a tag on the lines. Returns how many lines got it (lines that have it already are skipped)."""
    from app.i18n import _
    check_cards_editable(deck, user)
    lines = _get_lines(deck, line_ids)
    tag = resolve_tag(deck, user, name, global_scope=global_scope)
    current = line_tag_ids([line.id for line in lines])
    todo = [line for line in lines if tag.id not in current[line.id]]
    if any(len(current[line.id]) >= MAX_TAGS_PER_LINE for line in todo):
        raise DeckEditError(_('A card can have at most %(max)s tags.', max=MAX_TAGS_PER_LINE))
    if not todo:
        return 0
    before = _event_lines(_states(todo))
    for line in todo:
        db.session.add(DeckComponentTag(deck_component_id=line.id, tag_id=tag.id))
    db.session.flush()
    record_event(deck.id, 'tag_add', {'tag': tag.name, 'tag_id': tag.id, 'global': tag.deck_id is None,
                                      'count': len(todo), 'before': before})
    return len(todo)


def remove_tag(deck, user, line_ids, tag_id) -> int:
    """Take a tag off the lines. The tag itself stays (an undo can put it back)."""
    check_cards_editable(deck, user)
    lines = _get_lines(deck, line_ids)
    tag = get_usable_tag(deck, user, tag_id)
    current = line_tag_ids([line.id for line in lines])
    todo = [line for line in lines if tag.id in current[line.id]]
    if not todo:
        return 0
    before = _event_lines(_states(todo))
    db.session.execute(sa.delete(DeckComponentTag).where(
        DeckComponentTag.tag_id == tag.id,
        DeckComponentTag.deck_component_id.in_([line.id for line in todo])))
    db.session.flush()
    record_event(deck.id, 'tag_remove', {'tag': tag.name, 'tag_id': tag.id, 'count': len(todo),
                                         'before': before})
    return len(todo)


def rename_tag(deck, user, tag_id, new_name) -> CardTag:
    """Rename a tag. A global tag is renamed in all the user's decks, a deck tag in this deck only."""
    from app.i18n import _
    check_cards_editable(deck, user)
    tag = get_usable_tag(deck, user, tag_id)
    new_name = clean_tag_name(new_name)
    if new_name == tag.name:
        return tag
    clash = _find(deck, user, new_name, global_scope=tag.deck_id is None)
    if clash is not None and clash.id != tag.id:
        raise DeckEditError(_('A tag with this name already exists.'))
    old = tag.name
    tag.name = new_name
    db.session.flush()
    record_event(deck.id, 'tag_rename', {'tag_id': tag.id, 'old': old, 'new': new_name,
                                         'global': tag.deck_id is None})
    return tag


def tag_names_by_line(line_ids) -> dict[int, list[str]]:
    """Tag names per line id, sorted, for the deck view."""
    ids = list(line_ids)
    out: dict[int, list[str]] = {i: [] for i in ids}
    if ids:
        for line_id, name in db.session.execute(
                sa.select(DeckComponentTag.deck_component_id, CardTag.name)
                .join(CardTag, CardTag.id == DeckComponentTag.tag_id)
                .where(DeckComponentTag.deck_component_id.in_(ids))):
            out[line_id].append(name)
    for names in out.values():
        names.sort(key=str.casefold)
    return out


def copy_line_tags(source_line_ids_to_new: dict[int, int], source_deck_id: int, new_deck_id: int,
                   user_id: int) -> None:
    """Clone helper: global tags are reused, the source deck's own tags are copied to the new deck."""
    if not source_line_ids_to_new:
        return
    tags = line_tag_ids(list(source_line_ids_to_new))
    copies: dict[int, int] = {}
    for old_line, tag_ids in tags.items():
        for tag_id in tag_ids:
            tag = db.session.get(CardTag, tag_id)
            if tag is None:
                continue
            if tag.deck_id == source_deck_id:
                if tag_id not in copies:
                    new_tag = CardTag(user_id=tag.user_id or user_id, deck_id=new_deck_id, name=tag.name)
                    db.session.add(new_tag)
                    db.session.flush()
                    copies[tag_id] = new_tag.id
                tag_id = copies[tag_id]
            db.session.add(DeckComponentTag(deck_component_id=source_line_ids_to_new[old_line], tag_id=tag_id))
    db.session.flush()
