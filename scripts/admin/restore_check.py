"""Prove a backup restores (a backup that was never restored is only a hope).

    python scripts/admin/restore_check.py                 # newest backup
    python scripts/admin/restore_check.py 20261026-210000
    python scripts/admin/restore_check.py --into-live     # real disaster recovery (asks first)

Drill (default): restores the backup into SEPARATE databases next to the live
ones (Postgres rooflens_restore_check, MongoDB rooflens_restore_check), checks
every table's row count and every collection's document count against the
backup's manifest, times it, and drops the copies. The live data is never touched.

--into-live: replaces the live databases with the backup.
  Postgres: restore into a NEW database exactly as in the drill and verify it; only
            if every count matches, disconnect the sessions and swap the names
            (live -> <name>_before_<stamp>, new -> live). The live database is never
            modified, so a failed restore changes nothing, and the old database is
            kept: rolling back is renaming it back. The API's connection pool
            reconnects by itself (backend/app/db/postgres.py).
            (Restoring over the live database with pg_restore --clean cannot work
            here: it cannot drop the constraints the yearly partitions inherit.)
  MongoDB:  mongorestore --drop, collection by collection; afterwards rerun
            scripts/etl/sync_mongo.py, which rebuilds the read model from Postgres.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from common import COUNT_TABLES, ENV, MONGO, MONGO_COUNTS, PG, REPO, backup_root, dexec, mongo_eval, sql, step

CHECK_DB = "rooflens_restore_check"


def compare(want: dict, got: dict, exact: bool = True) -> list[str]:
    bad = []
    for k in sorted(set(want) | set(got)):
        w, g = want.get(k), got.get(k)
        ok = (g == w) if exact else (w is not None and g is not None and min(w) <= g <= max(w))
        if not ok:
            bad.append(f"{k}: backup {w}, restored {g}")
    return bad


def review_drift(db_name: str, fix: bool) -> int | None:
    """Buildings whose embedded review summary disagrees with their reviews
    (backend/app/services/reviews.py, rule 7). A database dump of MongoDB is not
    one snapshot, so a summary and its reviews can be dumped moments apart."""
    try:
        sys.path.insert(0, str(REPO / "backend"))
        from pymongo import MongoClient
        from app.services.reviews import reconcile_review_summaries
    except ImportError:
        print("    (activate the backend venv to check the review summaries)")
        return None
    client = MongoClient(f"{ENV.get('MONGO_HOST', 'localhost')}:{ENV.get('MONGO_PORT', '27017')}",
                         username=ENV["MONGO_ROOT_USER"], password=ENV["MONGO_ROOT_PASSWORD"],
                         authSource="admin", directConnection=True, serverSelectionTimeoutMS=5000)
    try:
        return len(reconcile_review_summaries(client[db_name], fix=fix))
    finally:
        client.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stamp", nargs="?", help="backup folder name (default: newest)")
    ap.add_argument("--into-live", action="store_true", help="replace the live databases (asks first)")
    ap.add_argument("--keep", action="store_true", help="keep the drill copies for inspection")
    a = ap.parse_args()

    root = backup_root()
    stamps = sorted(p.name for p in root.iterdir() if (p / "manifest.json").exists())
    if not stamps:
        sys.exit(f"No backups in {root}; run scripts/admin/backup.py first.")
    stamp = a.stamp or stamps[-1]
    src = root / stamp
    m = json.loads((src / "manifest.json").read_text())
    live = a.into_live
    if live:
        print(f"This REPLACES the live databases with backup {stamp} ({m['created']}).")
        print("Everything written since then is lost. Stop the API first.")
        if input('Type "restore" to continue: ').strip() != "restore":
            sys.exit("Cancelled.")
    t: dict[str, float] = {}
    problems: list[str] = []
    print(f"{'Restoring' if live else 'Restore drill for'} backup {stamp} ({m['created']})")

    # ------------------------------------------------------------------ PostgreSQL
    live_db = sql("SELECT current_database()")
    # Renaming or dropping a database needs a connection to ANOTHER database.
    admin_db = "template1" if live_db == "postgres" else "postgres"
    with step("postgres: copy dump into the container", t):
        with (src / "postgres.dump").open("rb") as f:
            dexec(PG, "cat > /tmp/restore.dump", user="postgres", stdin=f)
    swapped = False
    try:
        sql(f"DROP DATABASE IF EXISTS {CHECK_DB}", admin_db)
        sql(f"CREATE DATABASE {CHECK_DB} TEMPLATE template0", admin_db)
        with step("postgres: pg_restore into a separate database (4 parallel jobs)", t):
            dexec(PG, f'pg_restore -U "$POSTGRES_USER" -d {CHECK_DB} --jobs=4 --exit-on-error /tmp/restore.dump',
                  user="postgres")
        with step("postgres: counting restored rows", t):
            got = json.loads(sql(COUNT_TABLES, CHECK_DB))
        bad = compare(m["postgres"]["counts"], got, m["postgres"]["counts_exact"])
        problems += [f"postgres {b}" for b in bad]
        print(f"    {len(got)} tables/views, {sum(got.values()):,} rows; "
              f"{'all match the backup' if not bad else f'{len(bad)} DIFFER'}")
        if live and not bad:
            old = f"{live_db}_before_{stamp.replace('-', '_')}"
            with step(f"postgres: swap databases ({live_db} -> {old}, restored -> {live_db})", t):
                sql(f"""SELECT pg_terminate_backend(pid) FROM pg_stat_activity
                        WHERE datname IN ('{live_db}', '{CHECK_DB}') AND pid <> pg_backend_pid()""", admin_db)
                sql(f'ALTER DATABASE "{live_db}" RENAME TO "{old}"', admin_db)
                sql(f'ALTER DATABASE {CHECK_DB} RENAME TO "{live_db}"', admin_db)
            swapped = True
            print(f"    previous database kept as {old}. To undo: rename it back. To free the space:\n"
                  f"      DROP DATABASE {old};")
        elif live:
            print("    NOT swapped: the restored copy does not match the backup; the live database is unchanged")
    finally:
        dexec(PG, "rm -f /tmp/restore.dump", user="postgres", check=False)
        if not swapped and not a.keep:
            sql(f"DROP DATABASE IF EXISTS {CHECK_DB}", admin_db)

    # ------------------------------------------------------------------ MongoDB
    if "mongodb" in m and (not live or not problems):
        target = "$MONGO_INITDB_DATABASE" if live else CHECK_DB
        rename = "" if live else f'--nsFrom "$MONGO_INITDB_DATABASE.*" --nsTo "{CHECK_DB}.*"'
        try:
            with step(f"mongodb: mongorestore {'over the live database' if live else 'into a separate database'}", t):
                with (src / "mongodb.archive").open("rb") as f:
                    dexec(MONGO, f'mongorestore -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" '
                                 f'--authenticationDatabase admin --archive --gzip --drop --quiet '
                                 f'--nsInclude "$MONGO_INITDB_DATABASE.*" {rename}', stdin=f)
            got = json.loads(mongo_eval(MONGO_COUNTS, target))
            bad = compare(m["mongodb"]["counts"], got)
            problems += [f"mongodb {b}" for b in bad]
            print(f"    {len(got)} collections, {sum(got.values()):,} documents; "
                  f"{'all match the backup' if not bad else f'{len(bad)} DIFFER'}")
            drift = review_drift(ENV.get("MONGO_DB", "rooflens") if live else CHECK_DB, fix=live)
            if drift is not None:
                print(f"    review summaries: {drift} {'repaired' if live else 'differ from their reviews'}"
                      + (" (repair with --into-live, which reconciles)" if drift and not live else ""))
        finally:
            if not live and not a.keep:
                mongo_eval("db.dropDatabase()", CHECK_DB)

    total = sum(t.values())
    print(f"\n{'Restored' if live else 'Restore drill'}: {total:.1f} s in total")
    for p in problems:
        print(f"  DIFFERENT  {p}")
    if live:
        print("Next: python scripts/etl/sync_mongo.py, then start the API.")
    print("RESULT:", "OK, the backup restores completely" if not problems else f"{len(problems)} problem(s)")
    sys.exit(0 if not problems else 1)


if __name__ == "__main__":
    main()
