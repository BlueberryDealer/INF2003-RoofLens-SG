# Index experiment 2026-10-15 14:49 (Mac, 30 iterations, seed 42)

| Step | Query | Index size MB | Build s | Median ms | p95 ms | vs baseline | How resale_transaction was read |
|---|---|---|---|---|---|---|---|
| 0 baseline | block_detail | 0.0 | 0.0 | 65.967 | 70.857 | 1x | Seq Scan |
| 0 baseline | trend_10y | 0.0 | 0.0 | 71.269 | 86.601 | 1x | Seq Scan |
| 1 sale_month | block_detail | 6.7 | 0.3 | 9.163 | 9.672 | 7x | Index Only Scan bench_idx_month (heap fetches 0); Bitmap Heap Scan; Bitmap Index Scan bench_idx_month |
| 1 sale_month | trend_10y | 6.7 | 0.3 | 41.491 | 51.648 | 2x | Seq Scan; Index Only Scan bench_idx_month (heap fetches 0) |
| 2 block_month | block_detail | 26.4 | 0.6 | 0.226 | 0.277 | 292x | Index Only Scan bench_idx_month (heap fetches 0); Bitmap Heap Scan; Bitmap Index Scan bench_idx_block_month |
| 2 block_month | trend_10y | 26.4 | 0.6 | 20.250 | 50.761 | 4x | Index Only Scan bench_idx_month (heap fetches 0); Index Scan bench_idx_block_month |
| 3 covering | block_detail | 42.4 | 0.7 | 0.232 | 0.340 | 284x | Index Only Scan bench_idx_month (heap fetches 0); Index Only Scan bench_idx_covering (heap fetches 0) |
| 3 covering | trend_10y | 42.4 | 0.7 | 6.909 | 14.350 | 10x | Index Only Scan bench_idx_month (heap fetches 0); Index Only Scan bench_idx_covering (heap fetches 0) |
