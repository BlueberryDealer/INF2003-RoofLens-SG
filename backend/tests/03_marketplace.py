"""Checks buying and selling (migration 021) through the API, including two real
races: many buyers booking the same slot at once, and a seller accepting several
offers at once.

Usage (repo root, both databases up, migration 021 applied, .env complete):
    python backend/tests/03_marketplace.py

Test accounts end in @api.test and delete themselves at the end (DELETE /api/me),
which also removes their listings, viewings and offers (ON DELETE CASCADE).
"""

from __future__ import annotations

import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

results: list[tuple[bool, str, str]] = []
N = 10                                                   # buyers racing


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((bool(cond), name, detail))


def status_is(name: str, r, code: int, error: str | None = None) -> None:
    body = r.json() if r.content else {}
    ok = r.status_code == code and (error is None or body.get("error") == error)
    check(name, ok, f"{r.status_code} {str(body)[:140]}")


def at_once(calls) -> list:
    """Run the calls in parallel threads, released together by a barrier."""
    barrier = threading.Barrier(len(calls))
    out = [None] * len(calls)

    def run(i, fn):
        barrier.wait()
        out[i] = fn()

    threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


SGT = timezone(timedelta(hours=8))
day = (datetime.now(SGT) + timedelta(days=3)).replace(hour=0, minute=0, second=0, microsecond=0)
SLOT = (day + timedelta(hours=11)).isoformat()                # 11:00 in three days
USERS = [{"email": f"m{i}@api.test", "display_name": f"M{i}", "password": f"market-pass-{i}"} for i in range(N + 1)]

with TestClient(app) as c:
    for u in USERS:                                           # leftovers from an interrupted run
        r = c.post("/api/auth/login", json={"email": u["email"], "password": u["password"]})
        if r.status_code == 200:
            c.delete("/api/me", headers={"Authorization": f"Bearer {r.json()['token']}"})
    H = [{"Authorization": f"Bearer {c.post('/api/auth/register', json=u).json()['token']}"} for u in USERS]
    S, buyers = H[0], H[1:]

    # A real building and flat type with recent sales.
    top = c.get("/api/search/rank", params={"budget_max": 20000000, "limit": 1}).json()["results"][0]
    ft = next(f["flat_type_id"] for f in c.get("/api/flat-types").json() if f["name"] == top["flat_type"])
    new = {"block_id": top["block_id"], "flat_type_id": ft, "storey": 7, "floor_area_sqm": 90,
           "asking_price": float(top["median_price"])}

    # ------------------------------------------------------------ listings
    status_is("asking price 0 -> 400 (CHECK)", c.post("/api/listings", json={**new, "asking_price": 0}, headers=S), 400, "invalid_value")
    status_is("unknown building -> 404 (foreign key)", c.post("/api/listings", json={**new, "block_id": -1}, headers=S), 404)
    status_is("listing without logging in -> 401", c.post("/api/listings", json=new), 401)
    r = c.post("/api/listings", json=new, headers=S)
    status_is("seller lists a flat -> 201", r, 201)
    L = r.json()["listing_id"]
    check("...it is the seller's (is_mine) and compared with the median", r.json()["is_mine"] and r.json()["vs_median_pct"] is not None)
    check("...and public", any(x["listing_id"] == L for x in c.get("/api/listings", params={"block_id": top["block_id"]}).json()))
    check("...not the buyer's", c.get(f"/api/listings/{L}", headers=buyers[0]).json()["is_mine"] is False)

    # ------------------------------------------------------------ RACE 1: everyone books the same slot
    res = at_once([lambda h=h: c.post(f"/api/listings/{L}/viewings", json={"starts_at": SLOT}, headers=h) for h in buyers])
    codes = sorted(r.status_code for r in res)
    check(f"{N} buyers book the same slot at once -> exactly one 201, the rest 409",
          codes == [201] + [409] * (N - 1), str(codes))
    check("...refused with slot_taken (exclusion constraint)",
          all(r.json().get("error") == "slot_taken" for r in res if r.status_code == 409))
    check("taken slots show it, without the buyer", c.get(f"/api/listings/{L}/taken").json() != [])
    status_is("seller books his own flat -> 403", c.post(f"/api/listings/{L}/viewings", json={"starts_at": SLOT}, headers=S), 403)
    odd = (day + timedelta(hours=11, minutes=15)).isoformat()
    status_is("a slot at 11:15 -> 400", c.post(f"/api/listings/{L}/viewings", json={"starts_at": odd}, headers=buyers[0]), 400)

    # ------------------------------------------------------------ offers: in parallel, they don't block each other
    res = at_once([lambda h=h, i=i: c.post(f"/api/listings/{L}/offers", json={"amount": new["asking_price"] - 1000 * (i + 1)}, headers=h)
                   for i, h in enumerate(buyers)])
    check(f"{N} offers at once -> all 201 (FOR SHARE locks don't conflict)", all(r.status_code == 201 for r in res),
          str(sorted(r.status_code for r in res)))
    offers = [r.json()["offer_id"] for r in res]
    status_is("a second open offer from the same buyer -> 409",
              c.post(f"/api/listings/{L}/offers", json={"amount": 1}, headers=buyers[0]), 409, "already_exists")
    mine = c.get("/api/me/market", headers=S).json()["selling"]
    check(f"seller sees all {N} offers, labelled Buyer A..", len(mine[0]["offers"]) == N and mine[0]["offers"][0]["buyer"].startswith("Buyer "))
    b0 = c.get("/api/me/market", headers=buyers[0]).json()["buying"]
    check("a buyer sees only their own offer (RLS)", len(b0) == 1 and len(b0[0]["offers"]) == 1)
    status_is("a buyer accepts their own offer -> 403", c.post(f"/api/offers/{offers[0]}/accept", headers=buyers[0]), 403)

    # ------------------------------------------------------------ RACE 2: the seller accepts five offers at once
    res = at_once([lambda o=o: c.post(f"/api/offers/{o}/accept", headers=S) for o in offers[:5]])
    codes = sorted(r.status_code for r in res)
    check("seller accepts 5 offers at once -> exactly one 200, the rest 409 (FOR UPDATE)", codes == [200, 409, 409, 409, 409], str(codes))
    listing = c.get(f"/api/listings/{L}").json()
    check("listing is under offer", listing["status"] == "under_offer", listing["status"])
    sel = c.get("/api/me/market", headers=S).json()["selling"][0]["offers"]
    check("exactly one accepted, every other offer declined",
          sorted(o["status"] for o in sel) == ["accepted"] + ["rejected"] * (N - 1), str(sorted(o["status"] for o in sel)))
    status_is("a new offer on a flat under offer -> 409", c.post(f"/api/listings/{L}/offers", json={"amount": 1}, headers=buyers[-1]), 409)
    loser = next(o["offer_id"] for o in sel if o["status"] == "rejected")
    r = next(r for r in (c.post(f"/api/offers/{loser}/withdraw", headers=h) for h in buyers) if r.status_code != 404)
    status_is("withdrawing a declined offer -> 400 (state machine)", r, 400)

    # ------------------------------------------------------------ closing
    status_is("a buyer marks the flat sold -> 404 (RLS: not their listing)",
              c.patch(f"/api/listings/{L}", json={"status": "sold"}, headers=buyers[0]), 404)
    status_is("status 'open' is not an option -> 422", c.patch(f"/api/listings/{L}", json={"status": "open"}, headers=S), 422)
    status_is("seller marks it sold -> 200", c.patch(f"/api/listings/{L}", json={"status": "sold"}, headers=S), 200)
    views = [v for x in c.get("/api/me/market", headers=S).json()["selling"] for v in x["viewings"]]
    check("...the upcoming viewing was cancelled (trigger)", views and all(v["status"] == "cancelled" for v in views), str(views)[:120])

    for h in H:
        c.delete("/api/me", headers=h)
    check("test accounts and their listing are gone", c.get(f"/api/listings/{L}").status_code == 404)

for ok, name, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   <- {detail}" if not ok and detail else ""))
passed = sum(ok for ok, _, _ in results)
print(f"\n{passed} passed, {len(results) - passed} failed")
sys.exit(0 if passed == len(results) else 1)
