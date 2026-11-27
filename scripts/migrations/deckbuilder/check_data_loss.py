"""Data-loss check for the deckbuilder migrations.

Takes a snapshot of every table in the application schema and compares two
snapshots. A snapshot records, per table:

  * the row count,
  * the column list,
  * per column: the number of non-NULL values and an md5 checksum of the
    column's values in primary-key order.

Comparing a snapshot taken before a migration with one taken after it shows:

  LOSS     a table or column disappeared, a table has fewer rows, or a column
           has fewer non-NULL values than before. Every LOSS line must be
           explained before the migration is accepted.
  CHANGED  a column's values changed with the same row and non-NULL count.
           Expected for columns the migration rewrites; review the list.
  ADDED    new tables, new columns, or more rows. Expected for additive
           migrations.

Usage:
    python scripts/migrations/deckbuilder/check_data_loss.py snapshot --target local --out before.json
    python scripts/migrations/deckbuilder/check_data_loss.py snapshot --target prod  --out prod.json
    python scripts/migrations/deckbuilder/check_data_loss.py compare before.json after.json

SAFETY: `--target prod` opens a READ ONLY session and only runs SELECT
statements. Nothing in this script writes to any database.
"""

import argparse
import json
import os
import sys
from datetime import datetime

import psycopg2
from psycopg2 import sql
from dotenv import load_dotenv


def _url(target: str) -> str:
    load_dotenv()
    key = "DATABASE_URL" if target == "prod" else "LOCAL_DATABASE_URL"
    url = (os.environ.get(key) or "").replace("postgres://", "postgresql://")
    if not url:
        sys.exit(f"ERROR: {key} is not set.")
    if target == "local":
        from urllib.parse import urlsplit
        host = urlsplit(url).hostname
        if host not in ("localhost", "127.0.0.1"):
            sys.exit(f"ERROR: LOCAL_DATABASE_URL host {host!r} is not local. Refusing.")
    return url


def _primary_key(cur, schema: str, table: str) -> list[str]:
    cur.execute("""
        SELECT a.attname
        FROM pg_index i
        JOIN pg_class c ON c.oid = i.indrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(i.indkey)
        WHERE i.indisprimary AND n.nspname = %s AND c.relname = %s
        ORDER BY array_position(i.indkey, a.attnum)
    """, (schema, table))
    return [r[0] for r in cur.fetchall()]


def snapshot(target: str, schema: str) -> dict:
    conn = psycopg2.connect(_url(target))
    conn.set_session(readonly=True, autocommit=True)
    cur = conn.cursor()
    # Make checksums independent of server settings: timestamptz values are
    # rendered in UTC and text is ordered by byte value (collation "C"), so the
    # same data gives the same checksum on any server.
    cur.execute("SET TIME ZONE 'UTC'")
    cur.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = %s AND table_type = 'BASE TABLE'
        ORDER BY table_name
    """, (schema,))
    tables = [r[0] for r in cur.fetchall()]

    result = {"target": target, "schema": schema,
              "taken_at": datetime.now().isoformat(timespec="seconds"), "tables": {}}
    for table in tables:
        cur.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position
        """, (schema, table))
        columns = [r[0] for r in cur.fetchall()]
        pk = _primary_key(cur, schema, table) or columns
        tid = sql.Identifier(schema, table)
        order = sql.SQL(", ").join(
            sql.SQL('{}::text COLLATE "C"').format(sql.Identifier(c)) for c in pk)

        cur.execute(sql.SQL("SELECT count(*) FROM {}").format(tid))
        rows = cur.fetchone()[0]

        col_info = {}
        for col in columns:
            cid = sql.Identifier(col)
            cur.execute(sql.SQL(
                "SELECT count({c}), md5(coalesce(string_agg(coalesce({c}::text, '\\N'), '|' ORDER BY {o}), ''))"
                " FROM {t}").format(c=cid, o=order, t=tid))
            non_null, checksum = cur.fetchone()
            col_info[col] = {"non_null": non_null, "md5": checksum}
        result["tables"][table] = {"rows": rows, "primary_key": pk, "columns": col_info}
        print(f"  {table}: {rows} rows, {len(columns)} columns")
    conn.close()
    return result


def compare(before: dict, after: dict) -> int:
    loss, changed, added = [], [], []
    bt, at = before["tables"], after["tables"]
    for table, b in bt.items():
        a = at.get(table)
        if a is None:
            loss.append(f"table {table} is gone ({b['rows']} rows)")
            continue
        if a["rows"] < b["rows"]:
            loss.append(f"{table}: rows {b['rows']} -> {a['rows']}")
        elif a["rows"] > b["rows"]:
            added.append(f"{table}: rows {b['rows']} -> {a['rows']}")
        for col, bc in b["columns"].items():
            ac = a["columns"].get(col)
            if ac is None:
                loss.append(f"{table}.{col} is gone ({bc['non_null']} non-NULL values)")
            elif ac["non_null"] < bc["non_null"]:
                loss.append(f"{table}.{col}: non-NULL {bc['non_null']} -> {ac['non_null']}")
            elif ac["non_null"] > bc["non_null"]:
                added.append(f"{table}.{col}: non-NULL {bc['non_null']} -> {ac['non_null']} (values filled)")
            elif ac["md5"] != bc["md5"] and a["rows"] == b["rows"] and ac["non_null"] == bc["non_null"]:
                changed.append(f"{table}.{col}: values changed")
        for col in a["columns"]:
            if col not in b["columns"]:
                added.append(f"{table}.{col}: new column")
    for table in at:
        if table not in bt:
            added.append(f"table {table}: new ({at[table]['rows']} rows)")

    print(f"Before: {before['target']} {before['taken_at']}  After: {after['target']} {after['taken_at']}")
    for label, items in (("LOSS", loss), ("CHANGED", changed), ("ADDED", added)):
        print(f"\n{label}: {len(items)}")
        for item in items:
            print(f"  {item}")
    print("\nRESULT:", "DATA LOSS FOUND, review every LOSS line" if loss else "no data loss detected")
    return 1 if loss else 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--target", choices=["local", "prod"], default="local")
    s.add_argument("--schema", default=os.environ.get("DB_SCHEMA", "magic_stats_owner"))
    s.add_argument("--out", required=True)
    c = sub.add_parser("compare")
    c.add_argument("before")
    c.add_argument("after")
    args = p.parse_args()

    if args.cmd == "snapshot":
        data = snapshot(args.target, args.schema)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        print(f"Snapshot written to {args.out}")
        return 0
    with open(args.before, encoding="utf-8") as fh:
        before = json.load(fh)
    with open(args.after, encoding="utf-8") as fh:
        after = json.load(fh)
    return compare(before, after)


if __name__ == "__main__":
    sys.exit(main())
