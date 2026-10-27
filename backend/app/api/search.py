"""Search and ranking.

The ranking itself is ONE SQL function call, gold.rank_blocks(): window
functions turn each factor into a 0-100 score, comparable sales give the
affordability premium, and the function explains every result. The API only
validates the parameters and passes them on as bind parameters.
"""

from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from app.auth import optional_user
from app.db import mongo, postgres
from app.services import analytics

router = APIRouter(prefix="/api", tags=["search"])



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
    limit: int = Query(20, ge=1, le=100),
    user_id: int | None = Depends(optional_user),
    x_session_id: str | None = Header(None, description="random id the frontend keeps per browser"),
):
    if budget_min > budget_max:
        raise HTTPException(status_code=400, detail="budget_min cannot be more than budget_max")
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
              "limit": limit}
    t0 = time.perf_counter()
    with postgres.read() as conn:
        if hub_id is not None and not conn.execute(
                "SELECT 1 FROM silver.employment_hub WHERE hub_id = %s", (hub_id,)).fetchone():
            raise HTTPException(status_code=400, detail=f"unknown hub_id {hub_id} (see GET /api/hubs)")
        # Each parameter is cast to the type rank_blocks() declares. psycopg sends a
        # Python float as double precision and a small int as smallint, and Postgres
        # picks a function only on an exact type match (it will not silently turn
        # double precision into numeric, which could change the value).
        # The ranking, joined to each building's location and postal code for the map.
        rows = conn.execute("""
            SELECT r.*, l.postal_code, h.max_storey,
                   ST_Y(l.location::geometry) AS lat, ST_X(l.location::geometry) AS lng
            FROM gold.rank_blocks(
                %(flat_type)s::text, %(budget_max)s::numeric, %(min_lease)s::int, %(towns)s::text[],
                %(hub_id)s::int,
                %(w_affordability)s::numeric, %(w_commute)s::numeric, %(w_mrt)s::numeric,
                %(w_schools)s::numeric, %(w_food)s::numeric, %(w_green)s::numeric, %(w_lease)s::numeric,
                3, %(limit)s::int, %(budget_min)s::numeric) r
            LEFT JOIN silver.v_block_location l USING (block_id)
            -- Highest storey ever sold in the building: drives the height of its illustration.
            -- Precomputed (migration 025): computing it here probed all 38 yearly
            -- partitions per result, ~2 ms each (benchmarks/partition_experiment.py).
            LEFT JOIN gold.block_sale_facts h ON h.block_id = r.block_id
            ORDER BY r.rank
        """, params).fetchall()
    latency_ms = (time.perf_counter() - t0) * 1000

    # Logged AFTER the response is sent (BackgroundTasks), so logging never slows
    # down or breaks the search. Goes to MongoDB's time-series collection; skipped
    # while MongoDB is known to be down (app/db/mongo.py circuit breaker).
    if mongo.available():
        background.add_task(
            analytics.log_search, mongo.db, session_id=x_session_id or str(uuid.uuid4()), user_id=user_id,
            source="form", results_count=len(rows), latency_ms=latency_ms, on_unreachable=mongo.mark_down,
            filters={**{k: v for k, v in params.items() if k not in ("limit",) and v is not None},
                     "flat_type": params["flat_type"] or "ALL"})
    return {"params": params, "count": len(rows), "results": rows}


@router.post("/search/nl", status_code=501)
def natural_language_search():
    """JevAI: turns a sentence into the same parameters as /search/rank. Not built yet."""
    return JSONResponse(status_code=501, content={"error": "not_implemented",
                                                  "detail": "natural-language search is coming later"})


# ---------------------------------------------------------------- lookups for dropdowns

@router.get("/towns")
def towns():
    with postgres.read() as conn:
        return conn.execute("SELECT town_id, town_name FROM silver.town ORDER BY town_name").fetchall()


@router.get("/flat-types")
def flat_types():
    with postgres.read() as conn:
        return conn.execute("SELECT flat_type_id, name FROM silver.flat_type ORDER BY name").fetchall()


@router.get("/hubs")
def hubs():
    with postgres.read() as conn:
        # Commute times are estimates by MRT (migration 028); station_name says which station anchors the hub.
        return conn.execute("SELECT hub_id, name, station_name FROM silver.employment_hub ORDER BY hub_id").fetchall()
