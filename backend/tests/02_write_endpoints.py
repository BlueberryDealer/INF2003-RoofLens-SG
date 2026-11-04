"""Checks the write endpoints (accounts, watchlist, saved searches, reviews,
analytics) against the real databases, through the API, as two users.

Usage (repo root, both databases up, .env complete):
    python backend/tests/02_write_endpoints.py

Test accounts: ann@api.test / bob@api.test. They delete themselves at the end
(DELETE /api/me), which also removes their watchlist, searches and reviews,
so the databases end as they started.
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


def status_is(name: str, r, code: int, error: str | None = None) -> None:
    body = r.json() if r.content else {}
    ok = r.status_code == code and (error is None or body.get("error") == error)
    check(name, ok, f"{r.status_code} {str(body)[:120]}")


ANN = {"email": "ann@api.test", "display_name": "Ann", "password": "ann-password-1"}
BOB = {"email": "bob@api.test", "display_name": "Bob", "password": "bob-password-1"}

with TestClient(app) as c:
    # Leftovers from an interrupted earlier run: log in and delete.
    for u in (ANN, BOB):
        r = c.post("/api/auth/login", json={"email": u["email"], "password": u["password"]})
        if r.status_code == 200:
            c.delete("/api/me", headers={"Authorization": f"Bearer {r.json()['token']}"})

    # ------------------------------------------------------------ accounts
    r = c.post("/api/auth/register", json=ANN)
    status_is("register -> 201", r, 201)
    A = {"Authorization": f"Bearer {r.json().get('token')}"}
    status_is("same email, other case -> 409 (unique index on lower(email))",
              c.post("/api/auth/register", json={**ANN, "email": "ANN@api.test"}), 409, "already_exists")
    status_is("malformed email -> 400 (CHECK)",
              c.post("/api/auth/register", json={**ANN, "email": "not-an-email"}), 400, "invalid_value")
    status_is("password under 8 chars -> 400",
              c.post("/api/auth/register", json={**ANN, "email": "x@api.test", "password": "short"}), 400)
    status_is("wrong password -> 401", c.post("/api/auth/login", json={"email": ANN["email"], "password": "nope"}), 401)
    status_is("login ok", c.post("/api/auth/login", json={"email": "Ann@Api.Test", "password": ANN["password"]}), 200)
    status_is("no token -> 401", c.get("/api/me"), 401)
    status_is("forged token -> 401", c.get("/api/me", headers={"Authorization": "Bearer a.b.c"}), 401)
    status_is("public page with an expired or forged token -> 200 as a visitor",
              c.get("/api/listings", headers={"Authorization": "Bearer a.b.c"}), 200)
    r = c.patch("/api/me", headers=A, json={"display_name": "Ann Tan"})
    check("update display name", r.status_code == 200 and r.json().get("display_name") == "Ann Tan")

    # ------------------------------------------------------------ watchlist
    top = c.get("/api/search/rank", params={"flat_type": "4 ROOM", "budget_max": 700000, "limit": 2}).json()["results"]
    ft = next(f["flat_type_id"] for f in c.get("/api/flat-types").json() if f["name"] == "4 ROOM")
    b1, b2 = top[0]["block_id"], top[1]["block_id"]
    r = c.post("/api/me/watchlist", headers=A, json={"block_id": b1, "flat_type_id": ft,
                                                     "target_price": 10_000_000, "note": "near parents"})
    check("watchlist add -> 201, trigger recorded the median",
          r.status_code == 201 and r.json().get("added_median") is not None, str(r.json())[:120])
    status_is("add again -> 409 (composite primary key)",
              c.post("/api/me/watchlist", headers=A, json={"block_id": b1, "flat_type_id": ft}), 409)
    status_is("unknown building -> 404 (foreign key)",
              c.post("/api/me/watchlist", headers=A, json={"block_id": -1, "flat_type_id": ft}), 404, "unknown_reference")
    status_is("negative target -> 400 (CHECK)",
              c.patch(f"/api/me/watchlist/{b1}/{ft}", headers=A, json={"target_price": -5}), 400, "invalid_value")
    r = c.patch(f"/api/me/watchlist/{b1}/{ft}", headers=A, json={"note": "changed"})
    check("update only the note", r.status_code == 200 and r.json().get("note") == "changed"
          and float(r.json().get("target_price") or 0) == 10_000_000)
    check("alert fires (median <= target), derived by the view",
          any(a["block_id"] == b1 for a in c.get("/api/me/alerts", headers=A).json()))

    # ------------------------------------------------------------ saved searches
    status_is("save search -> 201", c.post("/api/me/searches", headers=A, json={
        "name": "Tampines 4-room", "params": {"flat_type": "4 ROOM", "budget_max": 600000}}), 201)
    status_is("search without budget -> 400 (JSONB CHECK)", c.post("/api/me/searches", headers=A, json={
        "name": "bad", "params": {"flat_type": "4 ROOM"}}), 400, "invalid_value")
    status_is("same name -> 409", c.post("/api/me/searches", headers=A, json={
        "name": "Tampines 4-room", "params": {"flat_type": "5 ROOM", "budget_max": 1}}), 409)
    sid = c.get("/api/me/searches", headers=A).json()[0]["search_id"]
    r = c.patch(f"/api/me/searches/{sid}", headers=A, json={"name": "Tampines 4-room, higher budget",
                                                              "params": {"flat_type": "4 ROOM", "budget_max": 650000}})
    check("rename a saved search and change its filters",
          r.status_code == 200 and r.json().get("params", {}).get("budget_max") == 650000)
    status_is("update to filters without a budget -> 400 (same JSONB CHECK)",
              c.patch(f"/api/me/searches/{sid}", headers=A, json={"params": {"flat_type": "4 ROOM"}}), 400)

    # ------------------------------------------------------------ Bob vs Ann (row-level security)
    r = c.post("/api/auth/register", json=BOB)
    B = {"Authorization": f"Bearer {r.json().get('token')}"}
    check("Bob sees an empty watchlist", c.get("/api/me/watchlist", headers=B).json() == [])
    status_is("Bob cannot delete Ann's watchlist item -> 404",
              c.delete(f"/api/me/watchlist/{b1}/{ft}", headers=B), 404)
    status_is("Bob cannot delete Ann's saved search -> 404", c.delete(f"/api/me/searches/{sid}", headers=B), 404)
    status_is("Bob cannot rename Ann's saved search -> 404",
              c.patch(f"/api/me/searches/{sid}", headers=B, json={"name": "mine now"}), 404)
    check("Ann's data intact", len(c.get("/api/me/watchlist", headers=A).json()) == 1)

    # ------------------------------------------------------------ reviews (MongoDB)
    before = c.get(f"/api/blocks/{b2}").json()["reviews"]
    r = c.post(f"/api/blocks/{b2}/reviews", headers=A, json={
        "rating": 4, "aspects": {"noise": 5, "transport": 4}, "tags": ["quiet"], "text": "Quiet block near the MRT."})
    status_is("review -> 201", r, 201)
    rid = r.json().get("review_id")
    after = c.get(f"/api/blocks/{b2}").json()["reviews"]
    check("building summary updated in the same transaction",
          after["count"] == before["count"] + 1 and str(after["recent"][0]["review_id"]) == rid)
    status_is("second review -> 409 (unique index)",
              c.post(f"/api/blocks/{b2}/reviews", headers=A, json={"rating": 3}), 409)
    status_is("rating 6 -> 400 ($jsonSchema validator)",
              c.post(f"/api/blocks/{b1}/reviews", headers=A, json={"rating": 6}), 400)
    status_is("review of unknown building -> 404 (and rolled back)",
              c.post("/api/blocks/-1/reviews", headers=A, json={"rating": 3}), 404)
    status_is("Bob cannot edit Ann's review -> 404", c.patch(f"/api/reviews/{rid}", headers=B, json={"rating": 1}), 404)
    status_is("Ann edits her review -> 204", c.patch(f"/api/reviews/{rid}", headers=A, json={"rating": 5}), 204)
    check("helpful vote", c.post(f"/api/reviews/{rid}/helpful", headers=B).json().get("helpful_votes") == 1)
    check("a second vote by the same user is not counted",
          c.post(f"/api/reviews/{rid}/helpful", headers=B).json().get("helpful_votes") == 1)
    check("reviews list for the building", any(x["_id"] == rid for x in c.get(f"/api/blocks/{b2}/reviews").json()))
    check("text search", any(x["_id"] == rid for x in c.get("/api/reviews/search", params={"q": "quiet"}).json()))

    # ------------------------------------------------------------ analytics
    s = c.get("/api/analytics/searches", params={"days": 1}).json()
    check("search insights ($facet)", all(k in s for k in ("top_towns", "budget_bands", "per_day", "by_source")))
    aspects = {a["aspect"] for a in c.get("/api/analytics/reviews").json()}
    check("review insights ($objectToArray)", {"noise", "transport"} <= aspects, str(aspects)[:100])

    # ------------------------------------------------------------ account deletion across both databases
    status_is("Ann deletes her account -> 204", c.delete("/api/me", headers=A), 204)
    gone = c.get(f"/api/blocks/{b2}").json()["reviews"]
    check("her review left MongoDB and the summary is back", gone["count"] == before["count"], str(gone)[:100])
    status_is("her old token no longer works -> 401", c.get("/api/me", headers=A), 401)
    status_is("Bob deletes his account -> 204", c.delete("/api/me", headers=B), 204)

for ok, name, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   <- {detail}" if not ok and detail else ""))
passed = sum(ok for ok, _, _ in results)
print(f"\n{passed} passed, {len(results) - passed} failed")
sys.exit(0 if passed == len(results) else 1)
