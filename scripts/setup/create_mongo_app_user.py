"""Create (or update) the API's MongoDB user with least privilege. Run once per machine.

Usage (repo root, MongoDB running, venv active):
    python scripts/setup/create_mongo_app_user.py

The MongoDB counterpart of Postgres' rooflens_app role (migration 018).
A custom role `rooflensApp` grants only what the API needs:

    read      every collection in the database
    write     reviews (insert / update / delete)
              block_profiles (update only: the review summary)
              search_events (insert only: logging)
    nothing   on amenities and market_snapshots (projections owned by the sync
              job), no dropping, no index or validator changes, no other databases

Limitation worth stating in the report: MongoDB privileges stop at the
collection. The app may update block_profiles, but MongoDB cannot restrict that
to the `reviews` field the way Postgres' column-level privileges restrict
app_user. Field ownership (consistency Rule 3) is therefore enforced by the code
(backend/app/services/reviews.py only writes `reviews.*`), not by the server.

Credentials: APP_MONGO_USER / APP_MONGO_PASSWORD from the git-ignored .env.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from pymongo import MongoClient

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

db_name = os.environ["MONGO_DB"]
user = os.getenv("APP_MONGO_USER", "rooflens_app")
password = os.getenv("APP_MONGO_PASSWORD")
if not password or password.startswith("change_me"):
    sys.exit("Set APP_MONGO_PASSWORD in .env to a real password first.")

admin_uri = (f"mongodb://{os.environ['MONGO_ROOT_USER']}:{os.environ['MONGO_ROOT_PASSWORD']}"
             f"@{os.getenv('MONGO_HOST', 'localhost')}:{os.getenv('MONGO_PORT', '27017')}/"
             f"?authSource=admin&directConnection=true")
db = MongoClient(admin_uri)[db_name]


def on(collection: str, *actions: str) -> dict:
    return {"resource": {"db": db_name, "collection": collection}, "actions": list(actions)}


privileges = [
    on("", "find"),                                     # "" = every (non-system) collection
    on("reviews", "insert", "update", "remove"),
    on("block_profiles", "update"),
    on("search_events", "insert"),
    # A time-series collection is a view over an internal bucket collection;
    # grant on both so inserts and reads work on every 7.x patch release.
    on("system.buckets.search_events", "find", "insert"),
]

existing_roles = {r["role"] for r in db.command("rolesInfo", 1)["roles"]}
if "rooflensApp" in existing_roles:
    db.command("updateRole", "rooflensApp", privileges=privileges, roles=[])
    print("updated role rooflensApp")
else:
    db.command("createRole", "rooflensApp", privileges=privileges, roles=[])
    print("created role rooflensApp")

existing_users = {u["user"] for u in db.command("usersInfo", 1)["users"]}
if user in existing_users:
    db.command("updateUser", user, pwd=password, roles=["rooflensApp"])
    print(f"updated user {user}")
else:
    db.command("createUser", user, pwd=password, roles=["rooflensApp"])
    print(f"created user {user}")

print(f"The API connects as {user} with authSource={db_name} (the user lives in the {db_name} database).")
