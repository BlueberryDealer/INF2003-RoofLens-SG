"""Tests: review transactions, analytics pipelines and the app user's privileges.

Usage (repo root, MongoDB running as a replica set, app user created, venv active):
    python database/mongodb/tests/02_reviews_and_privileges.py

Every operation under test runs AS THE APP USER (APP_MONGO_USER), the way the API
will. The root user is only used to pick a test building, inspect results and
clean up. Test reviews use user_id >= 990000 and test searches the session id
"test-session"; both are removed at the end, and the building's review summary
is checked to be back where it started.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import OperationFailure

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "backend"))
from app.services import analytics, reviews                       # noqa: E402
from app.services.reviews import ReviewError                      # noqa: E402

load_dotenv(REPO_ROOT / ".env")
HOST = f"{os.getenv('MONGO_HOST', 'localhost')}:{os.getenv('MONGO_PORT', '27017')}"
DB = os.environ["MONGO_DB"]
root_client = MongoClient(f"mongodb://{os.environ['MONGO_ROOT_USER']}:{os.environ['MONGO_ROOT_PASSWORD']}"
                          f"@{HOST}/?authSource=admin&directConnection=true")
app_client = MongoClient(f"mongodb://{os.getenv('APP_MONGO_USER', 'rooflens_app')}:{os.environ['APP_MONGO_PASSWORD']}"
                         f"@{HOST}/?authSource={DB}&directConnection=true")
root, app = root_client[DB], app_client[DB]

if not root_client.admin.command("hello").get("setName"):
    sys.exit("MongoDB is not running as a replica set: transactions need it. "
             "Recreate the container with the new docker-compose.yml (see the README step).")

results: list[tuple[bool, str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((bool(cond), name, detail))


def expect_error(name: str, fn, status: int | None = None, mongo_code: int | None = None) -> None:
    try:
        fn()
        results.append((False, name, "succeeded, but should have been refused"))
    except ReviewError as e:
        results.append((e.status == status, name, str(e)[:120]))
    except OperationFailure as e:
        results.append((e.code == mongo_code, name, f"code {e.code}: {str(e)[:100]}"))


U1, U2 = 990001, 990002
root.reviews.delete_many({"user_id": {"$gte": 990000}})
root.search_events.delete_many({"meta.session_id": "test-session"})
block = root.block_profiles.find_one({"location": {"$exists": True}}, {"address": 1, "reviews": 1})
B = block["_id"]
reviews.reconcile_review_summaries(root, fix=True)          # start from a consistent state
before = root.block_profiles.find_one({"_id": B})["reviews"]


def summary() -> dict:
    return root.block_profiles.find_one({"_id": B})["reviews"]


# ---------------------------------------------------------------- create
r1 = reviews.add_review(app_client, app, user_id=U1, block_id=B, rating=4,
                        aspects={"noise": 5, "transport": 4}, tags=["quiet", "near-mrt"],
                        text="Quiet block, short walk to the MRT.")
s = summary()
check("add: summary count +1 and rating_sum +4",
      (s["count"], s["rating_sum"]) == (before["count"] + 1, before["rating_sum"] + 4), str(s.get("count")))
check("add: newest review embedded first (subset pattern)", str(s["recent"][0]["review_id"]) == r1)

expect_error("second review by the same user -> 409 (unique index)",
             lambda: reviews.add_review(app_client, app, user_id=U1, block_id=B, rating=3), status=409)
expect_error("rating 6 -> 400 ($jsonSchema validator)",
             lambda: reviews.add_review(app_client, app, user_id=U2, block_id=B, rating=6), status=400)
expect_error("11 tags -> 400 ($jsonSchema validator)",
             lambda: reviews.add_review(app_client, app, user_id=U2, block_id=B, rating=3,
                                        tags=[f"t{i}" for i in range(11)]), status=400)
check("refused reviews left the summary unchanged", summary()["count"] == before["count"] + 1)

expect_error("unknown building -> 404",
             lambda: reviews.add_review(app_client, app, user_id=U2, block_id=-999, rating=3), status=404)
check("ROLLBACK: the review inserted before the 404 was undone",
      root.reviews.count_documents({"user_id": U2, "block_id": -999}) == 0,
      "insert happened first, then the transaction aborted")

r2 = reviews.add_review(app_client, app, user_id=U2, block_id=B, rating=2,
                        aspects={"noise": 2, "maintenance": 1}, text="Lifts often break down.")
s = summary()
check("second user: count +2, rating_sum +6 in total",
      (s["count"], s["rating_sum"]) == (before["count"] + 2, before["rating_sum"] + 6))
check("newest first in the embedded list", str(s["recent"][0]["review_id"]) == r2)

# ---------------------------------------------------------------- update / helpful
reviews.update_review(app_client, app, user_id=U1, review_id=r1, rating=5)
check("edit rating 4 -> 5: rating_sum +1", summary()["rating_sum"] == before["rating_sum"] + 7)
expect_error("editing someone else's review -> 404",
             lambda: reviews.update_review(app_client, app, user_id=U2, review_id=r1, rating=1), status=404)
check("helpful vote is an atomic $inc", reviews.mark_helpful(app, review_id=r1, user_id=U2) == 1)
check("the same user voting again does not count twice", reviews.mark_helpful(app, review_id=r1, user_id=U2) == 1)
check("list_reviews returns both, newest first",
      [r["_id"] for r in reviews.list_reviews(app, block_id=B)][:2] == [r2, r1])
check("text search finds the review by a word in it",
      any(r["_id"] == r2 for r in reviews.search_reviews(app, q="lifts")))

# ---------------------------------------------------------------- analytics
aspects = {a["aspect"]: a for a in analytics.review_aspects(app, town=block["address"]["town"])}
check("review_aspects averages a variable structure",
      aspects.get("noise", {}).get("reviews", 0) >= 2 and "maintenance" in aspects, str(list(aspects))[:80])
analytics.log_search(app, session_id="test-session", user_id=U1, source="form",
                     filters={"flat_type": "4 ROOM", "budget_max": 550000, "towns": ["TAMPINES"]},
                     results_count=12, latency_ms=3.2)
analytics.log_search(app, session_id="test-session", user_id=None, source="nl",
                     filters={"flat_type": "4 ROOM", "budget_max": 650000, "towns": ["BEDOK"]},
                     results_count=8, latency_ms=4.0)
check("app user can log searches (time-series insert)",
      root.search_events.count_documents({"meta.session_id": "test-session"}) == 2)
summ = analytics.search_summary(app, days=1)
check("search_summary $facet returns every section",
      all(k in summ for k in ("top_towns", "budget_bands", "per_day", "by_source", "flat_types")))
check("by_source separates form and JevAI searches",
      {"form", "nl"} <= {b["_id"] for b in summ.get("by_source", [])})

# ---------------------------------------------------------------- delete
reviews.delete_review(app_client, app, user_id=U1, review_id=r1)
s = summary()
check("delete: summary back to one test review",
      (s["count"], s["rating_sum"]) == (before["count"] + 1, before["rating_sum"] + 2))
check("deleted review removed from the embedded list",
      all(str(x["review_id"]) != r1 for x in s["recent"]))
check("Rule 7: reconciliation finds no drift", reviews.reconcile_review_summaries(root) == [])
check("account deletion removes all of a user's reviews in one transaction",
      reviews.delete_user_reviews(app_client, app, user_id=U2) == 1)
s = summary()
check("summary back exactly where it started",
      (s["count"], s["rating_sum"]) == (before["count"], before["rating_sum"]))

# ---------------------------------------------------------------- least privilege
check("app user can read projections", app.amenities.find_one() is not None)
expect_error("app user cannot write amenities -> Unauthorized (13)",
             lambda: app.amenities.insert_one({"type": "test"}), mongo_code=13)
# (Harmless targets: if a privilege were wrongly granted, nothing real is changed.)
expect_error("app user cannot change market_snapshots -> 13",
             lambda: app.market_snapshots.update_one({"_id": "no-such-doc"}, {"$set": {"x": 1}}), mongo_code=13)
expect_error("app user cannot create collections -> 13",
             lambda: app.create_collection("zz_privilege_test"), mongo_code=13)
expect_error("app user cannot create indexes -> 13",
             lambda: app["zz_privilege_test"].create_index("x"), mongo_code=13)
expect_error("app user cannot read other databases -> 13",
             lambda: app_client["admin"].system.users.find_one(), mongo_code=13)

# ---------------------------------------------------------------- clean up
root.reviews.delete_many({"user_id": {"$gte": 990000}})
root.search_events.delete_many({"meta.session_id": "test-session"})
root["zz_privilege_test"].drop()

for ok, name, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   <- {detail}" if not ok and detail else ""))
passed = sum(ok for ok, _, _ in results)
print(f"\n{passed} passed, {len(results) - passed} failed")
sys.exit(0 if passed == len(results) else 1)
