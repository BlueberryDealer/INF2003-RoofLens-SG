# Plan cache check 2026-10-16 00:32 (DESKTOP-KKFDTCG, 988,657 rows, block_detail pg_silver, 200 iterations, seed 42)

| Mode | psycopg prepare_threshold | plan_cache_mode | Median ms | p95 ms |
|---|---|---|---|---|
| not_prepared | None | auto | 1.132 | 1.968 |
| default | 5 | auto | 0.386 | 0.544 |
| prepared_custom | 0 | force_custom_plan | 0.476 | 0.607 |
| prepared_generic | 0 | force_generic_plan | 0.606 | 0.809 |

| Plan | Est. cost | Pages | Planning ms | Exec ms | Scans |
|---|---|---|---|---|---|
| force_custom_plan | 39.3 | 37 | 1.29 | 0.36 | Index Scan block_pkey; Index Scan street_pkey; Index Scan town_pkey; Seq Scan flat_type; Subquery Scan; Index Only Scan idx_resale_sale_month; Index Only Scan idx_resale_block_month_cov; Index Scan block_amenity_nearest_pkey |
| force_generic_plan | 39.3 | 20 | 0.45 | 0.12 | Index Scan block_pkey; Index Scan street_pkey; Index Scan town_pkey; Seq Scan flat_type; Subquery Scan; Index Only Scan idx_resale_sale_month; Index Only Scan idx_resale_block_month_cov; Index Scan block_amenity_nearest_pkey |
