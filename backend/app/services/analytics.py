"""Search logging and analytics (MongoDB aggregation pipelines): reference implementation.

    log_search()        one event per search into the time-series collection
                        `search_events` (compressed buckets, 90-day TTL)
    search_summary()    what people searched for: top towns, budget bands,
                        searches per day, form vs JevAI, in ONE $facet pipeline
    review_aspects()    average per-aspect rating, aggregating a VARIABLE structure:
                        each review may rate different aspects (noise, transport...)

The API calls these from /api/search/* (logging) and /api/analytics/* (reading).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from pymongo.database import Database
from pymongo.errors import ConnectionFailure

BUDGET_BANDS = [0, 400_000, 500_000, 600_000, 700_000, 800_000, 1_000_000]


def log_search(db: Database, *, session_id: str, user_id: int | None, source: str,
               filters: dict, results_count: int, latency_ms: float,
               on_unreachable: Callable[[Exception], None] | None = None) -> None:
    """Record one search. Call it AFTER the response is built; a logging failure
    must never fail the search itself, so errors are swallowed here.
    on_unreachable: told when MongoDB cannot be reached (the API's circuit breaker)."""
    try:
        db.search_events.insert_one({
            "ts": datetime.now(timezone.utc),
            # metaField: what identifies the series; MongoDB groups buckets by it
            "meta": {"session_id": session_id, "user_id": user_id, "source": source},
            "filters": filters,
            "results_count": int(results_count),
            "latency_ms": float(latency_ms),
        })
    except ConnectionFailure as e:
        if on_unreachable:
            on_unreachable(e)
    except Exception:                                  # noqa: BLE001 - logging is best-effort
        pass


def search_summary(db: Database, *, days: int = 7, top: int = 10) -> dict:
    """Several analyses over the same filtered events in one pass ($facet)."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    pipeline = [
        {"$match": {"ts": {"$gte": since}}},
        {"$facet": {
            "top_towns": [
                {"$unwind": "$filters.towns"},
                {"$group": {"_id": "$filters.towns", "searches": {"$sum": 1}}},
                {"$sort": {"searches": -1}}, {"$limit": top},
            ],
            "budget_bands": [
                {"$bucket": {"groupBy": "$filters.budget_max", "boundaries": BUDGET_BANDS,
                             "default": "1M+", "output": {"searches": {"$sum": 1}}}},
            ],
            "per_day": [
                {"$group": {"_id": {"$dateTrunc": {"date": "$ts", "unit": "day", "timezone": "Asia/Singapore"}},
                            "searches": {"$sum": 1}, "avg_latency_ms": {"$avg": "$latency_ms"}}},
                {"$sort": {"_id": 1}},
            ],
            "by_source": [
                {"$group": {"_id": "$meta.source", "searches": {"$sum": 1},
                            "avg_results": {"$avg": "$results_count"}}},
            ],
            "flat_types": [
                {"$group": {"_id": "$filters.flat_type", "searches": {"$sum": 1}}},
                {"$sort": {"searches": -1}},
            ],
        }},
    ]
    return next(db.search_events.aggregate(pipeline), {})


def review_aspects(db: Database, *, town: str | None = None) -> list[dict]:
    """Average rating per aspect, optionally for one town.
    Aspects are free-form keys ({"noise": 5, "transport": 4}), so $objectToArray
    turns each review's aspects into [{k, v}] rows that can be grouped."""
    pipeline: list[dict] = [{"$match": {"status": "visible", "aspects": {"$exists": True}}}]
    if town:
        pipeline += [
            # The town lives on the building, not the review: join to block_profiles.
            {"$lookup": {"from": "block_profiles", "localField": "block_id", "foreignField": "_id",
                         "pipeline": [{"$project": {"address.town": 1}}], "as": "block"}},
            {"$match": {"block.address.town": town.upper()}},
        ]
    pipeline += [
        {"$project": {"aspect": {"$objectToArray": "$aspects"}}},
        {"$unwind": "$aspect"},
        {"$group": {"_id": "$aspect.k", "avg_rating": {"$avg": "$aspect.v"}, "reviews": {"$sum": 1}}},
        {"$sort": {"reviews": -1, "_id": 1}},
        {"$project": {"_id": 0, "aspect": "$_id", "avg_rating": {"$round": ["$avg_rating", 2]}, "reviews": 1}},
    ]
    return list(db.reviews.aggregate(pipeline))
