"""Scale experiment: how does each approach grow as the sales table grows?

Usage (repo root, both databases running and synced, venv active):
    python benchmarks/scale_experiment.py                      # 100k, 250k, 500k, full; 30 iterations
    python benchmarks/scale_experiment.py --scales 100000,full --iterations 50

For each size it rebuilds the whole pipeline on a subset of the data and re-runs
the benchmark, exactly as the application would see that database:
    1. CALL silver.load_resale(NULL, cutoff)   the most recent months, up to ~N sales
    2. VACUUM ANALYZE                          (visibility map for index-only scans)
    3. CALL gold.refresh()                     materialized views
    4. scripts/etl/sync_mongo.py               MongoDB read models (with reconciliation)
    5. run_benchmark.run_workloads()           correctness check, then timing
    6. pg_silver again WITHOUT the 017 indexes, with parallel query on (default)
       and off, plus EXPLAIN ANALYZE plans of the live queries at every size

Why the most recent months: that is how this database really grows (one new
month at a time). The "recent" answers (last 24 months) are then the same at
every size, so any change in timing comes from the size of the data, not from
a different question. (trend_10y returns fewer months below ~250k rows, because
less than 10 years of history is loaded; noted in the results.)

Expectation to test:
    pg_silver, no index   grows ~linearly with rows   (reads the whole table)
    pg_silver, indexed    ~flat                       (B-tree depth grows ~log n)
    pg_gold, mongo        ~flat                       (precomputed, size of the answer)

The largest size is loaded last, so with the default --scales the databases end
in their normal full state. If the run stops early, the full data is reloaded
and re-synced before exiting.

mrt_800m is not included: amenities and locations don't change with the number
of sales.
"""

from __future__ import annotations

import argparse
import csv
import random
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from psycopg.rows import dict_row

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect                                     # noqa: E402
from run_benchmark import (RESULTS, SQL_BLOCK_SILVER, SQL_TREND, environment,  # noqa: E402
                           pct, run_workloads, sample_blocks, sample_town_types)
from sync_mongo import mongo_db                                            # noqa: E402

WORKLOADS = ["block_detail", "trend_10y", "budget_search"]
NOIDX = {"block_detail": (SQL_BLOCK_SILVER, sample_blocks, lambda x: (x,)),
         "trend_10y":    (SQL_TREND, sample_town_types, lambda x: x)}
T = "silver.resale_transaction"


def cutoff_for(pg, target: int | None) -> tuple[str | None, int]:
    """Earliest month such that loading that month onwards gives >= target sales."""
    total = 0
    for r in pg.execute("SELECT month, count(*) AS n FROM bronze.resale_raw "
                        "GROUP BY month ORDER BY month DESC"):
        total += r["n"]
        if target is not None and total >= target:
            return r["month"], total
    return None, total            # everything


def timed(pg, sql) -> float:
    t0 = time.perf_counter()
    pg.execute(sql)
    return time.perf_counter() - t0


def build(pg, cutoff) -> dict:
    """Rebuild silver, gold and MongoDB for one data size; returns stage timings."""
    t = {"load_s": timed(pg, f"CALL silver.load_resale(NULL, {'NULL' if cutoff is None else repr(cutoff)})")}
    t["vacuum_s"] = timed(pg, f"VACUUM ANALYZE {T}")
    t["refresh_s"] = timed(pg, "CALL gold.refresh()")
    t0 = time.perf_counter()
    p = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "etl" / "sync_mongo.py")],
                       cwd=REPO_ROOT, capture_output=True, text=True)
    t["sync_s"] = time.perf_counter() - t0
    if p.returncode != 0 or "MISMATCH" in p.stdout:
        raise RuntimeError(f"MongoDB sync failed or did not reconcile:\n{p.stdout}\n{p.stderr}")
    return t


def sizes(pg, mdb) -> dict:
    r = pg.execute(f"""SELECT count(*) AS n_rows,
                              -- summed over the partitions (migration 024); a plain table is its own tree
                              coalesce((SELECT sum(pg_relation_size(relid)) FROM pg_partition_tree('{T}')),
                                       pg_relation_size('{T}'))::bigint AS table_b,
                              coalesce((SELECT sum(pg_indexes_size(relid)) FROM pg_partition_tree('{T}')),
                                       pg_indexes_size('{T}'))::bigint  AS index_b,
                              (SELECT count(*) FROM gold.market_monthly) AS market_monthly_rows
                       FROM {T}""").fetchone()
    return {"rows": r["n_rows"], "table_mb": r["table_b"] / 2**20, "index_mb": r["index_b"] / 2**20,
            "market_monthly_rows": r["market_monthly_rows"],
            "mongo_market_snapshots": mdb.market_snapshots.count_documents({})}


def plan_info(pg, sql, params) -> dict:
    """How Postgres actually ran the query (EXPLAIN ANALYZE): the scan nodes on
    resale_transaction, parallel workers launched, and pages touched (shared buffers
    hit in memory + read from disk/OS cache). Explains the timings; they can't
    explain themselves."""
    root = pg.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()
    root = list(root.values())[0][0]
    nodes, workers = [], 0

    def walk(n):
        nonlocal workers
        workers += n.get("Workers Launched", 0)
        if n.get("Relation Name") == "resale_transaction" or "resale" in n.get("Index Name", ""):
            nodes.append(n["Node Type"] + (f" {n['Index Name']}" if n.get("Index Name") else ""))
        for c in n.get("Plans", []):
            walk(c)
    walk(root["Plan"])
    p = root["Plan"]
    return {"plan": "; ".join(dict.fromkeys(nodes)) or "(table not read)", "workers": workers,
            "pages": p.get("Shared Hit Blocks", 0) + p.get("Shared Read Blocks", 0),
            "exec_ms": root.get("Execution Time"), "plan_ms": root.get("Planning Time")}


def capture_plans(pg, variant, seed) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for name, (sql, sample, params) in NOIDX.items():
        info = plan_info(pg, sql, params(sample(pg, rng, 1)[0]))
        out.append({"workload": name, "variant": variant, **info})
        print(f"    plan {variant:<22} {name:<13} workers {info['workers']}  pages {info['pages']:>7,}  "
              f"planning {info['plan_ms']:.2f} ms  | {info['plan']}")
    return out


def time_live(pg, variant, iterations, warmup, seed) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for name, (sql, sample, params) in NOIDX.items():
        times = []
        for i, x in enumerate(sample(pg, rng, iterations + warmup)):
            t0 = time.perf_counter()
            pg.execute(sql, params(x)).fetchall()
            if i >= warmup:
                times.append((time.perf_counter() - t0) * 1000)
        out.append({"workload": name, "variant": variant, "n": len(times),
                    "median_ms": pct(times, 0.5), "p95_ms": pct(times, 0.95)})
        print(f"  {variant:<22} {name:<13} median {pct(times, 0.5):9.3f} ms   "
              f"p95 {pct(times, 0.95):9.3f} ms")
    return out


def time_without_indexes(pg, iterations, warmup, seed) -> tuple[list[dict], list[dict]]:
    """pg_silver with the 017 indexes dropped: the cost of a sequential scan at this size.
    Timed twice: with Postgres' default parallel query, and serial
    (max_parallel_workers_per_gather = 0). Parallel workers are added as a table
    grows, which bends the curve; the serial run shows the scan cost itself."""
    pg.execute("CALL silver.drop_resale_indexes()")
    pg.execute(f"ANALYZE {T}")
    timings, plans = [], []
    try:
        for variant, workers in [("pg_silver_noidx", None), ("pg_silver_noidx_serial", 0)]:
            if workers is not None:
                pg.execute(f"SET max_parallel_workers_per_gather = {workers}")
            timings += time_live(pg, variant, iterations, warmup, seed)
            plans += capture_plans(pg, variant, seed)
    finally:
        pg.execute("RESET max_parallel_workers_per_gather")
        pg.execute("CALL silver.create_resale_indexes()")
        pg.execute(f"VACUUM ANALYZE {T}")
    return timings, plans


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--scales", default="100000,250000,500000,full",
                    help="comma-separated row targets, smallest first; 'full' = all data")
    ap.add_argument("--iterations", type=int, default=30)
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    load_dotenv(REPO_ROOT / ".env")
    targets = [None if s.strip() == "full" else int(s) for s in args.scales.split(",")]

    mdb = mongo_db()
    handles = {"mongo": mdb}
    data_rows, read_rows, plan_rows = [], [], []
    full_loaded = False
    with connect() as pg:
        pg.row_factory = dict_row
        pg.autocommit = True
        handles["pg"] = pg
        try:
            for target in targets:
                cutoff, expected = cutoff_for(pg, target)
                label = "full" if cutoff is None else f"{target // 1000}k"
                print(f"\n=== {label}: sales from {cutoff or 'the start'} (~{expected:,} rows) ===")
                stages = build(pg, cutoff)
                full_loaded = cutoff is None
                sz = sizes(pg, mdb)
                print(f"  load {stages['load_s']:.1f} s, refresh {stages['refresh_s']:.1f} s, "
                      f"sync {stages['sync_s']:.1f} s | {sz['rows']:,} rows, table {sz['table_mb']:.0f} MB, "
                      f"indexes {sz['index_mb']:.0f} MB")
                data_rows.append({"scale": label, "from_month": cutoff or "start", **sz, **stages})

                summary, _, ok = run_workloads(pg, handles, WORKLOADS, args.iterations,
                                               args.warmup, args.seed)
                if not ok:
                    raise RuntimeError(f"variants disagree at {label}; results not comparable")
                plans = capture_plans(pg, "pg_silver (indexed)", args.seed)
                noidx, noidx_plans = time_without_indexes(pg, args.iterations, args.warmup, args.seed)
                summary += noidx
                read_rows += [{"scale": label, **s} for s in summary]
                plan_rows += [{"scale": label, **p} for p in plans + noidx_plans]
        finally:
            if not full_loaded:
                print("\nRestoring the full data set (load, refresh, sync)...")
                build(pg, None)
                print("Full data restored.")
        env = environment(pg, mdb)
        settings = {k: pg.execute(f"SHOW {k}").fetchone()[k] for k in
                    ("shared_buffers", "work_mem", "max_parallel_workers_per_gather",
                     "min_parallel_table_scan_size")}

    # ---------------------------------------------------------------- results
    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}_{socket.gethostname()}_scale"
    with open(f"{stem}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["scale", "workload", "variant", "n", "median_ms", "p95_ms"],
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(read_rows)

    scales = [d["scale"] for d in data_rows]
    with open(f"{stem}.md", "w") as f:
        f.write(f"# Scale experiment {datetime.now():%Y-%m-%d %H:%M} ({env['host']}, {env['machine']}, "
                f"{args.iterations} iterations, seed {args.seed})\n\n")
        f.write("## Data and pipeline per size\n\n")
        f.write("| Size | Sales from | Rows | Table MB | Index MB | market_monthly rows | "
                "Mongo buckets | Load s | Refresh s | Sync s |\n|---|---|---|---|---|---|---|---|---|---|\n")
        for d in data_rows:
            f.write(f"| {d['scale']} | {d['from_month']} | {d['rows']:,} | {d['table_mb']:.0f} | "
                    f"{d['index_mb']:.0f} | {d['market_monthly_rows']:,} | {d['mongo_market_snapshots']:,} | "
                    f"{d['load_s']:.1f} | {d['refresh_s']:.1f} | {d['sync_s']:.1f} |\n")
        f.write("\n## Read latency: median ms (p95)\n\n")
        f.write("| Workload | Variant | " + " | ".join(scales) + " |\n|---|---|"
                + "---|" * len(scales) + "\n")
        keys = list(dict.fromkeys((r["workload"], r["variant"]) for r in read_rows))
        for wl, v in sorted(keys, key=lambda k: (WORKLOADS.index(k[0]), k[1])):
            cells = []
            for s in scales:
                r = next((r for r in read_rows if r["scale"] == s and r["workload"] == wl
                          and r["variant"] == v), None)
                cells.append(f"{r['median_ms']:.3f} ({r['p95_ms']:.3f})" if r else "-")
            f.write(f"| {wl} | {v} | " + " | ".join(cells) + " |\n")
        f.write("\n## Query plans of the live queries (one input each)\n\n")
        f.write("Pages = 8 KB pages touched (shared buffers hit + read). Workers = parallel workers launched.\n\n")
        f.write("| Size | Workload | Variant | Workers | Pages | Planning ms | Exec ms | How resale_transaction was read |\n"
                "|---|---|---|---|---|---|---|---|\n")
        for p in plan_rows:
            f.write(f"| {p['scale']} | {p['workload']} | {p['variant']} | {p['workers']} | {p['pages']:,} | "
                    f"{p['plan_ms']:.2f} | {p['exec_ms']:.2f} | {p['plan']} |\n")
        f.write("\nPostgres settings: " + ", ".join(f"{k}={v}" for k, v in settings.items()) + "\n")
        f.write("\nNote: below ~250k rows less than 10 years of sales are loaded, so trend_10y "
                "returns fewer months there.\n")
    print(f"\nSaved {stem.name}.md and .csv in benchmarks/results/")


if __name__ == "__main__":
    main()
