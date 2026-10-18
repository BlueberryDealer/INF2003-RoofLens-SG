"""Search and ranking (api-spec section 2).

The ranking itself is ONE SQL function call, gold.rank_blocks(): window
functions turn each factor into a 0-100 score, comparable sales give the
affordability premium, and the function explains every result. The API only
validates the parameters and passes them on as bind parameters.
"""

from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query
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
    flat_type: str = Query(..., examples=["4 ROOM"]),
    budget_max: float = Query(..., gt=0, examples=[600000]),
    min_lease: int = Query(0, ge=0, le=99, description="minimum remaining lease in years"),
    towns: str | None = Query(None, description="comma-separated, e.g. TAMPINES,BEDOK"),
    hub_id: int | None = Query(None, description="commute factor: not implemented yet, reported under 'missing'"),
    w_affordability: float = weight(), w_commute: float = weight(), w_mrt: float = weight(),
    w_schools: float = weight(), w_food: float = weight(), w_green: float = weight(), w_lease: float = weight(),
    limit: int = Query(20, ge=1, le=100),
    user_id: int | None = Depends(optional_user),
    x_session_id: str | None = Header(None, description="random id the frontend keeps per browser"),
):
    town_list = [t.strip().upper() for t in towns.split(",") if t.strip()] if towns else None
    params = {"flat_type": flat_type.upper(), "budget_max": budget_max, "min_lease": min_lease,
              "towns": town_list, "hub_id": hub_id,
              "w_affordability": w_affordability, "w_commute": w_commute, "w_mrt": w_mrt,
              "w_schools": w_schools, "w_food": w_food, "w_green": w_green, "w_lease": w_lease,
              "limit": limit}
    t0 = time.perf_counter()
    with postgres.read() as conn:
        # Each parameter is cast to the type rank_blocks() declares. psycopg sends a
        # Python float as double precision and a small int as smallint, and Postgres
        # picks a function only on an exact type match (it will not silently turn
        # double precision into numeric, which could change the value).
        rows = conn.execute("""
            SELECT * FROM gold.rank_blocks(
                %(flat_type)s::text, %(budget_max)s::numeric, %(min_lease)s::int, %(towns)s::text[],
                %(hub_id)s::int,
                %(w_affordability)s::numeric, %(w_commute)s::numeric, %(w_mrt)s::numeric,
                %(w_schools)s::numeric, %(w_food)s::numeric, %(w_green)s::numeric, %(w_lease)s::numeric,
                3, %(limit)s::int)
        """, params).fetchall()
    latency_ms = (time.perf_counter() - t0) * 1000

    # Logged AFTER the response is sent (BackgroundTasks), so logging never slows
    # down or breaks the search. Goes to MongoDB's time-series collection.
    background.add_task(
        analytics.log_search, mongo.db, session_id=x_session_id or str(uuid.uuid4()), user_id=user_id,
        source="form", results_count=len(rows), latency_ms=latency_ms,
        filters={k: v for k, v in params.items() if k not in ("limit",) and v is not None})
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
        return conn.execute("SELECT hub_id, name FROM silver.employment_hub ORDER BY name").fetchall()
