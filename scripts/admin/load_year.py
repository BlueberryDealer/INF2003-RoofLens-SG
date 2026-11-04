"""Add, replace or remove one year of HDB resale data: the yearly admin task.

    python scripts/admin/load_year.py 2027 --file data/raw/resale/<new file>.csv
    python scripts/admin/load_year.py 2025                 # rebuild 2025 from what bronze already has
    python scripts/admin/load_year.py 1990 --remove        # take 1990 out (kept as an archive table)
    python scripts/admin/load_year.py 1990 --remove --drop # ... and drop it

Steps (each timed; the first failure stops everything after it):
  1. backup        scripts/admin/backup.py, so the load can be undone   (--no-backup to skip)
  2. bronze        the CSV as delivered, all text, one transaction per file (if --file)
  3. silver        CALL silver.load_resale_year(year): validate, quarantine bad rows,
                   stage the year in its own table, swap it in as the year's partition
                   (migration 027). One transaction: on any error nothing changes.
  4. vacuum        VACUUM (ANALYZE) of the new partition: statistics for the planner and
                   the visibility map that index-only scans need (cannot run in a procedure)
  5. gold          CALL gold.refresh(true): REFRESH ... CONCURRENTLY, readers never wait
  6. mongodb       scripts/etl/sync_mongo.py, the read model                (--no-sync to skip)

--remove replaces steps 2-4 with CALL silver.remove_resale_year(year) (migration 035):
the year's partition is detached in milliseconds, then kept as an archive table or
dropped. The backup, gold refresh and MongoDB sync run as for a load.

The API keeps serving throughout. Readers of the sales table wait only for the
partition swap in step 3 (milliseconds; benchmarks/bulk_load.py measures it).
Bad rows are listed at the end and kept in silver.resale_reject with the reason.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "etl"))
from load_bronze_resale import connect, load_file  # noqa: E402


def run_step(label: str, t: dict, fn):
    print(f"  {label} ...", end="", flush=True)
    t0 = time.perf_counter()
    out = fn()
    t[label] = time.perf_counter() - t0
    print(f" {t[label]:.1f} s")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("year", type=int)
    ap.add_argument("--file", type=Path, help="CSV to load into bronze first")
    ap.add_argument("--max-reject-pct", type=float, default=1.0,
                    help="abort if more than this %% of the year's rows fail validation (default 1)")
    ap.add_argument("--no-backup", action="store_true")
    ap.add_argument("--no-sync", action="store_true", help="leave MongoDB alone: no MongoDB backup, no sync")
    ap.add_argument("--remove", action="store_true", help="remove the year instead of loading it")
    ap.add_argument("--drop", action="store_true", help="with --remove: drop the year instead of archiving it")
    a = ap.parse_args()
    if a.drop and not a.remove:
        ap.error("--drop only goes with --remove")
    if a.remove and a.file:
        ap.error("--remove takes no --file")
    t: dict[str, float] = {}
    py = sys.executable
    print(f"{'Removing' if a.remove else 'Yearly load:'} {a.year}")

    if not a.no_backup:
        try:
            run_step("1. backup", t, lambda: subprocess.run(
                [py, str(REPO / "scripts/admin/backup.py")] + (["--skip-mongo"] if a.no_sync else []),
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE))
        except subprocess.CalledProcessError as e:
            last = (e.stderr or b"").decode(errors="replace").strip().splitlines()[-1:]
            print(f"\n  FAILED: the backup did not complete, so nothing was loaded.\n    {' '.join(last)}")
            sys.exit(1)
    with connect() as conn:
        conn.autocommit = True
        if a.remove:
            remove(conn, a, t)
            return
        if a.file:
            n = run_step(f"2. bronze: {a.file.name}", t, lambda: load_file(conn, a.file))
            print(f"     {n:,} raw rows")
        try:
            with conn.transaction():
                r = run_step(f"3. silver: validate, stage, swap partition {a.year}", t, lambda: conn.execute(
                    "CALL silver.load_resale_year(%s::int, %s::text, %s::numeric)",
                    (a.year, a.file.name if a.file else None, a.max_reject_pct)).fetchone())
        except Exception as e:                                      # the procedure rolled back
            print(f"\n  FAILED, nothing was changed:\n    {getattr(e, 'diag', None) and e.diag.message_primary or e}")
            sys.exit(1)
        loaded, rejected, replaced = r
        print(f"     {loaded:,} rows loaded, {rejected:,} quarantined, {replaced:,} replaced")
        run_step("4. vacuum (analyze) the new partition", t,
                 lambda: conn.execute(f"VACUUM (ANALYZE) silver.resale_transaction_y{a.year}"))
        run_step("5. gold: refresh concurrently", t, lambda: conn.execute("CALL gold.refresh(true)"))
        rejects = conn.execute("""SELECT reason, count(*), min(source_row_num) FROM silver.resale_reject
                                  WHERE load_year = %s::int GROUP BY reason ORDER BY 2 DESC""", (a.year,)).fetchall()
    if not a.no_sync:
        run_step("6. mongodb: sync the read model", t, lambda: subprocess.run(
            [py, str(REPO / "scripts/etl/sync_mongo.py")], check=True, stdout=subprocess.DEVNULL))

    print(f"\nDone in {sum(t.values()):.1f} s.")
    if rejects:
        print("Quarantined (SELECT * FROM silver.resale_reject WHERE load_year = %d):" % a.year)
        for reason, n, first in rejects:
            print(f"  {n:6,}  {reason}   (first: row {first})")


def remove(conn, a, t: dict) -> None:
    """--remove: detach the year, refresh gold, sync MongoDB (the backup ran before)."""
    try:
        with conn.transaction():
            removed, archive = run_step(f"2. silver: detach partition {a.year}", t, lambda: conn.execute(
                "CALL silver.remove_resale_year(%s::int, %s::boolean)", (a.year, not a.drop)).fetchone())
    except Exception as e:                                          # the procedure rolled back
        print(f"\n  FAILED, nothing was changed:\n    {getattr(e, 'diag', None) and e.diag.message_primary or e}")
        sys.exit(1)
    print(f"     {removed:,} rows removed" + (f", kept as {archive}" if archive else ", dropped"))
    run_step("3. gold: refresh concurrently", t, lambda: conn.execute("CALL gold.refresh(true)"))
    if not a.no_sync:
        run_step("4. mongodb: sync the read model", t, lambda: subprocess.run(
            [sys.executable, str(REPO / "scripts/etl/sync_mongo.py")], check=True, stdout=subprocess.DEVNULL))
    print(f"\nDone in {sum(t.values()):.1f} s.")


if __name__ == "__main__":
    main()
