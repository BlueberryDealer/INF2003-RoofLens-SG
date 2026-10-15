# Benchmark findings (Mac, indicative)

All numbers below come from the Mac (Apple Silicon, PostGIS image running under
x86 emulation, Docker Desktop). They are **indicative**: the official runs are on
the Windows x64 PC (see README). Each claim cites the results file it came from
in `benchmarks/results/`. Medians in ms unless stated.

## 1. Precomputation, not the document model, explains the speed

First comparison (before indexes), `block_detail` and `trend_10y` with three variants each:

| Workload | pg_silver (live) | pg_gold (precomputed SQL) | MongoDB |
|---|---|---|---|
| block_detail | 62 | 0.47 | 0.63 |
| trend_10y | 70.7 | 0.76 | 1.00 |

Live vs precomputed differs ~100×; precomputed Postgres vs MongoDB differs ~30%.
With only two variants (live SQL vs MongoDB) this would have looked like
"MongoDB is 100× faster", which is a different, wrong conclusion.

## 2. Index experiment (`*_index_experiment.md`)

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

## 3. Write cost (`*_write_cost.md`)

Full reload of 988,657 rows, 3 rounds:

| Strategy | Total | vs none | Index size after |
|---|---|---|---|
| No indexes | 24.9 s | – | – |
| Maintained during load | 27.1 s | +9% | 52.5 MB |
| Drop → load → rebuild | 25.5 s | +2% | 42.4 MB |

Row-by-row maintenance splits B-tree pages (rows arrive out of key order), giving a
24% larger index; one sorted build packs pages full. Migration 017 adopts
drop → load → rebuild inside `silver.load_resale()`.

## 4. With indexes, same machine (`*_summary.md`, after `--keep 3`)

| Workload | pg_silver | pg_gold | MongoDB |
|---|---|---|---|
| block_detail | 0.228 | 0.208 | 0.245 |
| trend_10y | 6.811 | 0.535 | 0.649 |
| budget_search | – | 0.707 | 0.666 |
| mrt_800m | 0.419 (PostGIS, p95 2.3) | – | 0.364 |

- Lookups: indexes alone bring the normalised, live query level with precomputed
  SQL and MongoDB.
- Aggregation: precomputation still wins ~10×, in either database.

## 5. Scale experiment (`*_scale.md`, second run, after the query fix below)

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

## 6. A non-sargable predicate, found by the scale experiment

The first scale run showed the indexed trend query growing (3.3 → 4.6 → 7.0 ms)
after its answer had stopped growing. Cause: the filter
`extract(year FROM sale_month) >= …` is a function of the column, which no B-tree
on `sale_month` can search, so every year of history was read and discarded.
Rewritten as `sale_month >= make_date(…)` (same answers, verified): at full size
6.96 → 3.4 ms, and pages became constant.

## 7. Parallel query hurts on the emulated Mac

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
  emulation inside Docker Desktop's VM. Not yet proven.
- **Prediction for the Windows run (native x64):** parallel should beat serial
  at 500k+ rows. If it does, the Mac result was an emulation artefact; if not,
  the cost is in the Docker setup.

## Open questions for the Windows run

1. Does parallel query help on native x64 (section 7)?
2. The indexed `pg_silver` block query measures 0.24 ms at 100k but 0.45–0.73 ms
   at 250k+, while its server execution time (0.11–0.22 ms) and pages (20) are
   constant. The extra time is outside execution; planning time is now recorded
   in the scale results to check this.
3. The PostGIS `mrt_800m` p95 tail (2.3 ms vs median 0.42).
4. Mac runs vary between sessions (no-index block_detail at full size: 65.5 ms in
   the index experiment, 84 ms serial / 116 ms parallel in the scale run). Report
   only same-session comparisons, and official numbers from Windows.
