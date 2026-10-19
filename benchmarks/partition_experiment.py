"""Partitioning: what does splitting the sales table by year (migration 024) buy, and cost?

Usage (repo root, Postgres running, migration 024 applied, venv active):
    python benchmarks/partition_experiment.py          # 30 runs per query
    python benchmarks/partition_experiment.py --n 50

Compares the real, partitioned silver.resale_transaction with an UNPARTITIONED
copy built for the run (bench_part.resale_flat: same rows, same primary key,
same two indexes from migration 017, vacuumed and analysed the same way).
Only the table layout differs.

Each query runs on both tables in two ways:
  fresh      EXPLAIN (ANALYZE, TIMING OFF): planned every time, as on an API
             connection's first calls. Reports planning and execution time
             separately and which partitions were actually read.
  prepared   the way the API runs a query it has seen 5+ times on a connection:
             a prepared statement, so Postgres may reuse a cached plan
             (benchmarks/FINDINGS.md A6). Timed in Python, round trip included.

    recent_2y        median price per flat type, last 24 months     (date filter: few partitions)
    block_recent     one building's sales, last 24 months           (date + building)
    trend_10y_town   monthly median for one town, 10 years          (date filter + joins)
    one_old_year     average price in one year a decade ago         (one partition)
    block_all_time   highest floor ever sold in one building        (NO date filter: every partition)
    ...from gold     the same answer from gold.block_sale_facts       (the fix, migration 025)
    whole_table      count and average per year, all rows           (everything)

Then maintenance, each inside a transaction that is rolled back (nothing changes):
    delete one year  DELETE FROM the unpartitioned copy WHERE <that year>
    detach one year  ALTER TABLE ... DETACH PARTITION <that year>

Results: benchmarks/results/<time>_<host>_partitioning.md
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from datetime import date, datetime
from pathlib import Path
from statistics import median

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect                              # noqa: E402

PART = "silver.resale_transaction"
FLAT = "bench_part.resale_flat"

QUERIES = {
    "recent_2y": """
        SELECT flat_type_id, percentile_cont(0.5) WITHIN GROUP (ORDER BY resale_price)
        FROM {T} WHERE sale_month >= %(from2)s GROUP BY flat_type_id""",
    "block_recent": """
        SELECT sale_month, flat_type_id, resale_price
        FROM {T} WHERE block_id = %(block)s AND sale_month >= %(from2)s""",
    "trend_10y_town": """
        SELECT t.sale_month, percentile_cont(0.5) WITHIN GROUP (ORDER BY t.resale_price)
        FROM {T} t JOIN silver.block b USING (block_id) JOIN silver.street s USING (street_id)
        WHERE s.town_id = %(town)s AND t.flat_type_id = %(ft)s AND t.sale_month >= %(from10)s
        GROUP BY t.sale_month""",
    "one_old_year": """
        SELECT avg(resale_price) FROM {T}
        WHERE sale_month >= %(old_from)s AND sale_month < %(old_to)s""",
    "block_all_time": """
        SELECT max(storey_high) FROM {T} WHERE block_id = %(block)s""",
    "whole_table": """
        SELECT date_trunc('year', sale_month), count(*), avg(resale_price) FROM {T} GROUP BY 1""",
}


def months_back(d: date, n: int) -> date:
    m = d.year * 12 + d.month - 1 - n
    return date(m // 12, m % 12 + 1, 1)


def scanned(plan: dict) -> tuple[set, set]:
    """Relations in the plan, and those actually read (loops > 0)."""
    seen, read = set(), set()

    def walk(node: dict) -> None:
        rel = node.get("Relation Name")
        if rel:
            seen.add(rel)
            if node.get("Actual Loops", 0) > 0:
                read.add(rel)
        for child in node.get("Plans", []):
            walk(child)

    walk(plan)
    return seen, read


def run_query(conn, sql: str, params: dict, n: int) -> dict:
    plan_ms, exec_ms = [], []
    for _ in range(n):
        out = conn.execute("EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) " + sql, params).fetchone()[0]
        doc = out[0] if isinstance(out, list) else json.loads(out)[0]
        plan_ms.append(doc["Planning Time"])
        exec_ms.append(doc["Execution Time"])
    seen, read = scanned(doc["Plan"])
    parts = lambda names: {r for r in names if r.startswith("resale_transaction_y")}   # noqa: E731
    return {"plan": median(plan_ms), "exec": median(exec_ms),
            "parts_read": len(parts(read)), "parts_planned": len(parts(seen))}


def run_prepared(conn, sql: str, params: dict, n: int) -> float:
    """Median client-side ms of a prepared statement, after warming the plan cache."""
    for _ in range(10):
        conn.execute(sql, params, prepare=True).fetchall()
    times = []
    for _ in range(n):
        t0 = time.perf_counter()
        conn.execute(sql, params, prepare=True).fetchall()
        times.append((time.perf_counter() - t0) * 1000)
    return median(times)


GOLD_FIX = "SELECT max_storey FROM gold.block_sale_facts WHERE block_id = %(block)s"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=30, help="runs per query and table")
    args = ap.parse_args()

    conn = connect()
    conn.autocommit = True
    conn.prepare_threshold = None            # plan every execution afresh
    kind = conn.execute("SELECT relkind FROM pg_class WHERE oid = %s::regclass", (PART,)).fetchone()[0]
    if kind != "p":
        sys.exit("silver.resale_transaction is not partitioned yet: apply migration 024 first.")
    n_parts = conn.execute("SELECT count(*) FROM pg_inherits WHERE inhparent = %s::regclass", (PART,)).fetchone()[0]

    print("building the unpartitioned copy ...")
    t0 = time.perf_counter()
    conn.execute("DROP SCHEMA IF EXISTS bench_part CASCADE; CREATE SCHEMA bench_part")
    conn.execute(f"CREATE TABLE {FLAT} AS SELECT * FROM {PART}")
    conn.execute(f"ALTER TABLE {FLAT} ADD PRIMARY KEY (txn_id)")
    conn.execute(f"ALTER TABLE {FLAT} ADD UNIQUE (source_file_id, source_row_num)")    # as before 024
    conn.execute(f"CREATE INDEX ON {FLAT} (sale_month)")
    conn.execute(f"CREATE INDEX ON {FLAT} (block_id, sale_month) INCLUDE (flat_type_id, resale_price)")
    for t in (FLAT, PART):
        conn.execute(f"VACUUM ANALYZE {t}")                 # same visibility map and statistics for both
    print(f"  done in {time.perf_counter() - t0:.0f} s")

    latest = conn.execute(f"SELECT max(sale_month) FROM {PART}").fetchone()[0]
    first = conn.execute(f"SELECT min(sale_month) FROM {PART}").fetchone()[0]
    old_year = max(first.year, latest.year - 10)
    block, = conn.execute(f"""SELECT block_id FROM {PART} WHERE sale_month >= %s
                              GROUP BY block_id ORDER BY count(*) DESC, block_id LIMIT 1""",
                          (months_back(latest, 23),)).fetchone()
    town, ft = conn.execute(f"""SELECT s.town_id, t.flat_type_id FROM {PART} t JOIN silver.block b USING (block_id)
                                JOIN silver.street s USING (street_id) GROUP BY 1, 2 ORDER BY count(*) DESC LIMIT 1""").fetchone()
    params = {"from2": months_back(latest, 23), "from10": months_back(latest, 119), "block": block,
              "town": town, "ft": ft, "old_from": date(old_year, 1, 1), "old_to": date(old_year + 1, 1, 1)}

    rows = []
    for name, sql in QUERIES.items():
        print(f"  {name} ...")
        flat = run_query(conn, sql.format(T=FLAT), params, args.n)
        part = run_query(conn, sql.format(T=PART), params, args.n)
        flat["prepared"] = run_prepared(conn, sql.format(T=FLAT), params, args.n)
        part["prepared"] = run_prepared(conn, sql.format(T=PART), params, args.n)
        rows.append((name, flat, part))
    gold = run_query(conn, GOLD_FIX, params, args.n)
    gold["prepared"] = run_prepared(conn, GOLD_FIX, params, args.n)
    plans = {t: "\n".join(r[0] for r in conn.execute(
                 "EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF, SUMMARY OFF) " + QUERIES["trend_10y_town"].format(T=t), params))
             for t in (FLAT, PART)}

    # Maintenance: remove one old year, then roll back.
    maint = {}
    with conn.transaction(force_rollback=True):
        t0 = time.perf_counter()
        deleted = conn.execute(f"DELETE FROM {FLAT} WHERE sale_month >= %s AND sale_month < %s",
                               (params["old_from"], params["old_to"])).rowcount
        maint["delete"] = (time.perf_counter() - t0) * 1000
    with conn.transaction(force_rollback=True):
        t0 = time.perf_counter()
        conn.execute(f"ALTER TABLE {PART} DETACH PARTITION silver.resale_transaction_y{old_year}")
        maint["detach"] = (time.perf_counter() - t0) * 1000

    sizes = conn.execute(f"""
        SELECT pg_total_relation_size('{FLAT}'),
               (SELECT sum(pg_total_relation_size(inhrelid))::bigint FROM pg_inherits WHERE inhparent = '{PART}'::regclass)
    """).fetchone()
    version = conn.execute("SHOW server_version").fetchone()[0]
    conn.execute("DROP SCHEMA bench_part CASCADE")
    conn.close()

    lines = [
        f"# Partitioning experiment ({socket.gethostname()}, PostgreSQL {version})\n",
        f"silver.resale_transaction: {n_parts} yearly partitions, {first:%Y-%m} to {latest:%Y-%m}. "
        f"Compared with an unpartitioned copy (same rows, keys and indexes). Median of {args.n} runs; "
        f"each query planned afresh. Building {block}, town {town}, flat type {ft}, old year {old_year}.\n",
        "## Fresh plans (EXPLAIN ANALYZE, server-side)\n",
        "| query | unpartitioned: plan + run (ms) | partitioned: plan + run (ms) | total, partitioned vs not | partitions read / in plan |",
        "|---|---|---|---|---|",
    ]
    for name, f, p in rows:
        tf, tp = f["plan"] + f["exec"], p["plan"] + p["exec"]
        verdict = f"{tf / tp:.1f}x faster" if tp < tf else f"{tp / tf:.1f}x slower"
        lines.append(f"| {name} | {f['plan']:.2f} + {f['exec']:.2f} | {p['plan']:.2f} + {p['exec']:.2f} | "
                     f"{verdict} | {p['parts_read']} / {p['parts_planned']} of {n_parts} |")
    lines.append(f"| block_all_time from gold (fix) | - | {gold['plan']:.2f} + {gold['exec']:.2f} | "
                 f"vs {rows[4][1]['plan'] + rows[4][1]['exec']:.2f} unpartitioned | - |")
    lines += ["", "## Prepared statements (as the API runs repeated queries; client-side, round trip included)\n",
              "| query | unpartitioned (ms) | partitioned (ms) | partitioned vs not |", "|---|---|---|---|"]
    for name, f, p in rows:
        a, b = f["prepared"], p["prepared"]
        lines.append(f"| {name} | {a:.2f} | {b:.2f} | {f'{a / b:.1f}x faster' if b < a else f'{b / a:.1f}x slower'} |")
    lines.append(f"| block_all_time from gold (fix) | - | {gold['prepared']:.2f} | - |")
    lines += [
        "",
        "Partitions read = executed (runtime pruning can skip partitions that are in the plan). "
        "In plan < total = pruned while planning.\n",
        f"## Removing one year ({old_year}, {deleted:,} rows), rolled back\n",
        "| method | time (ms) |",
        "|---|---|",
        f"| DELETE from the unpartitioned table | {maint['delete']:.1f} |",
        f"| DETACH PARTITION | {maint['detach']:.1f} |",
        "",
        "The DELETE also leaves dead rows for VACUUM to clean up; DETACH only changes the catalogue "
        "(the detached year becomes an ordinary table that can be archived or dropped).\n",
        f"Total size with indexes: unpartitioned {sizes[0] / 1e6:.1f} MB, partitioned {sizes[1] / 1e6:.1f} MB.",
        "",
        "## Plans: trend_10y_town\n",
        "Unpartitioned:\n", "```", plans[FLAT], "```", "", "Partitioned:\n", "```", plans[PART], "```",
    ]
    report = "\n".join(lines) + "\n"
    print("\n" + report)
    out = REPO_ROOT / "benchmarks" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{socket.gethostname()}_partitioning.md"
    out.write_text(report)
    print(f"saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
