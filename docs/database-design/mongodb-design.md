# MongoDB design

Implementation: `database/mongodb/setup/01_collections.js` (validators, indexes)
Tests: `database/mongodb/tests/01_schema_checks.js`

## 1. Why MongoDB at all

PostgreSQL is RoofLens's system of record. MongoDB is used where its model fits
the access pattern better, not as a copy of the relational schema:

| Need | Why a document fits better |
|---|---|
| Block detail page | Everything about one building in **one read**, instead of a 6-table join plus aggregates on every page view |
| Amenities | Four kinds of place with **different fields** (MRT lines, school CCAs, hawker stall counts) in one collection behind one geo index |
| Reviews | User-generated, **variable structure** (optional per-aspect ratings, free tags) |
| Search events | **High-volume, append-only**, expires after 90 days |

## 2. Collections

| Collection | Owner | Pattern | Documents |
|---|---|---|---|
| `block_profiles` | Projection of Postgres (+ review summary) | Extended reference, computed, subset | ~10,000, one per building |
| `amenities` | Projection of Postgres silver | Polymorphic | ~5,100 (7 types) |
| `market_snapshots` | Projection of Postgres silver | Bucket (one doc per town × type × year) | up to ~7,000 |
| `reviews` | **MongoDB** | Referenced (one doc per review) | grows with use |
| `search_events` | **MongoDB** | Time-series + TTL | grows, auto-expires |

### 2.1 `block_profiles`

```js
{
  _id: 4021,                                   // = silver.block.block_id (same key in both DBs)
  address: { block_no: "406", street_name: "ANG MO KIO AVE 10", town: "ANG MO KIO" },
  lease_commence_year: 1979,
  location: { type: "Point", coordinates: [103.8545, 1.3621] },   // [lng, lat]
  price_summary: [                             // last 24 months, one entry per flat type
    { flat_type: "3 ROOM", txn_count: 14, median_price: 412000, median_psm: 6058.8 },
    { flat_type: "4 ROOM", txn_count: 6,  median_price: 598000, median_psm: 6293.1 }
  ],
  amenities: { nearest_m: { mrt: 340, school: 210, hawker: 450, park: 120 } },
  remaining_lease_years: 52,                    // computed pattern: derived, stored on purpose
  reviews: { count: 12, rating_sum: 47, recent: [ /* latest 3 reviews */ ] },
  sync: { source_version: 17, synced_at: ISODate("2026-10-13T02:00:00Z") }
}
```

- **Extended reference:** address and town are copied in, so the page never joins.
- **Computed:** medians and amenity counts are precomputed by the sync job, not at read time.
- **Subset:** only the 3 most recent reviews are embedded; the rest stay in `reviews`.
  Embedding all reviews would make the document grow without limit.
- `price_summary` is an **array**, not an object keyed by flat type, so one
  multikey index can answer "blocks with a 4-room median under $600k".

### 2.2 `amenities` (polymorphic)

```js
{ _id: "mrt_exit:21404", type: "mrt", name: "SPRINGLEAF MRT STATION Exit 1", location: {...},
  station_name: "SPRINGLEAF", exit_code: "Exit 1", rail_type: "MRT" }
{ _id: "school:738907:ADMIRALTY PRIMARY SCHOOL", type: "school", name: "...", location: {...},
  level: "primary", has_primary: true, postal_code: "738907" }
{ _id: "hawker:119478", type: "hawker", name: "Tiong Bahru Market", location: {...},
  status: "Existing", is_open: true, stalls: 83 }
{ _id: "clinic:15M0211", type: "clinic", name: "Acumed Medical Group", location: {...},
  hci_code: "15M0211", programmes: ["CDMP", "CHAS"], postal_code: "629117" }      // Postgres migration 030
{ _id: "supermarket:S02185J000", type: "supermarket", name: "Cold Storage ...", location: {...},
  licence_no: "S02185J000", postal_code: "530982" }                                 // also: preschool
{ _id: "park:170541", type: "park", name: "...", location: {...},   // a point INSIDE the park
  boundary: { type: "MultiPolygon", ... }, area_ha: 4.6, is_nature_reserve: false }
```

The relational equivalent is the ISA hierarchy in silver (`silver.amenity` ->
`mrt_exit | school | hawker_centre | park`), which needs one table per subtype
plus joins. Here one collection and one compound `{type, location: 2dsphere}`
index serve "nearest X of any type", and the validator enforces per-type rules
with `anyOf`.

**Revised after profiling the real data:** the first design required MRT
`lines`, but LTA's file has no line information and its records are exits, so
an MRT document requires `station_name` and `rail_type` instead. MOE's 8 level
labels map onto 5 values. Parks are polygons, so `location` holds a point inside
the park (for the index) and `boundary` the outline.

**Modelling difference to state in comparisons:** `$geoNear` on `location`
measures to a park's interior point; Postgres measures to the park's **edge**.
Benchmarks comparing the two must use the same definition.

### 2.3 `reviews`

```js
{ _id: ObjectId(...), block_id: 4021, user_id: 88, rating: 4,
  aspects: { noise: 3, cleanliness: 5 },        // optional, any aspect name
  tags: ["quiet", "near mrt"], text: "...", created_at: ISODate(...),
  helpful_votes: 2, helpful_by: [17, 42], status: "visible" }
```

- **Unique index `{user_id, block_id}`:** one review per user per block, enforced by the database.
- **One helpful vote per user:** the vote is one `findOneAndUpdate` whose filter
  requires that the user is not yet in `helpful_by` and is not the author, and
  whose update does `$inc` and `$addToSet` together. A single-document update is
  atomic, so concurrent clicks are all counted and a repeated click is not.
  `helpful_by` is never returned by the API; deleting an account takes the
  user's votes back in the same transaction that deletes their reviews.
- `{block_id, created_at: -1}` serves "latest reviews for this block" in index order.

### 2.4 `market_snapshots` (bucket)

```js
{ town: "TAMPINES", flat_type: "4 ROOM", year: 2024,
  months: [ { month: 1, txn_count: 31, median_price: 556000, median_psm: 5346.2 }, ... ] }
```

A 10-year trend for one town and flat type reads **10 documents instead of 120**.

### 2.5 `search_events` (time-series)

```js
{ ts: ISODate(...), meta: { session_id: "...", user_id: 88 },
  filters: { town: "TAMPINES", flat_type: "4 ROOM", budget_max: 650000 },
  results_count: 23, latency_ms: 41 }
```

Stored as a native time-series collection (compressed internally), with a TTL
that deletes events after 90 days. Feeds "most-searched towns this week".

## 3. Validation

Every collection has a `$jsonSchema` validator (`validationLevel: strict`).
Rules worth noting:

- **Singapore bounding box on every GeoJSON point.** GeoJSON is `[longitude, latitude]`;
  swapping them is a common bug. The validator rejects any point outside
  103.55–104.10 E / 1.15–1.48 N, so a swapped pair fails at insert time.
- Integer fields require `int`/`long`, not `double`, so a lease year sent as a
  float (e.g. `1985.0` from Python) is rejected.
- Embedded `reviews.recent` is capped at 3 items, enforcing the subset pattern.

`tests/01_schema_checks.js` attempts one valid and several invalid inserts per
collection and checks each is accepted or rejected as designed.

## 4. Shared-data consistency rules

**Rule 1: every piece of data has exactly one owner.**

| Data | Owner | Copies |
|---|---|---|
| Transactions, buildings, streets, towns, amenities (ingested data) | Postgres silver | Projected into `block_profiles`, `amenities`, `market_snapshots` |
| Users, watchlists, price alerts | Postgres | None |
| Reviews | MongoDB `reviews` | Summary + 3 latest in `block_profiles.reviews` |
| Search events | MongoDB `search_events` | None |

**Rule 2: projections are never edited directly.** Only the sync job writes
projected fields. If a projection is wrong, fix Postgres and re-sync.

**Rule 3: field-level ownership inside `block_profiles`.** The sync job owns every
field except `reviews`; the review write path owns `reviews`. The sync job
therefore updates with `$set` on its own fields and **never** uses `replaceOne`,
which would wipe the review summary.

**Rule 4: sync is idempotent and versioned.** Each silver load gets a version
number. The sync job upserts every building with `sync.source_version = N`,
then deletes documents still carrying an older version (buildings that no
longer exist). Running it twice changes nothing.

**Rule 5: staleness is bounded and declared.** Projections are refreshed after
every silver load (source data changes at most daily). Anything that needs
read-your-own-writes, such as a user's watchlist, reads Postgres directly.

**Rule 6: cross-database references are checked on write.** A review's
`block_id` must exist (checked against `block_profiles._id`, same database, one
indexed lookup); `user_id` comes from the authenticated session, never from the
request body.

**Rule 7: reconciliation proves it.** A scheduled check compares Postgres and
MongoDB per building (transaction counts, medians) and recomputes each review
summary from `reviews`, reporting any drift.

**Transactions (was a known gap, resolved 18 Oct).** Saving a review is two
writes: insert into `reviews`, update the summary in `block_profiles`. MongoDB
now runs as a single-node replica set (`docker-compose.yml`), so both writes go
in one multi-document transaction (`backend/app/services/reviews.py`): a review
for a building that doesn't exist is inserted, the summary update finds no
building, and the transaction rolls the insert back. Rule 7's reconciliation
stays as a second line of defence. Tested in `tests/02_reviews_and_privileges.py`.

**Least privilege.** The API connects as `rooflens_app` with a custom role
(`scripts/setup/create_mongo_app_user.py`): read everything; write only
`reviews`, `block_profiles` (update) and `search_events` (insert). Unlike
Postgres, MongoDB cannot restrict a privilege to one *field*, so Rule 3 (the API
writes only `reviews.*` in `block_profiles`) is enforced by the code, not the server.

## 5. Is the NoSQL design independent of the SQL design?

(The final report template asks this directly.)

**Partly derived, partly independent:**

- `block_profiles`, `amenities` and `market_snapshots` are **derived** from the
  relational design by denormalisation. Conversion rules: embed what is always
  read together (address, price summary); precompute what is expensive to join
  or aggregate (medians, nearest amenities); bucket time series by year; keep
  the relational primary key as `_id` so the two stores can be reconciled.
- `reviews` and `search_events` are **independent**: they exist only in MongoDB,
  because their variable structure and write volume suit documents better.

## 6. SQL vs NoSQL comparisons (measured in benchmarks/FINDINGS.md)

Each pair answers the same question in both databases, for benchmarking:

| Question | PostgreSQL | MongoDB |
|---|---|---|
| Everything about one building | 6-table join + aggregates | `findOne({_id})` |
| MRT stations within 800 m of a block | PostGIS `ST_DWithin` + GiST index | `$geoNear` + 2dsphere index |
| Median price by town and distance band | `CASE` + `GROUP BY` + `PERCENTILE_CONT` | `$bucket` + `$group` |
| 10-year trend for a town and flat type | window functions over silver | read 10 bucket documents |
