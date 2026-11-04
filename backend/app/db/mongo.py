"""MongoDB client (one per process; pymongo keeps its own connection pool).

directConnection=true: MongoDB runs as a single-node replica set whose member
is named localhost:27017 (docker-compose.yml). Connecting directly skips replica
set discovery, which would otherwise try to reach that name.

When MongoDB is down
--------------------
Every MongoDB call would wait serverSelectionTimeoutMS (3 s) before failing.
A circuit breaker avoids paying that on every request: the first failure marks
MongoDB down for COOLDOWN seconds, and during that time calls skip MongoDB at
once. After the cooldown the next call tries again ("half-open"); a success
closes the breaker.

What happens instead depends on the data:
  * read-model pages (building page, nearby amenities, price trend) are answered
    from PostgreSQL, which holds the source data the documents were built from
    (first_available below);
  * data that lives ONLY in MongoDB (reviews, search analytics) gets a fast
    503 "database_unavailable" (require below);
  * search logging is skipped (it is best-effort by design).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import TypeVar

from fastapi import Response
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure

from app.config import settings

log = logging.getLogger("rooflens.mongo")

client = MongoClient(
    f"mongodb://{settings.mongo_user}:{settings.mongo_password}@{settings.mongo_host}:{settings.mongo_port}/"
    f"?authSource={settings.mongo_db}&directConnection=true",
    serverSelectionTimeoutMS=3000,     # fail fast if MongoDB is down
    connectTimeoutMS=2000,
    tz_aware=True,
)
db = client[settings.mongo_db]

COOLDOWN = 15.0                        # seconds to skip MongoDB after a connection failure
_down_until = 0.0


class MongoUnavailable(ConnectionFailure):
    """Raised without contacting MongoDB while the breaker is open (-> HTTP 503)."""


def available() -> bool:
    return time.monotonic() >= _down_until


def mark_down(err: Exception | None = None) -> None:
    global _down_until
    if available():                    # log once per outage, not once per request
        log.warning("MongoDB unreachable%s; skipping it for %.0f s",
                    f" ({type(err).__name__})" if err else "", COOLDOWN)
    _down_until = time.monotonic() + COOLDOWN


def mark_up() -> None:
    global _down_until
    _down_until = 0.0


def require() -> None:
    """FastAPI dependency for endpoints whose data lives only in MongoDB:
    answer 503 immediately while MongoDB is known to be down."""
    if not available():
        raise MongoUnavailable("MongoDB is not reachable")


T = TypeVar("T")


def first_available(from_mongo: Callable[[], T], from_pg: Callable[[], T], response: Response | None = None) -> T:
    """Answer from MongoDB's read model; if MongoDB cannot be reached, answer the
    same question from PostgreSQL. The X-Data-Source header says which one did."""
    if available():
        try:
            out = from_mongo()
            if response is not None:
                response.headers["X-Data-Source"] = "mongodb"
            return out
        except ConnectionFailure as e:      # server selection timeout, network error, ...
            mark_down(e)
    if response is not None:
        response.headers["X-Data-Source"] = "postgres-fallback"
    return from_pg()
