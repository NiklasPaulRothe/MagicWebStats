"""Helpers for the old name-based deck URLs (spec S3).

Old links such as ``/decks/show/<name>`` stay valid: they resolve the name to a
deck id and redirect to the id route. A name resolves only when exactly one deck
has it; otherwise the request ends in 404, so an ambiguous name never opens the
wrong deck. Redirects are temporary (302, or 307 for non-GET requests) because a
name may point to another deck after a rename.
"""
from __future__ import annotations

import sqlalchemy as sa
from flask import abort, redirect, request, url_for

from app import db
from app.models import Deck, StatsDeck


def deck_id_for_name(name: str | None, stats: bool = False) -> int:
    """The id of the only deck with this exact name; 404 for none or several.

    ``stats``: look among the statistics decks (for statistics pages), else among the decklists."""
    if not name:
        abort(404)
    model = StatsDeck if stats else Deck
    ids = db.session.scalars(sa.select(model.id).where(model.name == name).limit(2)).all()
    if len(ids) != 1:
        abort(404)
    return ids[0]


def redirect_to(endpoint: str, **values):
    """Redirect to ``endpoint`` and keep the query string.

    GET/HEAD use 302; other methods use 307 so the method and body are kept.
    """
    url = url_for(endpoint, **values)
    if request.query_string:
        url += '?' + request.query_string.decode('utf-8', 'replace')
    code = 302 if request.method in ('GET', 'HEAD') else 307
    return redirect(url, code=code)
