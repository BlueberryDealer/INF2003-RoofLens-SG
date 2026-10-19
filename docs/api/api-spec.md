# RoofLens SG: API spec (v1, for the backend and frontend)

This is the contract between the API and the databases. Every endpoint lists the
**database operation it performs** and the **database mechanism it demonstrates**,
because the marking rewards database work shown through the app (FAQ Q3: "the
front-end is able to demonstrate the database functions").

Read section 1 before writing any code: it lists the rules that keep the demo
safe and the report honest.

## 1. Ground rules

1. **The database does the work.** Ranking, medians, distances, validation and
   uniqueness already live in Postgres and MongoDB. The API calls them; it does not
   re-implement them in Python. If an endpoint needs logic that isn't in the
   database yet, raise it instead of writing it in the API.
2. **Parameterised queries only.** Never build SQL or Mongo filters with string
   formatting / f-strings from user input. psycopg: `cur.execute(sql, params)`.
3. **Connect as the app role, never as `rooflens` (superuser).** Migration 018
   adds a least-privilege Postgres role and a MongoDB app user; credentials go in
   `.env` (`APP_PG_USER`, `APP_PG_PASSWORD`, `APP_MONGO_USER`, `APP_MONGO_PASSWORD`).
   Until 018 lands, use the superuser locally, but read the names from config so
   switching is one line.
4. **Who owns what** (from `docs/database-design/mongodb-design.md`, Rule 1):

   | Data | Written to | Read from |
   |---|---|---|
   | Sales, buildings, amenities (ingested) | pipeline only (never the API) | Postgres `gold`/`silver`, MongoDB projections |
   | Users, watchlist, saved searches | **Postgres `app` schema** | Postgres |
   | Reviews | **MongoDB `reviews`** (+ summary in `block_profiles.reviews`) | MongoDB |
   | Search events | **MongoDB `search_events`** | MongoDB (analytics) |

   The API must never write to `silver`, `gold`, or the projected fields of
   `block_profiles`, `amenities`, `market_snapshots`.
5. **`user_id` always comes from the logged-in session**, never from the request
   body (consistency Rule 6).
6. **Map database errors to HTTP codes** (section 7) instead of catching and
   hiding them. A rejected duplicate review returning 409 *is* a demo of a unique index.

Suggested stack (matches the existing Python scripts): **FastAPI** + psycopg 3
(`psycopg_pool` for a connection pool) + pymongo; **React (Vite)** frontend.
FastAPI also generates interactive docs at `/docs`, which is handy in the video.

## 2. Search and ranking (Postgres)

### `GET /api/search/rank`
Ranked buildings for a buyer's criteria.

| Query param | Type | Default | Maps to `gold.rank_blocks(...)` |
|---|---|---|---|
| `flat_type` | text | all | `p_flat_type` (e.g. `4 ROOM`; omit or `ALL` = all flat types, migration 020) |
| `budget_max` | number, required | – | `p_budget_max` |
| `budget_min` | number | 0 | `p_budget_min` (migration 019; 400 if above `budget_max`) |
| `min_lease` | int | 0 | `p_min_lease` (remaining years) |
| `towns` | comma list | all | `p_towns` (text array) |
| `hub_id` | int | none | `p_hub_id` (commute not implemented yet: ignored, reported under `missing`) |
| `w_affordability`, `w_commute`, `w_mrt`, `w_schools`, `w_food`, `w_green`, `w_lease` | number 0–5 | 1 | the weights |
| `limit` | int 1–100 | 20 | `p_limit` |

```sql
SELECT * FROM gold.rank_blocks(%(flat_type)s, %(budget_max)s, %(min_lease)s, %(towns)s,
       %(hub_id)s, %(w_affordability)s, %(w_commute)s, %(w_mrt)s, %(w_schools)s,
       %(w_food)s, %(w_green)s, %(w_lease)s, 3, %(limit)s);
```

Response: list of `{rank, block_id, town, address, txn_count, median_price,
premium_pct, remaining_lease, total_score, scores{...}, strengths[], weakness, missing[]}`.
Show `strengths`/`weakness` on each result card: the explanation is a feature.

After responding, log the search (section 6, `source: "form"`).

**Demonstrates:** a set-returning SQL function over materialized views; window
functions (percent rank) for scoring; comparable-sales premium; PostGIS
nearest-amenity distances precomputed in gold.

### `POST /api/search/nl` (JevAI, built later by Mowli)
Body `{ "query": "4-room under 600k near MRT, good schools" }`. Returns
`{ "params": {...same fields as /search/rank...}, "results": [...] }`.
The model only produces `params` (validated against the same schema); results
come from `gold.rank_blocks`. **Until it exists, return 501.** Reserve the route
and a text box in the UI.

### Lookup lists (for dropdowns)
| Endpoint | Query |
|---|---|
| `GET /api/towns` | `SELECT town_id, town_name FROM silver.town ORDER BY town_name` |
| `GET /api/flat-types` | `SELECT flat_type_id, name FROM silver.flat_type ORDER BY name` |
| `GET /api/hubs` | `SELECT hub_id, name FROM silver.employment_hub ORDER BY name` |

## 3. Buildings

### `GET /api/blocks/{block_id}` (MongoDB)
`db.block_profiles.find_one({"_id": block_id})`. One document holds address,
lease, `remaining_lease_years`, `price_summary[]` per flat type,
`amenities.nearest_m{mrt, school, hawker, park}`, `location`, and
`reviews{count, rating_sum, recent[≤3]}`. Average rating = `rating_sum / count`
(compute in the API; 0 reviews → `null`). 404 if missing.

**Demonstrates:** the document read model (extended-reference, computed and
subset patterns): one indexed lookup instead of a 6-table join.

### `GET /api/blocks/{block_id}/sales?months=24` (Postgres)
Recent individual sales for the building, from the normalised tables:
```sql
SELECT sale_month, flat_type, flat_model, storey_low, storey_high,
       floor_area_sqm, resale_price, price_per_sqm, remaining_lease_years
FROM silver.v_resale_detail
WHERE block_id = %(block_id)s
  AND sale_month > (SELECT max(sale_month) FROM silver.resale_transaction) - make_interval(months => %(months)s)
ORDER BY sale_month DESC;
```
**Demonstrates:** a view over the snowflake joins; derived attributes computed in
the view; the 017 indexes.
(`v_resale_detail` doesn't expose `block_id` yet; migration 018 appends it to the
view. Until then, filter with `JOIN silver.resale_transaction USING (txn_id)`.)

### `GET /api/blocks/{block_id}/nearby?type=mrt&radius=800` (MongoDB)
`$geoNear` on `amenities` from the building's `location`, filtered by `type`,
`maxDistance` = radius (m, max 2000), returning name and distance.
**Demonstrates:** 2dsphere index and geospatial aggregation.

Optional `engine=pg` runs the PostGIS equivalent (`ST_DWithin` + `ORDER BY <->`)
so the demo can show both engines answering the same question (the benchmark's
`mrt_800m` workload has both queries: copy them from `benchmarks/run_benchmark.py`).

### `GET /api/market/trend?town=TAMPINES&flat_type=4%20ROOM&years=10` (MongoDB)
Read the yearly buckets: `db.market_snapshots.find({town, flat_type, year: {$gte: Y}}).sort("year", 1)`
and flatten `months[]`. Optional `engine=pg` reads `gold.market_monthly` (see
`SQL_TREND_GOLD` in `benchmarks/run_benchmark.py`).
**Demonstrates:** the bucket pattern (10 documents instead of 120 rows).

## 4. Users and watchlist (Postgres `app` schema, CRUD)

Tables are in **migration 018** (`database/postgres/migrations/018_app_schema_and_roles.sql`;
summary below). Tests showing every rule enforced: `database/postgres/tests/01_app_security_checks.sql`.

**Required in every request that touches `app` tables: tell Postgres who the user is.**
Row-level security hides and protects other users' rows, but only if the
transaction carries the user id:

```python
with pool.connection() as conn, conn.transaction():
    conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))  # true = this transaction only
    rows = conn.execute("SELECT * FROM app.v_watchlist_status").fetchall()       # already filtered to this user
```

Without it the user sees no rows and every insert is refused (42501). Keep
`WHERE user_id = ...` in your queries anyway; RLS is the safety net, not a reason
to skip it.

```sql
app.app_user   (user_id PK, email UNIQUE + format CHECK, display_name NOT NULL,
                password_hash NOT NULL,   -- bcrypt via pgcrypto crypt()
                created_at)
app.watchlist  (user_id FK -> app_user ON DELETE CASCADE,
                block_id FK -> silver.block, flat_type_id FK -> silver.flat_type,
                target_price numeric CHECK (> 0), note text CHECK (length <= 500),
                added_at, added_median numeric,       -- median when added, for "change since"
                PRIMARY KEY (user_id, block_id, flat_type_id))   -- many-to-many user x building
app.saved_search (search_id PK, user_id FK CASCADE, name, params jsonb CHECK object,
                  created_at, UNIQUE (user_id, name))
app.v_watchlist_status   -- view: watchlist + current median from gold, change since added,
                         -- and alert_triggered = current median <= target_price
```

| Endpoint | Operation | Demonstrates |
|---|---|---|
| `POST /api/auth/register` `{email, display_name, password}` | `SELECT app.register_user(%s, %s, %s)` → new user_id | case-insensitive unique email (409), email format CHECK (400), password ≥ 8 chars (400); bcrypt hashing inside the database |
| `POST /api/auth/login` `{email, password}` | `SELECT app.authenticate(%s, %s)` → user_id or NULL (→ 401) | the API never reads or compares password hashes (it isn't even allowed to `SELECT password_hash`) |
| `GET /api/me` / `PATCH /api/me` `{display_name}` | SELECT / UPDATE | Read / Update |
| `DELETE /api/me` | see "Deleting a user" below | cascading delete across both databases |
| `GET /api/me/watchlist` | `SELECT * FROM app.v_watchlist_status WHERE user_id = %s` | view joining app data with gold analytics |
| `POST /api/me/watchlist` `{block_id, flat_type_id, target_price?, note?}` | `INSERT INTO app.watchlist (user_id, block_id, flat_type_id, target_price, note)`; a trigger fills `added_median` | composite PK (already saved → 409); FK (unknown building → 404); trigger |
| `PATCH /api/me/watchlist/{block_id}/{flat_type}` `{target_price?, note?}` | UPDATE | CHECK constraints (negative price → 400) |
| `DELETE /api/me/watchlist/{block_id}/{flat_type}` | DELETE | Delete |
| `GET /api/me/alerts` | `... v_watchlist_status WHERE user_id = %s AND alert_triggered` | derived alerts from a view, no stored state |
| `GET/POST/DELETE /api/me/searches` | CRUD on `app.saved_search`; "run" = call `/search/rank` with stored `params` | JSONB column + uniqueness per user |

**Deleting a user** spans both databases: first delete the user's reviews through
the review service (section 5, so block summaries stay correct), then
`DELETE FROM app.app_user` (watchlist and saved searches go via `ON DELETE CASCADE`).
If the MongoDB step fails, do not delete the Postgres user.

Auth for the demo: a signed session token (e.g. JWT) holding `user_id`. Keep it
simple; it is not what is being marked, but `user_id` must come from it.

## 5. Reviews (MongoDB, CRUD + transactions)

Schema and indexes: `database/mongodb/setup/01_collections.js` (`reviews`).
Validator: rating 1–5, `aspects` any name → int 1–5, ≤10 unique tags, text ≤2000,
`status` visible/hidden. Unique index `(user_id, block_id)`: one review per user per building.

| Endpoint | Operation | Demonstrates |
|---|---|---|
| `GET /api/blocks/{id}/reviews?sort=recent\|helpful&page=` | `find({block_id, status:"visible"}).sort(...).skip().limit(10)` | index `(block_id, created_at)` |
| `POST /api/blocks/{id}/reviews` `{rating, aspects?, tags?, text?}` | **transaction:** insert review; `$inc` `reviews.count` and `reviews.rating_sum`; `$push` to `reviews.recent` with `$slice: -3` on `block_profiles` | multi-document transaction; validator (rating 6 → 400); unique index (second review → 409); subset pattern |
| `PATCH /api/reviews/{review_id}` (own review) | **transaction:** update review; `$inc rating_sum` by (new − old); refresh `recent` | same |
| `DELETE /api/reviews/{review_id}` (own review) | **transaction:** delete; `$inc` count −1, rating_sum −rating; `$pull` from `recent` | same |
| `POST /api/reviews/{review_id}/helpful` | `$inc helpful_votes` | atomic single-document update |
| `GET /api/reviews/search?q=quiet+mrt` | `$text` search, sorted by text score | text index |

Before inserting, check the building exists: `block_profiles.count_documents({"_id": id}, limit=1)` (Rule 6).

**Use the reference implementation: `backend/app/services/reviews.py`.** Call its
functions from the endpoints instead of writing your own MongoDB code:
`add_review`, `update_review`, `delete_review`, `delete_user_reviews` (account
deletion), `mark_helpful`, `list_reviews`, `search_reviews`. Each write runs as
one transaction (MongoDB is now a single-node replica set) and raises
`ReviewError(code, status, detail)`: return `status` as the HTTP code.
Tests: `database/mongodb/tests/02_reviews_and_privileges.py`.

Connect as the MongoDB app user (`APP_MONGO_USER`, created by
`scripts/setup/create_mongo_app_user.py`) with
`mongodb://USER:PASS@localhost:27017/?authSource=rooflens&directConnection=true`.
`directConnection=true` is required with the single-node replica set.

## 6. Search events and analytics (MongoDB)

Every `/search/rank` and `/search/nl` call inserts one event (after responding;
a logging failure must not fail the search). Use `log_search()`,
`search_summary()` and `review_aspects()` from `backend/app/services/analytics.py`:

```js
{ ts: new Date(), meta: { session_id, user_id /* or null */, source: "form" | "nl" },
  filters: { flat_type, budget_max, min_lease, towns, weights },
  results_count, latency_ms }
```

| Endpoint | Pipeline (outline) | Demonstrates |
|---|---|---|
| `GET /api/analytics/searches?days=7` | `$match` ts ≥ now−days → `$facet`: top towns (`$unwind` towns, `$group`, `$sort`, `$limit`), budget distribution (`$bucket` on `budget_max`), searches per day (`$dateTrunc`), form vs nl (`$group` on `meta.source`) | time-series collection, aggregation pipeline, `$facet`/`$bucket` |
| `GET /api/analytics/reviews?town=TAMPINES` | `$match` visible → `$lookup` town from `block_profiles` → `$objectToArray` on `aspects` → `$unwind` → `$group` by aspect: avg, count | aggregating a variable structure (aspects differ per review) |

Events older than 90 days are deleted automatically (TTL). Mention it; don't build anything for it.

## 7. Errors

Response body: `{ "error": "<code>", "detail": "<message>" }`.

| Database error | HTTP | Example |
|---|---|---|
| Postgres `23505` unique_violation | 409 | email already registered; building already in watchlist |
| Postgres `23503` foreign_key_violation | 404 | watchlist with an unknown `block_id` |
| Postgres `23514` check_violation | 400 | negative target price; malformed email |
| Postgres `42501` insufficient_privilege | 500 (+ log it) | app role tried something it may not; a bug, not a user error |
| Mongo `DuplicateKeyError` (11000) | 409 | second review for the same building |
| Mongo `WriteError` code 121 (validation) | 400 | rating 6; 11 tags |
| not found | 404 | |

psycopg exposes the code as `e.sqlstate`; pymongo as `e.code`.

## 8. What each part shows in the demo

| Screen | Endpoints | Relational / NoSQL mechanism on camera |
|---|---|---|
| Search with weight sliders | `/search/rank`, lookups | SQL function, window functions, explanations |
| Building page | `/blocks/{id}`, `/sales`, `/nearby`, `/market/trend`, reviews | document read model vs. live SQL view; `$geoNear`; buckets |
| Write a review (then try a second one, and a rating of 6) | reviews POST | transaction; unique index → 409; validator → 400 |
| Watchlist + alerts | `/me/watchlist`, `/me/alerts` | CRUD; composite PK; FK; CHECK; view |
| Insights | `/analytics/*` | aggregation pipelines on a time-series collection |
| (later) "Ask JevAI" box | `/search/nl` | AI fills parameters; the database ranks |

## 9. Who does what

| Part | Owner |
|---|---|
| Endpoints in sections 2–6, frontend screens | backend / frontend teammates |
| Migration 018 (`app` schema, roles, pgcrypto), MongoDB replica set + app user, reference review write path | Mowli |
| `/search/nl` (JevAI) | Mowli, after the rest works |

Questions or changes to this contract: raise them in the group before coding
around them, so the report and the code stay in step.
