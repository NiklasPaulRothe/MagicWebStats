"""Display formatting shared by templates, routes and API formatters (spec S2).

Dates are shown as "D.M.YYYY" (no zero padding), date-times as "D.M.YYYY HH:MM"
in 24-hour time. Both are independent of the server locale and of the UI
language. Machine values (sorting keys, ``<input type="date">``) stay ISO 8601
and must not go through these functions.
"""
from __future__ import annotations

from datetime import date, datetime

EMPTY = "-"


def format_date(d: date | datetime | None) -> str:
    """Format a date as "D.M.YYYY", or "-" for None.

    >>> format_date(date(2024, 3, 5))
    '5.3.2024'
    """
    if d is None:
        return EMPTY
    return f"{d.day}.{d.month}.{d.year}"


def format_datetime(dt: datetime | None) -> str:
    """Format a date-time as "D.M.YYYY HH:MM" (24-hour, no seconds), or "-" for None.

    A plain ``date`` is formatted without a time. Time zones are not converted.
    """
    if dt is None:
        return EMPTY
    if not isinstance(dt, datetime):
        return format_date(dt)
    return f"{dt.day}.{dt.month}.{dt.year} {dt.hour:02d}:{dt.minute:02d}"
