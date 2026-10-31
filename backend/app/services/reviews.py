"""Review write path (MongoDB): the reference implementation the API calls.

Why this module exists: a review lives in TWO places, and they must agree.
    reviews                      one document per review (MongoDB owns it)
    block_profiles.reviews       the building's summary: count, rating_sum and the
                                 3 latest reviews (subset pattern), shown on the
                                 building page without reading the reviews collection
Every change therefore writes two documents. Each function here does both inside
ONE multi-document transaction (needs the replica set, see docker-compose.yml):
either both writes happen or neither does.

Rules from docs/database-design/mongodb-design.md:
    Rule 3  this module writes only `reviews.*` inside block_profiles
            (the sync job owns every other field)
    Rule 6  the building must exist: checked INSIDE the transaction, after the
            insert, so a missing building rolls the insert back
    Rule 7  reconcile_review_summaries() recomputes summaries from the reviews
            and reports (optionally fixes) any drift

The API should call these functions and translate ReviewError.status to HTTP.
`user_id` must come from the logged-in session, never from the request body.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import MongoClient, ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, WriteError

RECENT = 3            # embedded latest reviews (must match the validator's maxItems)
SNIPPET_CHARS = 200


@dataclass
class ReviewError(Exception):
    code: str          # machine-readable, e.g. "duplicate_review"
    status: int        # HTTP status for the API
    detail: str

    def __str__(self) -> str:
        return f"{self.status} {self.code}: {self.detail}"


# ---------------------------------------------------------------- helpers

def _snippet(r: dict) -> dict:
    return {"review_id": r["_id"], "user_id": r["user_id"], "rating": r["rating"],
            "text": (r.get("text") or "")[:SNIPPET_CHARS], "created_at": r["created_at"]}


def _latest(db: Database, block_id: int, session) -> list[dict]:
    """The building's newest visible reviews, read inside the transaction
    (so it already sees this transaction's own writes)."""
    cur = (db.reviews.find({"block_id": block_id, "status": "visible"}, session=session)
           .sort([("created_at", -1), ("_id", -1)]).limit(RECENT))   # _id breaks same-millisecond ties
    return [_snippet(r) for r in cur]


def _oid(review_id: str) -> ObjectId:
    try:
        return ObjectId(review_id)
    except (InvalidId, TypeError):
        raise ReviewError("not_found", 404, "no such review") from None


def _run(client: MongoClient, fn):
    """Run fn(session) in a transaction and translate database errors.
    with_transaction retries automatically on transient errors (e.g. a write
    conflict with a concurrent review on the same building) and aborts on any
    other exception, undoing every write made so far."""
    try:
        with client.start_session() as s:
            return s.with_transaction(fn)
    except DuplicateKeyError:
        raise ReviewError("duplicate_review", 409, "you have already reviewed this building") from None
    except WriteError as e:
        if e.code == 121:                       # document failed $jsonSchema validation
            info = e.details.get("errInfo") or e.details.get("errmsg", "")
            raise ReviewError("invalid_review", 400, str(info)[:800]) from None
        raise


# ---------------------------------------------------------------- write path

def add_review(client: MongoClient, db: Database, *, user_id: int, block_id: int, rating: int,
               aspects: dict | None = None, tags: list | None = None, text: str | None = None) -> str:
    """Insert a review and update the building's summary atomically. Returns the review id."""
    doc = {"block_id": int(block_id), "user_id": int(user_id), "rating": rating,
           "created_at": datetime.now(timezone.utc), "status": "visible", "helpful_votes": 0}
    if aspects:
        doc["aspects"] = aspects
    if tags:
        doc["tags"] = tags
    if text:
        doc["text"] = text

    def txn(s):
        # Insert first: the validator (rating 1-5, aspects, tags...) and the unique
        # (user_id, block_id) index reject bad or duplicate reviews here.
        doc["_id"] = db.reviews.insert_one(doc, session=s).inserted_id
        res = db.block_profiles.update_one(
            {"_id": doc["block_id"]},
            {"$inc": {"reviews.count": 1, "reviews.rating_sum": rating},
             # Newest first, keep only RECENT: $position + $slice maintain the subset pattern.
             "$push": {"reviews.recent": {"$each": [_snippet(doc)], "$position": 0, "$slice": RECENT}}},
            session=s)
        if res.matched_count == 0:
            # Rule 6: unknown building. Raising aborts the transaction, so the
            # review inserted above is rolled back as well.
            raise ReviewError("block_not_found", 404, f"building {block_id} does not exist")
        return str(doc["_id"])

    return _run(client, txn)


def update_review(client: MongoClient, db: Database, *, user_id: int, review_id: str, rating: int | None = None,
                  aspects: dict | None = None, tags: list | None = None, text: str | None = None) -> None:
    """Edit your own review; keeps rating_sum and the embedded latest reviews correct."""
    rid = _oid(review_id)
    changes = {k: v for k, v in {"rating": rating, "aspects": aspects, "tags": tags, "text": text}.items()
               if v is not None}
    if not changes:
        raise ReviewError("nothing_to_update", 400, "no fields given")

    def txn(s):
        old = db.reviews.find_one({"_id": rid, "user_id": int(user_id)}, session=s)
        if old is None:                     # missing, or someone else's: same answer
            raise ReviewError("not_found", 404, "no such review")
        db.reviews.update_one({"_id": rid}, {"$set": changes}, session=s)
        db.block_profiles.update_one(
            {"_id": old["block_id"]},
            {"$inc": {"reviews.rating_sum": changes.get("rating", old["rating"]) - old["rating"]},
             "$set": {"reviews.recent": _latest(db, old["block_id"], s)}},
            session=s)

    _run(client, txn)


def delete_review(client: MongoClient, db: Database, *, user_id: int, review_id: str) -> None:
    """Delete your own review and take it out of the building's summary."""
    rid = _oid(review_id)

    def txn(s):
        old = db.reviews.find_one_and_delete({"_id": rid, "user_id": int(user_id)}, session=s)
        if old is None:
            raise ReviewError("not_found", 404, "no such review")
        db.block_profiles.update_one(
            {"_id": old["block_id"]},
            {"$inc": {"reviews.count": -1, "reviews.rating_sum": -old["rating"]},
             "$set": {"reviews.recent": _latest(db, old["block_id"], s)}},
            session=s)

    _run(client, txn)


def delete_user_reviews(client: MongoClient, db: Database, *, user_id: int) -> int:
    """All of a user's reviews, in ONE transaction (account deletion).
    Their helpful votes on other reviews are taken back too. Call this BEFORE deleting
    the user in Postgres. Returns how many reviews were deleted."""
    def txn(s):
        db.reviews.update_many({"helpful_by": int(user_id)},
                               {"$pull": {"helpful_by": int(user_id)}, "$inc": {"helpful_votes": -1}}, session=s)
        mine = list(db.reviews.find({"user_id": int(user_id)}, {"block_id": 1, "rating": 1}, session=s))
        if not mine:
            return 0
        db.reviews.delete_many({"user_id": int(user_id)}, session=s)
        per_block: dict[int, list[int]] = {}
        for r in mine:
            per_block.setdefault(r["block_id"], []).append(r["rating"])
        for block_id, ratings in per_block.items():
            db.block_profiles.update_one(
                {"_id": block_id},
                {"$inc": {"reviews.count": -len(ratings), "reviews.rating_sum": -sum(ratings)},
                 "$set": {"reviews.recent": _latest(db, block_id, s)}},
                session=s)
        return len(mine)

    return _run(client, txn)


def mark_helpful(db: Database, *, review_id: str, user_id: int) -> int:
    """One helpful vote per user. The filter (this user has not voted yet) and the
    update ($inc the count, $addToSet the voter) are applied to one document in one
    atomic step, so no transaction is needed: two users clicking at the same moment
    both count, and the same user clicking twice counts once. A vote on your own
    review does not count. Returns the total."""
    rid, uid = _oid(review_id), int(user_id)
    doc = db.reviews.find_one_and_update({"_id": rid, "status": "visible", "user_id": {"$ne": uid},
                                          "helpful_by": {"$ne": uid}},
                                         {"$inc": {"helpful_votes": 1}, "$addToSet": {"helpful_by": uid}},
                                         projection={"helpful_votes": 1}, return_document=ReturnDocument.AFTER)
    if doc is None:                                  # already voted, own review, or no such review
        doc = db.reviews.find_one({"_id": rid, "status": "visible"}, {"helpful_votes": 1})
        if doc is None:
            raise ReviewError("not_found", 404, "no such review")
    return doc["helpful_votes"]


# ---------------------------------------------------------------- reads

def list_reviews(db: Database, *, block_id: int, sort: str = "recent", page: int = 1, per_page: int = 10) -> list[dict]:
    """A page of a building's visible reviews. sort: 'recent' or 'helpful'."""
    order = ([("created_at", -1), ("_id", -1)] if sort == "recent"
             else [("helpful_votes", -1), ("created_at", -1), ("_id", -1)])
    cur = (db.reviews.find({"block_id": int(block_id), "status": "visible"}, {"helpful_by": 0})
           .sort(order).skip((max(page, 1) - 1) * per_page).limit(per_page))
    return [{**r, "_id": str(r["_id"])} for r in cur]


def search_reviews(db: Database, *, q: str, limit: int = 20) -> list[dict]:
    """Full-text search over review text and tags (text index), best matches first."""
    cur = (db.reviews.find({"$text": {"$search": q}, "status": "visible"},
                           {"score": {"$meta": "textScore"}, "block_id": 1, "rating": 1, "text": 1, "tags": 1})
           .sort([("score", {"$meta": "textScore"})]).limit(limit))
    return [{**r, "_id": str(r["_id"])} for r in cur]


# ---------------------------------------------------------------- Rule 7

def reconcile_review_summaries(db: Database, *, fix: bool = False) -> list[dict]:
    """Recompute every building's review summary from `reviews` and compare it
    with block_profiles.reviews. Returns the buildings that drifted; with
    fix=True, overwrites their summaries with the recomputed values."""
    actual = {r["_id"]: r for r in db.reviews.aggregate([
        {"$match": {"status": "visible"}},
        {"$group": {"_id": "$block_id", "count": {"$sum": 1}, "rating_sum": {"$sum": "$rating"}}},
    ])}
    stored = {d["_id"]: d.get("reviews", {}) for d in db.block_profiles.find(
        {"$or": [{"reviews.count": {"$gt": 0}}, {"_id": {"$in": list(actual)}}]}, {"reviews": 1})}
    drift = []
    for block_id in set(actual) | set(stored):
        want = actual.get(block_id, {"count": 0, "rating_sum": 0})
        have = stored.get(block_id, {})
        if (have.get("count", 0), have.get("rating_sum", 0)) != (want["count"], want["rating_sum"]):
            drift.append({"block_id": block_id, "stored": {"count": have.get("count", 0),
                          "rating_sum": have.get("rating_sum", 0)},
                          "actual": {"count": want["count"], "rating_sum": want["rating_sum"]}})
            if fix:
                db.block_profiles.update_one({"_id": block_id}, {"$set": {
                    "reviews.count": want["count"], "reviews.rating_sum": want["rating_sum"],
                    "reviews.recent": _latest(db, block_id, None)}})
    return drift
