# Index experiment 2026-10-15 18:58 (DESKTOP-KKFDTCG, 50 iterations, seed 42)

| Step | Query | Index size MB | Build s | Median ms | p95 ms | vs baseline | How resale_transaction was read |
|---|---|---|---|---|---|---|---|
| 0 baseline | block_detail | 0.0 | 0.0 | 39.494 | 43.070 | 1x | Seq Scan |
| 0 baseline | trend_10y | 0.0 | 0.0 | 17.762 | 19.197 | 1x | Seq Scan |
| 1 sale_month | block_detail | 6.7 | 0.2 | 9.851 | 11.591 | 4x | Index Only Scan bench_idx_month (heap fetches 0); Bitmap Heap Scan; Bitmap Index Scan bench_idx_month |
| 1 sale_month | trend_10y | 6.7 | 0.2 | 22.092 | 24.202 | 1x | Bitmap Heap Scan; Bitmap Index Scan bench_idx_month |
| 2 block_month | block_detail | 26.4 | 0.5 | 0.258 | 0.424 | 153x | Index Only Scan bench_idx_month (heap fetches 0); Bitmap Heap Scan; Bitmap Index Scan bench_idx_block_month |
| 2 block_month | trend_10y | 26.4 | 0.5 | 6.482 | 10.760 | 3x | Index Scan bench_idx_block_month |
| 3 covering | block_detail | 42.4 | 0.5 | 0.287 | 0.371 | 137x | Index Only Scan bench_idx_month (heap fetches 0); Index Only Scan bench_idx_covering (heap fetches 0) |
| 3 covering | trend_10y | 42.4 | 0.5 | 3.523 | 6.632 | 5x | Index Only Scan bench_idx_covering (heap fetches 0) |
