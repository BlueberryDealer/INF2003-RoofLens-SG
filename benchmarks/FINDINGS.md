# Benchmark findings

Part A holds the **official results** (Windows x64 PC, 15 Oct). Part B holds the
earlier **development runs on the Mac**, which found the method problems (an
unfair comparison, a non-sargable query, emulation artefacts) before the official
runs. Each claim cites its results file in `benchmarks/results/`. Medians in ms
unless stated.

# Part A: official results (Windows)

**Environment:** Intel 13th/14th-gen CPU (Family 6 Model 183), 20 logical CPUs,
Windows 11 x64; Docker Desktop on WSL 2 with 20 CPUs and 7.7 GB RAM; PostgreSQL
16.4 + PostGIS 3.4, MongoDB 7.0.45 (the Mac had 7.0.43: the `mongo:7.0` tag
follows patch releases); Python 3.13; 988,657 sales. Data copied from the Mac with
`pg_dump`/`mongodump` (identical rows), then `VACUUM ANALYZE`. Postgres defaults:
`shared_buffers` 128 MB, `work_mem` 4 MB, 2 parallel workers per query. Both
databases in Docker on the same machine, OneDrive paused, nothing else running.

## A1. Headline comparison (`20261015-185807_DESKTOP-KKFDTCG_summary.md`, n = 100)

| Workload | pg_silver (live, indexed) | pg_gold (precomputed) | MongoDB |
|---|---|---|---|
| block_detail | 0.393 (p95 0.624) | 0.373 (0.580) | 0.512 (0.816) |
| trend_10y | 3.136 (6.949) | 0.522 (0.634) | 0.664 (0.930) |
| budget_search | – | 0.783 (1.375) | 0.967 (1.742) |
| mrt_800m | 0.461 (1.960), PostGIS | – | 0.603 (0.866), `$geoNear` |

All variants returned identical answers on 20 checked inputs per workload.

- **Lookups:** with the 017 indexes, the live query over the normalised snowflake
  is within 5% of the precomputed view (0.393 vs 0.373 ms).
- **Aggregation:** precomputation still wins 6× (3.136 vs 0.522 ms), in either database.
- **Precomputed Postgres vs MongoDB:** Postgres is 20–30% faster on every
  precomputed workload. The document model gives no speed advantage here; it
  earns its place through flexibility (polymorphic amenities, embedded reviews,
  TTL search events), not latency.
- **Spatial:** PostGIS has the lower median, MongoDB the tighter tail (p95 0.87 vs
  1.96 ms; mean 0.64 vs 0.78). The tail appeared on the Mac too, so it is not an
  emulation artefact (open question 2).
- **Where sub-millisecond time goes:** for the indexed building query, Postgres
  reports 0.09–0.10 ms execution + ~0.25 ms planning, of a 0.39 ms total. At this
  level the per-query overhead (planning, driver, Docker's port forwarding)
  matters more than the data structure.

## A2. Index experiment (`20261015-185822_DESKTOP-KKFDTCG_index_experiment.md`, n = 50)

| Step | Index size | block_detail | trend_10y | How the table was read |
|---|---|---|---|---|
| 0 none | – | 39.5 | 17.8 | parallel Seq Scan |
| 1 `(sale_month)` | 6.7 MB | 9.9 | **22.1** | latest month = 1 index lookup; trend: Bitmap scan on sale_month |
| 2 `+ (block_id, sale_month)` | 26.4 MB | 0.258 | 6.5 | building's rows directly |
| 3 covering | 42.4 MB | 0.287 | 3.5 | Index Only Scan, 0 heap fetches |

- Step 1 made the trend query **slower** (17.8 → 22.1 ms): the planner used the
  `sale_month` index for a 10-year range (about a quarter of all rows), giving up
  the parallel scan. An index on a non-selective condition can cost more than it saves.
- Steps 2/3 give a ~150× faster building lookup; the covering index halves the
  trend query again (6.5 → 3.5 ms) by never visiting the table.

## A3. Write cost (`20261015-190206_DESKTOP-KKFDTCG_write_cost.md`, 3 full reloads each)

| Strategy | Total | vs none | Index size after |
|---|---|---|---|
| No indexes | 20.9 s | – | – |
| Maintained during load | 24.2 s | +15% | 52.5 MB |
| Drop → load → rebuild (migration 017) | 21.6 s | +3% | 42.4 MB |

Same pattern as the Mac, with a larger penalty for row-by-row maintenance. The
index sizes are identical on both machines (page splits are deterministic).

## A4. Scale (`20261015-190631_DESKTOP-KKFDTCG_scale.md`, n = 50 per size)

| Rows | 101k | 251k | 500k | 989k |
|---|---|---|---|---|
| No index, serial: block_detail | 6.8 | 15.2 | 29.7 | 58.3 |
| … pages touched | 2,021 | 4,975 | 9,961 | 19,773 |
| No index, parallel: block_detail | 6.2 | 13.4 | 28.0 | 46.1 |
| … workers launched | 0 | 1 | 2 | 2 |
| No index, serial: trend_10y | 7.1 | 15.5 | 24.3 | 39.6 |
| No index, parallel: trend_10y | 6.7 | 10.9 | 19.1 | 24.9 |
| Indexed pg_silver: block_detail (pages) | 0.348 (19) | 0.615 (20) | 0.589 (20) | 0.576 (20) |
| Indexed pg_silver: trend_10y (pages) | 1.64 (2,149) | 3.14 (2,183) | 3.05 (2,187) | 3.38 (2,180) |
| pg_gold block_detail | 0.345 | 0.345 | 0.342 | 0.361 |
| MongoDB block_detail | 0.445 | 0.478 | 0.460 | 0.495 |
| Load / refresh / sync (s) | 2.3 / 15.4 / 2.0 | 5.7 / 15.1 / 1.9 | 11.1 / 15.3 / 3.0 | 22.9 / 14.9 / 3.0 |

- **Sequential scan: linear.** Pages grow exactly with rows; serial time stays at
  ~3 ms per 1,000 pages (3.4, 3.1, 3.0, 2.9).
- **Index lookup: flat.** 19–20 pages at every size (B-tree depth grows ~log n).
- **Precomputed: flat.** pg_gold 0.34–0.36 ms and MongoDB 0.45–0.50 ms from 100k to 1M rows.
- **Parallel query helps on native x64**, 1.1–1.6× in the timings (EXPLAIN:
  1.7× for block_detail at full size) with 2 workers. This confirms the
  prediction from the Mac, where parallel plans were up to 2.5× *slower*: that
  was an emulation artefact (B7).
- **Pipeline:** load ~23 s per million rows (linear); `gold.refresh()` ~15 s at
  every size (dominated by the recent 24 months, which every size contains).

## A5. Mac vs Windows: what changed and why

| | Mac (emulated) | Windows (native) |
|---|---|---|
| Serial scan, block_detail, full size | 84 ms | 58 ms |
| Parallel scan, block_detail, full size | 116 ms | 46 ms |
| Parallel vs serial | 0.4–0.7× (slower) | 1.1–1.6× (faster) |
| pg_gold block_detail | 0.21–0.29 ms | 0.35–0.37 ms |

The native machine computes faster, yet its sub-millisecond reads are slower.
Postgres' own execution time is about the same on both (~0.1 ms), so the difference
lies outside the database: most likely the path from Windows into Docker's WSL 2
VM. Relative conclusions (which variant wins, how each grows) agree on both machines.

## A6. Plan caching (`20261016-003200_DESKTOP-KKFDTCG_plan_cache.md`, n = 200)

The indexed `pg_silver` building query, full data, four ways (each on a fresh connection):

| Mode | Median | p95 |
|---|---|---|
| Never prepared: parsed and planned on every call | 1.132 | 1.968 |
| Driver default (psycopg prepares after 5 calls) | 0.386 | 0.544 |
| Prepared, forced custom plan | 0.476 | 0.607 |
| Prepared, forced generic plan | 0.606 | 0.809 |

- **Prepared statements cut this query ~3×** (1.13 → 0.39 ms). For a 6-table
  join that reads 20 pages, parsing and planning cost more than executing
  (execution ~0.1 ms). Every benchmark ran with the driver default, i.e. prepared.
- **The custom and generic plans are the same** (same scans, same estimated cost
  39.3), so a different cached plan is *not* what made this query slower in the
  scale experiment. Hypothesis rejected.
- The spread between the three prepared modes (0.39–0.61 ms) is within what this
  script can resolve: unlike `run_benchmark.py`, it runs the modes one after
  another instead of alternating them, so drift between modes is not cancelled.
  Only the ~3× difference is a firm result.

## Open questions

1. **Indexed `pg_silver` block_detail ~0.6 ms in the scale experiment from 250k
   rows up.** Plan caching is ruled out (A6). The same query at the same full
   size measures 0.386–0.393 ms in quiet runs (A1, A6), close to the 0.348 ms at
   100k, so this is most likely not a size effect but a measurement artefact: the
   scale experiment times straight after reloading, refreshing and syncing, and
   that background work (autovacuum on the refreshed views, MongoDB writing out
   the sync) is larger at larger sizes. Not proven; a settle period before timing
   would test it. It does not affect the scale conclusions, which rest on pages
   and on differences of 10× or more.
2. **PostGIS `mrt_800m` p95 tail** (1.96 vs median 0.46 ms), on both machines.
   Likely depends on the input (dense areas with many exits); not yet investigated.

# Part B: development runs (Mac, indicative)

Apple Silicon, PostGIS image under x86 emulation in Docker Desktop. These runs
found the method problems below; their absolute numbers are not used in the
report. **Caution:** the Mac index experiment (B2) and the first scale run used the
non-sargable trend query (B6), so their trend_10y numbers are not comparable with
Part A.

## B1. Precomputation, not the document model, explains the speed

First comparison (before indexes), `block_detail` and `trend_10y` with three variants each:

| Workload | pg_silver (live) | pg_gold (precomputed SQL) | MongoDB |
|---|---|---|---|
| block_detail | 62 | 0.47 | 0.63 |
| trend_10y | 70.7 | 0.76 | 1.00 |

Live vs precomputed differs ~100×; precomputed Postgres vs MongoDB differs ~30%.
With only two variants (live SQL vs MongoDB) this would have looked like
"MongoDB is 100× faster", which is a different, wrong conclusion.

## B2. Index experiment (`*_index_experiment.md`)

| Step | Index size | block_detail | trend_10y | Plan |
|---|---|---|---|---|
| 0 none | – | 65.5 | 69.3 | Seq Scan |
| 1 `(sale_month)` | 6.7 MB | 8.9 | 39.8 | max(sale_month) = one index lookup |
| 2 `+ (block_id, sale_month)` | 26.4 MB | 0.22 | 26.9 | Bitmap scan for one building |
| 3 covering `INCLUDE (flat_type_id, resale_price)` | 42.4 MB | 0.26 | 7.9 | Index Only Scan, 0 heap fetches |

- Step 1: finding the latest month was ~86% of the building query's cost.
  Reading the plan, not guessing, found that.
- Step 3: the covering index answers from the index alone. Needs VACUUM
  (visibility map), otherwise the table is still visited.

## B3. Write cost (`*_write_cost.md`)

Full reload of 988,657 rows, 3 rounds:

| Strategy | Total | vs none | Index size after |
|---|---|---|---|
| No indexes | 24.9 s | – | – |
| Maintained during load | 27.1 s | +9% | 52.5 MB |
| Drop → load → rebuild | 25.5 s | +2% | 42.4 MB |

Row-by-row maintenance splits B-tree pages (rows arrive out of key order), giving a
24% larger index; one sorted build packs pages full. Migration 017 adopts
drop → load → rebuild inside `silver.load_resale()`.

## B4. With indexes, same machine (`*_summary.md`, after `--keep 3`)

| Workload | pg_silver | pg_gold | MongoDB |
|---|---|---|---|
| block_detail | 0.228 | 0.208 | 0.245 |
| trend_10y | 6.811 | 0.535 | 0.649 |
| budget_search | – | 0.707 | 0.666 |
| mrt_800m | 0.419 (PostGIS, p95 2.3) | – | 0.364 |

- Lookups: indexes alone bring the normalised, live query level with precomputed
  SQL and MongoDB.
- Aggregation: precomputation still wins ~10×, in either database.

## B5. Scale experiment (`*_scale.md`, second run, after the query fix below)

Pages = 8 KB pages touched (from EXPLAIN ANALYZE BUFFERS).

| Rows | 101k | 251k | 500k | 989k |
|---|---|---|---|---|
| No index, serial: block_detail | 7.6 | 18.5 | 40.9 | 84.0 |
| … pages | 2,021 | 4,975 | 9,961 | 19,773 |
| Indexed: block_detail, pages | 19 | 20 | 20 | 20 |
| Indexed: trend_10y | 1.6 | 3.1 | 3.9 | 3.4 |
| … pages | 2,148 | 2,182 | 2,186 | 2,179 |
| pg_gold block_detail | 0.21 | 0.23 | 0.24 | 0.29 |
| MongoDB block_detail | 0.25 | 0.26 | 0.30 | 0.35 |

- **Sequential scan is linear.** Pages grow exactly with rows; serial time per
  1,000 pages stays at 3.7–4.3 ms. block_detail touches ~2× the table's pages
  because it scans twice (latest month, then the building's rows).
- **Indexed lookups are flat.** 19–20 pages at every size: a 10× bigger table
  added at most one page to the lookup (a B-tree grows by levels, logarithmically).
- **Indexed trend is flat once the answer is fixed** (≥250k rows = 120 months).
  Its ~2,150 pages are about one index descent per building in the town, which
  doesn't depend on how many sales exist.
- **Precomputed reads stay flat** (sizes of the answers, not of the tables).
- **Pipeline:** load is linear (~25 s per million rows); `gold.refresh()` is
  ~19–21 s at every size, because the gold views are dominated by the recent
  24 months, which are the same at every size.

## B6. A non-sargable predicate, found by the scale experiment

The first scale run showed the indexed trend query growing (3.3 → 4.6 → 7.0 ms)
after its answer had stopped growing. Cause: the filter
`extract(year FROM sale_month) >= …` is a function of the column, which no B-tree
on `sale_month` can search, so every year of history was read and discarded.
Rewritten as `sale_month >= make_date(…)` (same answers, verified): at full size
6.96 → 3.4 ms, and pages became constant.

## B7. Parallel query hurts on the emulated Mac

No-index timings, default settings (parallel) vs `max_parallel_workers_per_gather = 0`:

| Rows | 101k | 251k | 500k | 989k |
|---|---|---|---|---|
| Workers launched | 0 | 1 | 2 | 2 |
| block_detail parallel | 8.1 | 27.2 | 104.3 | 115.6 |
| block_detail serial | 7.6 | 18.5 | 40.9 | 84.0 |
| trend_10y parallel | 7.9 | 23.2 | 81.9 | 82.3 |
| trend_10y serial | 7.8 | 17.8 | 29.3 | 48.7 |

- Workers appear exactly at Postgres' size thresholds (table ≥ 8 MB → 1 worker,
  ≥ 24 MB → 2; capped at 2). This explains the first run's odd curve: steep
  where workers were added, flat where the count stayed at 2.
- Here every parallel plan was **slower** than serial, by up to 2.5×. Likely
  cause: starting and coordinating worker processes is expensive under x86
  emulation inside Docker Desktop's VM.
- **Prediction for the Windows run (native x64):** parallel should beat serial
  at 500k+ rows. **Confirmed (A4):** on Windows, parallel was 1.1–1.6× faster
  with the same workers and the same pages, so the Mac slowdown was an
  emulation artefact, not a property of Postgres.

## B8. Concurrency (`20261019-093232_Mac_concurrency.md`, 32 clients, 20 rounds)

Many clients act on the same thing at the same instant (`concurrency.py`).
Correct = one winner; clean = every client got a real answer, no errors.

| booking race (same slot) | correct? | clean? | double bookings | deadlocks | gave up | bookings/s, no conflicts |
|---|---|---|---|---|---|---|
| naive check-then-insert | no | yes | 20/20 rounds, up to 32 on one slot | 0 | 0 | 3,665 |
| lock the listing (`FOR UPDATE`) | yes | yes | 0 | 0 | 0 | 201 |
| `SERIALIZABLE` + retry | yes | yes | 0 | 0 (620 serialization retries) | 0 | 932 (9,189 retries) |
| `EXCLUDE` constraint + retry | yes | **no** | 0 | 3,262 | 62 | 5,270 |
| advisory lock on (listing, slot) + constraint | yes | yes | 0 | 0 | 0 | 3,894 |

| accept race (one listing) | correct? | clean? | most accepted | deadlocks |
|---|---|---|---|---|
| naive | no | no | 32 | 527 |
| partial unique index only | yes | no | 1 | 559 (+61 unique-index errors) |
| `FOR UPDATE` (app.accept_offer) | yes | yes | 1 | 0 (620 clean refusals) |

- Naive code is wrong under concurrency every time: check-then-write lets every
  client pass the check before anyone writes.
- The `EXCLUDE` constraint never allowed a double booking, but it inserts and
  THEN checks, so same-slot buyers wait on each other's uncommitted rows and
  deadlock (confirmed in two separate runs; not seen on the Linux dev VM, so it
  depends on timing). Correct is not the same as clean.
- Locking the whole listing is correct and clean but serialises every booking
  of the listing: 19x fewer bookings/s than the slot lock when nobody conflicts.
- `SERIALIZABLE` aborted ~2 transactions per booking that never conflicted:
  its predicate locks cover index pages, not individual slots, so neighbouring
  slots look like conflicts.
- **Decision:** `app.book_viewing()` takes the slot lock (migration 023), with the
  constraint kept as the guarantee; `app.accept_offer()` keeps `FOR UPDATE`.
- Mac = x86 emulation (see B7): the correctness columns stand; take the speeds
  from a Windows run before quoting them (to do: A7).

## B9. Partitioning by year (`20261019-150348_..._partitioning.md`, 1990-2026, 38 partitions, n = 30)

Migration 024 split `silver.resale_transaction` (~1M rows) into one partition per
year. Compared with an unpartitioned copy with the same rows, keys and indexes.

| query | unpartitioned (ms) | partitioned (ms) | partitioned vs not | partitions read |
|---|---|---|---|---|
| recent_2y (date filter) | 18.9 | 16.9 | 1.1x faster | 4 of 38 |
| one_old_year (one year) | 2.3 | 2.0 | 1.2x faster | 1 of 38 |
| block_recent (building + date) | 0.02 | 0.12 | 4.5x slower | 4 of 38 |
| trend_10y_town (date + joins) | 4.7 | 10.5 | 2.2x slower | 12 of 38 |
| block_all_time (no date filter) | 0.06 | 2.16 | 35x slower | 38 of 38 |
| whole_table | 107 | 108 | same | 38 of 38 |
| block_all_time from gold (migration 025) | - | 0.02 | 3x faster than unpartitioned | - |

Fresh plans (plan + run). With prepared statements the gaps shrink but keep their
direction (block_all_time 9.4x, block_recent 1.4x slower; recent_2y 1.2x faster).
Removing a year (19,373 rows): DELETE 8.4 ms, DETACH PARTITION 4.2 ms.
Size with indexes: 170 MB unpartitioned, 201 MB partitioned (+18%).

- **Pruning works**, at plan time (literal dates) and at run time (dates from a
  subquery: skipped partitions show "never executed"). But at ~1M rows (fits in
  memory) a B-tree on `sale_month` already reaches the same rows, so the gain on
  date-filtered queries is only 10-20%.
- **Why the trend query got slower:** same plan shape on both tables (642
  buildings in the town, nested loop into the sales index), but the inner side
  is one index search per building unpartitioned and an Append of **12** index
  searches per building partitioned: 642 x 12 = 7,704 index descents instead
  of 642, most finding 0-1 rows.
- **Why single-building lookups got slower:** planning grows with the number
  of partitions considered (0.01 -> 0.10 ms; 2.04 ms when all 38 are), and with
  no date filter every year's index is searched. Prepared statements don't
  remove it: in PostgreSQL 16 a cached generic plan still has to open and lock
  every partition it may touch.
- **The app's own hot paths are unaffected:** the trend chart and ranking read
  gold materialized views, not silver. The one silver query on a hot path
  (highest floor per building, 30x per search) moved to `gold.block_sale_facts`
  (migration 025): 0.02 ms, faster than before partitioning.
- **Size +18%:** the primary key and the source-row unique key must include
  `sale_month` (wider entries), plus per-partition overhead (38 tables, 4 index
  trees each).
- **Decision:** keep partitioning for growth (~25k rows/month) and data
  lifecycle (archive/drop a year by DETACH, no DELETE + VACUUM), with hot reads
  served from gold. At this size it is not a speed feature; it would become one
  at tens of millions of rows or data larger than memory.

## B10. OLAP cube vs live aggregation (`20261019-154356_..._olap.md`, n = 30)

`gold.market_cube` (migration 026): one pass of
`GROUP BY ROLLUP(region, town), CUBE(flat_type), ROLLUP(year)` over all ~1M sales
-> 6,909 cells, 1.5 MB, built in 7.1 s. Six questions of a drill-down session, through
the API's own code, from the cube and live from the sales:

| question | rows | cube (ms) | live (ms) | cube faster by |
|---|---|---|---|---|
| all of Singapore, by region | 5 | 0.53 | 1,880 | 3,528x |
| West, by town (drill-down) | 7 | 0.53 | 684 | 1,283x |
| Jurong West, by flat type (drill-down) | 5 | 0.55 | 199 | 364x |
| Jurong West 4-room, by year (pivot) | 37 | 1.06 | 145 | 136x |
| 2026, by town (slice) | 26 | 0.71 | 223 | 313x |
| 4-room in 2026, by region (dice) | 5 | 0.68 | 214 | 312x |

Every answer identical (also checked by `backend/tests/04_insights.py`, 15 checks,
including towns summing to their region and regions to the total).

- **Cube time is flat (0.5-1 ms) whatever the slice; live time grows with the
  rows in the slice**: 145 ms for one town's 4-room flats, 1.9 s for all of
  Singapore. Live, the opening view of the explorer alone would take ~2 s and a
  six-click session 3.3 s; from the cube the whole session takes 4 ms.
- **Cost:** 7.1 s per data load (`gold.refresh()`) and 1.5 MB. That is less than
  four live "all of Singapore" queries, so the cube pays for itself within the
  first two sessions after each monthly load.
- **Why the cube is built from the sales, not from `gold.market_monthly`:** a
  median cannot be rolled up from smaller groups (the median of monthly medians
  is not the yearly median). Counts and sums could be; medians must see the rows.
  So the cube is one pass over the facts with grouping sets, not a sum of other
  aggregates.
- The rolled-up "all" is a NULL; `GROUPING()` distinguishes it from a real NULL,
  and the unique index uses `NULLS NOT DISTINCT` (PostgreSQL 15+) so each cell is
  exactly one row (also what `REFRESH ... CONCURRENTLY` requires).
- Note 2026 is a partial year (to October) in this data.
