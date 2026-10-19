"""Checks the market explorer (migration 026) through the API: every drill-down
question answered from the precomputed cube must equal the same question computed
live from the sales, and impossible questions are refused.

Usage (repo root, both databases up, migration 026 applied, .env complete):
    python backend/tests/04_insights.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

results: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((bool(cond), name, detail))


with TestClient(app) as c:
    get = lambda **q: c.get("/api/insights/market", params=q)       # noqa: E731

    dims = c.get("/api/insights/dimensions").json()
    check("dimensions: regions with towns, flat types, years",
          dims["regions"] and all(r["towns"] for r in dims["regions"]) and dims["flat_types"] and dims["years"])

    # A drill path through the real data: biggest region -> its biggest town -> ...
    regions = get(by="region").json()
    region = max(regions["rows"], key=lambda r: r["sales"])["key"]
    town = max(get(by="town", region=region).json()["rows"], key=lambda r: r["sales"])["key"]
    ftype = max(get(by="flat_type", town=town).json()["rows"], key=lambda r: r["sales"])["key"]
    year = max(dims["years"])

    check("roll-up is consistent: region sales add up to the total",
          sum(r["sales"] for r in regions["rows"]) == regions["total"]["sales"])
    towns = get(by="town", region=region).json()
    check("drill-down is consistent: the region's towns add up to the region",
          sum(r["sales"] for r in towns["rows"]) == next(r["sales"] for r in regions["rows"] if r["key"] == region))
    check("every town row belongs to the chosen region",
          set(r["key"] for r in towns["rows"]) <= set(next(x["towns"] for x in dims["regions"] if x["region"] == region)))

    for q in [dict(), dict(by="region"), dict(by="town", region=region), dict(by="flat_type", town=town),
              dict(by="year", town=town, flat_type=ftype), dict(by="town", year=year),
              dict(by="region", flat_type=ftype, year=year), dict(by="flat_type", region=region, year=year)]:
        a, b = get(**q, source="cube"), get(**q, source="live")
        same = a.status_code == b.status_code == 200 and a.json()["total"] == b.json()["total"] \
            and a.json()["rows"] == b.json()["rows"]
        check(f"cube == live: {q or 'all of Singapore'}", same, f"{a.status_code}/{b.status_code}")

    r = get(by="town", town=town)
    check("breaking down by a fixed dimension -> 400", r.status_code == 400, str(r.status_code))
    r = get(by="town", region="NOWHERE")
    check("a slice with no sales -> 404", r.status_code == 404, str(r.status_code))
    r = get(by="street")
    check("an unknown dimension -> 422", r.status_code == 422, str(r.status_code))

for ok, name, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   <- {detail}" if not ok and detail else ""))
passed = sum(ok for ok, _, _ in results)
print(f"\n{passed} passed, {len(results) - passed} failed")
sys.exit(0 if passed == len(results) else 1)
