# SQL vs NoSQL benchmark

`run_benchmark.py` asks PostgreSQL and MongoDB the same questions, checks they
give the same answers, then times them.

```bash
python benchmarks/run_benchmark.py --check-only     # 1. do both sides agree?
python benchmarks/run_benchmark.py                  # 2. timed run (100 iterations per variant)
```

Results go to `benchmarks/results/<timestamp>_<host>_raw.csv` (every timing) and
`_summary.md` (median, p95, mean, min, plus the environment). Commit the files
from the official run: they are evidence for the report.

## Workloads

| Workload | Question | Variants |
|---|---|---|
| `block_detail` | Everything about one building: address, lease, recent prices per flat type, nearest amenities | `pg_silver`: computed live from normalised silver tables · `pg_gold`: precomputed materialized views · `mongo`: one `findOne` |
| `mrt_800m` | MRT exits within 800 m of a building, nearest first | `pg_postgis`: `ST_DWithin` + GiST · `mongo_geonear`: `$geoNear` + 2dsphere |
| `trend_10y` | Monthly median price for a town and flat type, last 10 years | `pg_silver`: aggregate over the sales table · `pg_gold`: precomputed monthly view (migration 016) · `mongo_buckets`: read 10 yearly bucket documents |
| `budget_search` | Buildings in a town whose recent 4-room median is within budget | `pg_gold`: join + filter · `mongo`: `$elemMatch` on `price_summary` |

`block_detail` and `trend_10y` have three variants on purpose. `pg_silver` vs `pg_gold` measures
what **precomputing** buys; `pg_gold` vs `mongo` measures what the **document
model** buys on top. With only two variants those two effects are blurred together.
(The first version of `trend_10y` had only `pg_silver` and `mongo_buckets`, which
compared live computation against precomputed documents; `pg_gold` was added to
make it a fair three-way comparison.)

## Fairness rules

1. **Same answers.** Before timing, each workload runs 20 inputs through every
   variant and compares the results. Any mismatch stops that workload from being
   timed. (`mrt_800m` allows only exits within 1% of the 800 m edge to differ,
   because the two systems model the earth slightly differently.)
2. **Same inputs.** Inputs are sampled once with a fixed seed (`--seed 42`) and
   reused for every variant.
3. **Warm-up.** 10 untimed runs per variant first.
4. **Alternating order.** Each iteration alternates which variant runs first, so
   slow drift (caches warming, CPU clock changes) can't systematically favour one.
5. **End-to-end timing** from Python: send the query and read every result.
   One reused connection per database; connection set-up is not timed.
6. **Median and p95**, not just the mean: the mean hides a slow tail.
7. **Same machine, both native.** Both databases in Docker on one x64 machine,
   nothing else running. (On Apple Silicon the PostGIS image runs under
   emulation, which would unfairly slow Postgres; official numbers come from
   the Windows PC.)

## Known differences (state these with the results)

- **trend_10y query change (15 Oct):** `pg_silver`'s date filter was
  `extract(year FROM sale_month) >= …`, which no index can serve (non-sargable),
  so it read every year of history. It is now `sale_month >= make_date(…)`, the
  same filter `pg_gold` uses; answers are identical. `pg_silver` trend numbers
  from before this change are not comparable with later ones.

- **Earth model:** both sides use a sphere for `mrt_800m` (`use_spheroid = false`
  in PostGIS), but the radii can differ slightly.
- **Park distance is not benchmarked:** Postgres measures to a park's edge,
  MongoDB's `$geoNear` to a point inside it. Different questions.
- **Indexes:** since migration 017, `silver.resale_transaction` has two
  secondary indexes, `(sale_month)` and `(block_id, sale_month) INCLUDE
  (flat_type_id, resale_price)`, chosen from the two experiments below. Results
  from before 017 ran with no secondary indexes (`pg_silver` scanned the table);
  say which state a result comes from. After a reload, run
  `VACUUM ANALYZE silver.resale_transaction;` before benchmarking, so the
  index-only scans don't have to visit the table.

## Planned experiments (each: change one thing, re-run, compare)

1. **Index experiment** (`index_experiment.py`): adds indexes to
   `silver.resale_transaction` one step at a time (`sale_month`; then
   `(block_id, sale_month)`; then a covering version) and records timings, index
   size and the query plan per step. It drops the permanent 017 indexes first
   (true baseline) and always restores them at the end.
   Result: `(sale_month)` alone cut the building query 65.5 → 8.9 ms (finding the
   latest month was most of the cost); the covering index gave index-only scans
   (block 0.26 ms, trend 7.9 ms).
2. **Write cost** (`write_cost.py`): times a full reload (`CALL silver.load_resale()`)
   with no indexes, with the indexes maintained during the load, and with
   drop → load → rebuild. Result: +9% and a 52.5 MB index when maintained, +2% and
   42.4 MB when rebuilt, so `silver.load_resale()` now drops and rebuilds them.
3. **Scale** (`scale_experiment.py`): rebuilds silver, gold and MongoDB at 100k /
   250k / 500k / full rows (most recent months first, the way the data really
   grows) and re-runs `block_detail`, `trend_10y` and `budget_search` at each size,
   plus `pg_silver` without the 017 indexes. Tests the expectation: sequential
   scan grows linearly, indexed lookup ~log n, precomputed ~flat. Ends with the
   full data loaded and synced (restores it if the run stops early).
4. **Concurrency** (`concurrency.py`): many clients act on the same thing at the
   same instant, released together by a barrier, one connection each. Three
   experiments, each comparing naive check-then-write code with the mechanisms
   of migration 021: (1) N buyers book the same viewing slot - naive READ
   COMMITTED vs `SELECT ... FOR UPDATE` vs SERIALIZABLE with retries vs the
   EXCLUDE constraint; (2) a seller accepts N offers at once - naive vs the
   partial unique index vs `FOR UPDATE`; (3) throughput when nobody conflicts.
   Runs in a scratch schema `bench_cc` (dropped at the end). First run (dev VM,
   16 clients, 2 ms think time): naive double-booked in 8/8 rounds (up to 16
   bookings of one slot) and accepted up to 16 offers on one listing, or
   deadlocked; every mechanism gave exactly one winner. Without conflicts the
   constraint was fastest (~2,000 bookings/s), the listing lock and
   SERIALIZABLE ~10x slower (one lock queue; ~3 retries per booking).
   On the Mac (32 clients) the EXCLUDE constraint also DEADLOCKED: it inserts the
   row and then checks it, so two buyers of one slot each wait for the other's
   uncommitted row. Still no double booking, but the losers got 40P01 instead of
   "taken". Hence: the script retries deadlocks like serialization failures, the
   API retries bookings (postgres.retrying), and a fifth strategy, an advisory
   lock on (listing, slot), makes same-slot buyers queue instead (no deadlocks,
   other slots unaffected: ~2,200 vs ~2,800 bookings/s on the dev VM).
   Mac run (32 clients, 20 rounds): constraint alone 4,887 deadlocks and 93
   buyers giving up; slot lock 0 and 0, at 3,760 vs 5,351 bookings/s without
   conflicts. So app.book_viewing() takes the slot lock (migration 023), with
   the constraint kept as the guarantee. Results tables have "correct?" (one
   winner) and "clean?" (every client got a real answer, no errors) columns.
5. **Partitioning** (`partition_experiment.py`): migration 024 splits
   `silver.resale_transaction` into one partition per year. The script builds an
   unpartitioned copy (same rows, keys and 017 indexes, vacuumed the same way)
   and runs six queries on both with `EXPLAIN (ANALYZE, TIMING OFF)`, reporting
   planning and execution time separately and how many partitions were read:
   recent 2 years, one building's recent sales, a town's 10-year trend, one old
   year, one building all-time (no date filter: every partition), and the whole
   table. Then removes one old year both ways inside a rolled-back transaction:
   `DELETE` vs `DETACH PARTITION`. Expectation: date-filtered queries and the
   removal win, queries without a date filter lose (one index probe per year,
   more planning). On the 8,640-row dev copy partitioning lost almost
   everywhere - overhead dominates a tiny table - so the full data decides.
   Since 024, `index_experiment.py`, `write_cost.py` and `scale_experiment.py`
   sum sizes over the partitions (a partitioned parent reports 0 bytes).
6. **OLAP cube** (`olap_experiment.py`): migration 026 precomputes
   `gold.market_cube` with `GROUP BY ROLLUP(region, town), CUBE(flat_type),
   ROLLUP(year)` (12 grouping sets in one pass). The script asks a drill-down
   session's six questions (by region -> a region by town -> a town by flat
   type -> by year, plus a slice and a dice) through the API's own code, from
   the cube and live from the sales, checks every answer is identical, and
   reports both times plus the cube's build time and size.
7. **Bulk loading** (`bulk_load.py`): (1) one year of rows inserted five ways:
   row by row with autocommit, row by row in one transaction, `executemany`,
   multi-row `VALUES`, and `COPY`; (2) adding a year the old way (full reload)
   and the new way (`silver.load_resale_year`, migration 027) while a second
   connection reads one building's sales every 20 ms, reporting the longest
   wait; (3) `gold.refresh()` blocking vs `CONCURRENTLY` with a reader on the
   market cube. Rebuilds the same data from bronze; run `sync_mongo.py` after.
8. **Resilience and recovery** (`backend/tests/05_resilience.py`,
   `scripts/admin/restore_check.py`, `scripts/admin/pitr_drill.py`): database
   outages while the API runs, restore drills and point-in-time recovery
   (FINDINGS B11, B12).

## Moving the data to the Windows PC

Don't re-run the whole pipeline there; copy the two databases.

The dump files are created **inside** the containers and copied out with
`docker cp`. (Redirecting with `>` in PowerShell rewrites the output as text and
corrupts a binary dump.)

On the Mac:
```bash
docker exec rooflens-postgres pg_dump -U rooflens -Fc -f /tmp/rooflens.pgdump rooflens
docker cp rooflens-postgres:/tmp/rooflens.pgdump .
docker exec rooflens-mongodb mongodump -u rooflens -p change_me --authenticationDatabase admin --db rooflens --archive=/tmp/rooflens.mongo.archive
docker cp rooflens-mongodb:/tmp/rooflens.mongo.archive .
```

On the Windows PC (repo cloned, `.env` created, `docker compose up -d`):
```bash
docker cp rooflens.pgdump rooflens-postgres:/tmp/
docker exec rooflens-postgres pg_restore -U rooflens -d rooflens --clean --if-exists /tmp/rooflens.pgdump
docker cp rooflens.mongo.archive rooflens-mongodb:/tmp/
docker exec rooflens-mongodb mongorestore -u rooflens -p change_me --authenticationDatabase admin --drop --archive=/tmp/rooflens.mongo.archive
```
Then `python benchmarks/run_benchmark.py --check-only` before the timed run.
