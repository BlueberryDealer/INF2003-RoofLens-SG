"""Write cost of the experiment indexes: how much slower does a full reload get?

Usage (repo root, Postgres running with data loaded, venv active):
    python benchmarks/write_cost.py             # 3 rounds (~9 full reloads, several minutes)
    python benchmarks/write_cost.py --rounds 5

index_experiment.py measured what the indexes buy for READS. Every index also
has to be updated on every INSERT, so this script measures what they cost for
WRITES, using the real load path (rebuilds all ~1M rows of
silver.resale_transaction).

Since migration 017, silver.load_resale() IS strategy C (drop, load via
silver.load_resale_core(), rebuild). A and B call load_resale_core() directly.

Three strategies, each timed end to end:
    A  no_indexes   load with no secondary indexes (today's state)
    B  maintained   indexes exist during the load, updated row by row
    C  rebuild      drop the indexes, load, then CREATE INDEX once at the end
                    (the classic bulk-load pattern: one sorted build is cheaper
                     than ~1M individual insertions)

The indexes are the permanent ones from migration 017 (step 3 of index_experiment.py):
    (sale_month)  and  (block_id, sale_month) INCLUDE (flat_type_id, resale_price)

The data after every load is identical (same bronze rows, stable dimension keys),
so the gold views and MongoDB stay valid. The indexes are always in place at the end.
"""

from __future__ import annotations

import argparse
import socket
import sys
import time
from datetime import datetime
from pathlib import Path
from statistics import median

from dotenv import load_dotenv
from psycopg.rows import dict_row

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "benchmarks"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect                              # noqa: E402
from index_experiment import T                                      # noqa: E402

INDEX_NAMES = ["idx_resale_sale_month", "idx_resale_block_month_cov"]   # migration 017
STRATEGIES = ["A no_indexes", "B maintained", "C rebuild"]


def create(pg) -> float:
    t0 = time.perf_counter()
    pg.execute("CALL silver.create_resale_indexes()")
    return time.perf_counter() - t0


def index_mb(pg) -> float:
    b = 0
    for name in INDEX_NAMES:
        # summed over the yearly index partitions since migration 024
        r = pg.execute("SELECT coalesce((SELECT sum(pg_relation_size(relid)) FROM pg_partition_tree(to_regclass(%s))),"
                       " pg_relation_size(to_regclass(%s)))::bigint AS b", (f"silver.{name}", f"silver.{name}")).fetchone()
        b += r["b"] or 0
    return b / 2**20


def run(pg, strategy) -> dict:
    """Returns load seconds, index-build seconds and index size for one reload."""
    pg.execute("CALL silver.drop_resale_indexes()")
    if strategy.startswith("B"):
        create(pg)
    pg.execute("CHECKPOINT")             # start every load from the same clean state
    t0 = time.perf_counter()
    pg.execute("CALL silver.load_resale_core()")
    load_s = time.perf_counter() - t0
    build_s = create(pg) if strategy.startswith("C") else 0.0
    n = pg.execute(f"SELECT count(*) AS n FROM {T}").fetchone()["n"]
    return {"load_s": load_s, "build_s": build_s, "total_s": load_s + build_s,
            "index_mb": index_mb(pg), "rows": n}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rounds", type=int, default=3)
    args = ap.parse_args()
    load_dotenv(REPO_ROOT / ".env")

    results = {s: [] for s in STRATEGIES}
    with connect() as pg:
        pg.row_factory = dict_row
        pg.autocommit = True
        for rnd in range(args.rounds):
            # Rotate the order each round so drift (caches, disk, CPU clock)
            # doesn't systematically favour one strategy.
            order = STRATEGIES[rnd % 3:] + STRATEGIES[:rnd % 3]
            for s in order:
                r = run(pg, s)
                results[s].append(r)
                print(f"round {rnd + 1}  {s:<13} load {r['load_s']:6.1f} s  "
                      f"+ index build {r['build_s']:4.1f} s  = {r['total_s']:6.1f} s  "
                      f"index {r['index_mb']:5.1f} MB  rows {r['rows']:,}")
        create(pg)                       # leave the database in its normal state
        pg.execute(f"VACUUM ANALYZE {T}")
        print("Permanent indexes (migration 017) in place.")

    base = median(r["total_s"] for r in results["A no_indexes"])
    lines = [f"# Write cost of indexes {datetime.now():%Y-%m-%d %H:%M} "
             f"({socket.gethostname()}, {args.rounds} rounds, full reload of silver.resale_transaction)\n",
             "Indexes: `(sale_month)` + `(block_id, sale_month) INCLUDE (flat_type_id, resale_price)`\n",
             "| Strategy | Median load s | Median index build s | Median total s | vs no indexes | Index MB after |",
             "|---|---|---|---|---|---|"]
    print()
    for s in STRATEGIES:
        rs = results[s]
        tot = median(r["total_s"] for r in rs)
        row = (f"| {s} | {median(r['load_s'] for r in rs):.1f} | {median(r['build_s'] for r in rs):.1f} | "
               f"{tot:.1f} | {(tot / base - 1) * 100:+.0f}% | {median(r['index_mb'] for r in rs):.1f} |")
        lines.append(row)
        print(row)
    out = REPO_ROOT / "benchmarks" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{socket.gethostname()}_write_cost.md"
    out.write_text("\n".join(lines) + "\n")
    print(f"Saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
