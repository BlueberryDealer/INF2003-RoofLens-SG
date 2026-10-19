"""OLAP: answering drill-down questions from a precomputed cube vs computing them live.

Usage (repo root, Postgres running, migration 026 applied, venv active):
    python benchmarks/olap_experiment.py            # 30 runs per question
    python benchmarks/olap_experiment.py --n 50

The market explorer asks questions like "median price by town in the East, 4-room,
2024". Migration 026 precomputes every such combination in gold.market_cube with
GROUP BY ROLLUP (region, town), CUBE (flat_type), ROLLUP (year). This script asks
the same questions both ways, through the API's own code paths
(app.api.insights.market, source=cube vs source=live), and reports:

  * that both give IDENTICAL answers (every row and measure compared)
  * how long each takes (median of n)
  * what the cube costs: build (refresh) time, rows, size

A typical session in the explorer: start at all of Singapore by region, drill into
a region, a town, a flat type, then slice by a year.

Results: benchmarks/results/<time>_<host>_olap.md
"""

from __future__ import annotations

import argparse
import socket
import sys
import time
from datetime import datetime
from pathlib import Path
from statistics import median

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect                              # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=30)
    args = ap.parse_args()

    from app.api import insights           # noqa: E402  (needs .env: uses the API's pool and role)
    from app.db import postgres
    postgres.pool.open(wait=True, timeout=10)

    admin = connect()
    admin.autocommit = True
    t0 = time.perf_counter()
    admin.execute("REFRESH MATERIALIZED VIEW gold.market_cube")
    build_s = time.perf_counter() - t0
    cube_rows, cube_mb, version = admin.execute(
        "SELECT (SELECT count(*) FROM gold.market_cube), pg_total_relation_size('gold.market_cube') / 1e6, "
        "current_setting('server_version')").fetchone()

    def ask(source: str, **q) -> dict:
        # Called as a plain function, so every parameter is passed (FastAPI fills
        # the defaults only for real requests).
        return insights.market(**{"by": None, "region": None, "town": None, "flat_type": None, "year": None,
                                  **q, "source": source})

    # A realistic drill path, built from the data: biggest region, its biggest town, ...
    top = lambda **kw: ask("cube", **kw)["rows"]                                          # noqa: E731
    region = max(top(by="region"), key=lambda r: r["sales"])["key"]
    town = max(top(by="town", region=region), key=lambda r: r["sales"])["key"]
    ftype = max(top(by="flat_type", town=town), key=lambda r: r["sales"])["key"]
    year = max(r["key"] for r in top(by="year"))
    questions = [
        ("all of Singapore, by region", dict(by="region")),
        (f"{region.title()}, by town", dict(by="town", region=region)),
        (f"{town.title()}, by flat type", dict(by="flat_type", town=town)),
        (f"{town.title()} {ftype.lower()}, by year", dict(by="year", town=town, flat_type=ftype)),
        (f"{year}, by town (slice)", dict(by="town", year=year)),
        (f"{ftype.lower()} in {year}, by region (dice)", dict(by="region", flat_type=ftype, year=year)),
    ]

    rows = []
    for name, q in questions:
        print(f"  {name} ...")
        res, times = {}, {}
        for source in ("cube", "live"):
            res[source] = ask(source, **q)
            ts = []
            for _ in range(args.n):
                t = time.perf_counter()
                ask(source, **q)
                ts.append((time.perf_counter() - t) * 1000)
            times[source] = median(ts)
        same = res["cube"]["total"] == res["live"]["total"] and res["cube"]["rows"] == res["live"]["rows"]
        rows.append((name, len(res["cube"]["rows"]), times["cube"], times["live"], same))
    postgres.pool.close()

    lines = [
        f"# OLAP experiment ({socket.gethostname()}, PostgreSQL {version})\n",
        f"gold.market_cube: {cube_rows:,} cells, {cube_mb:.1f} MB, built in {build_s:.1f} s "
        f"(REFRESH: one pass of GROUP BY ROLLUP(region, town), CUBE(flat_type), ROLLUP(year) over all sales). "
        f"Median of {args.n} calls through the API code, round trip included.\n",
        "| question | rows | cube (ms) | live (ms) | cube faster by | identical answers? |",
        "|---|---|---|---|---|---|",
    ]
    for name, n_rows, c, l, same in rows:
        lines.append(f"| {name} | {n_rows} | {c:.2f} | {l:.1f} | {l / c:.0f}x | {'yes' if same else '**NO**'} |")
    session_cube = sum(r[2] for r in rows)
    session_live = sum(r[3] for r in rows)
    lines += ["", f"A whole drill-down session (all six questions): cube {session_cube:.1f} ms, live {session_live:.0f} ms. "
              f"The cube's build cost ({build_s:.1f} s) is paid once per data load (gold.refresh()), "
              f"so it is repaid after about {build_s * 1000 / max(session_live - session_cube, 0.001):.0f} sessions."]
    report = "\n".join(lines) + "\n"
    print("\n" + report)
    out = REPO_ROOT / "benchmarks" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{socket.gethostname()}_olap.md"
    out.write_text(report)
    print(f"saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
