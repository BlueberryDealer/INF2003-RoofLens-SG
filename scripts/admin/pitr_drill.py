"""Point-in-time recovery drill: undo an accidental DELETE without losing anything else.

    python scripts/admin/pitr_drill.py

The scenario every DBA fears: someone runs a DELETE with the wrong WHERE clause.
A nightly dump would take the WHOLE database back to last night, losing every
booking and offer since. Point-in-time recovery instead replays the write-ahead
log (WAL) up to the second before the mistake, and only the lost rows are copied
back into the live database:

  1. base backup     pg_basebackup: a physical copy of the running cluster
  2. the accident    DELETE every listing of the demo seller; ON DELETE CASCADE
                     also deletes their viewings and offers
  3. recover         a SECOND Postgres server, inside the same container on port
                     5433, starts from the base backup and replays archived WAL
                     (restore_command) until recovery_target_time = just before
                     the DELETE committed, then opens read-write ("promote")
  4. copy back       the lost rows, from the recovered server into the live one,
                     in ONE transaction: all of them or none (constraints stay on)
  5. verify          live counts equal those before the accident; clean up

Needs WAL archiving on (docker-compose.yml: archive_mode, archive_command).
Safe to run: if anything fails after the DELETE, the rows are put back from a
copy taken just before it, so the drill never loses data.
Touches only the demo seller's listings (scripts/setup/seed_marketplace.py).
"""

from __future__ import annotations

import re
import sys
import time
from datetime import datetime

from common import PG, dexec, sql, step

SELLER = "demo-seller@demo.rooflens"
SIDE = "-h /tmp -p 5433"                   # the recovery server inside the container
SIDE_PSQL = f'psql -X -v ON_ERROR_STOP=1 {SIDE} -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At'
COUNTS = """SELECT json_build_object(
  'listings', (SELECT count(*) FROM app.listing WHERE seller_id = {s}),
  'viewings', (SELECT count(*) FROM app.viewing v JOIN app.listing l USING (listing_id) WHERE l.seller_id = {s}),
  'offers',   (SELECT count(*) FROM app.offer o JOIN app.listing l USING (listing_id) WHERE l.seller_id = {s}),
  'all_listings', (SELECT count(*) FROM app.listing))"""
TABLES = ("listing", "viewing", "offer")   # parents first, for the foreign keys


def side_sql(query: str) -> str:
    q = query.replace("'", "'\"'\"'")
    return dexec(PG, f"{SIDE_PSQL} -c '{q}'", user="postgres", capture=True).stdout.decode().strip()


def main() -> None:
    t: dict[str, float] = {}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-drill"

    # ------------------------------------------------------------------ preconditions
    if sql("SHOW archive_mode") != "on":
        sys.exit("WAL archiving is off. Recreate the Postgres container with the current docker-compose.yml:\n"
                 "  docker compose up -d postgres")
    failed = sql("SELECT coalesce(last_failed_wal, '') || '|' || coalesce(last_archived_wal, '') FROM pg_stat_archiver")
    last_failed, last_ok = failed.split("|")
    if last_failed and last_failed >= last_ok:
        sys.exit(f"WAL archiving is failing (last failed segment {last_failed}); see the Postgres log.")
    seller = sql(f"SELECT user_id FROM app.app_user WHERE email = '{SELLER}'")
    if not seller:
        sys.exit(f"No {SELLER}; run scripts/setup/seed_marketplace.py first.")
    before = sql(COUNTS.format(s=seller))
    if '"listings" : 0' in before:
        sys.exit("The demo seller has no listings to delete; reseed first.")
    print(f"Point-in-time recovery drill ({stamp})\n  before: {before}")

    # ------------------------------------------------------------------ 1. base backup
    with step("1. base backup (pg_basebackup)", t):
        dexec(PG, f'pg_basebackup -U "$POSTGRES_USER" -D /backups/base/{stamp} --format=tar --gzip '
                  f'--wal-method=fetch --checkpoint=fast --label=rooflens-{stamp}', user="postgres")

    ids = sql(f"SELECT string_agg(listing_id::text, ',') FROM app.listing WHERE seller_id = {seller}")
    where = {"listing": f"listing_id IN ({ids})", "viewing": f"listing_id IN ({ids})", "offer": f"listing_id IN ({ids})"}
    # Safety copy, so the drill can always undo its own accident.
    for tb in TABLES:
        sql(f"COPY (SELECT * FROM app.{tb} WHERE {where[tb]}) TO '/tmp/safety_{tb}.copy'")
    time.sleep(1.0)                                      # let the clock move past the backup

    # ------------------------------------------------------------------ 2. the accident
    target = sql("SELECT clock_timestamp()")             # the moment before the mistake
    time.sleep(1.0)
    sql(f"DELETE FROM app.listing WHERE seller_id = {seller}")
    after = sql(COUNTS.format(s=seller))
    print(f"  2. accident at {target[11:19]} (server clock, UTC): DELETE FROM app.listing WHERE seller_id = {seller}\n     after:  {after}")

    restored = False
    try:
        # Close the WAL segment holding the DELETE and wait until it is archived.
        seg = sql("SELECT pg_walfile_name(pg_switch_wal())")
        with step("   waiting for the WAL archive", t):
            for _ in range(120):
                if sql("SELECT coalesce(last_archived_wal, '') FROM pg_stat_archiver") >= seg:
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError(f"WAL segment {seg} was not archived within 60 s")

        # -------------------------------------------------------------- 3. recover to the second before
        with step("3. recover a copy to just before the DELETE (replay WAL)", t):
            dexec(PG, f'''
                set -e
                pg_ctl -D /tmp/pitr stop -m immediate >/dev/null 2>&1 || true
                rm -rf /tmp/pitr && mkdir -m 700 /tmp/pitr
                tar -xzf /backups/base/{stamp}/base.tar.gz -C /tmp/pitr
                [ -f /backups/base/{stamp}/pg_wal.tar.gz ] && tar -xzf /backups/base/{stamp}/pg_wal.tar.gz -C /tmp/pitr/pg_wal
                cat >> /tmp/pitr/postgresql.auto.conf <<CONF
restore_command = 'cp /backups/wal/%f %p'
recovery_target_time = '{target}'
recovery_target_action = 'promote'
CONF
                touch /tmp/pitr/recovery.signal
                pg_ctl -D /tmp/pitr -l /tmp/pitr.log -w -t 600 -s start \
                  -o "-p 5433 -c listen_addresses='' -c unix_socket_directories=/tmp -c archive_mode=off"
                for i in $(seq 1 600); do
                  [ "$({SIDE_PSQL} -c 'SELECT pg_is_in_recovery()' 2>/dev/null)" = "f" ] && exit 0
                  sleep 0.5
                done
                echo "recovery did not finish" >&2; exit 1''', user="postgres")
        log = dexec(PG, "cat /tmp/pitr.log", user="postgres", capture=True).stdout.decode()
        stop = re.search(r"recovery stopping before commit of transaction \d+, time [^\n]+", log)
        replayed = len(re.findall(r"restored log file", log))
        recovered = side_sql(COUNTS.format(s=seller))
        print(f"     {stop.group(0) if stop else 'recovery target reached'}\n"
              f"     {replayed} archived WAL segment(s) replayed; recovered copy: {recovered}")
        if recovered.split('"all_listings"')[0] != before.split('"all_listings"')[0]:
            raise RuntimeError("the recovered copy does not match the state before the accident")

        # -------------------------------------------------------------- 4. copy the lost rows back
        with step("4. copy the lost rows back into the live database (one transaction)", t):
            for tb in TABLES:
                side_sql(f"COPY (SELECT * FROM app.{tb} WHERE {where[tb]}) TO '/tmp/pitr_{tb}.copy'")
            sql("BEGIN; " + " ".join(f"COPY app.{tb} FROM '/tmp/pitr_{tb}.copy';" for tb in TABLES) + " COMMIT;")
        restored = True
    finally:
        if not restored:
            print("  !! recovery failed; putting the rows back from the safety copy")
            sql("BEGIN; " + " ".join(f"COPY app.{tb} FROM '/tmp/safety_{tb}.copy';" for tb in TABLES) + " COMMIT;")
        dexec(PG, "pg_ctl -D /tmp/pitr stop -m fast >/dev/null 2>&1; rm -rf /tmp/pitr /tmp/pitr.log "
                  "/tmp/pitr_*.copy /tmp/safety_*.copy", user="postgres", check=False)

    # ------------------------------------------------------------------ 5. verify
    final = sql(COUNTS.format(s=seller))
    ok = final == before
    rto = t.get("3. recover a copy to just before the DELETE (replay WAL)", 0) + \
        t.get("4. copy the lost rows back into the live database (one transaction)", 0)
    print(f"  5. live now: {final}\n")
    print(f"RESULT: {'OK, every deleted row is back' if ok else 'MISMATCH'}; time to recover {rto:.1f} s "
          f"(recovery point: the second before the DELETE; with archive_timeout = 60 s, "
          f"a lost server would lose at most ~60 s of commits)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
