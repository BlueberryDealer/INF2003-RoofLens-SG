"""SQL vs NoSQL benchmark: the same questions, asked of PostgreSQL and MongoDB.

Usage (repo root, both databases running and synced, venv active):
    python benchmarks/run_benchmark.py --check-only        # do both sides agree? (no timing)
    python benchmarks/run_benchmark.py                     # full run, 100 iterations each
    python benchmarks/run_benchmark.py --iterations 300 --only block_detail,budget_search

Method (see benchmarks/README.md):
  * Inputs are sampled once (fixed seed) and the SAME inputs go to every variant.
  * Before timing, each workload checks that all variants return the same answer.
    A fast query that answers a different question is not a valid comparison.
  * Each variant gets warm-up runs first; timed runs then alternate the order of
    variants every iteration, so slow drift (caches, CPU boost) can't favour one.
  * Timing is end-to-end from Python: send the query AND read every result row,
    over one reused connection per database. Connection set-up is excluded.
  * Reports median and p95 (the slow tail), not just the mean.
Results: benchmarks/results/<timestamp>_<host>_raw.csv and _summary.md
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import platform
import random
import socket
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from psycopg.rows import dict_row

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect      # noqa: E402
from sync_mongo import mongo_db             # noqa: E402

RESULTS = REPO_ROOT / "benchmarks" / "results"
RADIUS_M = 800


def r2(x):
    return None if x is None else round(float(x), 2)


# ======================================================================== workloads
# Each workload: sample(pg, rng, n) -> inputs; variants: {name: fn(handle, input) -> normalised result}

# ---------------------------------------------------------------- 1. block_detail
# "Everything about one building": address, lease, recent prices per flat type,
# nearest amenities.

SQL_BLOCK_SILVER = """
    -- Computed LIVE from the normalised silver tables (the snowflake end).
    WITH anchor AS (SELECT max(sale_month) AS m FROM silver.resale_transaction)
    SELECT tw.town_name AS town, st.street_name, b.block_no, b.lease_commence_year,
           (SELECT json_agg(json_build_object('flat_type', ft.name, 'txn_count', x.n,
                                              'median_price', x.med) ORDER BY ft.name)
            FROM (SELECT t.flat_type_id, count(*) AS n,
                         percentile_cont(0.5) WITHIN GROUP (ORDER BY t.resale_price) AS med
                  FROM silver.resale_transaction t, anchor
                  WHERE t.block_id = b.block_id AND t.sale_month > anchor.m - INTERVAL '24 months'
                  GROUP BY t.flat_type_id) x
            JOIN silver.flat_type ft USING (flat_type_id)) AS prices,
           (SELECT json_object_agg(n.amenity_type, n.distance_m)
            FROM gold.block_amenity_nearest n WHERE n.block_id = b.block_id) AS nearest
    FROM silver.block b
    JOIN silver.street st USING (street_id)
    JOIN silver.town tw USING (town_id)
    WHERE b.block_id = %s
"""

SQL_BLOCK_GOLD = """
    -- Reads PRECOMPUTED gold materialized views (denormalised, in SQL).
    SELECT tw.town_name AS town, st.street_name, b.block_no, b.lease_commence_year,
           (SELECT json_agg(json_build_object('flat_type', ft.name, 'txn_count', bs.txn_count,
                                              'median_price', bs.median_price) ORDER BY ft.name)
            FROM gold.block_recent_stats bs JOIN silver.flat_type ft USING (flat_type_id)
            WHERE bs.block_id = b.block_id) AS prices,
           (SELECT json_object_agg(n.amenity_type, n.distance_m)
            FROM gold.block_amenity_nearest n WHERE n.block_id = b.block_id) AS nearest
    FROM silver.block b
    JOIN silver.street st USING (street_id)
    JOIN silver.town tw USING (town_id)
    WHERE b.block_id = %s
"""


def norm_block_pg(row):
    return (row["town"], row["street_name"], row["block_no"], row["lease_commence_year"],
            tuple((p["flat_type"], p["txn_count"], r2(p["median_price"])) for p in (row["prices"] or [])),
            tuple(sorted((row["nearest"] or {}).items())))


def block_pg(sql):
    def run(pg, block_id):
        return norm_block_pg(pg.execute(sql, (block_id,)).fetchone())
    return run


def block_mongo(mdb, block_id):
    d = mdb.block_profiles.find_one({"_id": block_id})
    a = d["address"]
    prices = sorted(d.get("price_summary", []), key=lambda p: p["flat_type"])
    return (a["town"], a["street_name"], a["block_no"], d["lease_commence_year"],
            tuple((p["flat_type"], p["txn_count"], r2(p["median_price"])) for p in prices),
            tuple(sorted(d.get("amenities", {}).get("nearest_m", {}).items())))


def sample_blocks(pg, rng, n):
    # Buildings with at least one recent sale, so the price part is non-trivial.
    ids = [r["block_id"] for r in pg.execute(
        "SELECT DISTINCT block_id FROM gold.block_recent_stats ORDER BY block_id").fetchall()]
    return [rng.choice(ids) for _ in range(n)]


# ---------------------------------------------------------------- 2. mrt_800m
# "MRT exits within 800 m of this building", nearest first.
# Both sides use a SPHERE model (PostGIS use_spheroid=false) so the geometry
# matches MongoDB's spherical $geoNear as closely as possible.

SQL_MRT = """
    SELECT a.source_key, ST_Distance(a.geog, p.g, false) AS d
    FROM silver.amenity a
    JOIN silver.mrt_exit m USING (amenity_id),
         (SELECT ST_SetSRID(ST_MakePoint(%(lng)s, %(lat)s), 4326)::geography AS g) p
    WHERE m.rail_type = 'MRT' AND ST_DWithin(a.geog, p.g, %(r)s, false)
    ORDER BY d
"""


def mrt_pg(pg, loc):
    return [(r["source_key"], r["d"]) for r in pg.execute(SQL_MRT, {**loc, "r": RADIUS_M})]


def mrt_mongo(mdb, loc):
    return [(d["_id"], d["d"]) for d in mdb.amenities.aggregate([
        {"$geoNear": {"near": {"type": "Point", "coordinates": [loc["lng"], loc["lat"]]},
                      "distanceField": "d", "maxDistance": RADIUS_M, "spherical": True,
                      "query": {"type": "mrt", "rail_type": "MRT"}}},
        {"$project": {"_id": 1, "d": 1}},
    ])]


def sample_locations(pg, rng, n):
    rows = pg.execute("""SELECT ST_X(location::geometry) AS lng, ST_Y(location::geometry) AS lat
                         FROM silver.address_location WHERE location IS NOT NULL
                         ORDER BY street_id, block_no""").fetchall()
    return [dict(rng.choice(rows)) for _ in range(n)]


def mrt_agree(a, b):
    """Same exits, allowing only exits within 1% of the 800 m edge to differ
    (the two systems' earth models differ by a fraction of a percent)."""
    da, db = dict(a), dict(b)
    for k in set(da) ^ set(db):
        d = da.get(k, db.get(k))
        if abs(d - RADIUS_M) > RADIUS_M * 0.01:
            return False
    return all(abs(da[k] - db[k]) <= max(1.0, da[k] * 0.005) for k in set(da) & set(db))


# ---------------------------------------------------------------- 3. trend_10y
# "Monthly median price for this town and flat type over the last 10 years."

SQL_TREND = """
    -- The date filter is written on the bare column (sale_month >= a date), so the
    -- (block_id, sale_month) index can range-scan it. The first version used
    -- extract(year FROM t.sale_month) >= ..., which no index on sale_month can
    -- serve (non-sargable), so every year of history was read and then discarded;
    -- found by the scale experiment. Same answers, same filter as SQL_TREND_GOLD.
    SELECT extract(year FROM t.sale_month)::int AS year, extract(month FROM t.sale_month)::int AS month,
           count(*) AS txn_count, percentile_cont(0.5) WITHIN GROUP (ORDER BY t.resale_price) AS median_price
    FROM silver.resale_transaction t
    JOIN silver.block b USING (block_id)
    JOIN silver.street s USING (street_id)
    JOIN silver.town tw USING (town_id)
    JOIN silver.flat_type ft USING (flat_type_id)
    WHERE tw.town_name = %(town)s AND ft.name = %(flat_type)s
      AND t.sale_month >= make_date(%(from_year)s, 1, 1)
    GROUP BY 1, 2 ORDER BY 1, 2
"""


SQL_TREND_GOLD = """
    -- Reads the PRECOMPUTED monthly view (migration 016): the SQL equivalent of
    -- MongoDB's yearly buckets.
    SELECT extract(year FROM m.sale_month)::int AS year, extract(month FROM m.sale_month)::int AS month,
           m.txn_count, m.median_price
    FROM gold.market_monthly m
    JOIN silver.town tw USING (town_id)
    JOIN silver.flat_type ft USING (flat_type_id)
    WHERE tw.town_name = %(town)s AND ft.name = %(flat_type)s
      AND m.sale_month >= make_date(%(from_year)s, 1, 1)
    ORDER BY m.sale_month
"""


def trend_pg(sql):
    def run(pg, q):
        return [(r["year"], r["month"], r["txn_count"], r2(r["median_price"])) for r in pg.execute(sql, q)]
    return run


def trend_mongo(mdb, q):
    out = []
    for d in mdb.market_snapshots.find({"town": q["town"], "flat_type": q["flat_type"],
                                        "year": {"$gte": q["from_year"]}}).sort("year", 1):
        out += [(d["year"], m["month"], m["txn_count"], r2(m["median_price"]))
                for m in sorted(d["months"], key=lambda m: m["month"])]
    return out


def sample_town_types(pg, rng, n):
    anchor_year = pg.execute("SELECT extract(year FROM max(sale_month))::int AS y "
                             "FROM silver.resale_transaction").fetchone()["y"]
    combos = pg.execute("""SELECT tw.town_name AS town, ft.name AS flat_type, ts.txn_count
                           FROM gold.town_recent_stats ts
                           JOIN silver.town tw USING (town_id) JOIN silver.flat_type ft USING (flat_type_id)
                           ORDER BY 1, 2""").fetchall()
    busy = [{"town": c["town"], "flat_type": c["flat_type"]} for c in combos if c["txn_count"] >= 50]
    if not busy:   # tiny test databases only; real data has plenty of busy combinations
        print("  (trend_10y: no town/flat type with 50+ recent sales; sampling from all)")
        busy = [{"town": c["town"], "flat_type": c["flat_type"]} for c in combos]
    combos = busy
    return [{**rng.choice(combos), "from_year": anchor_year - 9} for _ in range(n)]


# ---------------------------------------------------------------- 4. budget_search
# "Buildings in this town whose recent 4-room median is within my budget."

SQL_BUDGET = """
    SELECT bs.block_id
    FROM gold.block_recent_stats bs
    JOIN silver.flat_type ft USING (flat_type_id)
    JOIN silver.block b USING (block_id)
    JOIN silver.street s USING (street_id)
    JOIN silver.town tw USING (town_id)
    WHERE tw.town_name = %(town)s AND ft.name = '4 ROOM' AND bs.median_price <= %(budget)s
    ORDER BY bs.block_id
"""


def budget_pg(pg, q):
    return [r["block_id"] for r in pg.execute(SQL_BUDGET, q)]


def budget_mongo(mdb, q):
    return sorted(d["_id"] for d in mdb.block_profiles.find(
        {"address.town": q["town"],
         "price_summary": {"$elemMatch": {"flat_type": "4 ROOM", "median_price": {"$lte": q["budget"]}}}},
        {"_id": 1}))


def sample_budgets(pg, rng, n):
    towns = [r["town_name"] for r in pg.execute(
        "SELECT DISTINCT tw.town_name FROM gold.town_recent_stats ts JOIN silver.town tw USING (town_id) "
        "JOIN silver.flat_type ft USING (flat_type_id) WHERE ft.name = '4 ROOM' ORDER BY 1").fetchall()]
    return [{"town": rng.choice(towns), "budget": rng.choice([450_000, 550_000, 650_000, 750_000])}
            for _ in range(n)]


WORKLOADS = {
    "block_detail": (sample_blocks, {"pg_silver": ("pg", block_pg(SQL_BLOCK_SILVER)),
                                     "pg_gold": ("pg", block_pg(SQL_BLOCK_GOLD)),
                                     "mongo": ("mongo", block_mongo)}, None),
    "mrt_800m": (sample_locations, {"pg_postgis": ("pg", mrt_pg),
                                    "mongo_geonear": ("mongo", mrt_mongo)}, mrt_agree),
    "trend_10y": (sample_town_types, {"pg_silver": ("pg", trend_pg(SQL_TREND)),
                                      "pg_gold": ("pg", trend_pg(SQL_TREND_GOLD)),
                                      "mongo_buckets": ("mongo", trend_mongo)}, None),
    "budget_search": (sample_budgets, {"pg_gold": ("pg", budget_pg),
                                       "mongo": ("mongo", budget_mongo)}, None),
}


# ======================================================================== runner

def pct(values, p):
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def environment(pg, mdb) -> dict:
    return {
        "host": socket.gethostname(), "platform": platform.platform(), "machine": platform.machine(),
        "processor": platform.processor() or "unknown", "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "postgres": pg.execute("SHOW server_version").fetchone()["server_version"],
        "mongodb": mdb.command("buildInfo").get("version", "unknown"),
        "resale_rows": pg.execute("SELECT count(*) AS n FROM silver.resale_transaction").fetchone()["n"],
    }


def run_workloads(pg, handles, names, iterations, warmup, seed, check_only=False):
    """Correctness check, then timing, for each named workload.
    Returns (summary rows, raw timing rows, whether every workload agreed).
    Also used by scale_experiment.py, which calls it once per data size."""
    rng = random.Random(seed)
    raw, summary, ok_all = [], [], True
    for name in names:
        sample, variants, agree = WORKLOADS[name]
        inputs = sample(pg, rng, iterations + warmup)
        agree = agree or (lambda a, b: a == b)

        # ---- correctness first: every variant must give the same answer
        checks = inputs[:20]
        ref_name = next(iter(variants))
        mismatches = 0
        for x in checks:
            ref = variants[ref_name][1](handles[variants[ref_name][0]], x)
            for v, (db, fn) in list(variants.items())[1:]:
                got = fn(handles[db], x)
                if not agree(ref, got):
                    mismatches += 1
                    if mismatches <= 2:
                        print(f"  MISMATCH {name}: {ref_name} vs {v} for input {x}\n"
                              f"    {ref_name}: {str(ref)[:300]}\n    {v}: {str(got)[:300]}")
        status = "AGREE" if mismatches == 0 else f"{mismatches} MISMATCHES"
        print(f"{name:<14} correctness on {len(checks)} inputs: {status}")
        ok_all &= mismatches == 0
        if check_only or mismatches:
            continue

        # ---- timing
        order = list(variants)
        times = {v: [] for v in order}
        for i, x in enumerate(inputs):
            seq = order if i % 2 == 0 else order[::-1]       # alternate order
            for v in seq:
                db, fn = variants[v]
                t0 = time.perf_counter()
                fn(handles[db], x)
                ms = (time.perf_counter() - t0) * 1000
                if i >= warmup:
                    times[v].append(ms)
                    raw.append({"workload": name, "variant": v, "iteration": i - warmup, "ms": round(ms, 4)})
        for v in order:
            t = times[v]
            summary.append({"workload": name, "variant": v, "n": len(t),
                            "median_ms": pct(t, 0.5), "p95_ms": pct(t, 0.95),
                            "mean_ms": statistics.fmean(t), "min_ms": min(t)})
            print(f"  {v:<15} median {pct(t, 0.5):9.3f} ms   p95 {pct(t, 0.95):9.3f} ms   n={len(t)}")
    return summary, raw, ok_all


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--iterations", type=int, default=100)
    ap.add_argument("--warmup", type=int, default=10)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--check-only", action="store_true", help="only verify the variants agree")
    ap.add_argument("--only", help="comma-separated workload names")
    args = ap.parse_args()
    load_dotenv(REPO_ROOT / ".env")

    names = args.only.split(",") if args.only else list(WORKLOADS)
    handles = {"mongo": mongo_db()}
    with connect() as pg:
        pg.row_factory = dict_row
        pg.autocommit = True            # no transaction wrapper around each timed read
        handles["pg"] = pg
        env = environment(pg, handles["mongo"])
        print("Environment:", ", ".join(f"{k}={v}" for k, v in env.items()))
        summary, raw, ok_all = run_workloads(pg, handles, names, args.iterations, args.warmup,
                                             args.seed, args.check_only)

    if args.check_only:
        sys.exit(0 if ok_all else 1)
    if not summary:
        sys.exit("No workload was timed (see mismatches above).")

    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = RESULTS / f"{datetime.now():%Y%m%d-%H%M%S}_{env['host']}"
    with open(f"{stem}_raw.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["workload", "variant", "iteration", "ms"])
        w.writeheader()
        w.writerows(raw)
    with open(f"{stem}_summary.md", "w") as f:
        f.write(f"# Benchmark {datetime.now():%Y-%m-%d %H:%M}\n\n")
        f.write("| Setting | Value |\n|---|---|\n")
        for k, v in {**env, "iterations": args.iterations, "warmup": args.warmup, "seed": args.seed}.items():
            f.write(f"| {k} | {v} |\n")
        f.write("\n| Workload | Variant | n | Median ms | p95 ms | Mean ms | Min ms |\n|---|---|---|---|---|---|---|\n")
        for s in summary:
            f.write(f"| {s['workload']} | {s['variant']} | {s['n']} | {s['median_ms']:.3f} | "
                    f"{s['p95_ms']:.3f} | {s['mean_ms']:.3f} | {s['min_ms']:.3f} |\n")
    print(f"Saved {stem.name}_raw.csv and _summary.md in benchmarks/results/")


if __name__ == "__main__":
    main()
