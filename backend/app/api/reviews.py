"""Reviews and analytics: MongoDB.

The endpoints are thin: app/services/reviews.py does each write as one
multi-document transaction, app/services/analytics.py runs the pipelines.

Deliberately NOT validated here: rating range, number of tags, text length.
MongoDB's $jsonSchema validator enforces them, so "rating 6" comes back as a
400 from the database itself (a useful demo, and one rule in one place).
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel

from app.auth import account_locked, current_user
from app.db import mongo
from app.services import analytics, reviews

# Reviews and analytics live only in MongoDB: while it is known to be down, answer
# 503 at once instead of waiting 3 s per request (circuit breaker, app/db/mongo.py).
router = APIRouter(prefix="/api", tags=["reviews & analytics"], dependencies=[Depends(mongo.require)])


class ReviewIn(BaseModel):
    rating: int
    aspects: dict[str, int] | None = None     # free-form: {"noise": 5, "transport": 4}
    tags: list[str] | None = None
    text: str | None = None


class ReviewUpdate(BaseModel):
    rating: int | None = None
    aspects: dict[str, int] | None = None
    tags: list[str] | None = None
    text: str | None = None


@router.get("/blocks/{block_id}/reviews")
def list_reviews(block_id: int, sort: Literal["recent", "helpful"] = "recent", page: int = Query(1, ge=1)):
    return reviews.list_reviews(mongo.db, block_id=block_id, sort=sort, page=page)


@router.post("/blocks/{block_id}/reviews", status_code=201)
def add_review(block_id: int, body: ReviewIn, user_id: int = Depends(current_user)):
    """Transaction: insert the review + update the building's summary.
    Second review by the same user -> 409 (unique index); rating 6 -> 400 (validator);
    unknown building -> 404, and the inserted review is rolled back."""
    with account_locked(user_id):           # an account deletion can't slip in before the write
        review_id = reviews.add_review(mongo.client, mongo.db, user_id=user_id, block_id=block_id,
                                       **body.model_dump(exclude_none=True))
    return {"review_id": review_id}


@router.patch("/reviews/{review_id}", status_code=204)
def update_review(review_id: str, body: ReviewUpdate, user_id: int = Depends(current_user)):
    with account_locked(user_id):
        reviews.update_review(mongo.client, mongo.db, user_id=user_id, review_id=review_id,
                              **body.model_dump(exclude_none=True))
    return Response(status_code=204)


@router.delete("/reviews/{review_id}", status_code=204)
def delete_review(review_id: str, user_id: int = Depends(current_user)):
    reviews.delete_review(mongo.client, mongo.db, user_id=user_id, review_id=review_id)
    return Response(status_code=204)


@router.post("/reviews/{review_id}/helpful")
def helpful(review_id: str, user_id: int = Depends(current_user)):
    """One vote per user, in one atomic update: concurrent clicks are never lost,
    and a second click by the same user does not count again."""
    with account_locked(user_id):           # the vote stores the user id in helpful_by
        return {"helpful_votes": reviews.mark_helpful(mongo.db, review_id=review_id, user_id=user_id)}


@router.get("/reviews/search")
def search_reviews(q: str = Query(..., min_length=2)):
    """Full-text search over review text and tags (MongoDB text index)."""
    return reviews.search_reviews(mongo.db, q=q)


# ---------------------------------------------------------------- analytics

@router.get("/analytics/searches")
def search_insights(days: int = Query(7, ge=1, le=90)):
    """Top towns, budget bands, searches per day, form vs JevAI: one $facet pipeline
    over the time-series collection (events older than 90 days expire by TTL)."""
    return analytics.search_summary(mongo.db, days=days)


@router.get("/analytics/reviews")
def review_insights(town: str | None = None):
    """Average rating per aspect, across a variable structure ($objectToArray)."""
    return analytics.review_aspects(mongo.db, town=town)
