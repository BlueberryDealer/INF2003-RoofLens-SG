"""RoofLens SG API.

Run (repo root, venv active, both databases up):
    uvicorn app.main:app --reload --app-dir backend
Then open http://localhost:8000/docs for interactive documentation.
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from psycopg_pool import PoolTimeout
from pymongo.errors import PyMongoError

from app import errors
from app.api import blocks, insights, market, reviews, search, users
from app.config import settings
from app.db import mongo, postgres


log = logging.getLogger("rooflens.api")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        postgres.pool.open(wait=True, timeout=10)
    except PoolTimeout:
        # Start anyway: requests get a fast 503 and /api/health says what is down,
        # while the pool keeps reconnecting in the background. When Postgres comes
        # up the API works without being restarted.
        log.error("PostgreSQL not reachable at startup; starting degraded")
    yield
    postgres.pool.close()
    mongo.client.close()


app = FastAPI(title="RoofLens SG API", version="0.1", lifespan=lifespan,
              description="HDB resale decision support: PostgreSQL + PostGIS and MongoDB.")
app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins),
                   allow_methods=["*"], allow_headers=["*"])
errors.install(app)

app.include_router(search.router)
app.include_router(blocks.router)
app.include_router(users.router)
app.include_router(reviews.router)
app.include_router(market.router)
app.include_router(insights.router)


@app.get("/api/health", tags=["health"])
def health(response: Response):
    """Checks each database separately and says which features are affected.

    200 {"status": "ok"} when both answer; 503 "degraded" (one down) or "down"
    (both) otherwise. The frontend's status banner reads this. Errors are reported
    by type only, never with connection details."""
    def timed(fn):
        t0 = time.perf_counter()
        try:
            out = {"ok": True, **fn()}
        except (psycopg.Error, PoolTimeout, PyMongoError) as e:
            out = {"ok": False, "error": type(e).__name__}
        out["ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return out

    def pg():
        with postgres.read() as conn:
            return conn.execute("SELECT current_user AS role, "
                                "(SELECT count(*) FROM gold.block_recent_stats) AS ranked_rows").fetchone()

    def mg():
        mongo.client.admin.command("ping")             # a real ping, even while the breaker is open,
        mongo.mark_up()                                # so a recovered MongoDB is noticed at once
        return {"user": settings.mongo_user, "block_profiles": mongo.db.block_profiles.estimated_document_count()}

    checks = {"postgres": timed(pg), "mongodb": timed(mg)}
    if not checks["mongodb"]["ok"]:
        mongo.mark_down()
    up = [k for k, v in checks.items() if v["ok"]]
    status = "ok" if len(up) == 2 else "degraded" if up else "down"
    affected = []
    if not checks["postgres"]["ok"]:
        affected += ["search", "sales history", "accounts and watchlist", "listings, viewings and offers", "market explorer"]
    if not checks["mongodb"]["ok"]:
        affected += ["reviews", "search analytics"]
    if status != "ok":
        response.status_code = 503
        response.headers["Retry-After"] = "5"
    return {"status": status, "affected": affected, **checks}
