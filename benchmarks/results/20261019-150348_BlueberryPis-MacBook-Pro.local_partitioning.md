# Partitioning experiment (BlueberryPis-MacBook-Pro.local, PostgreSQL 16.4 (Debian 16.4-1.pgdg110+2))

silver.resale_transaction: 38 yearly partitions, 1990-01 to 2026-10. Compared with an unpartitioned copy (same rows, keys and indexes). Median of 30 runs; each query planned afresh. Building 8242, town 27, flat type 4, old year 2016.

## Fresh plans (EXPLAIN ANALYZE, server-side)

| query | unpartitioned: plan + run (ms) | partitioned: plan + run (ms) | total, partitioned vs not | partitions read / in plan |
|---|---|---|---|---|
| recent_2y | 0.09 + 18.83 | 0.17 + 16.70 | 1.1x faster | 4 / 4 of 38 |
| block_recent | 0.01 + 0.01 | 0.10 + 0.02 | 4.5x slower | 4 / 4 of 38 |
| trend_10y_town | 0.15 + 4.55 | 0.56 + 9.89 | 2.2x slower | 12 / 12 of 38 |
| one_old_year | 0.02 + 2.29 | 0.04 + 1.95 | 1.2x faster | 1 / 1 of 38 |
| block_all_time | 0.03 + 0.03 | 2.04 + 0.12 | 34.9x slower | 38 / 38 of 38 |
| whole_table | 0.09 + 107.05 | 0.51 + 107.00 | 1.0x slower | 38 / 38 of 38 |
| block_all_time from gold (fix) | - | 0.01 + 0.01 | vs 0.06 unpartitioned | - |

## Prepared statements (as the API runs repeated queries; client-side, round trip included)

| query | unpartitioned (ms) | partitioned (ms) | partitioned vs not |
|---|---|---|---|
| recent_2y | 19.49 | 16.80 | 1.2x faster |
| block_recent | 0.25 | 0.35 | 1.4x slower |
| trend_10y_town | 4.85 | 10.88 | 2.2x slower |
| one_old_year | 2.53 | 2.16 | 1.2x faster |
| block_all_time | 0.26 | 2.48 | 9.4x slower |
| whole_table | 101.70 | 106.55 | 1.0x slower |
| block_all_time from gold (fix) | - | 0.19 | - |

Partitions read = executed (runtime pruning can skip partitions that are in the plan). In plan < total = pruned while planning.

## Removing one year (2016, 19,373 rows), rolled back

| method | time (ms) |
|---|---|
| DELETE from the unpartitioned table | 8.4 |
| DETACH PARTITION | 4.2 |

The DELETE also leaves dead rows for VACUUM to clean up; DETACH only changes the catalogue (the detached year becomes an ordinary table that can be archived or dropped).

Total size with indexes: unpartitioned 170.2 MB, partitioned 201.3 MB.

## Plans: trend_10y_town

Unpartitioned:

```
GroupAggregate (actual rows=120 loops=1)
  Group Key: t.sale_month
  ->  Sort (actual rows=8079 loops=1)
        Sort Key: t.sale_month
        Sort Method: quicksort  Memory: 508kB
        ->  Nested Loop (actual rows=8079 loops=1)
              ->  Hash Join (actual rows=642 loops=1)
                    Hash Cond: (b.street_id = s.street_id)
                    ->  Seq Scan on block b (actual rows=10022 loops=1)
                    ->  Hash (actual rows=26 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          ->  Seq Scan on street s (actual rows=26 loops=1)
                                Filter: (town_id = '27'::smallint)
                                Rows Removed by Filter: 571
              ->  Index Only Scan using resale_flat_block_id_sale_month_flat_type_id_resale_price_idx on resale_flat t (actual rows=13 loops=642)
                    Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                    Filter: (flat_type_id = '4'::smallint)
                    Rows Removed by Filter: 13
                    Heap Fetches: 0
```

Partitioned:

```
GroupAggregate (actual rows=120 loops=1)
  Group Key: t.sale_month
  ->  Sort (actual rows=8079 loops=1)
        Sort Key: t.sale_month
        Sort Method: quicksort  Memory: 508kB
        ->  Nested Loop (actual rows=8079 loops=1)
              ->  Hash Join (actual rows=642 loops=1)
                    Hash Cond: (b.street_id = s.street_id)
                    ->  Seq Scan on block b (actual rows=10022 loops=1)
                    ->  Hash (actual rows=26 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          ->  Seq Scan on street s (actual rows=26 loops=1)
                                Filter: (town_id = '27'::smallint)
                                Rows Removed by Filter: 571
              ->  Append (actual rows=13 loops=642)
                    ->  Index Only Scan using resale_transaction_y2016_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2016 t_1 (actual rows=0 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 0
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2017_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2017 t_2 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2018_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2018 t_3 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2019_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2019 t_4 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2020_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2020 t_5 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2021_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2021 t_6 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2022_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2022 t_7 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 2
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2023_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2023 t_8 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2024_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2024 t_9 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2025 t_10 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Index Only Scan using resale_transaction_y2026_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2026 t_11 (actual rows=1 loops=642)
                          Index Cond: ((block_id = b.block_id) AND (sale_month >= '2016-11-01'::date))
                          Filter: (flat_type_id = '4'::smallint)
                          Rows Removed by Filter: 1
                          Heap Fetches: 0
                    ->  Seq Scan on resale_transaction_y2027 t_12 (actual rows=0 loops=642)
                          Filter: ((sale_month >= '2016-11-01'::date) AND (flat_type_id = '4'::smallint) AND (block_id = b.block_id))
```
