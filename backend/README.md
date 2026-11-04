# RoofLens SG API (FastAPI)

Thin layer over the databases: the ranking, validation, privileges and
row-level security all live in PostgreSQL and MongoDB. Every endpoint, with
its parameters and responses, is listed at http://localhost:8000/docs while the
API runs.

## Run

From the repo root, with both databases up and the venv active:

```bash
pip install -r backend/requirements.txt
uvicorn app.main:app --reload --app-dir backend
```

Open http://localhost:8000/docs for interactive documentation (try every endpoint there).

`.env` must contain `APP_PG_USER/APP_PG_PASSWORD` (migration 018 +
`scripts/setup/set_app_password.py`), `APP_MONGO_USER/APP_MONGO_PASSWORD`
(`scripts/setup/create_mongo_app_user.py`) and `JWT_SECRET`.

## Layout

| Path | What |
|---|---|
| `app/main.py` | app, CORS, startup/shutdown, `/api/health` |
| `app/config.py` | settings from `.env` |
| `app/db/postgres.py` | connection pool; `read()` and `as_user(user_id)` (row-level security) |
| `app/db/mongo.py` | MongoDB client (single-node replica set, `directConnection=true`) |
| `app/errors.py` | database errors → HTTP status + `{error, detail}` |
| `app/auth.py` | login tokens; `current_user` / `optional_user` dependencies |
| `app/api/*.py` | routes (search, buildings, …) |
| `app/services/*.py` | MongoDB reference code: reviews (transactions), analytics (pipelines) |
| `app/services/jevai.py` | JevAI: a typed sentence → the search filters (Jev by TypeSafe AI, or keyword rules without a key) |

## Tests

Each test file runs the API in-process against the real databases and prints a
PASS/FAIL line per check (repo root, venv active, both databases loaded):

| Test | Checks | What it proves |
|---|---|---|
| `01_read_endpoints.py` | 44 | ranking, filters, JevAI, building pages; MongoDB and PostGIS give the same answers |
| `02_write_endpoints.py` | 43 | accounts, watchlist, saved searches, reviews: each rule is refused by the database (409, 400, 404) and row-level security keeps users apart |
| `03_marketplace.py` | 27 | 10 buyers booking one slot at once: exactly one wins; offers and accepting under concurrency |
| `04_insights.py` | 15 | the OLAP cube equals the live GROUP BY; roll-up and drill-down add up |
| `05_resilience.py` | 22 | stops each database container and checks the API answers 503 fast, falls back, and recovers (needs Docker) |

```bash
for t in backend/tests/0*.py; do python "$t" || break; done
```
