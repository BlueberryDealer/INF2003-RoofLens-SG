"""MongoDB client (one per process; pymongo keeps its own connection pool).

directConnection=true: MongoDB runs as a single-node replica set whose member
is named localhost:27017 (docker-compose.yml). Connecting directly skips replica
set discovery, which would otherwise try to reach that name.
"""

from __future__ import annotations

from pymongo import MongoClient

from app.config import settings

client = MongoClient(
    f"mongodb://{settings.mongo_user}:{settings.mongo_password}@{settings.mongo_host}:{settings.mongo_port}/"
    f"?authSource={settings.mongo_db}&directConnection=true",
    serverSelectionTimeoutMS=3000,     # fail fast if MongoDB is down
    tz_aware=True,
)
db = client[settings.mongo_db]
