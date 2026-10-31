"""Checks the read-only API endpoints against the real databases.

Usage (repo root, both databases up, .env has APP_PG_*, APP_MONGO_*, JWT_SECRET):
    python backend/tests/01_read_endpoints.py

Uses FastAPI's TestClient (no server needed). Besides status codes, it checks
that the two engines agree where the API offers both (?engine=mongo|pg).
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
    h = c.get("/api/health").json()
    check("health: connected as the least-privilege Postgres role",
          h.get("postgres", {}).get("role") == "rooflens_app", str(h)[:150])
    check("health: MongoDB reachable as the app user", h.get("mongodb", {}).get("block_profiles", 0) > 0)

    check("lookups: towns", len(c.get("/api/towns").json()) >= 20)
    check("lookups: flat types", any(f["name"] == "4 ROOM" for f in c.get("/api/flat-types").json()))

    r = c.get("/api/search/rank", params={"flat_type": "4 ROOM", "budget_max": 600000, "w_lease": 3,
                                          "towns": "TAMPINES,BEDOK", "limit": 5},
              headers={"X-Session-Id": "test-session-api"})
    body = r.json()
    check("rank: 200 with results", r.status_code == 200 and body.get("count", 0) > 0, str(body)[:150])
    check("rank: weights passed through (w_lease=3)", body.get("params", {}).get("w_lease") == 3)
    res = body.get("results") or [{}]
    check("rank: only the requested towns", all(x.get("town") in ("TAMPINES", "BEDOK") for x in res))
    check("rank: within budget", all(x.get("median_price", 1e12) <= 600000 for x in res))
    check("rank: every result explains itself", all("strengths" in x and "scores" in x for x in res))
    check("rank: bad input refused (budget -5 -> 422)",
          c.get("/api/search/rank", params={"flat_type": "4 ROOM", "budget_max": -5}).status_code == 422)
    # Price range (migration 019): the minimum is applied inside rank_blocks().
    rr = c.get("/api/search/rank", params={"flat_type": "4 ROOM", "budget_min": 500000, "budget_max": 700000,
                                           "limit": 100}).json().get("results", [])
    check("rank: price range respected (500k-700k)",
          len(rr) > 0 and all(500000 <= x["median_price"] <= 700000 for x in rr), f"{len(rr)} results")
    # All flat types (migration 020): rows are (building, flat type) pairs, each labelled.
    ra = c.get("/api/search/rank", params={"budget_max": 20000000, "limit": 100}).json().get("results", [])
    check("rank: no flat type = all flat types, each row labelled",
          len({x["flat_type"] for x in ra}) > 1 and all(x.get("flat_type") for x in ra),
          str(sorted({x.get("flat_type") for x in ra})))
    check("rank: flat_type=ALL means the same", c.get("/api/search/rank", params={
          "flat_type": "ALL", "budget_max": 20000000, "limit": 100}).json().get("count") == len(ra))
    check("rank: minimum above maximum refused (400)",
          c.get("/api/search/rank", params={"flat_type": "4 ROOM", "budget_min": 800000,
                                           "budget_max": 500000}).status_code == 400)

    b = res[0].get("block_id")
    d = c.get(f"/api/blocks/{b}").json()
    check("building: one MongoDB document with prices and nearest amenities",
          d.get("block_id") == b and d.get("price_summary") and "nearest_m" in d.get("amenities", {}), str(d)[:150])
    sales = c.get(f"/api/blocks/{b}/sales", params={"months": 24}).json()
    check("building: recent sales from the Postgres view", isinstance(sales, list) and len(sales) >= 3)
    kd = c.get(f"/api/blocks/{b}/details").json()
    check("building: key details per flat type (storeys, area, models)",
          isinstance(kd, list) and kd and all(x["storey_min"] <= x["storey_max"] and x["area_min"] <= x["area_typical"]
                                              <= x["area_max"] and x["flat_models"] for x in kd), str(kd)[:150])
    check("key details of an unknown building -> 404", c.get("/api/blocks/999999999/details").status_code == 404)
    nf = c.get("/api/blocks/-1")
    check("unknown building -> 404 in the {error, detail} shape",
          nf.status_code == 404 and nf.json().get("error") == "not_found")

    m = c.get(f"/api/blocks/{b}/nearby", params={"type": "mrt", "radius": 1000, "engine": "mongo"}).json()
    p = c.get(f"/api/blocks/{b}/nearby", params={"type": "mrt", "radius": 1000, "engine": "pg"}).json()
    check("nearby MRT: MongoDB $geoNear and PostGIS return the same number of exits",
          len(m) == len(p), f"mongo {len(m)} vs pg {len(p)}")
    check("nearby MRT: same nearest exit, distances within 1%",
          not m or (m[0]["name"] == p[0]["name"] and abs(m[0]["distance_m"] - p[0]["distance_m"]) <= 0.01 * p[0]["distance_m"] + 1),
          f"{m[:1]} vs {p[:1]}")

    town = res[0].get("town", "TAMPINES")
    tm = c.get("/api/market/trend", params={"town": town, "flat_type": "4 ROOM", "years": 10, "engine": "mongo"}).json()
    tp = c.get("/api/market/trend", params={"town": town, "flat_type": "4 ROOM", "years": 10, "engine": "pg"}).json()
    check("trend: MongoDB buckets and Postgres view give the same months",
          [x["month"] for x in tm] == [x["month"] for x in tp] and len(tm) > 100, f"{len(tm)} vs {len(tp)} months")
    check("trend: same medians", all(abs(a["median_price"] - b_["median_price"]) < 0.01 for a, b_ in zip(tm, tp)))

    # JevAI (POST /api/search/nl): a sentence -> the same filters -> the same ranking.
    # Works without an API key (rule-based reader); with TYPESAFE_API_KEY, Jev reads it.
    nl = c.post("/api/search/nl", headers={"X-Session-Id": "test-session-api"},
                json={"query": "4-room under 650k in Tampines, near MRT, I work at one-north"})
    nj = nl.json() if nl.status_code == 200 else {}
    np_ = nj.get("params", {})
    check("JevAI: sentence read into filters", nl.status_code == 200 and np_.get("flat_type") == "4 ROOM"
          and np_.get("budget_max") == 650000 and np_.get("towns") == ["TAMPINES"] and np_.get("w_mrt") == 3
          and np_.get("hub_id") is not None, f"{nj.get('interpreted_by')}: {np_}")
    form = {k: (",".join(v) if isinstance(v, list) else v) for k, v in np_.items() if v is not None}
    same = c.get("/api/search/rank", params=form).json()
    check("JevAI: same ranking as the form with the same filters",
          [r["block_id"] for r in nj.get("results", [])] == [r["block_id"] for r in same["results"]])
    check("JevAI: says what it understood and who read it",
          nj.get("understood", "").startswith("4-room flats up to $650k in Tampines")
          and nj.get("interpreted_by") in ("jev", "rules"), f"{nj.get('understood')} ({nj.get('interpreted_by')})")
    kh = c.post("/api/search/nl", json={"query": "yishun"}).json()["params"]
    kt = c.post("/api/search/nl", json={"query": "near Khatib"}).json()["params"]
    check("JevAI: a bare town name, and a neighbourhood (Khatib -> its town), are read as the town",
          kh.get("towns") == ["YISHUN"] and kt.get("towns") == ["YISHUN"], f"{kh.get('towns')} / {kt.get('towns')}")
    ab = c.post("/api/search/nl", json={"query": "amk or sbw, work at je"}).json()["params"]
    check("JevAI: short forms (AMK, SBW) read as towns, 'work at JE' as the workplace",
          sorted(ab.get("towns") or []) == ["ANG MO KIO", "SEMBAWANG"] and ab.get("hub_id") is not None,
          f"{ab.get('towns')} hub={ab.get('hub_id')}")
    # "More filters" (migration 029) and three more amenity factors (migration 030)
    def rank(**p):
        return c.get("/api/search/rank", params={"budget_max": 700000, "flat_type": "4 ROOM", "limit": 30, **p})
    rs = rank(floors="3,4").json()["results"]
    check("more filters: floor bands 3,4 -> every result sold flats on floors 11-20",
          rs and all({3, 4} & set(r["floor_bands"]) for r in rs), str([r["floor_bands"] for r in rs[:5]]))
    ra = rank(area_min=95, area_max=105).json()["results"]
    check("more filters: floor area 95-105 sqm respected",
          ra and all(95 <= r["median_area"] <= 105 for r in ra), str([r["median_area"] for r in ra[:8]]))
    schools = c.get("/api/schools").json()
    check("schools: the primary schools list", len(schools) > 100, f"{len(schools)} schools")
    if schools:
        sid = next((x["school_key"] for x in schools if "NANYANG" in x["name"]), schools[0]["school_key"])
        r1, r2 = rank(school=sid).json()["results"], rank(school=sid, school_km=2).json()["results"]
        check("more filters: within 1 km / 2 km of a school",
              all(r["chosen_school_m"] <= 1000 for r in r1) and all(r["chosen_school_m"] <= 2000 for r in r2)
              and len(r2) >= len(r1), f"1 km: {len(r1)}, 2 km: {len(r2)}")
    rf = rank(for_sale="true", budget_max=2000000).json()["results"]
    check("more filters: only flats for sale", all(r["for_sale"] > 0 for r in rf), f"{len(rf)} results")
    check("more filters: bad floor band refused (400)", rank(floors="9").status_code == 400)
    check("more filters: unknown school refused (400)", rank(school="school:000000:NOWHERE").status_code == 400)
    rw = rank(w_supermarket=3, w_clinic=3, w_preschool=3).json()["results"]
    check("new factors: supermarket, clinic and pre-school scores in every result",
          rw and all(all(k in r["scores"] for k in ("supermarket", "clinic", "preschool")) for r in rw))
    mf = c.post("/api/search/nl", json={"query": "4-room high floor, at least 90 sqm, near a supermarket"}).json()["params"]
    check("JevAI: reads floor, floor area and the new amenity priorities",
          mf.get("floor_bands") and min(mf["floor_bands"]) >= 3 and mf.get("area_min") == 90 and mf.get("w_supermarket") == 3,
          str({k: mf.get(k) for k in ("floor_bands", "area_min", "w_supermarket")}))
    check("JevAI: empty or too-long sentence refused (422)",
          c.post("/api/search/nl", json={"query": ""}).status_code == 422
          and c.post("/api/search/nl", json={"query": "x" * 301}).status_code == 422)

    # Commute (migration 028): estimated minutes to a workplace hub.
    hubs = c.get("/api/hubs").json()
    check("hubs: six workplaces, each anchored to an MRT station",
          len(hubs) == 6 and all(x["station_name"] for x in hubs), str(hubs)[:150])
    if hubs:
        hub = hubs[0]["hub_id"]
        rc = c.get("/api/search/rank", params={"flat_type": "4 ROOM", "budget_max": 650000, "hub_id": hub,
                                               "w_commute": 3, "limit": 20}).json()["results"]
        mins = [r["commute_min"] for r in rc]
        # Buildings OneMap could not geocode (~1.5%) have no location, hence no estimate.
        check("rank with a hub: results have an estimated commute (0-300 min)",
              rc and sum(m is not None for m in mins) >= len(mins) - 2
              and all(0 < m <= 300 for m in mins if m is not None), str(mins[:10]))
        check("rank with a hub: commute is 'missing' only where there is no estimate",
              all(("commute" in (r["missing"] or [])) == (r["commute_min"] is None) for r in rc))
        r0 = c.get("/api/search/rank", params={"flat_type": "4 ROOM", "budget_max": 650000, "limit": 5}).json()
        check("rank without a hub: commute switched off (weight 0, no minutes, not 'missing')",
              r0["params"]["w_commute"] == 0 and all(r["commute_min"] is None and "commute" not in (r["missing"] or [])
                                                     for r in r0["results"]))
    check("rank with an unknown hub -> 400",
          c.get("/api/search/rank", params={"budget_max": 650000, "hub_id": 999}).status_code == 400)

    # The search above was logged to MongoDB in the background. Checked INSIDE the
    # `with` block: leaving it shuts the app down, which closes the MongoDB client.
    from app.db import mongo
    logged = mongo.db.search_events.count_documents({"meta.session_id": "test-session-api"})
    check("the search was logged to MongoDB (time-series)", logged >= 1, f"{logged} events")
    # (The app user may not delete events: least privilege. They expire after 90 days.)

for ok, name, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   <- {detail}" if not ok and detail else ""))
passed = sum(ok for ok, _, _ in results)
print(f"\n{passed} passed, {len(results) - passed} failed")
sys.exit(0 if passed == len(results) else 1)
