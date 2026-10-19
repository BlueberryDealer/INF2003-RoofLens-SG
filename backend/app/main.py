"""RoofLens SG API.

Run (repo root, venv active, both databases up):
    uvicorn app.main:app --reload --app-dir backend
Then open http://localhost:8000/docs for interactive documentation.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import errors
from app.api import blocks, insights, market, reviews, search, users
from app.config import settings
from app.db import mongo, postgres


@asynccontextmanager
async def lifespan(_: FastAPI):
    postgres.pool.open(wait=True, timeout=10)     # fail at startup, not on the first request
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
def health():
    """Checks both databases and reports which account the API is using."""
    with postgres.read() as conn:
        pg = conn.execute("SELECT current_user AS role, "
                          "(SELECT count(*) FROM gold.block_recent_stats) AS ranked_rows").fetchone()
    mongo.client.admin.command("ping")
    return {"status": "ok", "postgres": pg,
            "mongodb": {"user": settings.mongo_user, "block_profiles": mongo.db.block_profiles.estimated_document_count()}}
