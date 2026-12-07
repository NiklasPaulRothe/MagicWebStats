"""Display formatting shared by templates, routes and API formatters (spec S2).

Dates are shown as "D.M.YYYY" (no zero padding), date-times as "D.M.YYYY HH:MM"
in 24-hour time. Both are independent of the server locale and of the UI
language. Machine values (sorting keys, ``<input type="date">``) stay ISO 8601
and must not go through these functions.
"""
from __future__ import annotations

from datetime import date, datetime

EMPTY = "-"


def format_date(d: date | datetime | str | None) -> str:
    """Format a date as "D.M.YYYY", or "-" for None.

    An ISO string ("2024-03-05", as some services return for sorting) is parsed
    first. Any other string (for example a "–" placeholder) is returned as is.

    >>> format_date(date(2024, 3, 5))
    '5.3.2024'
    """
    if d is None:
        return EMPTY
    if isinstance(d, str):
        try:
            d = date.fromisoformat(d[:10])
        except ValueError:
            return d
    return f"{d.day}.{d.month}.{d.year}"


def format_eur(value) -> str:
    """A euro amount with a decimal comma ("12,34 €"), or "-" for None."""
    if value is None:
        return EMPTY
    return f"{float(value):,.2f}".replace(',', ' ').replace('.', ',').replace(' ', '.') + "\u00a0€"


def format_datetime(dt: datetime | None) -> str:
    """Format a date-time as "D.M.YYYY HH:MM" (24-hour, no seconds), or "-" for None.

    A plain ``date`` is formatted without a time. Time zones are not converted.
    """
    if dt is None:
        return EMPTY
    if not isinstance(dt, datetime):
        return format_date(dt)
    return f"{dt.day}.{dt.month}.{dt.year} {dt.hour:02d}:{dt.minute:02d}"
