"""Bulk loading: how to insert a year of data, and what users feel while it happens.

Usage (repo root, Postgres running, migration 027 applied, venv active, app idle):
    python benchmarks/bulk_load.py
    python benchmarks/bulk_load.py --skip-full      # leave out the (slow) full reload

Part 1. Five ways to insert one year of sales (~27,000 rows) into a plain table
        (bench_load.ins, dropped afterwards):
          row by row, autocommit      every INSERT its own transaction: a WAL flush per row
          row by row, one transaction one flush at the end, but one round trip per row
          executemany                 psycopg 3 sends them pipelined (no wait per row)
          multi-row VALUES, 1,000/stmt one statement per 1,000 rows
          COPY                        Postgres's bulk path: one stream, no per-row statement
        Row-by-row with autocommit is timed on 2,000 rows and scaled up.

Part 2. Adding a year while a user keeps reading (a second connection runs one
        building's recent sales every 20 ms and records how long each took):
          full reload     CALL silver.load_resale(): TRUNCATE + re-insert every sale
          yearly load     CALL silver.load_resale_year(<latest full year>) (migration 027)
        "blocked" = the longest a single reader query waited.

Part 3. Refreshing gold while a user reads the market explorer (gold.market_cube):
          REFRESH MATERIALIZED VIEW              blocks readers of each view while it runs
          REFRESH MATERIALIZED VIEW CONCURRENTLY never blocks readers; slower

The data ends as it started (Part 2 rebuilds the same rows from bronze; it ends
with VACUUM ANALYZE and gold.refresh). Sale ids change, so run
scripts/etl/sync_mongo.py afterwards if you use the app.

Results: benchmarks/results/<time>_<host>_bulk_load.md
"""

from __future__ import annotations

import argparse
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from statistics import median

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect                              # noqa: E402

COLS = ("block_id", "flat_type_id", "flat_model_id", "sale_month", "storey_low", "storey_high",
        "floor_area_sqm", "resale_price")
INSERT = f"INSERT INTO bench_load.ins ({', '.join(COLS)}) VALUES ({', '.join(['%s'] * len(COLS))})"


class Reader(threading.Thread):
    """Runs one query again and again on its own connection, recording each latency."""

    def __init__(self, query: str, params: dict):
        super().__init__(daemon=True)
        self.query, self.params = query, params
        self.lat: list[float] = []
        self.stop = threading.Event()
        self.conn = connect()
        self.conn.autocommit = True

    def run(self) -> None:
        while not self.stop.is_set():
            t0 = time.perf_counter()
            self.conn.execute(self.query, self.params).fetchall()
            self.lat.append((time.perf_counter() - t0) * 1000)
            time.sleep(0.02)

    def finish(self) -> dict:
        self.stop.set()
        self.join()
        self.conn.close()
        lat = sorted(self.lat)
        return {"queries": len(lat), "median_ms": median(lat) if lat else 0, "max_ms": lat[-1] if lat else 0,
                "slow": sum(x > 100 for x in lat)}


def during(conn, label: str, sql: str, reader_q: str, params: dict) -> dict:
    r = Reader(reader_q, params)
    r.start()
    time.sleep(1.0)                                       # a baseline before the operation
    t0 = time.perf_counter()
    cur = conn.execute(sql)
    out = cur.fetchall() if cur.description else None
    took = time.perf_counter() - t0
    time.sleep(1.0)
    res = r.finish()
    res.update(label=label, seconds=took, out=out)
    print(f"  {label}: {took:.1f} s; reader: {res['queries']} queries, median {res['median_ms']:.1f} ms, "
          f"longest {res['max_ms']:,.0f} ms, {res['slow']} over 100 ms")
    return res


def insert_methods(conn, rows: list[tuple]) -> list[tuple[str, int, float]]:
    conn.execute("CREATE SCHEMA IF NOT EXISTS bench_load")
    conn.execute("DROP TABLE IF EXISTS bench_load.ins")
    conn.execute("""CREATE TABLE bench_load.ins (id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        block_id INTEGER, flat_type_id SMALLINT, flat_model_id SMALLINT, sale_month DATE, storey_low SMALLINT,
        storey_high SMALLINT, floor_area_sqm NUMERIC(6,1), resale_price NUMERIC(12,2))""")
    res = []

    def timed(label, n, fn):
        conn.execute("TRUNCATE bench_load.ins")
        conn.execute("CHECKPOINT")                        # same starting point for each method
        t0 = time.perf_counter()
        fn()
        s = time.perf_counter() - t0
        got = conn.execute("SELECT count(*) FROM bench_load.ins").fetchone()[0]
        assert got == n, (label, got, n)
        res.append((label, n, s))
        print(f"  {label:34} {n:>7,} rows {s:8.2f} s  {n / s:>10,.0f} rows/s")

    slow = rows[:2000]
    timed("row by row, autocommit", len(slow), lambda: [conn.execute(INSERT, r) for r in slow])

    def one_tx():
        with conn.transaction():
            for r in rows:
                conn.execute(INSERT, r)
    timed("row by row, one transaction", len(rows), one_tx)

    def many():
        with conn.transaction(), conn.cursor() as cur:
            cur.executemany(INSERT, rows)
    timed("executemany (pipelined)", len(rows), many)

    def multi():
        with conn.transaction():
            for i in range(0, len(rows), 1000):
                chunk = rows[i:i + 1000]
                values = ", ".join(["(" + ", ".join(["%s"] * len(COLS)) + ")"] * len(chunk))
                conn.execute(f"INSERT INTO bench_load.ins ({', '.join(COLS)}) VALUES {values}",
                             [v for r in chunk for v in r])
    timed("multi-row VALUES, 1,000 per statement", len(rows), multi)

    def copy():
        with conn.transaction(), conn.cursor() as cur, \
                cur.copy(f"COPY bench_load.ins ({', '.join(COLS)}) FROM STDIN") as cp:
            for r in rows:
                cp.write_row(r)
    timed("COPY", len(rows), copy)
    conn.execute("DROP SCHEMA bench_load CASCADE")
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-full", action="store_true", help="skip the full reload in part 2")
    a = ap.parse_args()
    host = socket.gethostname()

    with connect() as conn:
        conn.autocommit = True
        version = conn.execute("SHOW server_version").fetchone()[0]
        # The latest COMPLETE year in bronze (as delivered), so both loads in part 2 have it.
        year = conn.execute("""SELECT max(y) FROM (SELECT left(month, 4)::int AS y FROM bronze.resale_raw
                               WHERE month ~ '^\\d{4}-\\d{2}$' GROUP BY 1 HAVING count(DISTINCT month) = 12) x""").fetchone()[0]
        total = conn.execute("SELECT count(*) FROM silver.resale_transaction").fetchone()[0]
        rows = conn.execute(f"SELECT {', '.join(COLS)} FROM silver.resale_transaction "
                            "WHERE sale_month >= make_date(%s, 1, 1) AND sale_month < make_date(%s + 1, 1, 1)",
                            (year, year)).fetchall()
        block = conn.execute("""SELECT block_id FROM silver.resale_transaction WHERE sale_month >= make_date(%s, 1, 1)
                                GROUP BY 1 ORDER BY count(*) DESC LIMIT 1""", (year,)).fetchone()[0]
        print(f"Bulk load benchmark ({host}, PostgreSQL {version}): {total:,} sales; year {year}: {len(rows):,} rows\n")

        print("Part 1: inserting one year of rows")
        methods = insert_methods(conn, [tuple(r) for r in rows])

        print(f"\nPart 2: adding a year while a reader queries building {block} every 20 ms")
        reader_q = """SELECT sale_month, flat_type_id, resale_price FROM silver.resale_transaction
                      WHERE block_id = %(b)s AND sale_month >= make_date(%(y)s - 1, 1, 1)"""
        loads = []
        if not a.skip_full:
            loads.append(during(conn, "full reload: CALL silver.load_resale()", "CALL silver.load_resale()",
                                reader_q, {"b": block, "y": year}))
            conn.execute("VACUUM (ANALYZE) silver.resale_transaction")
        loads.append(during(conn, f"yearly load: CALL silver.load_resale_year({year})",
                            f"CALL silver.load_resale_year({year})", reader_q, {"b": block, "y": year}))
        conn.execute(f"VACUUM (ANALYZE) silver.resale_transaction_y{year}")

        print("\nPart 3: refreshing gold while a reader uses the market explorer")
        cube_q = """SELECT region, sales, median_price FROM gold.market_cube
                    WHERE NOT all_regions AND all_towns AND all_types AND all_years AND %(x)s"""
        refresh = [during(conn, "gold.refresh() (blocking)", "CALL gold.refresh(false)", cube_q, {"x": True}),
                   during(conn, "gold.refresh(true) (concurrently)", "CALL gold.refresh(true)", cube_q, {"x": True})]

    lines = [f"# Bulk load benchmark ({host}, PostgreSQL {version})\n",
             f"{total:,} sales in total; the year used is {year} ({len(rows):,} rows).\n",
             "## 1. Inserting one year of rows\n", "| method | rows | seconds | rows/s | time for the year |",
             "|---|---|---|---|---|"]
    for label, n, s in methods:
        lines.append(f"| {label} | {n:,} | {s:.2f} | {n / s:,.0f} | {s * len(rows) / n:.1f} s"
                     + (" (scaled)" if n != len(rows) else "") + " |")
    copy_s = methods[-1][2]
    lines += ["", f"COPY is {methods[0][2] * len(rows) / methods[0][1] / copy_s:,.0f}x faster than autocommitted "
                  f"row-by-row INSERTs and {methods[1][2] / copy_s:.1f}x faster than row-by-row in one transaction.\n",
              f"## 2. Adding a year while a user reads (one building's sales, every 20 ms)\n",
              "| operation | seconds | reader queries | median ms | longest wait ms | queries over 100 ms |",
              "|---|---|---|---|---|---|"]
    for r in loads + refresh:
        if r in refresh and r is refresh[0]:
            lines += ["", "## 3. Refreshing gold while a user reads the market explorer\n",
                      "| operation | seconds | reader queries | median ms | longest wait ms | queries over 100 ms |",
                      "|---|---|---|---|---|---|"]
        lines.append(f"| {r['label']} | {r['seconds']:.1f} | {r['queries']} | {r['median_ms']:.1f} | "
                     f"{r['max_ms']:,.0f} | {r['slow']} |")
    report = "\n".join(lines) + "\n"
    out = REPO_ROOT / "benchmarks" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{host}_bulk_load.md"
    out.write_text(report)
    print("\n" + report + f"saved {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
