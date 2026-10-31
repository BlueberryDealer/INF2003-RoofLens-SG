"""Search and ranking.

The ranking itself is ONE SQL function call, gold.rank_blocks(): window
functions turn each factor into a 0-100 score, comparable sales give the
affordability premium, and the function explains every result. The API only
validates the parameters and passes them on as bind parameters.

JevAI (/search/nl) reads a sentence into the SAME parameters and calls the same
run_rank(): the AI fills in the form, the database ranks.
"""

from __future__ import annotations

import logging
import re
import time
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth import optional_user
from app.db import mongo, postgres
from app.services import analytics, jevai

router = APIRouter(prefix="/api", tags=["search"])
log = logging.getLogger("rooflens.jevai")


def weight():
    # A NEW Query object per parameter: FastAPI stores each parameter's settings on
    # the object, so seven parameters sharing one object interfere (a bug we hit:
    # w_lease=3 was silently read as 1).
    return Query(1.0, ge=0, le=5, description="weight 0-5")


@router.get("/search/rank")
def rank(
    background: BackgroundTasks,
    flat_type: str | None = Query(None, examples=["4 ROOM"], description="omit (or ALL) for all flat types"),
    budget_max: float = Query(..., gt=0, examples=[600000]),
    budget_min: float = Query(0, ge=0, examples=[400000], description="lowest median price; 0 = no minimum"),
    min_lease: int = Query(0, ge=0, le=99, description="minimum remaining lease in years"),
    towns: str | None = Query(None, description="comma-separated, e.g. TAMPINES,BEDOK"),
    hub_id: int | None = Query(None, ge=1, description="workplace (GET /api/hubs); ranks by estimated commute there. "
                                                    "Without it the commute factor is off (weight 0)"),
    w_affordability: float = weight(), w_commute: float = weight(), w_mrt: float = weight(),
    w_schools: float = weight(), w_food: float = weight(), w_green: float = weight(), w_lease: float = weight(),
    w_clinic: float = weight(), w_preschool: float = weight(), w_supermarket: float = weight(),   # migration 030
    # "More filters" (migration 029)
    floors: str | None = Query(None, examples=["3,4"], description="floor bands, comma-separated: 1 = floors 1-5, "
                                                                 "2 = 6-10, ... 6 = 26-30, 7 = above 30"),
    area_min: float | None = Query(None, ge=20, le=300, description="minimum median floor area, sqm"),
    area_max: float | None = Query(None, ge=20, le=300, description="maximum median floor area, sqm"),
    school: str | None = Query(None, max_length=200, description="a primary school's school_key (GET /api/schools)"),
    school_km: int = Query(1, ge=1, le=2, description="within 1 km or 2 km of the school"),
    for_sale: bool = Query(False, description="only flats listed for sale now"),
    limit: int = Query(20, ge=1, le=100),
    user_id: int | None = Depends(optional_user),
    x_session_id: str | None = Header(None, description="random id the frontend keeps per browser"),
):
    if budget_min > budget_max:
        raise HTTPException(status_code=400, detail="budget_min cannot be more than budget_max")
    if area_min is not None and area_max is not None and area_min > area_max:
        raise HTTPException(status_code=400, detail="area_min cannot be more than area_max")
    try:
        bands = sorted({int(b) for b in floors.split(",") if b.strip()}) if floors else None
    except ValueError:
        raise HTTPException(status_code=400, detail="floors must be numbers 1-7, e.g. 3,4") from None
    if bands and not all(1 <= b <= 7 for b in bands):
        raise HTTPException(status_code=400, detail="floors must be numbers 1-7, e.g. 3,4")
    town_list = [t.strip().upper() for t in towns.split(",") if t.strip()] if towns else None
    # Commute needs a destination: with no hub the factor is switched off rather
    # than scored as "missing" for every building.
    if hub_id is None:
        w_commute = 0
    # No flat type (or "ALL") = every flat type: rank_blocks() then ranks
    # (building, flat type) pairs, and each row says which flat type it is.
    ft = flat_type.strip().upper() if flat_type and flat_type.strip() else None
    params = {"flat_type": None if ft == "ALL" else ft, "budget_max": budget_max, "budget_min": budget_min, "min_lease": min_lease,
              "towns": town_list, "hub_id": hub_id,
              "w_affordability": w_affordability, "w_commute": w_commute, "w_mrt": w_mrt,
              "w_schools": w_schools, "w_food": w_food, "w_green": w_green, "w_lease": w_lease,
              "w_clinic": w_clinic, "w_preschool": w_preschool, "w_supermarket": w_supermarket,
              "floor_bands": bands or None, "area_min": area_min, "area_max": area_max,
              "school": school, "school_m": school_km * 1000, "for_sale": for_sale,
              "limit": limit}
    return run_rank(params, background, user_id, x_session_id, source="form")


MORE_FILTERS = {"floor_bands": None, "area_min": None, "area_max": None, "school": None, "school_m": 1000,
                "for_sale": False, "w_clinic": 1.0, "w_preschool": 1.0, "w_supermarket": 1.0}


def run_rank(params: dict, background: BackgroundTasks, user_id: int | None, session_id: str | None,
             source: str) -> dict:
    """Runs gold.rank_blocks() with validated parameters and logs the search (source "form" or "nl").
    Shared by the search form (/search/rank) and JevAI (/search/nl), so both rank identically."""
    t0 = time.perf_counter()
    with postgres.read() as conn:
        if params["hub_id"] is not None and not conn.execute(
                "SELECT 1 FROM silver.employment_hub WHERE hub_id = %s", (params["hub_id"],)).fetchone():
            raise HTTPException(status_code=400, detail=f"unknown hub_id {params['hub_id']} (see GET /api/hubs)")
        params = {**MORE_FILTERS, **params}
        # The school arrives as its stable key (migration 033); amenity ids change on every reload.
        school_id = None
        if params["school"] is not None:
            row = conn.execute("SELECT school_id FROM silver.v_primary_school WHERE school_key = %s",
                               (params["school"],)).fetchone()
            if not row:
                raise HTTPException(status_code=400, detail="unknown school (see GET /api/schools)")
            school_id = row["school_id"]
        # The ranking, joined to each building's location and postal code (for the map)
        # and its distance to the nearest amenity of each type (shown next to the scores,
        # which are relative to the other results). Each parameter is cast to the type
        # rank_blocks() declares: psycopg sends a Python float as double precision and a
        # small int as smallint, and Postgres picks a function only on an exact type
        # match (it will not silently turn double precision into numeric).
        rows = conn.execute("""
            SELECT r.*, l.postal_code, h.max_storey,
                   ST_Y(l.location::geometry) AS lat, ST_X(l.location::geometry) AS lng,
                   (SELECT jsonb_object_agg(n.amenity_type, n.distance_m)       -- primary key lookup
                    FROM gold.block_amenity_nearest n WHERE n.block_id = r.block_id) AS distances_m
            FROM gold.rank_blocks(
                %(flat_type)s::text, %(budget_max)s::numeric, %(min_lease)s::int, %(towns)s::text[],
                %(hub_id)s::int,
                %(w_affordability)s::numeric, %(w_commute)s::numeric, %(w_mrt)s::numeric,
                %(w_schools)s::numeric, %(w_food)s::numeric, %(w_green)s::numeric, %(w_lease)s::numeric,
                3, %(limit)s::int, %(budget_min)s::numeric,
                p_floor_bands => %(floor_bands)s::smallint[], p_area_min => %(area_min)s::numeric,
                p_area_max => %(area_max)s::numeric, p_school_id => %(school_id)s::int,
                p_school_m => %(school_m)s::int, p_for_sale => %(for_sale)s::boolean,
                w_clinic => %(w_clinic)s::numeric, w_preschool => %(w_preschool)s::numeric,
                w_supermarket => %(w_supermarket)s::numeric) r
            LEFT JOIN silver.v_block_location l USING (block_id)
            -- Highest storey ever sold in the building: drives the height of its illustration.
            -- Precomputed (migration 025): computing it here probed all 38 yearly
            -- partitions per result, ~2 ms each (benchmarks/partition_experiment.py).
            LEFT JOIN gold.block_sale_facts h ON h.block_id = r.block_id
            ORDER BY r.rank
        """, {**params, "school_id": school_id}).fetchall()
    latency_ms = (time.perf_counter() - t0) * 1000

    # Logged AFTER the response is sent (BackgroundTasks), so logging never slows
    # down or breaks the search. Goes to MongoDB's time-series collection; skipped
    # while MongoDB is known to be down (app/db/mongo.py circuit breaker).
    if mongo.available():
        background.add_task(
            analytics.log_search, mongo.db, session_id=session_id or str(uuid.uuid4()), user_id=user_id,
            source=source, results_count=len(rows), latency_ms=latency_ms, on_unreachable=mongo.mark_down,
            filters={**{k: v for k, v in params.items() if k not in ("limit",) and v is not None},
                     "flat_type": params["flat_type"] or "ALL"})
    return {"params": params, "count": len(rows), "results": rows}


# Neighbourhood -> town, worked out by the database: each MRT/LRT station belongs to
# the town of most HDB blocks within 800 m of it (PostGIS, using the GiST index on
# block locations). So "Khatib" means YISHUN and "Tanah Merah" means BEDOK, without
# a hand-typed list. Computed once per API process; the stations rarely change.
PLACE_TOWN_SQL = """
    WITH st AS (
        SELECT m.station_name, ST_Centroid(ST_Collect(a.geog::geometry))::geography AS geog
        FROM silver.mrt_exit m JOIN silver.amenity a USING (amenity_id)
        GROUP BY m.station_name),
    near AS (
        SELECT st.station_name, b.town_name, count(*) AS blocks
        FROM st JOIN silver.v_block_location b ON ST_DWithin(b.location, st.geog, 800)
        GROUP BY st.station_name, b.town_name)
    SELECT DISTINCT ON (station_name) station_name, town_name, blocks
    FROM near ORDER BY station_name, blocks DESC
"""
_place_towns: dict[str, str] | None = None


def place_towns(conn) -> dict[str, str]:
    global _place_towns
    if _place_towns is None:
        _place_towns = {r["station_name"].upper(): r["town_name"] for r in conn.execute(PLACE_TOWN_SQL)
                        if r["blocks"] >= 20 and not re.search(r"\d", r["station_name"])
                        and r["station_name"].upper() not in jevai.NOT_PLACES
                        and r["station_name"].lower() not in jevai.HUB_WORDS}   # "one-north" is a workplace
    return _place_towns


class NLQuery(BaseModel):
    query: str = Field(..., min_length=3, max_length=300, examples=["4-room under 600k in Tampines, near MRT, work at one-north"])
    limit: int = Field(30, ge=1, le=100)


@router.post("/search/nl")
def natural_language_search(
    body: NLQuery,
    background: BackgroundTasks,
    user_id: int | None = Depends(optional_user),
    x_session_id: str | None = Header(None, description="random id the frontend keeps per browser"),
):
    """JevAI: a sentence -> the same parameters as /search/rank -> the same ranking.

    The AI only fills in the search form (app/services/jevai.py); gold.rank_blocks()
    ranks. Jev (TypeSafe AI) reads the sentence when TYPESAFE_API_KEY is set; otherwise,
    or if the call fails, the rule-based reader does. `interpreted_by` says which one did.
    The search is logged with source "nl" (the analytics separate form and JevAI)."""
    with postgres.read() as conn:
        towns = [r["town_name"] for r in conn.execute("SELECT town_name FROM silver.town ORDER BY 1")]
        flat_types = [r["name"] for r in conn.execute("SELECT name FROM silver.flat_type ORDER BY 1")]
        hubs = {r["name"]: r["hub_id"] for r in conn.execute("SELECT hub_id, name FROM silver.employment_hub")}
        places = place_towns(conn)
        schools = {r["school_key"]: r["name"] for r in conn.execute("SELECT school_key, name FROM silver.v_primary_school")}
    fallback = None
    rules = jevai.read_with_rules(body.query, towns, flat_types, list(hubs), places, schools)
    try:
        raw = jevai.merge(jevai.read_with_jev(body.query, towns, flat_types, list(hubs), places), rules)
        by = "jev"
    except Exception as e:                    # noqa: BLE001 - any failure: the rules still answer
        raw, by = rules, "rules"
        fallback = "no API key set" if "TYPESAFE_API_KEY" in str(e) else type(e).__name__
        if fallback != "no API key set":
            log.warning("JevAI: Jev unavailable (%s: %s); used the rule-based reader", type(e).__name__, e)
    params = jevai.to_params(raw, towns, flat_types, hubs, schools)
    params["limit"] = body.limit
    result = run_rank(params, background, user_id, x_session_id, source="nl")
    return {"query": body.query, "understood": jevai.describe(params, {v: k for k, v in hubs.items()}, schools),
            "interpreted_by": by, "fallback_reason": fallback, **result}


# ---------------------------------------------------------------- lookups for dropdowns

@router.get("/towns")
def towns():
    with postgres.read() as conn:
        return conn.execute("SELECT town_id, town_name FROM silver.town ORDER BY town_name").fetchall()


@router.get("/flat-types")
def flat_types():
    with postgres.read() as conn:
        return conn.execute("SELECT flat_type_id, name FROM silver.flat_type ORDER BY name").fetchall()


@router.get("/schools")
def schools():
    """Primary schools, for the "near a school" filter (migration 029)."""
    with postgres.read() as conn:
        # school_key is stable across reloads (migration 033); use it in searches and links.
        return conn.execute("SELECT school_key, name FROM silver.v_primary_school ORDER BY name").fetchall()


@router.get("/hubs")
def hubs():
    with postgres.read() as conn:
        # Commute times are estimates by MRT (migration 028); station_name says which station anchors the hub.
        return conn.execute("SELECT hub_id, name, station_name FROM silver.employment_hub ORDER BY hub_id").fetchall()
