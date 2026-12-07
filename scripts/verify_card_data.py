"""Print the card-data counts of the run report without importing anything.

Spec S1 deckbuilder-card-data, Requirement 12.3. Read-only: the connection is
opened as a READ ONLY session and only SELECT statements are run.

Usage:
    python scripts/verify_card_data.py                 # local database (LOCAL_DATABASE_URL)
    python scripts/verify_card_data.py --target prod   # DATABASE_URL, read-only
"""
import argparse
import os
import sys

import psycopg2
from dotenv import load_dotenv

try:
    from scripts.card_import_report import collect_counts, format_counts
    from scripts.fetch_card_data import TargetError, resolve_target
except ImportError:  # run as `python scripts/verify_card_data.py`
    from card_import_report import collect_counts, format_counts  # type: ignore[no-redef]
    from fetch_card_data import TargetError, resolve_target  # type: ignore[no-redef]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--target', choices=('local', 'prod'), default='local',
                        help='local (default) uses LOCAL_DATABASE_URL; prod uses DATABASE_URL read-only.')
    args = parser.parse_args(argv)
    load_dotenv()
    try:
        url = resolve_target(args.target, os.environ)
    except TargetError as e:
        print(f'ERROR: {e}')
        return 2

    conn = psycopg2.connect(url)
    conn.set_session(readonly=True, autocommit=True)
    try:
        cur = conn.cursor()
        # Which database this is, so the script can also be used to check the target before go-live.
        cur.execute('SELECT current_database(), inet_server_addr()')
        database, host = cur.fetchone()
        print(f'Connected ({args.target}, read-only): database {database} on {host or "local socket"}')
        # Before migration 001 the new card columns do not exist yet: say so instead of failing on them.
        cur.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = 'magic_stats_owner' "
                    "AND table_name = 'cards' AND column_name = 'first_print'")
        if cur.fetchone() is None:
            print('The deckbuilder migrations are not applied here yet (cards.first_print is missing), '
                  'so there are no card-data counts to check. Expected before go-live.')
            print('RESULT: NOT MIGRATED')
            return 3
        counts = collect_counts(cur)
        cur.close()
    finally:
        conn.close()

    print(f'===== Card data ({args.target}, read-only) =====')
    for line in format_counts(counts):
        print(line)
    problems = []
    if counts['first_print_rows'] != counts['distinct_oracles']:
        problems.append('first_print rows differ from distinct oracle ids')
    if counts['oracles_with_several_first_prints']:
        problems.append('some oracle ids have several first prints')
    if counts['deck_lines_with_missing_card']:
        problems.append('deck lines point at card ids that are not in cards')
    print('RESULT:', 'OK' if not problems else 'CHECK: ' + '; '.join(problems))
    return 0 if not problems else 1


if __name__ == '__main__':
    sys.exit(main())
