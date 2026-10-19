"""Concurrency: what happens when many users act on the same thing at the same instant?

Usage (repo root, Postgres running, venv active):
    python benchmarks/concurrency.py                    # defaults: 32 clients, 20 rounds
    python benchmarks/concurrency.py --clients 64 --rounds 30 --think-ms 5

Migration 021 protects the marketplace with database mechanisms. This script
shows WHY each one is needed: it runs the same race with naive application code
(check, then write) and with each mechanism, and counts the damage.

Experiment 1 - booking race. N buyers press "Book" on the SAME slot at once
(a barrier releases all threads together). Correct result: exactly 1 booking.
    naive         READ COMMITTED: SELECT "is it free?"  ...  INSERT
    lock          SELECT ... FOR UPDATE on the listing row first (pessimistic)
    serializable  SERIALIZABLE isolation, retry on serialization failure (optimistic)
    constraint    no check at all: INSERT, the EXCLUDE constraint decides (declarative).
                  Under heavy contention for ONE slot this deadlocks: the constraint
                  inserts first and checks after, so two buyers wait for each other.
                  Postgres aborts one; the client retries and then sees "taken".
    slot lock     an advisory lock on (listing, slot) first, then the constraint:
                  same-slot buyers queue instead of deadlocking, other slots stay parallel

Experiment 2 - accept race. A seller's N clicks accept N different offers on one
listing at once (two tabs, a double click, a retrying client). Correct: 1 accepted.
    naive         read status 'open' ... accept   (no lock, no index)
    index only    same naive code, but the partial UNIQUE index exists
    lock          SELECT ... FOR UPDATE, as app.accept_offer() does

Experiment 3 - throughput without conflicts. N buyers book DIFFERENT slots of one
listing as fast as they can for a few seconds. Nobody should be refused, so this
measures what each strategy costs when there is no race to lose.

--think-ms is the gap between the check and the write: in a real app this is the
network round trip and the Python code between two queries. The default 2 ms is
modest; 0 makes the window as small as possible.

Everything runs in a scratch schema `bench_cc` that is dropped at the end; the
real app tables are not touched. Results: benchmarks/results/<time>_<host>_concurrency.md
"""

from __future__ import annotations

import argparse
import random
import socket
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

import psycopg
from psycopg import errors
from psycopg.types.range import Range

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect                              # noqa: E402

SETUP = """
DROP SCHEMA IF EXISTS bench_cc CASCADE;
CREATE SCHEMA bench_cc;
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE TABLE bench_cc.listing (listing_id int PRIMARY KEY, status text NOT NULL DEFAULT 'open');
-- viewings WITHOUT the exclusion constraint (for naive / lock / serializable)
CREATE TABLE bench_cc.viewing_plain (id serial PRIMARY KEY, listing_id int NOT NULL, buyer_id int NOT NULL, slot tstzrange NOT NULL);
CREATE INDEX ON bench_cc.viewing_plain USING gist (listing_id, slot);
-- viewings WITH it, exactly as in migration 021
CREATE TABLE bench_cc.viewing_excl (id serial PRIMARY KEY, listing_id int NOT NULL, buyer_id int NOT NULL, slot tstzrange NOT NULL,
    CONSTRAINT no_double_booking EXCLUDE USING gist (listing_id WITH =, slot WITH &&));
CREATE TABLE bench_cc.offer_plain (offer_id serial PRIMARY KEY, listing_id int NOT NULL, status text NOT NULL DEFAULT 'pending');
CREATE TABLE bench_cc.offer_guarded (offer_id serial PRIMARY KEY, listing_id int NOT NULL, status text NOT NULL DEFAULT 'pending');
CREATE UNIQUE INDEX offer_one_accepted ON bench_cc.offer_guarded (listing_id) WHERE status = 'accepted';
"""

BASE = datetime(2030, 1, 1, 2, 0, tzinfo=timezone.utc)      # 10:00 in Singapore; far from real data
HALF_HOUR = timedelta(minutes=30)
STRATEGIES = ["naive", "lock", "serializable", "constraint", "slot lock"]


def slot(i: int) -> Range:
    start = BASE + i * HALF_HOUR
    return Range(start, start + HALF_HOUR, "[)")


# ------------------------------------------------------------------ one booking attempt per strategy
def book(conn: psycopg.Connection, strategy: str, listing: int, buyer: int, s: Range, think: float) -> tuple[str, int, int]:
    """Returns (outcome, retries, deadlocks). outcome: booked | taken | failed

    A deadlock or serialization failure aborts the attempt, and the client tries
    again (the standard response to both): on the retry it sees the committed
    winner and gets a clean "taken"."""
    table = "bench_cc.viewing_excl" if strategy in ("constraint", "slot lock") else "bench_cc.viewing_plain"
    retries = deadlocks = 0
    while True:
        try:
            with conn.transaction():
                if think and strategy in ("constraint", "slot lock"):
                    # These strategies have no "check" step, so the app's think time
                    # comes before the write - and outside any lock, as in the real
                    # app.book_viewing() (an earlier version slept INSIDE the slot
                    # lock, which made every same-slot buyer wait 2 ms in turn).
                    time.sleep(think)
                if strategy == "lock":
                    conn.execute("SELECT 1 FROM bench_cc.listing WHERE listing_id = %s FOR UPDATE", (listing,))
                if strategy == "slot lock":
                    # A lock on THIS slot only (an advisory lock keyed by listing and slot):
                    # people booking the same slot queue, other slots run in parallel.
                    # same key as migration 023: (listing, start time / 30 minutes)
                    conn.execute("SELECT pg_advisory_xact_lock(%s, (extract(epoch FROM %s::timestamptz) / 1800)::int)",
                                 (listing, s.lower))
                if strategy not in ("constraint", "slot lock"):
                    taken = conn.execute(f"SELECT 1 FROM {table} WHERE listing_id = %s AND slot && %s",
                                         (listing, s)).fetchone()
                    if taken:
                        return "taken", retries, deadlocks
                if think and strategy not in ("constraint", "slot lock"):
                    time.sleep(think)
                conn.execute(f"INSERT INTO {table} (listing_id, buyer_id, slot) VALUES (%s, %s, %s)", (listing, buyer, s))
            return "booked", retries, deadlocks
        except errors.ExclusionViolation:
            return "taken", retries, deadlocks
        except (errors.SerializationFailure, errors.DeadlockDetected) as e:
            # Deadlock with the exclusion constraint: Postgres inserts the row and THEN
            # checks it. Two buyers inserting the same slot each find the other's
            # uncommitted row and wait for it - a cycle - so one is aborted.
            retries += 1
            deadlocks += isinstance(e, errors.DeadlockDetected)
            if retries > 50:
                return "failed", retries, deadlocks
            time.sleep(random.uniform(0, 0.005 * min(retries, 10)))   # back off, then try again


def accept(conn: psycopg.Connection, strategy: str, listing: int, offer: int, think: float) -> str:
    """Returns accepted | refused (clean 'already accepted') | unique (index violation) | deadlock"""
    table = "bench_cc.offer_plain" if strategy in ("naive", "lock") else "bench_cc.offer_guarded"
    try:
        with conn.transaction():
            lock = " FOR UPDATE" if strategy == "lock" else ""
            status = conn.execute(f"SELECT status FROM bench_cc.listing WHERE listing_id = %s{lock}", (listing,)).fetchone()[0]
            if status != "open":
                return "refused"
            if think:
                time.sleep(think)
            conn.execute(f"UPDATE {table} SET status = 'accepted' WHERE offer_id = %s", (offer,))
            conn.execute(f"UPDATE {table} SET status = 'rejected' WHERE listing_id = %s AND status = 'pending' AND offer_id <> %s",
                         (listing, offer))
            conn.execute("UPDATE bench_cc.listing SET status = 'under_offer' WHERE listing_id = %s", (listing,))
        return "accepted"
    except errors.UniqueViolation:
        return "unique"
    except errors.DeadlockDetected:
        # Without a lock, transaction A holds its offer and waits for B's (to reject
        # it) while B holds its own and waits for A's: a cycle. Postgres detects it
        # after deadlock_timeout (1 s) and aborts one of them.
        return "deadlock"


# ------------------------------------------------------------------ running N clients at once
class Clients:
    """N worker threads, each with its own connection (like N app servers)."""

    def __init__(self, n: int):
        self.conns = [connect() for _ in range(n)]
        for c in self.conns:
            c.autocommit = True                  # transactions are explicit: conn.transaction()

    def race(self, fn) -> list:
        """Run fn(i, conn) on every client, all released at the same instant."""
        barrier = threading.Barrier(len(self.conns))
        out: list = [None] * len(self.conns)

        def run(i: int) -> None:
            barrier.wait()
            try:
                out[i] = fn(i, self.conns[i])
            except psycopg.Error as e:            # record it; one failure must not stop the run
                out[i] = ("error", 0, 0) if fn.__name__ != "accept_call" else "error"
                print(f"  client {i}: {type(e).__name__}: {e.diag.message_primary}")

        threads = [threading.Thread(target=run, args=(i,)) for i in range(len(self.conns))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return out

    def set_isolation(self, serializable: bool) -> None:
        level = psycopg.IsolationLevel.SERIALIZABLE if serializable else psycopg.IsolationLevel.READ_COMMITTED
        for c in self.conns:
            c.isolation_level = level

    def close(self) -> None:
        for c in self.conns:
            c.close()


def experiment_booking(admin, clients: Clients, rounds: int, think: float) -> list[dict]:
    rows = []
    for strategy in STRATEGIES:
        clients.set_isolation(strategy == "serializable")
        per_round, retries, deadlocks, errs, times = [], 0, 0, 0, []
        for r in range(rounds):
            listing = 1000 + r
            admin.execute("INSERT INTO bench_cc.listing (listing_id) VALUES (%s) ON CONFLICT DO NOTHING", (listing,))
            s = slot(r)
            t0 = time.perf_counter()
            res = clients.race(lambda i, c: book(c, strategy, listing, i, s, think))
            times.append(time.perf_counter() - t0)
            table = "bench_cc.viewing_excl" if strategy in ("constraint", "slot lock") else "bench_cc.viewing_plain"
            n = admin.execute(f"SELECT count(*) FROM {table} WHERE listing_id = %s AND slot && %s", (listing, s)).fetchone()[0]
            per_round.append(n)
            retries += sum(x[1] for x in res)
            deadlocks += sum(x[2] for x in res)
            errs += sum(1 for x in res if x[0] in ("failed", "error"))
        admin.execute("TRUNCATE bench_cc.viewing_plain, bench_cc.viewing_excl, bench_cc.listing")
        rows.append({"strategy": strategy, "rounds": rounds,
                     "bad_rounds": sum(1 for n in per_round if n != 1),
                     "max_bookings": max(per_round), "total_extra": sum(n - 1 for n in per_round if n > 1),
                     "retries": retries, "deadlocks": deadlocks, "errors": errs, "median_ms": median(times) * 1000})
    clients.set_isolation(False)
    return rows


def experiment_accept(admin, clients: Clients, rounds: int, think: float) -> list[dict]:
    rows = []
    n = len(clients.conns)
    for strategy in ["naive", "index only", "lock"]:
        table = "bench_cc.offer_plain" if strategy in ("naive", "lock") else "bench_cc.offer_guarded"
        accepted_per_round, outcomes = [], Counter()
        for r in range(rounds):
            listing = 5000 + r
            admin.execute("INSERT INTO bench_cc.listing (listing_id) VALUES (%s)", (listing,))
            offers = [admin.execute(f"INSERT INTO {table} (listing_id) VALUES (%s) RETURNING offer_id", (listing,)).fetchone()[0]
                      for _ in range(n)]
            def accept_call(i, c):
                return accept(c, strategy, listing, offers[i], think)
            res = clients.race(accept_call)
            outcomes.update(res)
            accepted_per_round.append(admin.execute(
                f"SELECT count(*) FROM {table} WHERE listing_id = %s AND status = 'accepted'", (listing,)).fetchone()[0])
        admin.execute("TRUNCATE bench_cc.offer_plain, bench_cc.offer_guarded, bench_cc.listing")
        rows.append({"strategy": strategy, "rounds": rounds,
                     "bad_rounds": sum(1 for a in accepted_per_round if a != 1),
                     "max_accepted": max(accepted_per_round),
                     "accepted_calls": outcomes["accepted"], "refused": outcomes["refused"],
                     "unique": outcomes["unique"], "deadlocks": outcomes["deadlock"], "calls": sum(outcomes.values())})
    return rows


def experiment_throughput(admin, clients: Clients, seconds: float, think: float) -> list[dict]:
    rows = []
    n = len(clients.conns)
    for strategy in STRATEGIES:
        clients.set_isolation(strategy == "serializable")
        admin.execute("INSERT INTO bench_cc.listing (listing_id) VALUES (1) ON CONFLICT DO NOTHING")
        stop = time.perf_counter() + seconds

        def worker(i: int, c) -> tuple[int, int, int]:
            done = retries = refused = 0
            k = 0
            while time.perf_counter() < stop:
                outcome, rt, _ = book(c, strategy, 1, i, slot(10_000 + k * n + i), think)   # a slot nobody else uses
                retries += rt
                k += 1
                if outcome == "booked":
                    done += 1
                else:
                    refused += 1
            return done, retries, refused

        res = clients.race(worker)
        booked = sum(x[0] for x in res)
        rows.append({"strategy": strategy, "bookings": booked, "per_second": booked / seconds,
                     "retries": sum(x[1] for x in res), "refused": sum(x[2] for x in res)})
        admin.execute("TRUNCATE bench_cc.viewing_plain, bench_cc.viewing_excl, bench_cc.listing")
    clients.set_isolation(False)
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clients", type=int, default=32)
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--think-ms", type=float, default=2.0)
    ap.add_argument("--seconds", type=float, default=5.0, help="duration of experiment 3, per strategy")
    args = ap.parse_args()
    think = args.think_ms / 1000

    admin = connect()
    admin.autocommit = True
    admin.execute(SETUP)
    clients = Clients(args.clients)
    try:
        print(f"experiment 1: {args.clients} buyers book the same slot, {args.rounds} rounds per strategy ...")
        e1 = experiment_booking(admin, clients, args.rounds, think)
        print(f"experiment 2: {args.clients} accepts on one listing, {args.rounds} rounds per strategy ...")
        e2 = experiment_accept(admin, clients, args.rounds, think)
        print(f"experiment 3: {args.clients} buyers, different slots, {args.seconds:.0f} s per strategy ...")
        e3 = experiment_throughput(admin, clients, args.seconds, think)
    finally:
        clients.close()
        admin.execute("DROP SCHEMA IF EXISTS bench_cc CASCADE")
        version = admin.execute("SHOW server_version").fetchone()[0]
        admin.close()

    ok = lambda bad: "yes" if bad == 0 else "**no**"          # noqa: E731
    lines = [
        f"# Concurrency experiments ({socket.gethostname()}, PostgreSQL {version})\n",
        f"{args.clients} concurrent clients (one connection each), think time {args.think_ms:g} ms between check and write.\n",
        "## 1. Booking race: everyone books the same slot (correct = exactly 1 booking)\n",
        "Correct = exactly one booking. Clean = every buyer got a real answer (booked or taken), none gave up.\n",
        "| strategy | correct? | clean? | rounds with a double booking | most bookings of one slot | extra bookings in total | retries | of which deadlocks | gave up / errors | median time per race (ms) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in e1:
        lines.append(f"| {r['strategy']} | {ok(r['bad_rounds'])} | {ok(r['errors'])} | {r['bad_rounds']} / {r['rounds']} | {r['max_bookings']} | "
                     f"{r['total_extra']} | {r['retries']} | {r['deadlocks']} | {r['errors']} | {r['median_ms']:.1f} |")
    lines += ["", "## 2. Accept race: the seller accepts every offer at once (correct = exactly 1 accepted)\n",
              "Correct = exactly one accepted. Clean = every click got accepted or a clear refusal, no errors.\n",
              "| strategy | correct? | clean? | rounds with 2+ accepted | most accepted on one listing | calls that accepted | clean refusals | unique-index errors | deadlocks |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in e2:
        lines.append(f"| {r['strategy']} | {ok(r['bad_rounds'])} | {ok(r['unique'] + r['deadlocks'])} | {r['bad_rounds']} / {r['rounds']} | {r['max_accepted']} | "
                     f"{r['accepted_calls']} | {r['refused']} | {r['unique']} | {r['deadlocks']} |")
    lines += ["", f"## 3. Throughput with no conflicts: different slots, {args.seconds:g} s per strategy\n",
              "| strategy | bookings | bookings per second | retries | refused |",
              "|---|---|---|---|---|"]
    for r in e3:
        lines.append(f"| {r['strategy']} | {r['bookings']} | {r['per_second']:.0f} | {r['retries']} | {r['refused']} |")
    lines += ["", "Strategies: naive = check then write, READ COMMITTED; lock = SELECT ... FOR UPDATE on the listing first; "
              "serializable = SERIALIZABLE with retries; constraint = EXCLUDE constraint, no check, retry on deadlock; "
              "slot lock = advisory lock on (listing, slot), then the EXCLUDE constraint. "
              "Index only = naive code with the partial UNIQUE index (status = 'accepted')."]
    report = "\n".join(lines) + "\n"
    print("\n" + report)
    out = REPO_ROOT / "benchmarks" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{socket.gethostname()}_concurrency.md"
    out.write_text(report)
    print(f"saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
