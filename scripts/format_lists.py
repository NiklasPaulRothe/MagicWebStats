"""Format lists for the nightly job (spec S9): the Canadian Highlander points list.

``parse_points_page`` is pure (HTML text in, ``{card name: points}`` out) so it is tested without a
network. ``run_formats_phase`` fetches the page and replaces the stored list only when the new list
looks plausible; on any failure the last stored list stays (plan 7.1, owner answer Q10).
"""
from __future__ import annotations

from html.parser import HTMLParser

import requests

POINTS_URL = 'https://canadianhighlander.ca/points-list/'
POINTS_FORMAT = 'Canadian Highlander'
MIN_ROWS = 10          # a list with fewer rows is not a real list
MIN_SHARE = 0.5        # a list under half the stored size is not trusted


class _Rows(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self._row = []
        elif tag in ('td', 'th') and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self._cell is not None and self._row is not None:
            self._row.append(' '.join(''.join(self._cell).split()))
            self._cell = None
        elif tag == 'tr' and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None


def parse_points_page(html: str) -> dict[str, int]:
    """Card name -> points from the points page. Rows without a whole-number second cell are skipped."""
    parser = _Rows()
    parser.feed(html or '')
    points: dict[str, int] = {}
    for row in parser.rows:
        if len(row) < 2 or not row[1].isdigit():
            continue
        name = row[0].replace('\u2019', "'").strip()
        if name:
            points[name] = int(row[1])
    return points


def plausible(new_count: int, stored_count: int) -> bool:
    if new_count < MIN_ROWS:
        return False
    return stored_count == 0 or new_count >= stored_count * MIN_SHARE


def run_formats_phase(conn, fetch=None) -> None:
    """Fetch the Canadian Highlander list and store it. Non-fatal: a failure keeps the stored list."""
    print('Fetching the Canadian Highlander points list...')
    try:
        from psycopg2.extras import execute_values

        if fetch is None:
            def fetch():
                response = requests.get(POINTS_URL, headers={'User-Agent': 'MagicWebStats/1.0'}, timeout=60)
                response.raise_for_status()
                return response.text
        points = parse_points_page(fetch())
        cur = conn.cursor()
        cur.execute("SELECT count(*) FROM magic_stats_owner.format_points WHERE format = %s", (POINTS_FORMAT,))
        stored = cur.fetchone()[0]
        if not plausible(len(points), stored):
            print(f'Points list not replaced: {len(points)} rows read, {stored} stored (kept the stored list).')
            conn.rollback()
            return
        cur.execute("DELETE FROM magic_stats_owner.format_points WHERE format = %s", (POINTS_FORMAT,))
        execute_values(cur, """
            INSERT INTO magic_stats_owner.format_points (format, card_name, points, fetched_at)
            VALUES %s
        """, [(POINTS_FORMAT, name, pts) for name, pts in points.items()], template='(%s, %s, %s, now())')
        conn.commit()
        cur.close()
        print(f'Points list stored: {len(points)} cards.')
    except Exception as e:
        print(f'Points list failed (non-fatal, the stored list is kept): {e}')
        conn.rollback()
