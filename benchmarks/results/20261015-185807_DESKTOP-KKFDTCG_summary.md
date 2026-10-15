# Benchmark 2026-10-15 18:58

| Setting | Value |
|---|---|
| host | DESKTOP-KKFDTCG |
| platform | Windows-11-10.0.26300-SP0 |
| machine | AMD64 |
| processor | Intel64 Family 6 Model 183 Stepping 1, GenuineIntel |
| cpu_count | 20 |
| python | 3.13.12 |
| postgres | 16.4 (Debian 16.4-1.pgdg110+2) |
| mongodb | 7.0.45 |
| resale_rows | 988657 |
| iterations | 100 |
| warmup | 10 |
| seed | 42 |

| Workload | Variant | n | Median ms | p95 ms | Mean ms | Min ms |
|---|---|---|---|---|---|---|
| block_detail | pg_silver | 100 | 0.393 | 0.624 | 0.423 | 0.242 |
| block_detail | pg_gold | 100 | 0.373 | 0.580 | 0.389 | 0.206 |
| block_detail | mongo | 100 | 0.512 | 0.816 | 0.548 | 0.337 |
| mrt_800m | pg_postgis | 100 | 0.461 | 1.960 | 0.781 | 0.245 |
| mrt_800m | mongo_geonear | 100 | 0.603 | 0.866 | 0.642 | 0.440 |
| trend_10y | pg_silver | 100 | 3.136 | 6.949 | 3.483 | 1.232 |
| trend_10y | pg_gold | 100 | 0.522 | 0.634 | 0.531 | 0.373 |
| trend_10y | mongo_buckets | 100 | 0.664 | 0.930 | 0.693 | 0.470 |
| budget_search | pg_gold | 100 | 0.783 | 1.375 | 0.842 | 0.326 |
| budget_search | mongo | 100 | 0.967 | 1.742 | 1.037 | 0.436 |
