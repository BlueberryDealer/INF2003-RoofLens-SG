"""Evidence for the report's design claims, measured on the real data in one run.

Usage (repo root, Postgres running, venv active; connects as the owner from .env):
    python benchmarks/report_evidence.py
    python benchmarks/report_evidence.py --only DF      # just some sections

  A. Normalisation (BCNF): each functional dependency the schema relies on, checked
     against all ~1M raw rows; the candidate keys of every table.
  B. Redundant relationships: for every foreign key A -> C, is there ANOTHER chain
     of foreign keys from A to C? If so, the direct key is either redundant (the
     same fact stored twice) or a different fact (buyer vs seller). Listed for review.
  C. The three showcase queries: EXPLAIN (ANALYZE, BUFFERS) on the full data:
     the ranking (CTEs + window functions + PostGIS), the comparable-sales
     self-join (range join + ordered-set aggregate), the OLAP cube (GROUPING SETS).
  D. B+-trees from the inside (pageinspect): height, pages and fan-out of real
     indexes, and why a lookup costs ~height page reads whatever the table size.
  E. Hash index vs B+-tree on the same 1M keys: build time, size, equality lookup,
     and what a hash index cannot do (ranges, ORDER BY).
  F. Join algorithms: the same join run as hash join, merge join and nested loop,
     for a large and a selective query; which one the planner picks and why.

Creates the pageinspect extension and a scratch schema bench_ev; removes both.
Results: benchmarks/results/<time>_<host>_report_evidence.md (plans included).
"""

from __future__ import annotations

import random
import re
import socket
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect                              # noqa: E402

out: list[str] = []


def say(line: str = "") -> None:
    print(line)
    out.append(line)


def one(conn, q, p=None):
    return conn.execute(q, p).fetchone()[0]


def explain(conn, q: str, p=None) -> tuple[float, str]:
    plan = "\n".join(r[0] for r in conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + q, p).fetchall())
    ms = float(re.search(r"Execution Time: ([\d.]+) ms", plan).group(1))
    return ms, plan


def nodes(plan: str) -> str:
    """The distinct plan operations, in order of first appearance."""
    seen = []
    for m in re.finditer(r"(?:->  |^)([A-Z][A-Za-z ]+?)(?: on | using |  \(| \(|$)", plan, re.M):
        n = m.group(1).strip()
        if n not in seen and not n.startswith(("Planning", "Execution", "Buffers", "Sort Key", "Group Key",
                                                "Filter", "Index Cond", "Hash Cond", "Join Filter", "Rows",
                                                "Merge Cond", "Recheck", "Heap", "Order By", "Presorted",
                                                "Output", "Worker", "Workers", "Window", "Cache", "One-Time")):
            seen.append(n)
    return ", ".join(seen)


# ---------------------------------------------------------------------------- A
def normalisation(conn) -> None:
    say("## A. Functional dependencies, checked on the raw data\n")
    raw = one(conn, "SELECT count(*) FROM bronze.resale_raw")
    checks = [
        ("street -> town (stored once per street)",
         """SELECT count(*) FROM (SELECT upper(trim(street_name)) FROM bronze.resale_raw
            GROUP BY 1 HAVING count(DISTINCT upper(trim(town))) > 1) x""", "streets in two towns"),
        ("(street, block) -/-> lease year: a block number is not a building",
         """SELECT count(*) FROM (SELECT upper(trim(street_name)), upper(trim(block)) FROM bronze.resale_raw
            GROUP BY 1, 2 HAVING count(DISTINCT trim(lease_commence_date)) > 1) x""",
         "addresses with more than one lease start (rebuilt blocks), so the key is (street, block, lease year)"),
        ("flat model -/-> flat type",
         """SELECT count(*) FROM (SELECT upper(trim(flat_model)) FROM bronze.resale_raw
            GROUP BY 1 HAVING count(DISTINCT replace(upper(trim(flat_type)), '-', ' ')) > 1) x""",
         "flat models that occur with several flat types, so neither determines the other"),
        ("flat type -/-> flat model",
         """SELECT count(*) FROM (SELECT replace(upper(trim(flat_type)), '-', ' ') FROM bronze.resale_raw
            GROUP BY 1 HAVING count(DISTINCT upper(trim(flat_model))) > 1) x""",
         "flat types that occur with several models"),
        ("(sale month, lease year) -> remaining lease (derived, not stored)",
         """SELECT count(*) FILTER (WHERE abs(split_part(remaining_lease, ' ', 1)::int
                                         - (99 - (left(month, 4)::int - lease_commence_date::int))) > 1)
            FROM bronze.resale_raw WHERE remaining_lease ~ '^\\d+ years'""",
         "rows (of those that have it) where the published remaining lease differs from 99 - (sale year - lease year) by more than a year"),
        ("town -> region (one region per town)",
         "SELECT count(*) FROM silver.town WHERE region_id IS NULL",
         "towns without exactly one region (region_id is a single NOT-NULL-in-practice column)"),
    ]
    say(f"Raw rows checked: {raw:,}\n")
    say("| dependency | result | meaning |")
    say("|---|---|---|")
    for name, q, meaning in checks:
        say(f"| {name} | {one(conn, q):,} | {meaning} |")
    say("\nCandidate keys of every table (primary key and UNIQUE constraints):\n")
    say("| table | candidate keys |")
    say("|---|---|")
    for t, keys in conn.execute("""
        SELECT c.conrelid::regclass::text, string_agg(regexp_replace(pg_get_constraintdef(c.oid), '^(PRIMARY KEY|UNIQUE) ', ''),
                                                       '; ' ORDER BY c.contype, c.conname)
        FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid JOIN pg_namespace n ON n.oid = r.relnamespace
        WHERE c.contype IN ('p', 'u') AND n.nspname IN ('silver', 'app') AND NOT r.relispartition
        GROUP BY 1 ORDER BY 1"""):
        say(f"| {t} | {keys} |")


# ---------------------------------------------------------------------------- B
def redundancy(conn) -> None:
    say("\n## B. Redundant relationships: other foreign-key paths between the same tables\n")
    edges = conn.execute("""
        SELECT c.conrelid::regclass::text AS a, c.confrelid::regclass::text AS b,
               (SELECT string_agg(attname, ',') FROM pg_attribute WHERE attrelid = c.conrelid AND attnum = ANY (c.conkey)) AS col
        FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid
        WHERE c.contype = 'f' AND NOT r.relispartition
          AND c.connamespace::regnamespace::text IN ('silver', 'app')""").fetchall()
    graph = defaultdict(list)
    for a, b, col in edges:
        graph[a].append((b, col))

    def paths(src, dst, skip, seen):
        for nxt, col in graph[src]:
            if (src, nxt, col) == skip or nxt in seen:
                continue
            if nxt == dst:
                yield [f"{src}.{col}"]
            else:
                for rest in paths(nxt, dst, skip, seen | {nxt}):
                    yield [f"{src}.{col}"] + rest
    found = 0
    say(f"{len(edges)} foreign keys between the silver and app tables.\n")
    say("| direct foreign key | another path to the same table | same fact? |")
    say("|---|---|---|")
    for a, b, col in edges:
        for p in paths(a, b, (a, b, col), {a}):
            found += 1
            same = "no: the buyer, not the listing's seller" if col == "buyer_id" else "check"
            say(f"| {a}.{col} -> {b} | {' -> '.join(p)} -> {b} | {same} |")
    if not found:
        say("| (none) | | |")
    say(f"\n{found} alternative path(s). A path that reaches the same row would be a redundant link "
        "(the same fact twice, free to disagree); one that reaches a different row is a different fact.")


# ---------------------------------------------------------------------------- C
def showcase(conn, plans: dict) -> None:
    say("\n## C. The three showcase queries (EXPLAIN ANALYZE on the full data)\n")
    queries = {
        "1. Explainable ranking: gold.rank_blocks() (CTEs, percent_rank() window functions, PostGIS distances)":
            ("SELECT * FROM gold.rank_blocks('4 ROOM', 600000, 0, NULL, NULL, 1, 1, 1, 1, 1, 1, 1, 3, 20, 0)", None),
        "2. Comparable sales: gold.sale_comparable_premium's query (self-join on ranges, median per sale)":
            (conn.execute("SELECT pg_get_viewdef('gold.sale_comparable_premium'::regclass)").fetchone()[0].rstrip(";"), None),
        "3. OLAP cube: gold.market_cube's query (ROLLUP and CUBE, 12 grouping sets in one pass)":
            (conn.execute("SELECT pg_get_viewdef('gold.market_cube'::regclass)").fetchone()[0].rstrip(";"), None),
    }
    say("| query | execution (ms) | rows | plan operations |")
    say("|---|---|---|---|")
    for name, (q, p) in queries.items():
        ms, plan = explain(conn, q, p)
        rows = re.search(r"\(actual time=[\d.]+\.\.[\d.]+ rows=(\d+)", plan).group(1)
        plans[name] = plan
        say(f"| {name} | {ms:,.0f} | {int(rows):,} | {nodes(plan)} |")


# ---------------------------------------------------------------------------- D
def btrees(conn) -> None:
    say("\n## D. B+-trees from the inside (pageinspect)\n")
    conn.execute("CREATE EXTENSION IF NOT EXISTS pageinspect")
    conn.execute("CREATE SCHEMA IF NOT EXISTS bench_ev")
    conn.execute("DROP TABLE IF EXISTS bench_ev.sales")
    t0 = time.perf_counter()
    conn.execute("""CREATE TABLE bench_ev.sales AS SELECT txn_id, block_id, sale_month, resale_price
                    FROM silver.resale_transaction""")
    conn.execute("CREATE INDEX sales_btree ON bench_ev.sales USING btree (txn_id)")
    conn.execute("VACUUM ANALYZE bench_ev.sales")
    year = one(conn, "SELECT extract(year FROM max(sale_month))::int - 1 FROM silver.resale_transaction")
    idx = [("bench_ev.sales_btree", "all sales in ONE table (txn_id)"),
           (f"silver.resale_transaction_y{year}_pkey", f"one yearly partition ({year}) of the real table"),
           ("bronze.resale_raw_pkey", "raw rows (_load_id, _row_num)"),
           ("silver.block_pkey", "buildings"),
           ("app.app_user_email_ci", "accounts, lower(email)")]
    say("| index | what | rows | pages | height | root fan-out | internal fan-out | avg keys per leaf |")
    say("|---|---|---|---|---|---|---|---|")
    for name, what in idx:
        if one(conn, "SELECT to_regclass(%s) IS NULL", (name,)):
            continue
        rows = one(conn, f"SELECT reltuples::bigint FROM pg_class WHERE oid = %s::regclass", (name,))
        pages = one(conn, "SELECT relpages FROM pg_class WHERE oid = %s::regclass", (name,))
        root, level = conn.execute("SELECT root, level FROM bt_metap(%s)", (name,)).fetchone()
        fan = one(conn, "SELECT live_items FROM bt_page_stats(%s, %s)", (name, root))
        inner = "-"
        if level >= 2:                       # a page one level below the root (the root is rightmost: no high key)
            child = one(conn, "SELECT (ctid::text::point)[0]::int FROM bt_page_items(%s, %s) LIMIT 1 OFFSET 1",
                        (name, root))
            inner = f"{one(conn, 'SELECT live_items - 1 FROM bt_page_stats(%s, %s)', (name, child)):,}"
        leaves = max(pages - 1, 1)
        say(f"| {name} | {what} | {max(rows, 0):,} | {pages:,} | {level + 1} | {fan:,} | {inner} | "
            f"{(max(rows, 0) / leaves) if level else max(rows, 0):,.0f} |")
    say("\nheight = levels from root to leaf = pages read by one lookup in the index. Each full internal page "
        "points to a few hundred pages below it (internal fan-out), so each level multiplies the reachable keys "
        "by a few hundred: a million keys need 3 levels, a billion 4 or 5. The root only has as many entries "
        "as there are pages below it, so its fan-out is small. A yearly partition's tree is one level shorter, "
        "but a query without a date filter must descend all 38 of them.")


# ---------------------------------------------------------------------------- E
def hash_vs_btree(conn) -> None:
    say("\n## E. Hash index vs B+-tree on the same keys\n")
    n = one(conn, "SELECT count(*) FROM bench_ev.sales")
    ids = [r[0] for r in conn.execute("SELECT txn_id FROM bench_ev.sales TABLESAMPLE SYSTEM (5) LIMIT 2000")]
    lo = one(conn, "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY txn_id) FROM bench_ev.sales")
    res = {}
    for kind in ("btree", "hash"):
        conn.execute("DROP INDEX IF EXISTS bench_ev.sales_btree, bench_ev.sales_idx")
        t0 = time.perf_counter()
        conn.execute(f"CREATE INDEX sales_idx ON bench_ev.sales USING {kind} (txn_id)")
        build = time.perf_counter() - t0
        conn.execute("ANALYZE bench_ev.sales")
        size = one(conn, "SELECT pg_relation_size('bench_ev.sales_idx')")
        lat = []
        for i in ids:                                  # psycopg prepares after 5 uses: plan once, run many
            t0 = time.perf_counter()
            conn.execute("SELECT resale_price FROM bench_ev.sales WHERE txn_id = %s", (i,)).fetchall()
            lat.append((time.perf_counter() - t0) * 1e6)
        rng_ms, rng_plan = explain(conn, f"SELECT count(*) FROM bench_ev.sales WHERE txn_id BETWEEN {lo} AND {lo + 1000}")
        ord_ms, ord_plan = explain(conn, "SELECT txn_id FROM bench_ev.sales ORDER BY txn_id LIMIT 10")
        res[kind] = (build, size, median(lat), rng_ms, nodes(rng_plan), ord_ms, nodes(ord_plan))
    say(f"{n:,} keys (txn_id), each index built alone on the same table.\n")
    say("| | B+-tree | hash |")
    say("|---|---|---|")
    b, h = res["btree"], res["hash"]
    say(f"| build time | {b[0]:.2f} s | {h[0]:.2f} s |")
    say(f"| size | {b[1] / 1e6:.1f} MB | {h[1] / 1e6:.1f} MB |")
    say(f"| equality lookup, median of {len(ids):,} (round trip) | {b[2]:.0f} µs | {h[2]:.0f} µs |")
    say(f"| range: txn_id BETWEEN x AND x+1000 | {b[3]:.2f} ms ({b[4]}) | {h[3]:.2f} ms ({h[4]}) |")
    say(f"| ORDER BY txn_id LIMIT 10 | {b[5]:.2f} ms ({b[6]}) | {h[5]:.2f} ms ({h[6]}) |")
    say("\nA hash index stores only the hash of each key, in buckets: it can answer `=` and nothing else, "
        "because nearby keys land in unrelated buckets. A B+-tree keeps keys in order in linked leaves, so "
        "one descent finds the start of a range and the leaves are then read in order. That is why every "
        "index in this project is a B+-tree (or GiST for space and time ranges).")


# ---------------------------------------------------------------------------- F
def joins(conn, plans: dict) -> None:
    say("\n## F. Join algorithms: the same query, three ways\n")
    street = one(conn, """SELECT s.street_name FROM silver.street s JOIN silver.block b USING (street_id)
                          JOIN silver.resale_transaction t USING (block_id) GROUP BY 1 ORDER BY count(*) DESC LIMIT 1""")
    big = """SELECT tw.town_name, count(*), avg(t.resale_price)
             FROM silver.resale_transaction t
             JOIN silver.block b ON b.block_id = t.block_id
             JOIN silver.street s ON s.street_id = b.street_id
             JOIN silver.town tw ON tw.town_id = s.town_id
             GROUP BY 1"""
    # Filtered on the STREET, not on the join key, so the filter cannot be copied
    # to the sales side: only a nested loop can use the (block_id, sale_month) index.
    small = f"""SELECT t.sale_month, t.resale_price, b.block_no
                FROM silver.street s
                JOIN silver.block b ON b.street_id = s.street_id
                JOIN silver.resale_transaction t ON t.block_id = b.block_id
                WHERE s.street_name = '{street.replace("'", "''")}'"""
    forced = {"planner's choice": {},
              "hash join": {"enable_mergejoin": "off", "enable_nestloop": "off"},
              "merge join": {"enable_hashjoin": "off", "enable_nestloop": "off"},
              "nested loop": {"enable_hashjoin": "off", "enable_mergejoin": "off"}}
    say("| query | method | execution (ms) | joins used |")
    say("|---|---|---|---|")
    for qname, q in (("all ~1M sales by town (large)", big), (f"one street's sales ({street}) (selective)", small)):
        for label, settings in forced.items():
            with conn.transaction():
                # Forcing a method works by making the others look enormously expensive;
                # that estimate would switch on JIT compilation and add its compile time.
                conn.execute("SET LOCAL jit = off")
                for k, v in settings.items():
                    conn.execute(f"SET LOCAL {k} = {v}")
                ms, plan = min((explain(conn, q) for _ in range(3)), key=lambda x: x[0])
            kinds = Counter(re.findall(r"(Hash Join|Merge Join|Nested Loop)", plan))
            plans[f"{qname}: {label}"] = plan
            say(f"| {qname} | {label} | {ms:,.1f} | {', '.join(f'{v} x {k}' for k, v in kinds.items())} |")
    say("\nHash join: build a hash table on the smaller input, probe it with each row of the larger "
        "(cost ~ both inputs once). Merge join: both inputs sorted on the key, then walked together. "
        "Nested loop: for each outer row, look the inner up (with an index, ~ outer rows x index height). "
        "The planner estimates each from statistics and picks the cheapest: hash for the large join, "
        "nested loop with index lookups when one side is a single street.")


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="ABCDEF", help="sections to run, e.g. DF (E needs D)")
    only = ap.parse_args().only.upper()
    host = socket.gethostname()
    plans: dict[str, str] = {}
    with connect() as conn:
        conn.autocommit = True
        version = conn.execute("SHOW server_version").fetchone()[0]
        say(f"# Report evidence ({host}, PostgreSQL {version}, {datetime.now():%Y-%m-%d %H:%M})\n")
        try:
            if "A" in only: normalisation(conn)
            if "B" in only: redundancy(conn)
            if "C" in only: showcase(conn, plans)
            if "D" in only or "E" in only: btrees(conn)
            if "E" in only: hash_vs_btree(conn)
            if "F" in only: joins(conn, plans)
        finally:
            conn.execute("DROP SCHEMA IF EXISTS bench_ev CASCADE")
            conn.execute("DROP EXTENSION IF EXISTS pageinspect")
    say("\n## Plans\n")
    for name, plan in plans.items():
        say(f"### {name}\n\n```\n{plan}\n```\n")
    path = REPO_ROOT / "benchmarks" / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{host}_report_evidence.md"
    path.write_text("\n".join(out) + "\n")
    print(f"saved {path.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
