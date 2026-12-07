"""Apply every deckbuilder migration (go_live_all_pure.sql) from the command line, without psql.

Usage (owner, at go-live, after the backup):
    python scripts/migrations/deckbuilder/go_live.py                     # DATABASE_URL from .env (production)
    python scripts/migrations/deckbuilder/go_live.py --database-url URL  # another database, e.g. a test copy

It shows the database it is connected to and asks you to type that database's name before it changes anything.
The whole file runs in ONE transaction: on any error everything is rolled back and nothing is changed. On an
already or partly migrated database the file's first statement stops it (nothing is changed either).
Afterwards run the nightly import once (fills the card columns of 001):  python scripts/fetch_card_data.py
"""
import argparse
import os
import sys

import psycopg2
from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
SQL_FILE = os.path.join(HERE, "go_live_all_pure.sql")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database-url", help="Target database (default: DATABASE_URL from .env).")
    parser.add_argument("--yes", action="store_true", help="Do not ask (for tests on throwaway copies only).")
    args = parser.parse_args(argv)
    load_dotenv(os.path.join(ROOT, ".env"))
    url = (args.database_url or os.environ.get("DATABASE_URL") or "").replace("postgres://", "postgresql://")
    if not url:
        print("ERROR: no database URL (DATABASE_URL is not set).")
        return 2
    if not os.path.isfile(SQL_FILE):
        print(f"ERROR: {SQL_FILE} is missing. Run build_go_live.py first.")
        return 2
    sql = open(SQL_FILE, encoding="utf-8").read()

    conn = psycopg2.connect(url)
    conn.autocommit = True          # the file has its own BEGIN ... COMMIT
    cur = conn.cursor()
    cur.execute("SELECT current_database(), inet_server_addr(), version()")
    database, host, version = cur.fetchone()
    print(f"Target: database {database} on {host or 'local socket'} ({version.split(',')[0]})")
    if not args.yes:
        answer = input(f"Type the database name ({database}) to apply all deckbuilder migrations: ").strip()
        if answer != database:
            print("Not confirmed. Nothing was changed.")
            conn.close()
            return 1
    try:
        cur.execute(sql)
    except psycopg2.Error as error:
        try:
            cur.execute("ROLLBACK")
        except psycopg2.Error:
            pass
        conn.close()
        print("FAILED, the transaction was rolled back and nothing was changed:")
        print(f"  {str(error).strip()}")
        return 3
    cur.execute("SELECT to_regclass('magic_stats_owner.decklists') IS NOT NULL")
    done = cur.fetchone()[0]
    conn.close()
    if not done:
        print("FAILED: the migrations did not arrive (decklists is missing).")
        return 3
    print("All deckbuilder migrations applied. Next: deploy the new code, then run python scripts/fetch_card_data.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
