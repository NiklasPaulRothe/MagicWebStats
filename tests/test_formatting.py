"""Date display formatting (spec S2, requirement 5, Property 3)."""
import re
from datetime import date, datetime

from hypothesis import given, strategies as st

from app.api.formatters import format_date_german
from app.formatting import format_date, format_datetime

DATE_RE = re.compile(r'^(\d{1,2})\.(\d{1,2})\.(\d{4})$')
DATETIME_RE = re.compile(r'^(\d{1,2})\.(\d{1,2})\.(\d{4}) (\d{2}):(\d{2})$')


def test_examples():
    assert format_date(date(2024, 3, 5)) == '5.3.2024'
    assert format_date(date(2024, 12, 25)) == '25.12.2024'
    assert format_date(None) == '-'
    assert format_datetime(datetime(2024, 3, 5, 14, 7, 59)) == '5.3.2024 14:07'
    assert format_datetime(datetime(2024, 3, 5, 0, 0)) == '5.3.2024 00:00'
    assert format_datetime(None) == '-'


def test_date_given_to_datetime_formatter_has_no_time():
    assert format_datetime(date(2024, 3, 5)) == '5.3.2024'


def test_datetime_given_to_date_formatter_drops_time():
    assert format_date(datetime(2024, 3, 5, 23, 59)) == '5.3.2024'


def test_iso_strings_are_parsed_and_placeholders_kept():
    assert format_date('2024-03-05') == '5.3.2024'
    assert format_date('\u2013') == '\u2013'
    assert format_date('') == ''


def test_german_helper_delegates():
    assert format_date_german(date(2024, 3, 5)) == '5.3.2024'
    assert format_date_german(None) == '-'


@given(st.dates(min_value=date(1900, 1, 1), max_value=date(2100, 12, 31)))
def test_property_date_round_trip(d):
    s = format_date(d)
    m = DATE_RE.match(s)
    assert m
    day, month, year = (int(x) for x in m.groups())
    assert date(year, month, day) == d
    assert not m.group(1).startswith('0') and not m.group(2).startswith('0')


@given(st.datetimes(min_value=datetime(1900, 1, 1), max_value=datetime(2100, 12, 31, 23, 59)))
def test_property_datetime_round_trip(dt):
    s = format_datetime(dt)
    m = DATETIME_RE.match(s)
    assert m
    day, month, year, hour, minute = (int(x) for x in m.groups())
    assert datetime(year, month, day, hour, minute) == dt.replace(second=0, microsecond=0)
