"""Back up both databases (admin task; run nightly, and before any bulk load).

    python scripts/admin/backup.py             # both databases, keep the newest 7
    python scripts/admin/backup.py --keep 14

Writes <BACKUP_DIR>/<timestamp>/ (default ~/rooflens-backups, outside the repo):
  postgres.dump    pg_dump custom format: compressed; restorable table by table and
                   in parallel. pg_dump reads ONE consistent snapshot (a REPEATABLE
                   READ transaction), so the app keeps running and the dump never
                   contains half a transaction.
  mongodb.archive  mongodump of the app database, gzip-compressed.
  manifest.json    row counts per table / documents per collection, sizes,
                   SHA-256 checksums and timings; restore_check.py compares against it.

When WAL archiving is on (docker-compose.yml), it also takes a PHYSICAL base backup
inside the container (/backups/base/<timestamp>): together with the archived WAL
that is what point-in-time recovery starts from (pitr_drill.py). WAL older than
the oldest kept base backup is then deleted (pg_archivecleanup).

Logical vs physical: the dump is portable (any Postgres 16+, one table at a time)
but restoring it rebuilds every index; the base backup restores the exact files
and can be rolled forward to any second, but only on the same major version.

MongoDB: only reviews and search_events exist ONLY in MongoDB. block_profiles,
amenities and market_snapshots are rebuilt from Postgres by scripts/etl/sync_mongo.py,
so after a restore they can also be regenerated instead of trusted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

from common import COUNT_TABLES, MONGO, MONGO_COUNTS, PG, backup_root, dexec, human, mongo_eval, sql, step


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", type=int, default=7, help="backups to keep (older ones are deleted)")
    ap.add_argument("--skip-mongo", action="store_true")
    a = ap.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    root = backup_root()
    out = root / stamp
    out.mkdir()
    t: dict[str, float] = {}
    manifest: dict = {"stamp": stamp, "created": datetime.now().isoformat(timespec="seconds")}
    print(f"Backup {stamp} -> {out}")

    # ------------------------------------------------------------------ PostgreSQL (logical)
    with step("postgres: counting rows", t):
        before = json.loads(sql(COUNT_TABLES))
    with step("postgres: pg_dump (one consistent snapshot)", t):
        with (out / "postgres.dump").open("wb") as f:
            dexec(PG, 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --compress=6', user="postgres", stdout=f)
    after = json.loads(sql(COUNT_TABLES))
    # The counts are read just before and after the dump. If nothing was written
    # meanwhile they equal the dump's snapshot exactly; otherwise the drill
    # accepts anything between the two.
    manifest["postgres"] = {
        "file": "postgres.dump", "bytes": (out / "postgres.dump").stat().st_size, "sha256": sha256(out / "postgres.dump"),
        "server": sql("SHOW server_version"), "counts_exact": before == after,
        "counts": before if before == after else {k: [before.get(k), after.get(k)] for k in set(before) | set(after)},
    }

    # ------------------------------------------------------------------ PostgreSQL (physical base backup)
    archiving = sql("SHOW archive_mode") == "on"
    manifest["pitr"] = {"archive_mode": archiving}
    if archiving:
        with step("postgres: base backup for point-in-time recovery", t):
            dexec(PG, f'pg_basebackup -U "$POSTGRES_USER" -D /backups/base/{stamp} --format=tar --gzip '
                      f'--wal-method=fetch --checkpoint=fast --label=rooflens-{stamp}', user="postgres")
        manifest["pitr"]["base_backup"] = f"/backups/base/{stamp}"
    else:
        print("  (WAL archiving is off: no base backup. Recreate the container with the current "
              "docker-compose.yml to enable point-in-time recovery.)")

    # ------------------------------------------------------------------ MongoDB
    if not a.skip_mongo:
        with step("mongodb: mongodump", t):
            with (out / "mongodb.archive").open("wb") as f:
                dexec(MONGO, f'mongodump -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" '
                             f'--authenticationDatabase admin --db "$MONGO_INITDB_DATABASE" --archive --gzip --quiet',
                      stdout=f)
        manifest["mongodb"] = {"file": "mongodb.archive", "bytes": (out / "mongodb.archive").stat().st_size,
                               "sha256": sha256(out / "mongodb.archive"), "counts": json.loads(mongo_eval(MONGO_COUNTS))}

    manifest["seconds"] = {k: round(v, 2) for k, v in t.items()}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))

    # ------------------------------------------------------------------ retention
    kept = sorted(p for p in root.iterdir() if p.is_dir() and p.name[:8].isdigit())
    for old in kept[:-a.keep]:
        shutil.rmtree(old)
        print(f"  deleted old backup {old.name}")
    if archiving:
        # Physical: keep the same number of base backups; drop WAL that only the
        # deleted ones needed. *.backup files mark where each base backup starts.
        dexec(PG, f'''
            cd /backups/base && ls -1d 2* 2>/dev/null | sort | head -n -{a.keep} | xargs -r rm -rf
            oldest=$(ls -1 /backups/base | sort | head -n 1)
            if [ -n "$oldest" ]; then
              first=$(tar -xzOf /backups/base/$oldest/base.tar.gz backup_label 2>/dev/null | sed -n 's/^START WAL LOCATION: .*(file \\([0-9A-F]*\\)).*/\\1/p')
              [ -n "$first" ] && pg_archivecleanup /backups/wal "$first"
            fi''', user="postgres")

    size = sum(p.stat().st_size for p in out.iterdir())
    print(f"\nDone: {human(size)} in {sum(t.values()):.1f} s"
          f" (postgres {human(manifest['postgres']['bytes'])}"
          + (f", mongodb {human(manifest['mongodb']['bytes'])}" if "mongodb" in manifest else "") + ")")
    print(f"  {sum(manifest['postgres']['counts'].values()) if manifest['postgres']['counts_exact'] else 'n/a'} "
          f"postgres rows, counts {'exact' if manifest['postgres']['counts_exact'] else 'changed during the dump'}")
    print(f"Check it restores: python scripts/admin/restore_check.py {stamp}")


if __name__ == "__main__":
    main()
