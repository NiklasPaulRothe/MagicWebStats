"""The deck primer (spec S12b): a Markdown subset, cleaned by an HTML sanitiser.

Allowed: paragraphs, headings, bold, italic, lists, quotes, code, horizontal rules and links (http and https only).
``[[Card name]]`` becomes a link that opens the card popup of a printing of that card; an unknown name stays plain
text. Everything else is removed by ``nh3``, so the result is safe to show to every viewer.
"""
from __future__ import annotations

import re

import markdown
import nh3
import sqlalchemy as sa
from markupsafe import Markup, escape

from app import db
from app.models import Card

MAX_PRIMER = 20000
CARD_LINK = re.compile(r'\[\[([^\[\]\n]{1,150})\]\]')
TAGS = {'p', 'br', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'strong', 'em', 'b', 'i', 'ul', 'ol', 'li', 'blockquote',
        'code', 'pre', 'hr', 'a'}
ATTRIBUTES = {'a': {'href', 'title', 'class', 'data-card-id'}}
NOT_A_CARD_LAYOUTS = ('token', 'double_faced_token', 'emblem', 'art_series')


def _t(message, **kw):
    from app.i18n import _
    return _(message, **kw)


class PrimerError(Exception):
    """``str(error)`` is a translated message fit for the user."""


def clean_primer(text) -> str | None:
    primer = (text or '').replace('\r\n', '\n').strip()
    if len(primer) > MAX_PRIMER:
        raise PrimerError(_t('The primer can have at most %(max)s characters.', max=MAX_PRIMER))
    return primer or None


def _card_ids(names) -> dict[str, str]:
    """A printing id per lower-case card name (or front face name), newest printing first."""
    lowered = {n.strip().lower() for n in names if n.strip()}
    if not lowered:
        return {}
    found: dict[str, str] = {}
    rows = db.session.execute(
        sa.select(Card.id, Card.name).where(sa.func.lower(Card.name).in_(lowered),
                                            Card.layout.not_in(NOT_A_CARD_LAYOUTS))
        .order_by(Card.released_at.desc().nullslast(), Card.id)).all()
    for card_id, name in rows:
        found.setdefault(name.lower(), card_id)
    for name in lowered - set(found):
        card_id = db.session.scalar(
            sa.select(Card.id).where(
                sa.func.lower(Card.name).like(
                    name.replace('\\', '').replace('%', r'\%').replace('_', r'\_') + ' // %', escape='\\'),
                Card.layout.not_in(NOT_A_CARD_LAYOUTS))
            .order_by(Card.released_at.desc().nullslast(), Card.id).limit(1))
        if card_id:
            found[name] = card_id
    return found


def _link_cards(text: str) -> str:
    names = [m.group(1) for m in CARD_LINK.finditer(text)]
    ids = _card_ids(names)

    def replace(match):
        name = match.group(1).strip()
        card_id = ids.get(name.lower())
        if card_id is None:
            return str(escape(name))
        return (f'<a href="#" class="stack-card-btn primer-card" data-card-id="{escape(card_id)}">'
                f'{escape(name)}</a>')
    return CARD_LINK.sub(replace, text)


def render(text: str | None) -> Markup:
    """The primer as safe HTML."""
    if not text:
        return Markup('')
    html = markdown.markdown(_link_cards(text), extensions=['sane_lists'], output_format='html')
    cleaned = nh3.clean(html, tags=TAGS, attributes=ATTRIBUTES, url_schemes={'http', 'https'},
                        link_rel='noopener noreferrer nofollow')
    return Markup(cleaned)
