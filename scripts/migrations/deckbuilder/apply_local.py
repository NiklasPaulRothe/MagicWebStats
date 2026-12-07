"""Apply one numbered deckbuilder migration to the LOCAL database, with the
data-loss check around it.

Steps: snapshot -> apply -> snapshot -> compare -> apply again -> snapshot ->
compare (proves the file is idempotent). Snapshots are written to
backups/snapshots/. The exit status is non-zero when any step fails or the
first comparison reports LOSS.

Usage:
    python scripts/migrations/deckbuilder/apply_local.py 001_card_data_foundation.sql

SAFETY: only LOCAL_DATABASE_URL is used, and only when its host is localhost or
127.0.0.1. This script never connects to any other database.
"""
import os
import subprocess
import sys
from datetime import datetime
from urllib.parse import urlsplit

from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CHECK = os.path.join(HERE, "check_data_loss.py")
SNAPS = os.path.join(ROOT, "backups", "snapshots")


def find_psql() -> str:
    for d in (os.environ.get("PG_BIN_DIR"), r"C:\Program Files\PostgreSQL\18\bin"):
        if d:
            exe = os.path.join(d, "psql.exe" if os.name == "nt" else "psql")
            if os.path.isfile(exe):
                return exe
    return "psql"


def _mask(arg: str) -> str:
    """Hide the password of a database URL in printed commands."""
    if "://" in arg and "@" in arg:
        parts = urlsplit(arg)
        if parts.password:
            return arg.replace(f":{parts.password}@", ":***@", 1)
    return arg


def run(cmd, env=None) -> int:
    shown = [os.path.basename(cmd[0])] + [_mask(c) for c in cmd[1:]]
    print(f"\n$ {' '.join(shown)}")
    r = subprocess.run(cmd, env=env, text=True, encoding="utf-8", errors="replace",
                       capture_output=True)
    if r.stdout:
        print(r.stdout.rstrip())
    if r.stderr:
        print(r.stderr.rstrip())
    return r.returncode


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    name = sys.argv[1]
    sql_file = name if os.path.isabs(name) else os.path.join(HERE, name)
    if not os.path.isfile(sql_file):
        print(f"ERROR: migration file not found: {sql_file}")
        return 2

    load_dotenv(os.path.join(ROOT, ".env"))
    url = (os.environ.get("LOCAL_DATABASE_URL") or "").replace("postgres://", "postgresql://")
    host = urlsplit(url).hostname
    if not url or host not in ("localhost", "127.0.0.1"):
        print(f"ERROR: LOCAL_DATABASE_URL is missing or not local (host={host!r}). Refusing.")
        return 2

    os.makedirs(SNAPS, exist_ok=True)
    tag = os.path.splitext(os.path.basename(sql_file))[0].split("_")[0]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    before = os.path.join(SNAPS, f"before_{tag}_{stamp}.json")
    after = os.path.join(SNAPS, f"after_{tag}_{stamp}.json")
    again = os.path.join(SNAPS, f"after_{tag}_rerun_{stamp}.json")

    py = sys.executable
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    psql = [find_psql(), url, "-v", "ON_ERROR_STOP=1", "-q", "-f", sql_file]

    if run([py, CHECK, "snapshot", "--target", "local", "--out", before], env):
        return 1
    if run(psql, env):
        print("ERROR: migration failed; nothing was committed (the file runs in one transaction).")
        return 1
    if run([py, CHECK, "snapshot", "--target", "local", "--out", after], env):
        return 1
    loss = run([py, CHECK, "compare", before, after], env)

    print("\n--- second run (idempotence) ---")
    if run(psql, env):
        return 1
    if run([py, CHECK, "snapshot", "--target", "local", "--out", again], env):
        return 1
    rerun = run([py, CHECK, "compare", after, again], env)

    print(f"\nRESULT {os.path.basename(sql_file)}: first apply "
          f"{'DATA LOSS' if loss else 'no data loss'}; second apply "
          f"{'CHANGED SOMETHING' if rerun else 'no data loss'}")
    return 1 if (loss or rerun) else 0


if __name__ == "__main__":
    sys.exit(main())
