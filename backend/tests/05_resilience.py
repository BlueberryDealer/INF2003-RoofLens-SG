"""What the app does when a database goes down, and that it recovers by itself.

Stops each database container in turn WHILE the API keeps running, checks what
users get, starts it again and checks the API recovers without a restart:

  MongoDB down   building page, nearby amenities and price trend are answered
                 from PostgreSQL (same data as the documents, X-Data-Source:
                 postgres-fallback); reviews get a fast 503; search still works;
                 /api/health says "degraded" and names what is affected.
  Postgres down  requests get 503 database_unavailable within ~3 s (not a 30 s
                 hang), with Retry-After; the building page is still served
                 from MongoDB; /api/health says what is down.
  Back up        both recover on their own; the times are printed for
                 benchmarks/FINDINGS.md.

Usage (repo root, both containers up and loaded, .env complete):
    python backend/tests/05_resilience.py

It runs `docker stop/start rooflens-postgres|rooflens-mongodb`. Other commands
can be given in RL_STOP_PG, RL_START_PG, RL_STOP_MONGO, RL_START_MONGO.
The databases are always started again at the end, even if a check fails.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402

from app.db import mongo  # noqa: E402
from app.main import app  # noqa: E402

logging.getLogger("psycopg.pool").setLevel(logging.ERROR)     # expected reconnect noise

CMD = {k: os.getenv(f"RL_{k}", d) for k, d in {
    "STOP_PG": "docker stop rooflens-postgres", "START_PG": "docker start rooflens-postgres",
    "STOP_MONGO": "docker stop rooflens-mongodb", "START_MONGO": "docker start rooflens-mongodb"}.items()}

results: list[tuple[bool, str, str]] = []
timings: dict[str, float] = {}


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((bool(cond), name, detail))


def run(cmd: str) -> None:
    subprocess.run(cmd, shell=True, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def timed(c: TestClient, path: str, **params):
    t0 = time.perf_counter()
    r = c.get(path, params=params)
    return r, (time.perf_counter() - t0) * 1000


def wait_for(c: TestClient, path: str, ok, limit: float = 90.0, **params) -> float | None:
    """Seconds until `ok(response)` holds, or None after `limit` seconds."""
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < limit:
        r = c.get(path, params=params)
        if ok(r):
            return time.perf_counter() - t0
        time.sleep(0.5)
    return None


def num(v) -> float | None:
    return None if v is None else round(float(v), 1)


def same_profile(a: dict, b: dict) -> bool:
    """The fallback document says the same as the MongoDB one (reviews aside)."""
    def norm(d):
        return (d["address"], d["lease_commence_year"], d.get("remaining_lease_years"),
                sorted((p["flat_type"], p["txn_count"], num(p.get("median_price")), num(p.get("median_psm")))
                       for p in d["price_summary"]),
                {k: num(v) for k, v in d["amenities"]["nearest_m"].items()})
    return norm(a) == norm(b)


with TestClient(app) as c:
    # ---------------------------------------------------------------- baseline: both up
    r = c.get("/api/health")
    check("baseline: both databases up -> health 200 ok", r.status_code == 200 and r.json()["status"] == "ok",
          f"{r.status_code} {r.text[:200]}")
    if r.status_code != 200:
        sys.exit("Start both containers (docker compose up -d) and load the data first.")
    s = c.get("/api/search/rank", params={"budget_max": 2_000_000, "limit": 1}).json()["results"][0]
    block, town, ftype = s["block_id"], s["town"], s["flat_type"]
    page_mongo = c.get(f"/api/blocks/{block}")
    trend_mongo = c.get("/api/market/trend", params={"town": town, "flat_type": ftype, "years": 3})
    check("baseline: building page comes from MongoDB", page_mongo.headers.get("x-data-source") == "mongodb")

    try:
        # ------------------------------------------------------------ MongoDB down
        run(CMD["STOP_MONGO"])
        mongo.mark_up()                                   # start the outage with a closed breaker

        r, ms_first = timed(c, f"/api/blocks/{block}")
        timings["mongo down: first building page (detects outage)"] = ms_first
        check("mongo down: building page still 200", r.status_code == 200, f"{r.status_code} {r.text[:200]}")
        check("mongo down: answered by PostgreSQL", r.headers.get("x-data-source") == "postgres-fallback",
              str(r.headers.get("x-data-source")))
        if r.status_code == 200:
            check("mongo down: fallback says the same as the MongoDB document",
                  same_profile(page_mongo.json(), r.json()))
            check("mongo down: reviews marked unavailable (not 'no reviews')",
                  r.json()["reviews_available"] is False and r.json()["reviews"] is None)

        r, ms = timed(c, f"/api/blocks/{block}")
        timings["mongo down: next building page (circuit breaker open)"] = ms
        check("mongo down: later requests skip MongoDB (< 500 ms)", r.status_code == 200 and ms < 500, f"{ms:.0f} ms")

        r = c.get("/api/market/trend", params={"town": town, "flat_type": ftype, "years": 3})
        same = r.status_code == 200 and [(m["month"], m["txn_count"], num(m["median_price"])) for m in r.json()] == \
            [(m["month"], m["txn_count"], num(m["median_price"])) for m in trend_mongo.json()]
        check("mongo down: price trend from PostgreSQL equals MongoDB's", same, f"{r.status_code}")

        r = c.get(f"/api/blocks/{block}/nearby", params={"type": "mrt"})
        check("mongo down: nearby amenities from PostgreSQL",
              r.status_code == 200 and r.headers.get("x-data-source") == "postgres-fallback", str(r.status_code))

        r, ms = timed(c, f"/api/blocks/{block}/reviews")
        timings["mongo down: reviews -> 503"] = ms
        check("mongo down: reviews -> fast 503 database_unavailable",
              r.status_code == 503 and r.json()["error"] == "database_unavailable" and ms < 500, f"{r.status_code} {ms:.0f} ms")
        check("mongo down: 503 carries Retry-After", r.headers.get("retry-after") == "5")

        r, ms = timed(c, "/api/search/rank", budget_max=2_000_000, limit=5)
        timings["mongo down: search (logging skipped)"] = ms
        check("mongo down: search still works, not slowed by logging", r.status_code == 200 and ms < 1500,
              f"{r.status_code} {ms:.0f} ms")

        r = c.get("/api/health")
        body = r.json()
        check("mongo down: health 503 'degraded', names reviews",
              r.status_code == 503 and body["status"] == "degraded" and "reviews" in body["affected"]
              and body["postgres"]["ok"] and not body["mongodb"]["ok"], r.text[:200])

        run(CMD["START_MONGO"])
        t = wait_for(c, "/api/health", lambda r: r.status_code == 200)
        timings["mongo back: seconds until health ok"] = (t or -1) * 1000
        check("mongo back: health ok again without restarting the API", t is not None)
        t = wait_for(c, f"/api/blocks/{block}", lambda r: r.headers.get("x-data-source") == "mongodb")
        check("mongo back: building page served by MongoDB again", t is not None)

        # ------------------------------------------------------------ Postgres down
        run(CMD["STOP_PG"])
        r, ms = timed(c, "/api/search/rank", budget_max=2_000_000, limit=5)
        timings["postgres down: search -> 503"] = ms
        check("postgres down: search -> 503 database_unavailable",
              r.status_code == 503 and r.json()["error"] == "database_unavailable", f"{r.status_code} {r.text[:150]}")
        check("postgres down: answered within 5 s (no 30 s hang)", ms < 5000, f"{ms:.0f} ms")
        check("postgres down: 503 carries Retry-After", r.headers.get("retry-after") == "5")

        r = c.get(f"/api/blocks/{block}")
        check("postgres down: building page still served by MongoDB",
              r.status_code == 200 and r.headers.get("x-data-source") == "mongodb", f"{r.status_code}")

        r = c.get("/api/health")
        check("postgres down: health 503 names search as affected",
              r.status_code == 503 and not r.json()["postgres"]["ok"] and "search" in r.json()["affected"], r.text[:200])

        run(CMD["START_PG"])
        t = wait_for(c, "/api/search/rank", lambda r: r.status_code == 200, budget_max=2_000_000, limit=5)
        timings["postgres back: seconds until search works"] = (t or -1) * 1000
        check("postgres back: search works again without restarting the API", t is not None)
        r, ms = timed(c, "/api/search/rank", budget_max=2_000_000, limit=5)
        check("postgres back: normal speed again (< 500 ms)", r.status_code == 200 and ms < 500, f"{ms:.0f} ms")
    finally:
        for cmd in (CMD["START_MONGO"], CMD["START_PG"]):         # never leave a database stopped
            subprocess.run(cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

for ok, name, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   <- {detail}" if not ok and detail else ""))
print("\nTimings (for benchmarks/FINDINGS.md):")
for k, v in timings.items():
    print(f"  {k:58} {v / 1000:6.1f} s" if "seconds" in k else f"  {k:58} {v:6.0f} ms")
passed = sum(ok for ok, _, _ in results)
print(f"\n{passed} passed, {len(results) - passed} failed")
sys.exit(0 if passed == len(results) else 1)
