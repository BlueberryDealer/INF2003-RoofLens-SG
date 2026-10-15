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

- **Earth model:** both sides use a sphere for `mrt_800m` (`use_spheroid = false`
  in PostGIS), but the radii can differ slightly.
- **Park distance is not benchmarked:** Postgres measures to a park's edge,
  MongoDB's `$geoNear` to a point inside it. Different questions.
- **Indexes as of this run:** `silver.resale_transaction` deliberately has **no
  secondary indexes** yet, so `pg_silver` scans the sales table. This is the
  baseline for the index experiments below, not the best Postgres can do.

## Planned experiments (each: change one thing, re-run, compare)

1. Index `silver.resale_transaction (block_id)` → effect on `block_detail / pg_silver`.
2. Index `silver.resale_transaction (sale_month)` and a composite for town/type → `trend_10y`.
3. Scale: run at 100k / 500k / full rows (`CALL silver.load_resale(NULL, 'YYYY-MM')`
   loads a subset) to see how each variant grows with data size.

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
