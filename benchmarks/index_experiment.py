"""Index experiment: add indexes one step at a time and measure each step.

Usage (repo root, Postgres running with data loaded, venv active):
    python benchmarks/index_experiment.py                  # 50 iterations per step
    python benchmarks/index_experiment.py --iterations 100

Measures the two LIVE queries (pg_silver) from run_benchmark.py, which read
silver.resale_transaction directly:
    block_detail : one building's recent sales (+ the latest month in the data)
    trend_10y    : 10 years of monthly medians for a town and flat type

Steps are cumulative except step 3, which replaces step 2's index with a covering one:
    0  baseline       no secondary indexes (the state before migration 017)
    1  sale_month     (sale_month)                 -> max(sale_month) becomes one index lookup
    2  block_month    + (block_id, sale_month)     -> jump straight to one building's recent sales
    3  covering       (block_id, sale_month) INCLUDE (flat_type_id, resale_price)
                                                    -> answer from the index alone (index-only scan)

For each step it records index size and build time, median/p95 timings, and the
plan Postgres chose (from EXPLAIN ANALYZE), so each speed-up can be explained.
Migration 017 made step 3 permanent (as idx_resale_*), so the script first
drops those (CALL silver.drop_resale_indexes()) to get a true baseline, and
always restores them at the end (CALL silver.create_resale_indexes()).
"""

from __future__ import annotations

import argparse
import random
import socket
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
from run_benchmark import (SQL_BLOCK_SILVER, SQL_TREND, pct,               # noqa: E402
                           sample_blocks, sample_town_types)

T = "silver.resale_transaction"
INDEXES = {
    "bench_idx_month":       f"CREATE INDEX bench_idx_month ON {T} (sale_month)",
    "bench_idx_block_month": f"CREATE INDEX bench_idx_block_month ON {T} (block_id, sale_month)",
    "bench_idx_covering":    f"CREATE INDEX bench_idx_covering ON {T} (block_id, sale_month) "
                             f"INCLUDE (flat_type_id, resale_price)",
}
STEPS = [
    ("0 baseline",    []),
    ("1 sale_month",  ["bench_idx_month"]),
    ("2 block_month", ["bench_idx_month", "bench_idx_block_month"]),
    ("3 covering",    ["bench_idx_month", "bench_idx_covering"]),
]
QUERIES = {"block_detail": (SQL_BLOCK_SILVER, sample_blocks, lambda x: (x,)),
           "trend_10y":    (SQL_TREND, sample_town_types, lambda x: x)}


def drop_all(pg):
    for name in INDEXES:
        pg.execute(f"DROP INDEX IF EXISTS silver.{name}")


def plan_summary(pg, sql, params) -> str:
    """Condense EXPLAIN ANALYZE into how resale_transaction was read, e.g.
    'Index Only Scan bench_idx_covering (heap fetches 0)' or 'Seq Scan'."""
    plan = pg.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()
    root = list(plan.values())[0][0]
    found = []

    def walk(n):
        if n.get("Relation Name") == "resale_transaction" or "bench_idx" in n.get("Index Name", ""):
            s = n["Node Type"] + (f" {n['Index Name']}" if n.get("Index Name") else "")
            if "Heap Fetches" in n:
                s += f" (heap fetches {n['Heap Fetches']})"
            found.append(s)
        for c in n.get("Plans", []):
            walk(c)
    walk(root["Plan"])
    return "; ".join(dict.fromkeys(found)) or "(table not read)"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--iterations", type=int, default=50)
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    load_dotenv(REPO_ROOT / ".env")

    rows = []
    with connect() as pg:
        pg.row_factory = dict_row
        pg.autocommit = True
        pg.execute("CALL silver.drop_resale_indexes()")       # permanent ones from 017
        rng = random.Random(args.seed)
        inputs = {q: s(pg, rng, args.iterations + args.warmup) for q, (_, s, _) in QUERIES.items()}

        for step, idx_names in STEPS:
            drop_all(pg)
            build_s, size = 0.0, 0
            for name in idx_names:
                t0 = time.perf_counter()
                pg.execute(INDEXES[name])
                build_s += time.perf_counter() - t0
                # Since migration 024 the index is partitioned (one per year) and the parent
                # itself has size 0: sum the partitions. pg_partition_tree() returns no rows
                # for an ordinary index, hence the fallback to its own size.
                size += pg.execute("SELECT coalesce((SELECT sum(pg_relation_size(relid)) FROM pg_partition_tree(%s::regclass)),"
                                   " pg_relation_size(%s::regclass))::bigint AS b",
                                   (f"silver.{name}", f"silver.{name}")).fetchone()["b"]
            # VACUUM updates the visibility map, without which an index-only scan
            # still has to visit the table; ANALYZE refreshes planner statistics.
            pg.execute(f"VACUUM ANALYZE {T}")
            print(f"{step:<14} indexes: {', '.join(idx_names) or '(none)'}  "
                  f"size {size / 2**20:.1f} MB  built in {build_s:.1f} s")

            for q, (sql, _, params) in QUERIES.items():
                times = []
                for i, x in enumerate(inputs[q]):
                    t0 = time.perf_counter()
                    pg.execute(sql, params(x)).fetchall()
                    if i >= args.warmup:
                        times.append((time.perf_counter() - t0) * 1000)
                plan = plan_summary(pg, sql, params(inputs[q][0]))
                rows.append({"step": step, "query": q, "indexes": ", ".join(idx_names) or "(none)",
                             "size_mb": size / 2**20, "build_s": build_s,
                             "median": pct(times, 0.5), "p95": pct(times, 0.95), "plan": plan})
                print(f"    {q:<13} median {pct(times, 0.5):9.3f} ms  p95 {pct(times, 0.95):9.3f} ms  | {plan}")

        drop_all(pg)
        pg.execute("CALL silver.create_resale_indexes()")
        pg.execute(f"VACUUM ANALYZE {T}")
        print("Experiment indexes dropped; permanent indexes (migration 017) restored.")

    out = REPO_ROOT / "benchmarks" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{socket.gethostname()}_index_experiment.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    base = {r["query"]: r["median"] for r in rows if r["step"].startswith("0")}
    with out.open("w") as f:
        f.write(f"# Index experiment {datetime.now():%Y-%m-%d %H:%M} ({socket.gethostname()}, "
                f"{args.iterations} iterations, seed {args.seed})\n\n")
        f.write("| Step | Query | Index size MB | Build s | Median ms | p95 ms | vs baseline | How resale_transaction was read |\n")
        f.write("|---|---|---|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['step']} | {r['query']} | {r['size_mb']:.1f} | {r['build_s']:.1f} | "
                    f"{r['median']:.3f} | {r['p95']:.3f} | {base[r['query']] / r['median']:.0f}x | {r['plan']} |\n")
    print(f"Saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
