"""Diagnostic: is the live building query slower because of a cached (generic) plan?

Usage (repo root, full data loaded, venv active):
    python benchmarks/plan_cache_check.py
    python benchmarks/plan_cache_check.py --iterations 300

The puzzle (scale experiment, Mac and Windows alike): the indexed pg_silver
block_detail query takes ~0.35 ms at 100k rows but ~0.6 ms from 250k rows up,
while EXPLAIN ANALYZE shows the same plan, 20 pages, ~0.1 ms execution and
~0.25 ms planning at every size. So the extra time is something EXPLAIN with a
literal value doesn't show.

Hypothesis: prepared statements.
  * psycopg 3 prepares a query on the server once the same connection has run it
    5 times (prepare_threshold = 5). The benchmark runs each query 100+ times.
  * For a prepared statement Postgres plans the first 5 executions for their
    actual parameter value (CUSTOM plans), then may switch to one GENERIC plan
    that ignores the value and is reused without re-planning
    (plan_cache_mode = auto).
  * EXPLAIN with a literal value always shows a custom plan, so a different
    generic plan would be invisible to the scale experiment.

Test: time the same query, same inputs, in four modes, each on a fresh connection:
    not_prepared     psycopg never prepares; custom plan, planned every time
    default          psycopg/Postgres defaults (what every benchmark used)
    prepared_custom  prepared, plan_cache_mode = force_custom_plan
    prepared_generic prepared, plan_cache_mode = force_generic_plan
and print the custom and generic plans side by side.
Reading it: if 'default' behaves like one of the forced modes, that mode is what
the benchmarks have really been measuring. If the generic and custom plans
differ, or the modes differ a lot, plan caching explains the puzzle; if all four
are alike, the hypothesis is rejected and the cause is elsewhere.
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
from load_bronze_resale import connect                                  # noqa: E402
from run_benchmark import RESULTS, SQL_BLOCK_SILVER, pct, sample_blocks  # noqa: E402

MODES = {                # name: (psycopg prepare_threshold, plan_cache_mode)
    "not_prepared":     (None, "auto"),
    "default":          (5, "auto"),
    "prepared_custom":  (0, "force_custom_plan"),
    "prepared_generic": (0, "force_generic_plan"),
}


def scans(plan: dict) -> str:
    """Every scan node in the plan, e.g. 'Index Only Scan idx_resale_block_month_cov'."""
    out = []

    def walk(n):
        if "Scan" in n["Node Type"]:
            target = n.get("Index Name") or n.get("Relation Name") or n.get("CTE Name") or ""
            out.append(f"{n['Node Type']} {target}".strip())
        for c in n.get("Plans", []):
            walk(c)
    walk(plan)
    return "; ".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--iterations", type=int, default=200)
    ap.add_argument("--warmup", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    load_dotenv(REPO_ROOT / ".env")

    with connect() as pg:
        pg.row_factory = dict_row
        inputs = sample_blocks(pg, random.Random(args.seed), args.iterations + args.warmup)
        rows = pg.execute("SELECT count(*) AS n FROM silver.resale_transaction").fetchone()["n"]

    results = {}
    for mode, (threshold, cache_mode) in MODES.items():
        with connect() as pg:                       # fresh connection: no plans cached yet
            pg.row_factory = dict_row
            pg.autocommit = True
            pg.prepare_threshold = threshold
            pg.execute(f"SET plan_cache_mode = {cache_mode}")
            times = []
            for i, b in enumerate(inputs):
                t0 = time.perf_counter()
                pg.execute(SQL_BLOCK_SILVER, (b,)).fetchone()
                if i >= args.warmup:
                    times.append((time.perf_counter() - t0) * 1000)
            results[mode] = (pct(times, 0.5), pct(times, 0.95))
            print(f"  {mode:<17} median {results[mode][0]:7.3f} ms   p95 {results[mode][1]:7.3f} ms")

    # The two plans, from an explicit server-side prepared statement.
    plans = {}
    with connect() as pg:
        pg.row_factory = dict_row
        pg.autocommit = True
        pg.execute("PREPARE bq(int) AS " + SQL_BLOCK_SILVER.replace("%s", "$1"))
        for cache_mode in ("force_custom_plan", "force_generic_plan"):
            pg.execute(f"SET plan_cache_mode = {cache_mode}")
            root = pg.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE bq({int(inputs[0])})").fetchone()
            root = list(root.values())[0][0]
            p = root["Plan"]
            plans[cache_mode] = {"scans": scans(p), "cost": p["Total Cost"],
                                 "pages": p.get("Shared Hit Blocks", 0) + p.get("Shared Read Blocks", 0),
                                 "plan_ms": root.get("Planning Time", 0), "exec_ms": root["Execution Time"]}
            print(f"  plan {cache_mode:<19} cost {p['Total Cost']:9.1f}  pages {plans[cache_mode]['pages']:>6,}  "
                  f"planning {plans[cache_mode]['plan_ms']:.2f} ms  exec {plans[cache_mode]['exec_ms']:.2f} ms\n"
                  f"      {plans[cache_mode]['scans']}")

    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}_{socket.gethostname()}_plan_cache.md"
    with out.open("w") as f:
        f.write(f"# Plan cache check {datetime.now():%Y-%m-%d %H:%M} ({socket.gethostname()}, "
                f"{rows:,} rows, block_detail pg_silver, {args.iterations} iterations, seed {args.seed})\n\n")
        f.write("| Mode | psycopg prepare_threshold | plan_cache_mode | Median ms | p95 ms |\n|---|---|---|---|---|\n")
        for mode, (threshold, cache_mode) in MODES.items():
            f.write(f"| {mode} | {threshold} | {cache_mode} | {results[mode][0]:.3f} | {results[mode][1]:.3f} |\n")
        f.write("\n| Plan | Est. cost | Pages | Planning ms | Exec ms | Scans |\n|---|---|---|---|---|---|\n")
        for k, v in plans.items():
            f.write(f"| {k} | {v['cost']:.1f} | {v['pages']:,} | {v['plan_ms']:.2f} | {v['exec_ms']:.2f} | {v['scans']} |\n")
    print(f"Saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
