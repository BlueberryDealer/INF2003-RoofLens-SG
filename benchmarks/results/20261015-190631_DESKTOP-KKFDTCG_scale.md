# Scale experiment 2026-10-15 19:06 (DESKTOP-KKFDTCG, AMD64, 50 iterations, seed 42)

## Data and pipeline per size

| Size | Sales from | Rows | Table MB | Index MB | market_monthly rows | Mongo buckets | Load s | Refresh s | Sync s |
|---|---|---|---|---|---|---|---|---|---|
| 100k | 2022-12 | 101,292 | 8 | 9 | 5,414 | 627 | 2.3 | 15.4 | 2.0 |
| 250k | 2016-08 | 250,640 | 19 | 23 | 13,876 | 1,389 | 5.7 | 15.1 | 1.9 |
| 500k | 2006-03 | 500,064 | 39 | 46 | 26,689 | 2,544 | 11.1 | 15.3 | 3.0 |
| full | start | 988,657 | 77 | 90 | 45,045 | 4,228 | 22.9 | 14.9 | 3.0 |

## Read latency: median ms (p95)

| Workload | Variant | 100k | 250k | 500k | full |
|---|---|---|---|---|---|
| block_detail | mongo | 0.445 (0.626) | 0.478 (0.717) | 0.460 (0.685) | 0.495 (0.731) |
| block_detail | pg_gold | 0.345 (0.488) | 0.345 (0.509) | 0.342 (0.494) | 0.361 (0.477) |
| block_detail | pg_silver | 0.348 (0.437) | 0.615 (0.738) | 0.589 (0.744) | 0.576 (0.789) |
| block_detail | pg_silver_noidx | 6.226 (7.022) | 13.391 (15.429) | 27.996 (29.909) | 46.114 (48.543) |
| block_detail | pg_silver_noidx_serial | 6.830 (8.640) | 15.194 (16.280) | 29.693 (31.554) | 58.267 (61.127) |
| trend_10y | mongo_buckets | 0.630 (0.945) | 0.852 (1.056) | 0.748 (0.959) | 0.794 (1.109) |
| trend_10y | pg_gold | 0.417 (0.551) | 0.559 (0.762) | 0.535 (0.684) | 0.612 (0.751) |
| trend_10y | pg_silver | 1.642 (3.263) | 3.141 (5.934) | 3.048 (6.161) | 3.380 (6.252) |
| trend_10y | pg_silver_noidx | 6.664 (9.546) | 10.911 (12.972) | 19.093 (20.558) | 24.916 (27.098) |
| trend_10y | pg_silver_noidx_serial | 7.108 (9.638) | 15.497 (18.488) | 24.279 (27.985) | 39.568 (44.263) |
| budget_search | mongo | 0.964 (1.621) | 1.002 (1.882) | 0.940 (1.689) | 1.191 (2.277) |
| budget_search | pg_gold | 0.751 (1.279) | 0.797 (1.330) | 0.758 (1.250) | 0.834 (1.509) |

## Query plans of the live queries (one input each)

Pages = 8 KB pages touched (shared buffers hit + read). Workers = parallel workers launched.

| Size | Workload | Variant | Workers | Pages | Planning ms | Exec ms | How resale_transaction was read |
|---|---|---|---|---|---|---|---|
| 100k | block_detail | pg_silver (indexed) | 0 | 19 | 0.25 | 0.10 | Index Only Scan idx_resale_sale_month; Index Only Scan idx_resale_block_month_cov |
| 100k | trend_10y | pg_silver (indexed) | 0 | 2,149 | 0.23 | 8.22 | Index Only Scan idx_resale_block_month_cov |
| 100k | block_detail | pg_silver_noidx | 0 | 2,021 | 0.21 | 9.95 | Seq Scan |
| 100k | trend_10y | pg_silver_noidx | 0 | 1,573 | 0.20 | 10.71 | Seq Scan |
| 100k | block_detail | pg_silver_noidx_serial | 0 | 2,021 | 0.23 | 9.93 | Seq Scan |
| 100k | trend_10y | pg_silver_noidx_serial | 0 | 1,573 | 0.20 | 10.68 | Seq Scan |
| 250k | block_detail | pg_silver (indexed) | 0 | 20 | 0.26 | 0.10 | Index Only Scan idx_resale_sale_month; Index Only Scan idx_resale_block_month_cov |
| 250k | trend_10y | pg_silver (indexed) | 0 | 2,183 | 0.30 | 5.61 | Index Only Scan idx_resale_block_month_cov |
| 250k | block_detail | pg_silver_noidx | 1 | 4,975 | 0.24 | 17.29 | Seq Scan |
| 250k | trend_10y | pg_silver_noidx | 1 | 3,688 | 0.24 | 16.85 | Seq Scan |
| 250k | block_detail | pg_silver_noidx_serial | 0 | 4,975 | 0.24 | 24.67 | Seq Scan |
| 250k | trend_10y | pg_silver_noidx_serial | 0 | 3,050 | 0.22 | 25.94 | Seq Scan |
| 500k | block_detail | pg_silver (indexed) | 0 | 20 | 0.24 | 0.10 | Index Only Scan idx_resale_sale_month; Index Only Scan idx_resale_block_month_cov |
| 500k | trend_10y | pg_silver (indexed) | 0 | 2,187 | 1.64 | 9.83 | Index Only Scan idx_resale_block_month_cov |
| 500k | block_detail | pg_silver_noidx | 2 | 9,961 | 0.35 | 33.24 | Seq Scan |
| 500k | trend_10y | pg_silver_noidx | 2 | 6,819 | 0.29 | 23.19 | Seq Scan |
| 500k | block_detail | pg_silver_noidx_serial | 0 | 9,961 | 0.23 | 49.45 | Seq Scan |
| 500k | trend_10y | pg_silver_noidx_serial | 0 | 5,543 | 0.24 | 34.57 | Seq Scan |
| full | block_detail | pg_silver (indexed) | 0 | 20 | 0.25 | 0.09 | Index Only Scan idx_resale_sale_month; Index Only Scan idx_resale_block_month_cov |
| full | trend_10y | pg_silver (indexed) | 0 | 2,180 | 0.27 | 6.09 | Index Only Scan idx_resale_block_month_cov |
| full | block_detail | pg_silver_noidx | 2 | 19,773 | 0.23 | 57.90 | Seq Scan |
| full | trend_10y | pg_silver_noidx | 2 | 11,725 | 0.29 | 27.19 | Seq Scan |
| full | block_detail | pg_silver_noidx_serial | 0 | 19,773 | 0.24 | 97.05 | Seq Scan |
| full | trend_10y | pg_silver_noidx_serial | 0 | 10,449 | 0.24 | 50.25 | Seq Scan |

Postgres settings: shared_buffers=128MB, work_mem=4MB, max_parallel_workers_per_gather=2, min_parallel_table_scan_size=8MB

Note: below ~250k rows less than 10 years of sales are loaded, so trend_10y returns fewer months there.
