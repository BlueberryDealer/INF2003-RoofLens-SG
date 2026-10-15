# Index experiment 2026-10-15 14:49 (Mac, 30 iterations, seed 42)

| Step | Query | Index size MB | Build s | Median ms | p95 ms | vs baseline | How resale_transaction was read |
|---|---|---|---|---|---|---|---|
| 0 baseline | block_detail | 0.0 | 0.0 | 65.520 | 70.865 | 1x | Seq Scan |
| 0 baseline | trend_10y | 0.0 | 0.0 | 69.301 | 78.941 | 1x | Seq Scan |
| 1 sale_month | block_detail | 6.7 | 0.3 | 8.859 | 9.415 | 7x | Index Only Scan bench_idx_month (heap fetches 0); Bitmap Heap Scan; Bitmap Index Scan bench_idx_month |
| 1 sale_month | trend_10y | 6.7 | 0.3 | 39.840 | 49.188 | 2x | Seq Scan; Index Only Scan bench_idx_month (heap fetches 0) |
| 2 block_month | block_detail | 26.4 | 0.6 | 0.217 | 0.496 | 301x | Index Only Scan bench_idx_month (heap fetches 0); Bitmap Heap Scan; Bitmap Index Scan bench_idx_block_month |
| 2 block_month | trend_10y | 26.4 | 0.6 | 26.932 | 45.362 | 3x | Index Only Scan bench_idx_month (heap fetches 0); Index Scan bench_idx_block_month |
| 3 covering | block_detail | 42.4 | 0.7 | 0.260 | 0.393 | 252x | Index Only Scan bench_idx_month (heap fetches 0); Index Only Scan bench_idx_covering (heap fetches 0) |
| 3 covering | trend_10y | 42.4 | 0.7 | 7.936 | 17.273 | 9x | Index Only Scan bench_idx_month (heap fetches 0); Index Only Scan bench_idx_covering (heap fetches 0) |
