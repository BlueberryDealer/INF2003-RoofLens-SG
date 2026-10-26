# Report evidence (Mac, PostgreSQL 16.4 (Debian 16.4-1.pgdg110+2), 2026-10-26 21:12)

## A. Functional dependencies, checked on the raw data

Raw rows checked: 988,657

| dependency | result | meaning |
|---|---|---|
| street -> town (stored once per street) | 0 | streets in two towns |
| (street, block) -/-> lease year: a block number is not a building | 3 | addresses with more than one lease start (rebuilt blocks), so the key is (street, block, lease year) |
| flat model -/-> flat type | 10 | flat models that occur with several flat types, so neither determines the other |
| flat type -/-> flat model | 5 | flat types that occur with several models |
| (sale month, lease year) -> remaining lease (derived, not stored) | 1 | rows (of those that have it) where the published remaining lease differs from 99 - (sale year - lease year) by more than a year |
| town -> region (one region per town) | 0 | towns without exactly one region (region_id is a single NOT-NULL-in-practice column) |

Candidate keys of every table (primary key and UNIQUE constraints):

| table | candidate keys |
|---|---|
| app.app_user | (user_id) |
| app.listing | (listing_id) |
| app.offer | (offer_id) |
| app.saved_search | (search_id); (user_id, name) |
| app.viewing | (viewing_id) |
| app.watchlist | (user_id, block_id, flat_type_id) |
| silver.address_location | (street_id, block_no) |
| silver.amenity | (amenity_id); (amenity_id, amenity_type); (source_key) |
| silver.block | (block_id); (street_id, block_no, lease_commence_year) |
| silver.block_hub_commute | (block_id, hub_id) |
| silver.data_correction | (correction_id); (block_no, street_name, field, old_value) |
| silver.employment_hub | (hub_id); (name) |
| silver.flat_model | (flat_model_id); (name) |
| silver.flat_type | (flat_type_id); (name) |
| silver.geocode_rejection | (street_name, block_no) |
| silver.hawker_centre | (amenity_id) |
| silver.mrt_exit | (amenity_id) |
| silver.park | (amenity_id) |
| silver.region | (region_id); (region_name) |
| silver.resale_reject | (reject_id) |
| silver.resale_transaction | (txn_id, sale_month); (source_file_id, source_row_num, sale_month) |
| silver.school | (amenity_id) |
| silver.source_file | (source_file_id); (file_name) |
| silver.street | (street_id); (street_name) |
| silver.town | (town_id); (town_name) |

## B. Redundant relationships: other foreign-key paths between the same tables

25 foreign keys between the silver and app tables.

| direct foreign key | another path to the same table | same fact? |
|---|---|---|
| app.viewing.buyer_id -> app.app_user | app.viewing.listing_id -> app.listing.seller_id -> app.app_user | no: the buyer, not the listing's seller |
| app.offer.buyer_id -> app.app_user | app.offer.listing_id -> app.listing.seller_id -> app.app_user | no: the buyer, not the listing's seller |

2 alternative path(s). A path that reaches the same row would be a redundant link (the same fact twice, free to disagree); one that reaches a different row is a different fact.

## C. The three showcase queries (EXPLAIN ANALYZE on the full data)

| query | execution (ms) | rows | plan operations |
|---|---|---|---|
| 1. Explainable ranking: gold.rank_blocks() (CTEs, percent_rank() window functions, PostGIS distances) | 48 | 20 | Subquery Scan, Limit, Result, Sort, Nested Loop, Incremental Sort, HashAggregate, Nested Loop Left Join, Hash Join, Seq Scan, Hash, Index Scan, Memoize, Aggregate, Values Scan |
| 2. Comparable sales: gold.sale_comparable_premium's query (self-join on ranges, median per sale) | 22,487 | 49,172 | GroupAggregate, Hash Join, Nested Loop, Result, Limit, Append, Index Only Scan Backward, Bitmap Heap Scan, Bitmap Index Scan, Index Scan, Seq Scan, Hash, Sort, Merge Join, CTE Scan, Materialize |
| 3. OLAP cube: gold.market_cube's query (ROLLUP and CUBE, 12 grouping sets in one pass) | 6,993 | 6,909 | GroupAggregate, Gather Merge, Sort, Hash Join, Hash Left Join, Parallel Append, Parallel Seq Scan, Hash, Seq Scan |

## D. B+-trees from the inside (pageinspect)

| index | what | rows | pages | height | fan-out (root) | avg keys per leaf |
|---|---|---|---|---|---|---|
| bench_ev.sales_btree | all sales in ONE table (txn_id) | 988,657 | 2,714 | 3 | 10 | 364 |
| silver.resale_transaction_y2025_pkey | one yearly partition (2025) of the real table | 25,084 | 99 | 2 | 97 | 256 |
| bronze.resale_raw_pkey | raw rows (_load_id, _row_num) | 988,657 | 3,809 | 3 | 19 | 260 |
| silver.block_pkey | buildings | 10,022 | 30 | 2 | 28 | 346 |
| app.app_user_email_ci | accounts, lower(email) | 102 | 2 | 1 | 119 | 102 |

height = levels from root to leaf = pages read by one lookup in the index. With fan-out f, height = ceil(log_f(rows)): each level multiplies the reachable keys by f (a few hundred), so a million keys need 3 levels and a billion only 4 or 5.

## E. Hash index vs B+-tree on the same keys

988,657 keys (txn_id), each index built alone on the same table.

| | B+-tree | hash |
|---|---|---|
| build time | 0.26 s | 0.69 s |
| size | 22.2 MB | 33.6 MB |
| equality lookup, median of 2,000 (round trip) | 119 µs | 119 µs |
| range: txn_id BETWEEN x AND x+1000 | 0.13 ms (Aggregate, Index Only Scan) | 83.85 ms (Finalize Aggregate, Gather, Partial Aggregate, Parallel Seq Scan) |
| ORDER BY txn_id LIMIT 10 | 0.02 ms (Limit, Index Only Scan) | 91.63 ms (Limit, Gather Merge, Sort, Parallel Seq Scan) |

A hash index stores only the hash of each key, in buckets: it can answer `=` and nothing else, because nearby keys land in unrelated buckets. A B+-tree keeps keys in order in linked leaves, so one descent finds the start of a range and the leaves are then read in order. That is why every index in this project is a B+-tree (or GiST for space and time ranges).

## F. Join algorithms: the same query, three ways

| query | method | execution (ms) | joins used |
|---|---|---|---|
| all sales in 2025 by town (large) | planner's choice | 16.8 | 3 x Hash Join |
| all sales in 2025 by town (large) | hash join | 16.9 | 3 x Hash Join |
| all sales in 2025 by town (large) | merge join | 15.7 | 3 x Merge Join |
| all sales in 2025 by town (large) | nested loop | 19.9 | 3 x Nested Loop |
| one building's sales, all years (selective) | planner's choice | 0.3 | 2 x Nested Loop |
| one building's sales, all years (selective) | hash join | 0.4 | 1 x Nested Loop, 1 x Hash Join |
| one building's sales, all years (selective) | merge join | 0.3 | 1 x Nested Loop, 1 x Merge Join |
| one building's sales, all years (selective) | nested loop | 0.3 | 2 x Nested Loop |

Hash join: build a hash table on the smaller input, probe it with each row of the larger (cost ~ both inputs once). Merge join: both inputs sorted on the key, then walked together. Nested loop: for each outer row, look the inner up (with an index, ~ outer rows x index height). The planner estimates each from statistics and picks the cheapest: hash for the large join, nested loop with index lookups when one side is a single building.

## Plans

### 1. Explainable ranking: gold.rank_blocks() (CTEs, percent_rank() window functions, PostGIS distances)

```
Subquery Scan on rank_blocks  (cost=1985.47..1988.17 rows=20 width=298) (actual time=46.959..47.288 rows=20 loops=1)
  Buffers: shared hit=12112 read=389
  ->  Limit  (cost=1985.47..1987.97 rows=20 width=314) (actual time=46.952..47.269 rows=20 loops=1)
        Buffers: shared hit=12112 read=389
        ->  Result  (cost=1985.47..2061.84 rows=611 width=314) (actual time=46.869..47.159 rows=20 loops=1)
              Buffers: shared hit=12112 read=389
              ->  Sort  (cost=1985.47..1987.00 rows=611 width=298) (actual time=45.206..45.217 rows=20 loops=1)
                    Sort Key: (row_number() OVER (?))
                    Sort Method: top-N heapsort  Memory: 34kB
                    Buffers: shared hit=12112 read=389
                    ->  WindowAgg  (cost=1931.02..1969.21 rows=611 width=298) (actual time=44.605..44.946 rows=1364 loops=1)
                          Buffers: shared hit=12109 read=389
                          ->  Sort  (cost=1931.02..1932.55 rows=611 width=238) (actual time=44.429..44.492 rows=1364 loops=1)
                                Sort Key: ((((((((('1'::double precision * (CASE WHEN ((c.premium_pct IS NULL)) THEN '50'::double precision WHEN (count(c.premium_pct) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END)) + ('1'::double precision * (CASE WHEN ((c.commute_min IS NULL)) THEN '50'::double precision WHEN (count(c.commute_min) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.mrt_m IS NULL)) THEN '50'::double precision WHEN (count(c.mrt_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.school_m IS NULL)) THEN '50'::double precision WHEN (count(c.school_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.hawker_m IS NULL)) THEN '50'::double precision WHEN (count(c.hawker_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.park_m IS NULL)) THEN '50'::double precision WHEN (count(c.park_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.remaining_lease IS NULL)) THEN '50'::double precision WHEN (count(c.remaining_lease) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) / '7'::double precision)) DESC, (CASE WHEN ((c.premium_pct IS NULL)) THEN '50'::double precision WHEN (count(c.premium_pct) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END) DESC, c.txn_count DESC, c.block_id, c.flat_type
                                Sort Method: quicksort  Memory: 417kB
                                Buffers: shared hit=12109 read=389
                                ->  Nested Loop  (cost=1402.96..1902.75 rows=611 width=238) (actual time=33.773..43.916 rows=1364 loops=1)
                                      Buffers: shared hit=12103 read=389
                                      ->  WindowAgg  (cost=1402.36..1499.03 rows=611 width=159) (actual time=32.912..33.553 rows=1364 loops=1)
                                            Buffers: shared hit=12103 read=389
                                            ->  WindowAgg  (cost=1402.36..1439.45 rows=611 width=215) (actual time=31.634..32.066 rows=1364 loops=1)
                                                  Buffers: shared hit=12103 read=389
                                                  ->  Incremental Sort  (cost=1402.36..1428.76 rows=611 width=207) (actual time=31.455..31.535 rows=1364 loops=1)
                                                        Sort Key: ((c.premium_pct IS NULL)), c.premium_pct
                                                        Presorted Key: ((c.premium_pct IS NULL))
                                                        Full-sort Groups: 2  Sort Method: quicksort  Average Memory: 39kB  Peak Memory: 39kB
                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 357kB  Peak Memory: 357kB
                                                        Buffers: shared hit=12103 read=389
                                                        ->  WindowAgg  (cost=1383.64..1395.86 rows=611 width=207) (actual time=30.248..30.697 rows=1364 loops=1)
                                                              Buffers: shared hit=12095 read=389
                                                              ->  Sort  (cost=1383.64..1385.17 rows=611 width=199) (actual time=30.086..30.141 rows=1364 loops=1)
                                                                    Sort Key: ((c.premium_pct IS NULL)), c.premium_pct DESC
                                                                    Sort Method: quicksort  Memory: 347kB
                                                                    Buffers: shared hit=12095 read=389
                                                                    ->  WindowAgg  (cost=1318.28..1355.37 rows=611 width=199) (actual time=28.784..29.183 rows=1364 loops=1)
                                                                          Buffers: shared hit=12095 read=389
                                                                          ->  Incremental Sort  (cost=1318.28..1344.68 rows=611 width=191) (actual time=28.630..28.682 rows=1364 loops=1)
                                                                                Sort Key: ((c.commute_min IS NULL)), c.commute_min
                                                                                Presorted Key: ((c.commute_min IS NULL))
                                                                                Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 38kB  Peak Memory: 38kB
                                                                                Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 337kB  Peak Memory: 337kB
                                                                                Buffers: shared hit=12095 read=389
                                                                                ->  WindowAgg  (cost=1299.56..1311.78 rows=611 width=191) (actual time=27.764..28.157 rows=1364 loops=1)
                                                                                      Buffers: shared hit=12092 read=389
                                                                                      ->  Sort  (cost=1299.56..1301.09 rows=611 width=183) (actual time=27.608..27.662 rows=1364 loops=1)
                                                                                            Sort Key: ((c.commute_min IS NULL)), c.commute_min DESC
                                                                                            Sort Method: quicksort  Memory: 326kB
                                                                                            Buffers: shared hit=12092 read=389
                                                                                            ->  WindowAgg  (cost=1234.20..1271.29 rows=611 width=183) (actual time=26.841..27.252 rows=1364 loops=1)
                                                                                                  Buffers: shared hit=12092 read=389
                                                                                                  ->  Incremental Sort  (cost=1234.20..1260.59 rows=611 width=175) (actual time=26.683..26.737 rows=1364 loops=1)
                                                                                                        Sort Key: ((c.mrt_m IS NULL)), c.mrt_m
                                                                                                        Presorted Key: ((c.mrt_m IS NULL))
                                                                                                        Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 37kB  Peak Memory: 37kB
                                                                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 315kB  Peak Memory: 315kB
                                                                                                        Buffers: shared hit=12092 read=389
                                                                                                        ->  WindowAgg  (cost=1215.48..1227.70 rows=611 width=175) (actual time=25.840..26.281 rows=1364 loops=1)
                                                                                                              Buffers: shared hit=12092 read=389
                                                                                                              ->  Sort  (cost=1215.48..1217.00 rows=611 width=167) (actual time=25.682..25.736 rows=1364 loops=1)
                                                                                                                    Sort Key: ((c.mrt_m IS NULL)), c.mrt_m DESC
                                                                                                                    Sort Method: quicksort  Memory: 305kB
                                                                                                                    Buffers: shared hit=12092 read=389
                                                                                                                    ->  WindowAgg  (cost=1150.11..1187.20 rows=611 width=167) (actual time=24.536..24.927 rows=1364 loops=1)
                                                                                                                          Buffers: shared hit=12092 read=389
                                                                                                                          ->  Incremental Sort  (cost=1150.11..1176.51 rows=611 width=159) (actual time=24.378..24.432 rows=1364 loops=1)
                                                                                                                                Sort Key: ((c.school_m IS NULL)), c.school_m
                                                                                                                                Presorted Key: ((c.school_m IS NULL))
                                                                                                                                Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 36kB  Peak Memory: 36kB
                                                                                                                                Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 294kB  Peak Memory: 294kB
                                                                                                                                Buffers: shared hit=12092 read=389
                                                                                                                                ->  WindowAgg  (cost=1131.39..1143.61 rows=611 width=159) (actual time=23.599..23.990 rows=1364 loops=1)
                                                                                                                                      Buffers: shared hit=12092 read=389
                                                                                                                                      ->  Sort  (cost=1131.39..1132.92 rows=611 width=151) (actual time=23.440..23.495 rows=1364 loops=1)
                                                                                                                                            Sort Key: ((c.school_m IS NULL)), c.school_m DESC
                                                                                                                                            Sort Method: quicksort  Memory: 283kB
                                                                                                                                            Buffers: shared hit=12092 read=389
                                                                                                                                            ->  WindowAgg  (cost=1066.03..1103.12 rows=611 width=151) (actual time=22.332..22.711 rows=1364 loops=1)
                                                                                                                                                  Buffers: shared hit=12092 read=389
                                                                                                                                                  ->  Incremental Sort  (cost=1066.03..1092.43 rows=611 width=143) (actual time=22.181..22.232 rows=1364 loops=1)
                                                                                                                                                        Sort Key: ((c.hawker_m IS NULL)), c.hawker_m
                                                                                                                                                        Presorted Key: ((c.hawker_m IS NULL))
                                                                                                                                                        Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 36kB  Peak Memory: 36kB
                                                                                                                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 273kB  Peak Memory: 273kB
                                                                                                                                                        Buffers: shared hit=12092 read=389
                                                                                                                                                        ->  WindowAgg  (cost=1047.31..1059.53 rows=611 width=143) (actual time=21.010..21.373 rows=1364 loops=1)
                                                                                                                                                              Buffers: shared hit=12092 read=389
                                                                                                                                                              ->  Sort  (cost=1047.31..1048.84 rows=611 width=135) (actual time=20.851..20.903 rows=1364 loops=1)
                                                                                                                                                                    Sort Key: ((c.hawker_m IS NULL)), c.hawker_m DESC
                                                                                                                                                                    Sort Method: quicksort  Memory: 262kB
                                                                                                                                                                    Buffers: shared hit=12092 read=389
                                                                                                                                                                    ->  WindowAgg  (cost=981.95..1019.04 rows=611 width=135) (actual time=19.709..20.080 rows=1364 loops=1)
                                                                                                                                                                          Buffers: shared hit=12092 read=389
                                                                                                                                                                          ->  Incremental Sort  (cost=981.95..1008.34 rows=611 width=127) (actual time=19.528..19.580 rows=1364 loops=1)
                                                                                                                                                                                Sort Key: ((c.park_m IS NULL)), c.park_m
                                                                                                                                                                                Presorted Key: ((c.park_m IS NULL))
                                                                                                                                                                                Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 34kB  Peak Memory: 34kB
                                                                                                                                                                                Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 251kB  Peak Memory: 251kB
                                                                                                                                                                                Buffers: shared hit=12092 read=389
                                                                                                                                                                                ->  WindowAgg  (cost=963.23..975.45 rows=611 width=127) (actual time=18.782..19.156 rows=1364 loops=1)
                                                                                                                                                                                      Buffers: shared hit=12092 read=389
                                                                                                                                                                                      ->  Sort  (cost=963.23..964.76 rows=611 width=119) (actual time=18.575..18.629 rows=1364 loops=1)
                                                                                                                                                                                            Sort Key: ((c.park_m IS NULL)), c.park_m DESC
                                                                                                                                                                                            Sort Method: quicksort  Memory: 241kB
                                                                                                                                                                                            Buffers: shared hit=12092 read=389
                                                                                                                                                                                            ->  WindowAgg  (cost=897.86..934.95 rows=611 width=119) (actual time=17.454..17.791 rows=1364 loops=1)
                                                                                                                                                                                                  Buffers: shared hit=12092 read=389
                                                                                                                                                                                                  ->  Incremental Sort  (cost=897.86..924.26 rows=611 width=111) (actual time=17.283..17.330 rows=1364 loops=1)
                                                                                                                                                                                                        Sort Key: ((c.remaining_lease IS NULL)), c.remaining_lease
                                                                                                                                                                                                        Presorted Key: ((c.remaining_lease IS NULL))
                                                                                                                                                                                                        Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 33kB  Peak Memory: 33kB
                                                                                                                                                                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 230kB  Peak Memory: 230kB
                                                                                                                                                                                                        Buffers: shared hit=12092 read=389
                                                                                                                                                                                                        ->  WindowAgg  (cost=879.14..891.36 rows=611 width=111) (actual time=16.195..16.635 rows=1364 loops=1)
                                                                                                                                                                                                              Buffers: shared hit=12092 read=389
                                                                                                                                                                                                              ->  Sort  (cost=879.14..880.67 rows=611 width=103) (actual time=15.788..15.837 rows=1364 loops=1)
                                                                                                                                                                                                                    Sort Key: ((c.remaining_lease IS NULL)), c.remaining_lease DESC
                                                                                                                                                                                                                    Sort Method: quicksort  Memory: 219kB
                                                                                                                                                                                                                    Buffers: shared hit=12092 read=389
                                                                                                                                                                                                                    ->  Subquery Scan on c  (cost=829.49..850.87 rows=611 width=103) (actual time=14.585..15.351 rows=1364 loops=1)
                                                                                                                                                                                                                          Buffers: shared hit=12092 read=389
                                                                                                                                                                                                                          ->  HashAggregate  (cost=829.49..844.76 rows=611 width=120) (actual time=14.584..15.160 rows=1364 loops=1)
                                                                                                                                                                                                                                Group Key: bs.block_id, tw.town_name, b.block_no, st.street_name, bs.txn_count, bs.median_price, cp.median_premium_pct, bs.anchor_month, b.lease_commence_year, minutes
                                                                                                                                                                                                                                Batches: 1  Memory Usage: 585kB
                                                                                                                                                                                                                                Buffers: shared hit=12092 read=389
                                                                                                                                                                                                                                ->  Nested Loop Left Join  (cost=19.54..801.99 rows=611 width=77) (actual time=0.701..10.867 rows=5456 loops=1)
                                                                                                                                                                                                                                      Buffers: shared hit=12092 read=389
                                                                                                                                                                                                                                      ->  Nested Loop Left Join  (cost=19.25..672.73 rows=153 width=68) (actual time=0.687..7.383 rows=1364 loops=1)
                                                                                                                                                                                                                                            Join Filter: false
                                                                                                                                                                                                                                            Buffers: shared hit=8317 read=36
                                                                                                                                                                                                                                            ->  Nested Loop  (cost=19.25..671.20 rows=153 width=66) (actual time=0.680..7.126 rows=1364 loops=1)
                                                                                                                                                                                                                                                  Buffers: shared hit=8317 read=36
                                                                                                                                                                                                                                                  ->  Nested Loop Left Join  (cost=19.10..662.63 rows=153 width=58) (actual time=0.458..6.421 rows=1364 loops=1)
                                                                                                                                                                                                                                                        Buffers: shared hit=8267 read=36
                                                                                                                                                                                                                                                        ->  Hash Join  (cost=18.82..591.37 rows=153 width=54) (actual time=0.448..4.579 rows=1364 loops=1)
                                                                                                                                                                                                                                                              Hash Cond: (b.street_id = st.street_id)
                                                                                                                                                                                                                                                              Buffers: shared hit=4214
                                                                                                                                                                                                                                                              ->  Nested Loop  (cost=1.38..573.53 rows=153 width=42) (actual time=0.330..4.200 rows=1364 loops=1)
                                                                                                                                                                                                                                                                    Buffers: shared hit=4210
                                                                                                                                                                                                                                                                    ->  Hash Join  (cost=1.10..375.74 rows=459 width=32) (actual time=0.075..2.183 rows=1364 loops=1)
                                                                                                                                                                                                                                                                          Hash Cond: (bs.flat_type_id = ft.flat_type_id)
                                                                                                                                                                                                                                                                          Buffers: shared hit=118
                                                                                                                                                                                                                                                                          ->  Seq Scan on block_recent_stats bs  (cost=0.00..361.11 rows=3210 width=24) (actual time=0.035..1.787 rows=3320 loops=1)
                                                                                                                                                                                                                                                                                Filter: ((txn_count >= 3) AND (median_price >= '0'::numeric) AND (median_price <= '600000'::numeric))
                                                                                                                                                                                                                                                                                Rows Removed by Filter: 10629
                                                                                                                                                                                                                                                                                Buffers: shared hit=117
                                                                                                                                                                                                                                                                          ->  Hash  (cost=1.09..1.09 rows=1 width=10) (actual time=0.026..0.027 rows=1 loops=1)
                                                                                                                                                                                                                                                                                Buckets: 1024  Batches: 1  Memory Usage: 9kB
                                                                                                                                                                                                                                                                                Buffers: shared hit=1
                                                                                                                                                                                                                                                                                ->  Seq Scan on flat_type ft  (cost=0.00..1.09 rows=1 width=10) (actual time=0.020..0.020 rows=1 loops=1)
                                                                                                                                                                                                                                                                                      Filter: (name = '4 ROOM'::text)
                                                                                                                                                                                                                                                                                      Rows Removed by Filter: 6
                                                                                                                                                                                                                                                                                      Buffers: shared hit=1
                                                                                                                                                                                                                                                                    ->  Index Scan using block_pkey on block b  (cost=0.29..0.42 rows=1 width=14) (actual time=0.001..0.001 rows=1 loops=1364)
                                                                                                                                                                                                                                                                          Index Cond: (block_id = bs.block_id)
                                                                                                                                                                                                                                                                          Filter: ((99 - ((EXTRACT(year FROM bs.anchor_month))::integer - lease_commence_year)) >= 0)
                                                                                                                                                                                                                                                                          Buffers: shared hit=4092
                                                                                                                                                                                                                                                              ->  Hash  (cost=9.97..9.97 rows=597 width=20) (actual time=0.108..0.108 rows=597 loops=1)
                                                                                                                                                                                                                                                                    Buckets: 1024  Batches: 1  Memory Usage: 40kB
                                                                                                                                                                                                                                                                    Buffers: shared hit=4
                                                                                                                                                                                                                                                                    ->  Seq Scan on street st  (cost=0.00..9.97 rows=597 width=20) (actual time=0.003..0.052 rows=597 loops=1)
                                                                                                                                                                                                                                                                          Buffers: shared hit=4
                                                                                                                                                                                                                                                        ->  Index Scan using block_comparable_premium_block_id_flat_type_id_idx on block_comparable_premium cp  (cost=0.29..0.47 rows=1 width=12) (actual time=0.001..0.001 rows=1 loops=1364)
                                                                                                                                                                                                                                                              Index Cond: ((block_id = bs.block_id) AND (flat_type_id = bs.flat_type_id))
                                                                                                                                                                                                                                                              Buffers: shared hit=4053 read=36
                                                                                                                                                                                                                                                  ->  Memoize  (cost=0.15..0.19 rows=1 width=12) (actual time=0.000..0.000 rows=1 loops=1364)
                                                                                                                                                                                                                                                        Cache Key: st.town_id
                                                                                                                                                                                                                                                        Cache Mode: logical
                                                                                                                                                                                                                                                        Hits: 1339  Misses: 25  Evictions: 0  Overflows: 0  Memory Usage: 3kB
                                                                                                                                                                                                                                                        Buffers: shared hit=50
                                                                                                                                                                                                                                                        ->  Index Scan using town_pkey on town tw  (cost=0.14..0.18 rows=1 width=12) (actual time=0.001..0.001 rows=1 loops=25)
                                                                                                                                                                                                                                                              Index Cond: (town_id = st.town_id)
                                                                                                                                                                                                                                                              Buffers: shared hit=50
                                                                                                                                                                                                                                            ->  Result  (cost=0.00..0.00 rows=0 width=2) (actual time=0.000..0.000 rows=0 loops=1364)
                                                                                                                                                                                                                                                  One-Time Filter: false
                                                                                                                                                                                                                                      ->  Index Scan using block_amenity_nearest_pkey on block_amenity_nearest an  (cost=0.29..0.80 rows=4 width=13) (actual time=0.002..0.002 rows=4 loops=1364)
                                                                                                                                                                                                                                            Index Cond: (block_id = bs.block_id)
                                                                                                                                                                                                                                            Buffers: shared hit=3775 read=353
                                      ->  Aggregate  (cost=0.60..0.61 rows=1 width=96) (actual time=0.007..0.007 rows=1 loops=1364)
                                            ->  Sort  (cost=0.19..0.20 rows=7 width=73) (actual time=0.004..0.004 rows=7 loops=1364)
                                                  Sort Key: (((("*VALUES*".column2)::double precision * ("*VALUES*".column3 - '50'::double precision)) / '7'::double precision)) DESC
                                                  Sort Method: quicksort  Memory: 25kB
                                                  ->  Values Scan on "*VALUES*"  (cost=0.00..0.09 rows=7 width=73) (actual time=0.000..0.003 rows=7 loops=1364)
Planning:
  Buffers: shared hit=1560 read=31 dirtied=6
Planning Time: 11.179 ms
Execution Time: 48.406 ms
```

### 2. Comparable sales: gold.sale_comparable_premium's query (self-join on ranges, median per sale)

```
GroupAggregate  (cost=232667.02..234020.64 rows=10985 width=86) (actual time=16381.195..22444.009 rows=49172 loops=1)
  Group Key: r.txn_id, r.block_id, r.flat_type_id, r.price_per_sqm
  Filter: (count(*) >= 5)
  Rows Removed by Filter: 208
  Buffers: shared hit=839, temp read=214453 written=214759
  CTE recent
    ->  Hash Join  (cost=361.31..25518.91 rows=329553 width=29) (actual time=51.275..77.332 rows=49513 loops=1)
          Hash Cond: (b.street_id = st.street_id)
          Buffers: shared hit=839
          ->  Hash Join  (cost=343.88..24630.26 rows=329553 width=31) (actual time=2.914..23.245 rows=49513 loops=1)
                Hash Cond: (t.block_id = b.block_id)
                Buffers: shared hit=835
                ->  Nested Loop  (cost=63.38..23484.32 rows=329553 width=25) (actual time=1.400..15.356 rows=49513 loops=1)
                      Buffers: shared hit=780
                      ->  Result  (cost=10.79..10.80 rows=1 width=4) (actual time=0.223..0.248 rows=1 loops=1)
                            Buffers: shared hit=5
                            InitPlan 1 (returns $0)
                              ->  Limit  (cost=10.77..10.79 rows=1 width=4) (actual time=0.131..0.156 rows=1 loops=1)
                                    Buffers: shared hit=5
                                    ->  Append  (cost=10.77..26035.57 rows=988658 width=4) (actual time=0.123..0.147 rows=1 loops=1)
                                          Buffers: shared hit=5
                                          ->  Index Only Scan Backward using resale_transaction_y2027_sale_month_idx on resale_transaction_y2027 resale_transaction_38  (cost=0.12..8.14 rows=1 width=4) (actual time=0.009..0.010 rows=0 loops=1)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                                Buffers: shared hit=2
                                          ->  Index Only Scan Backward using resale_transaction_y2026_sale_month_idx on resale_transaction_y2026 resale_transaction_37  (cost=0.29..437.08 rows=20388 width=4) (actual time=0.056..0.056 rows=1 loops=1)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                                Buffers: shared hit=3
                                          ->  Index Only Scan Backward using resale_transaction_y2025_sale_month_idx on resale_transaction_y2025 resale_transaction_36  (cost=0.29..535.26 rows=25084 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2024_sale_month_idx on resale_transaction_y2024 resale_transaction_35  (cost=0.29..591.35 rows=27832 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2023_sale_month_idx on resale_transaction_y2023 resale_transaction_34  (cost=0.29..550.98 rows=25754 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2022_sale_month_idx on resale_transaction_y2022 resale_transaction_33  (cost=0.29..571.89 rows=26720 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2021_sale_month_idx on resale_transaction_y2021 resale_transaction_32  (cost=0.29..617.31 rows=29087 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2020_sale_month_idx on resale_transaction_y2020 resale_transaction_31  (cost=0.29..496.62 rows=23333 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2019_sale_month_idx on resale_transaction_y2019 resale_transaction_30  (cost=0.29..476.54 rows=22186 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2018_sale_month_idx on resale_transaction_y2018 resale_transaction_29  (cost=0.29..461.61 rows=21561 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2017_sale_month_idx on resale_transaction_y2017 resale_transaction_28  (cost=0.29..439.20 rows=20509 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2016_sale_month_idx on resale_transaction_y2016 resale_transaction_27  (cost=0.29..415.32 rows=19373 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2015_sale_month_idx on resale_transaction_y2015 resale_transaction_26  (cost=0.29..383.44 rows=17780 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2014_sale_month_idx on resale_transaction_y2014 resale_transaction_25  (cost=0.29..349.97 rows=16096 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2013_sale_month_idx on resale_transaction_y2013 resale_transaction_24  (cost=0.29..345.98 rows=16097 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2012_sale_month_idx on resale_transaction_y2012 resale_transaction_23  (cost=0.29..498.25 rows=23198 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2011_sale_month_idx on resale_transaction_y2011 resale_transaction_22  (cost=0.29..478.21 rows=22281 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2010_sale_month_idx on resale_transaction_y2010 resale_transaction_21  (cost=0.29..738.23 rows=34854 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2009_sale_month_idx on resale_transaction_y2009 resale_transaction_20  (cost=0.29..649.72 rows=30482 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2008_sale_month_idx on resale_transaction_y2008 resale_transaction_19  (cost=0.29..581.37 rows=27262 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2007_sale_month_idx on resale_transaction_y2007 resale_transaction_18  (cost=0.29..576.47 rows=26982 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2006_sale_month_idx on resale_transaction_y2006 resale_transaction_17  (cost=0.29..584.26 rows=27427 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2005_sale_month_idx on resale_transaction_y2005 resale_transaction_16  (cost=0.29..638.07 rows=30045 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2004_sale_month_idx on resale_transaction_y2004 resale_transaction_15  (cost=0.29..621.75 rows=29112 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2003_sale_month_idx on resale_transaction_y2003 resale_transaction_14  (cost=0.29..619.84 rows=29003 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2002_sale_month_idx on resale_transaction_y2002 resale_transaction_13  (cost=0.29..764.00 rows=36098 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2001_sale_month_idx on resale_transaction_y2001 resale_transaction_12  (cost=0.29..806.25 rows=38055 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y2000_sale_month_idx on resale_transaction_y2000 resale_transaction_11  (cost=0.29..738.38 rows=34862 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1999_sale_month_idx on resale_transaction_y1999 resale_transaction_10  (cost=0.29..1219.47 rows=57782 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1998_sale_month_idx on resale_transaction_y1998 resale_transaction_9  (cost=0.29..1078.45 rows=51095 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1997_sale_month_idx on resale_transaction_y1997 resale_transaction_8  (cost=0.29..676.07 rows=31759 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1996_sale_month_idx on resale_transaction_y1996 resale_transaction_7  (cost=0.29..743.37 rows=34919 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1995_sale_month_idx on resale_transaction_y1995 resale_transaction_6  (cost=0.29..581.85 rows=27289 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1994_sale_month_idx on resale_transaction_y1994 resale_transaction_5  (cost=0.29..561.82 rows=26373 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1993_sale_month_idx on resale_transaction_y1993 resale_transaction_4  (cost=0.29..389.32 rows=18116 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1992_sale_month_idx on resale_transaction_y1992 resale_transaction_3  (cost=0.29..314.09 rows=14503 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1991_sale_month_idx on resale_transaction_y1991 resale_transaction_2  (cost=0.29..281.25 rows=12855 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                          ->  Index Only Scan Backward using resale_transaction_y1990_sale_month_idx on resale_transaction_y1990 resale_transaction_1  (cost=0.29..271.12 rows=12505 width=4) (never executed)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                      ->  Append  (cost=52.59..20177.97 rows=329555 width=29) (actual time=1.136..11.943 rows=49513 loops=1)
                            Buffers: shared hit=775
                            ->  Bitmap Heap Scan on resale_transaction_y1990 t_1  (cost=52.59..242.11 rows=4168 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1990_sale_month_idx  (cost=0.00..51.55 rows=4168 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1991 t_2  (cost=53.50..247.77 rows=4285 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1991_sale_month_idx  (cost=0.00..52.42 rows=4285 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1992 t_3  (cost=57.75..276.26 rows=4834 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1992_sale_month_idx  (cost=0.00..56.54 rows=4834 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1993 t_4  (cost=75.09..346.68 rows=6039 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1993_sale_month_idx  (cost=0.00..73.58 rows=6039 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1994 t_5  (cost=104.42..500.29 rows=8791 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1994_sale_month_idx  (cost=0.00..102.22 rows=8791 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1995 t_6  (cost=106.78..517.22 rows=9096 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1995_sale_month_idx  (cost=0.00..104.51 rows=9096 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1996 t_7  (cost=138.50..662.10 rows=11640 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1996_sale_month_idx  (cost=0.00..135.59 rows=11640 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1997 t_8  (cost=122.33..599.12 rows=10586 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1997_sale_month_idx  (cost=0.00..119.68 rows=10586 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1998 t_9  (cost=196.29..966.77 rows=17032 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1998_sale_month_idx  (cost=0.00..192.03 rows=17032 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y1999 t_10  (cost=221.57..1094.48 rows=19261 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y1999_sale_month_idx  (cost=0.00..216.75 rows=19261 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2000 t_11  (cost=134.36..660.67 rows=11621 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2000_sale_month_idx  (cost=0.00..131.45 rows=11621 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2001 t_12  (cost=146.60..720.88 rows=12685 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2001_sale_month_idx  (cost=0.00..143.43 rows=12685 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2002 t_13  (cost=141.55..687.04 rows=12033 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2002_sale_month_idx  (cost=0.00..138.54 rows=12033 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2003 t_14  (cost=115.22..551.24 rows=9668 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2003_sale_month_idx  (cost=0.00..112.80 rows=9668 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2004 t_15  (cost=115.50..552.06 rows=9704 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2004_sale_month_idx  (cost=0.00..113.07 rows=9704 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2005 t_16  (cost=117.91..569.13 rows=10015 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2005_sale_month_idx  (cost=0.00..115.40 rows=10015 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2006 t_17  (cost=107.14..520.27 rows=9142 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2006_sale_month_idx  (cost=0.00..104.85 rows=9142 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2007 t_18  (cost=105.99..511.90 rows=8994 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2007_sale_month_idx  (cost=0.00..103.74 rows=8994 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2008 t_19  (cost=106.71..516.02 rows=9087 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2008_sale_month_idx  (cost=0.00..104.44 rows=9087 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2009 t_20  (cost=119.04..576.45 rows=10161 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2009_sale_month_idx  (cost=0.00..116.50 rows=10161 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2010 t_21  (cost=134.33..657.60 rows=11618 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2010_sale_month_idx  (cost=0.00..131.43 rows=11618 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2011 t_22  (cost=89.85..425.25 rows=7427 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2011_sale_month_idx  (cost=0.00..87.99 rows=7427 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2012 t_23  (cost=92.22..440.22 rows=7733 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2012_sale_month_idx  (cost=0.00..90.29 rows=7733 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2013 t_24  (cost=65.87..307.36 rows=5366 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2013_sale_month_idx  (cost=0.00..64.53 rows=5366 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2014 t_25  (cost=65.87..306.34 rows=5365 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2014_sale_month_idx  (cost=0.00..64.52 rows=5365 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2015 t_26  (cost=74.22..340.13 rows=5927 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2015_sale_month_idx  (cost=0.00..72.74 rows=5927 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2016 t_27  (cost=78.34..367.21 rows=6458 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2016_sale_month_idx  (cost=0.00..76.72 rows=6458 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2017 t_28  (cost=81.27..387.81 rows=6836 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2017_sale_month_idx  (cost=0.00..79.56 rows=6836 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2018 t_29  (cost=83.99..405.79 rows=7187 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2018_sale_month_idx  (cost=0.00..82.19 rows=7187 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2019 t_30  (cost=89.60..420.53 rows=7395 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2019_sale_month_idx  (cost=0.00..87.75 rows=7395 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2020 t_31  (cost=92.57..440.24 rows=7778 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2020_sale_month_idx  (cost=0.00..90.62 rows=7778 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2021 t_32  (cost=115.43..548.87 rows=9696 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2021_sale_month_idx  (cost=0.00..113.01 rows=9696 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2022 t_33  (cost=105.32..503.92 rows=8907 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2022_sale_month_idx  (cost=0.00..103.09 rows=8907 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2023 t_34  (cost=102.82..486.60 rows=8585 width=29) (never executed)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  ->  Bitmap Index Scan on resale_transaction_y2023_sale_month_idx  (cost=0.00..100.68 rows=8585 width=0) (never executed)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                            ->  Bitmap Heap Scan on resale_transaction_y2024 t_35  (cost=108.19..523.34 rows=9277 width=29) (actual time=0.693..2.233 rows=4041 loops=1)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  Heap Blocks: exact=276
                                  Buffers: shared hit=281
                                  ->  Bitmap Index Scan on resale_transaction_y2024_sale_month_idx  (cost=0.00..105.87 rows=9277 width=0) (actual time=0.313..0.313 rows=4041 loops=1)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                                        Buffers: shared hit=5
                            ->  Index Scan using resale_transaction_y2025_sale_month_idx on resale_transaction_y2025 t_36  (cost=0.29..264.61 rows=8361 width=30) (actual time=0.066..3.562 rows=25084 loops=1)
                                  Index Cond: (sale_month > (($0) - '2 years'::interval))
                                  Buffers: shared hit=272
                            ->  Bitmap Heap Scan on resale_transaction_y2026 t_37  (cost=80.96..385.90 rows=6796 width=30) (actual time=0.368..2.876 rows=20388 loops=1)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  Heap Blocks: exact=203
                                  Buffers: shared hit=222
                                  ->  Bitmap Index Scan on resale_transaction_y2026_sale_month_idx  (cost=0.00..79.26 rows=6796 width=0) (actual time=0.280..0.280 rows=20388 loops=1)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                                        Buffers: shared hit=19
                            ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=48) (actual time=0.003..0.004 rows=0 loops=1)
                                  Filter: (sale_month > (($0) - '2 years'::interval))
                ->  Hash  (cost=155.22..155.22 rows=10022 width=10) (actual time=1.413..1.414 rows=10022 loops=1)
                      Buckets: 16384  Batches: 1  Memory Usage: 559kB
                      Buffers: shared hit=55
                      ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=10) (actual time=0.036..0.616 rows=10022 loops=1)
                            Buffers: shared hit=55
          ->  Hash  (cost=9.97..9.97 rows=597 width=6) (actual time=48.301..48.302 rows=597 loops=1)
                Buckets: 1024  Batches: 1  Memory Usage: 32kB
                Buffers: shared hit=4
                ->  Seq Scan on street st  (cost=0.00..9.97 rows=597 width=6) (actual time=48.198..48.236 rows=597 loops=1)
                      Buffers: shared hit=4
  ->  Sort  (cost=207148.10..207231.49 rows=33353 width=46) (actual time=16380.162..17274.399 rows=15415671 loops=1)
        Sort Key: r.txn_id, r.block_id, r.flat_type_id, r.price_per_sqm
        Sort Method: external merge  Disk: 571896kB
        Buffers: shared hit=839, temp read=214453 written=214759
        ->  Merge Join  (cost=92741.68..204642.37 rows=33353 width=46) (actual time=114.401..12129.282 rows=15415671 loops=1)
              Merge Cond: ((r.town_id = c.town_id) AND (r.flat_type_id = c.flat_type_id))
              Join Filter: ((c.block_id <> r.block_id) AND (c.floor_area_sqm >= (r.floor_area_sqm * 0.9)) AND (c.floor_area_sqm <= (r.floor_area_sqm * 1.1)) AND (c.lease_commence_year >= (r.lease_commence_year - 5)) AND (c.lease_commence_year <= (r.lease_commence_year + 5)))
              Rows Removed by Join Filter: 26036936
              Buffers: shared hit=839
              ->  Sort  (cost=46934.34..47758.22 rows=329553 width=48) (actual time=100.856..108.823 rows=49513 loops=1)
                    Sort Key: r.town_id, r.flat_type_id
                    Sort Method: quicksort  Memory: 3956kB
                    Buffers: shared hit=839
                    ->  CTE Scan on recent r  (cost=0.00..6591.06 rows=329553 width=48) (actual time=51.372..89.025 rows=49513 loops=1)
                          Buffers: shared hit=839
              ->  Materialize  (cost=45807.34..47455.11 rows=329553 width=40) (actual time=12.924..1407.444 rows=41452602 loops=1)
                    ->  Sort  (cost=45807.34..46631.22 rows=329553 width=40) (actual time=12.886..16.605 rows=49513 loops=1)
                          Sort Key: c.town_id, c.flat_type_id
                          Sort Method: quicksort  Memory: 3704kB
                          ->  CTE Scan on recent c  (cost=0.00..6591.06 rows=329553 width=40) (actual time=0.075..4.119 rows=49513 loops=1)
Planning:
  Buffers: shared hit=4956 read=5 dirtied=5
Planning Time: 10.404 ms
JIT:
  Functions: 272
  Options: Inlining false, Optimization false, Expressions true, Deforming true
  Timing: Generation 7.005 ms, Inlining 0.000 ms, Optimization 2.723 ms, Emission 45.540 ms, Total 55.267 ms
Execution Time: 22486.908 ms
```

### 3. OLAP cube: gold.market_cube's query (ROLLUP and CUBE, 12 grouping sets in one pass)

```
GroupAggregate  (cost=83296.86..1044042.20 rows=3830023 width=226) (actual time=1656.667..6980.692 rows=6909 loops=1)
  Group Key: (COALESCE(r.region_name, 'UNASSIGNED'::text)), ft.name, ((EXTRACT(year FROM t.sale_month))::integer)
  Group Key: (COALESCE(r.region_name, 'UNASSIGNED'::text)), ft.name
  Group Key: (COALESCE(r.region_name, 'UNASSIGNED'::text))
  Group Key: ()
  Sort Key: ft.name, ((EXTRACT(year FROM t.sale_month))::integer), (COALESCE(r.region_name, 'UNASSIGNED'::text)), tw.town_name
    Group Key: ft.name, ((EXTRACT(year FROM t.sale_month))::integer), (COALESCE(r.region_name, 'UNASSIGNED'::text)), tw.town_name
    Group Key: ft.name, ((EXTRACT(year FROM t.sale_month))::integer)
    Group Key: ft.name
  Sort Key: ((EXTRACT(year FROM t.sale_month))::integer), (COALESCE(r.region_name, 'UNASSIGNED'::text)), tw.town_name
    Group Key: ((EXTRACT(year FROM t.sale_month))::integer), (COALESCE(r.region_name, 'UNASSIGNED'::text)), tw.town_name
    Group Key: ((EXTRACT(year FROM t.sale_month))::integer), (COALESCE(r.region_name, 'UNASSIGNED'::text))
    Group Key: ((EXTRACT(year FROM t.sale_month))::integer)
  Sort Key: (COALESCE(r.region_name, 'UNASSIGNED'::text)), tw.town_name, ft.name
    Group Key: (COALESCE(r.region_name, 'UNASSIGNED'::text)), tw.town_name, ft.name
    Group Key: (COALESCE(r.region_name, 'UNASSIGNED'::text)), tw.town_name
  Buffers: shared hit=10263, temp read=55669 written=57013
  ->  Gather Merge  (cost=83296.86..197978.25 rows=984673 width=71) (actual time=1655.560..1847.230 rows=984657 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=10263, temp read=7000 written=7022
        ->  Sort  (cost=82296.83..83322.53 rows=410280 width=71) (actual time=1572.622..1634.395 rows=328219 loops=3)
              Sort Key: (COALESCE(r.region_name, 'UNASSIGNED'::text)), ft.name, ((EXTRACT(year FROM t.sale_month))::integer)
              Sort Method: external merge  Disk: 15992kB
              Buffers: shared hit=10263, temp read=7000 written=7022
              Worker 0:  Sort Method: external merge  Disk: 20376kB
              Worker 1:  Sort Method: external merge  Disk: 19632kB
              ->  Hash Join  (cost=340.17..27217.92 rows=410280 width=71) (actual time=1200.814..1451.978 rows=328219 loops=3)
                    Hash Cond: (t.flat_type_id = ft.flat_type_id)
                    Buffers: shared hit=10169
                    ->  Hash Left Join  (cost=339.01..25487.73 rows=410280 width=65) (actual time=2.465..220.143 rows=328219 loops=3)
                          Hash Cond: (tw.region_id = r.region_id)
                          Buffers: shared hit=10104
                          ->  Hash Join  (cost=299.53..24367.79 rows=410280 width=35) (actual time=2.345..184.903 rows=328219 loops=3)
                                Hash Cond: (s.town_id = tw.town_id)
                                Buffers: shared hit=10101
                                ->  Hash Join  (cost=297.93..23120.14 rows=410280 width=25) (actual time=2.160..151.426 rows=328219 loops=3)
                                      Hash Cond: (b.street_id = s.street_id)
                                      Buffers: shared hit=10098
                                      ->  Hash Join  (cost=280.50..22018.08 rows=410280 width=27) (actual time=1.940..117.300 rows=328219 loops=3)
                                            Hash Cond: (t.block_id = b.block_id)
                                            Buffers: shared hit=10062
                                            ->  Parallel Append  (cost=0.00..20660.14 rows=410282 width=27) (actual time=0.362..77.816 rows=328219 loops=3)
                                                  Buffers: shared hit=9897
                                                  ->  Parallel Seq Scan on resale_transaction_y1999 t_10  (cost=0.00..1092.81 rows=33783 width=27) (actual time=0.420..11.406 rows=57414 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 368
                                                        Buffers: shared hit=584
                                                  ->  Parallel Seq Scan on resale_transaction_y1998 t_9  (cost=0.00..965.09 rows=29906 width=27) (actual time=0.417..10.137 rows=50843 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 252
                                                        Buffers: shared hit=515
                                                  ->  Parallel Seq Scan on resale_transaction_y2001 t_12  (cost=0.00..719.26 rows=22282 width=27) (actual time=0.094..7.117 rows=37879 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 176
                                                        Buffers: shared hit=384
                                                  ->  Parallel Seq Scan on resale_transaction_y2002 t_13  (cost=0.00..683.06 rows=21143 width=27) (actual time=0.105..6.561 rows=35948 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 150
                                                        Buffers: shared hit=365
                                                  ->  Parallel Seq Scan on resale_transaction_y2000 t_11  (cost=0.00..659.16 rows=20419 width=27) (actual time=0.123..6.263 rows=34716 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 146
                                                        Buffers: shared hit=352
                                                  ->  Parallel Seq Scan on resale_transaction_y1996 t_7  (cost=0.00..656.69 rows=20457 width=27) (actual time=0.091..6.218 rows=34772 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 147
                                                        Buffers: shared hit=349
                                                  ->  Parallel Seq Scan on resale_transaction_y2010 t_21  (cost=0.00..656.32 rows=20459 width=27) (actual time=0.065..5.859 rows=34779 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 75
                                                        Buffers: shared hit=349
                                                  ->  Parallel Seq Scan on resale_transaction_y1997 t_8  (cost=0.00..597.77 rows=18591 width=27) (actual time=0.097..5.560 rows=31602 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 157
                                                        Buffers: shared hit=318
                                                  ->  Parallel Seq Scan on resale_transaction_y2009 t_20  (cost=0.00..573.72 rows=17884 width=27) (actual time=0.085..4.987 rows=30401 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 81
                                                        Buffers: shared hit=305
                                                  ->  Parallel Seq Scan on resale_transaction_y2005 t_16  (cost=0.00..565.90 rows=17634 width=27) (actual time=0.073..5.214 rows=29977 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 68
                                                        Buffers: shared hit=301
                                                  ->  Parallel Seq Scan on resale_transaction_y2004 t_15  (cost=0.00..547.72 rows=17094 width=27) (actual time=0.077..4.992 rows=29060 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 52
                                                        Buffers: shared hit=291
                                                  ->  Parallel Seq Scan on resale_transaction_y2003 t_14  (cost=0.00..546.72 rows=17023 width=27) (actual time=0.082..4.969 rows=28939 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 64
                                                        Buffers: shared hit=291
                                                  ->  Parallel Seq Scan on resale_transaction_y2021 t_32  (cost=0.00..544.40 rows=17059 width=27) (actual time=0.077..4.933 rows=29001 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 86
                                                        Buffers: shared hit=288
                                                  ->  Parallel Seq Scan on resale_transaction_y2024 t_35  (cost=0.00..521.44 rows=16344 width=27) (actual time=0.070..4.523 rows=27784 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 48
                                                        Buffers: shared hit=276
                                                  ->  Parallel Seq Scan on resale_transaction_y2006 t_17  (cost=0.00..517.78 rows=16089 width=27) (actual time=0.068..4.488 rows=27351 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 76
                                                        Buffers: shared hit=276
                                                  ->  Parallel Seq Scan on resale_transaction_y1995 t_6  (cost=0.00..514.51 rows=15998 width=27) (actual time=0.071..4.479 rows=27196 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 93
                                                        Buffers: shared hit=274
                                                  ->  Parallel Seq Scan on resale_transaction_y2008 t_19  (cost=0.00..513.41 rows=16009 width=27) (actual time=0.070..4.358 rows=27216 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 46
                                                        Buffers: shared hit=273
                                                  ->  Parallel Seq Scan on resale_transaction_y2007 t_18  (cost=0.00..508.96 rows=15848 width=27) (actual time=0.077..4.301 rows=26942 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 40
                                                        Buffers: shared hit=271
                                                  ->  Parallel Seq Scan on resale_transaction_y2022 t_33  (cost=0.00..500.59 rows=15682 width=27) (actual time=0.074..4.459 rows=26660 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 60
                                                        Buffers: shared hit=265
                                                  ->  Parallel Seq Scan on resale_transaction_y1994 t_5  (cost=0.00..496.32 rows=15437 width=27) (actual time=0.069..4.427 rows=26243 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 130
                                                        Buffers: shared hit=264
                                                  ->  Parallel Seq Scan on resale_transaction_y2023 t_34  (cost=0.00..482.13 rows=15127 width=27) (actual time=0.067..1.481 rows=8572 loops=3)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 13
                                                        Buffers: shared hit=255
                                                  ->  Parallel Seq Scan on resale_transaction_y2025 t_36  (cost=0.00..470.22 rows=14734 width=28) (actual time=0.068..4.052 rows=25048 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 36
                                                        Buffers: shared hit=249
                                                  ->  Parallel Seq Scan on resale_transaction_y2020 t_31  (cost=0.00..436.67 rows=13683 width=27) (actual time=0.064..1.990 rows=11630 loops=2)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 36
                                                        Buffers: shared hit=231
                                                  ->  Parallel Seq Scan on resale_transaction_y2012 t_23  (cost=0.00..436.62 rows=13632 width=27) (actual time=0.061..3.741 rows=23174 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 24
                                                        Buffers: shared hit=232
                                                  ->  Parallel Seq Scan on resale_transaction_y2011 t_22  (cost=0.00..420.49 rows=13084 width=27) (actual time=0.063..3.558 rows=22243 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 38
                                                        Buffers: shared hit=224
                                                  ->  Parallel Seq Scan on resale_transaction_y2019 t_30  (cost=0.00..415.61 rows=13021 width=27) (actual time=0.091..3.819 rows=22136 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 50
                                                        Buffers: shared hit=220
                                                  ->  Parallel Seq Scan on resale_transaction_y2018 t_29  (cost=0.00..404.14 rows=12662 width=27) (actual time=0.065..3.498 rows=21525 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 36
                                                        Buffers: shared hit=214
                                                  ->  Parallel Seq Scan on resale_transaction_y2017 t_28  (cost=0.00..383.91 rows=11855 width=27) (actual time=0.076..3.360 rows=20153 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 356
                                                        Buffers: shared hit=204
                                                  ->  Parallel Seq Scan on resale_transaction_y2026 t_37  (cost=0.00..382.83 rows=11980 width=28) (actual time=0.068..3.208 rows=20366 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 22
                                                        Buffers: shared hit=203
                                                  ->  Parallel Seq Scan on resale_transaction_y2016 t_27  (cost=0.00..362.88 rows=11384 width=27) (actual time=0.076..3.148 rows=19353 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 20
                                                        Buffers: shared hit=192
                                                  ->  Parallel Seq Scan on resale_transaction_y1993 t_4  (cost=0.00..340.61 rows=10609 width=27) (actual time=0.064..3.070 rows=18036 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 80
                                                        Buffers: shared hit=181
                                                  ->  Parallel Seq Scan on resale_transaction_y2015 t_26  (cost=0.00..333.80 rows=10442 width=27) (actual time=0.065..2.908 rows=17752 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 28
                                                        Buffers: shared hit=177
                                                  ->  Parallel Seq Scan on resale_transaction_y2013 t_24  (cost=0.00..302.97 rows=9456 width=27) (actual time=0.065..2.633 rows=16075 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 22
                                                        Buffers: shared hit=161
                                                  ->  Parallel Seq Scan on resale_transaction_y2014 t_25  (cost=0.00..300.69 rows=9202 width=27) (actual time=0.079..2.606 rows=15644 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 452
                                                        Buffers: shared hit=160
                                                  ->  Parallel Seq Scan on resale_transaction_y1992 t_3  (cost=0.00..273.63 rows=8464 width=27) (actual time=0.069..2.668 rows=14388 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 115
                                                        Buffers: shared hit=146
                                                  ->  Parallel Seq Scan on resale_transaction_y1991 t_2  (cost=0.00..243.01 rows=7478 width=27) (actual time=0.067..2.335 rows=12712 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 143
                                                        Buffers: shared hit=130
                                                  ->  Parallel Seq Scan on resale_transaction_y1990 t_1  (cost=0.00..236.89 rows=7266 width=27) (actual time=0.078..2.417 rows=12352 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 153
                                                        Buffers: shared hit=127
                                                  ->  Parallel Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=56) (actual time=0.000..0.000 rows=0 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                            ->  Hash  (cost=155.22..155.22 rows=10022 width=8) (actual time=1.268..1.279 rows=10022 loops=3)
                                                  Buckets: 16384  Batches: 1  Memory Usage: 520kB
                                                  Buffers: shared hit=165
                                                  ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=8) (actual time=0.020..0.518 rows=10022 loops=3)
                                                        Buffers: shared hit=165
                                      ->  Hash  (cost=9.97..9.97 rows=597 width=6) (actual time=0.118..0.118 rows=597 loops=3)
                                            Buckets: 1024  Batches: 1  Memory Usage: 31kB
                                            Buffers: shared hit=12
                                            ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=6) (actual time=0.034..0.068 rows=597 loops=3)
                                                  Buffers: shared hit=12
                                ->  Hash  (cost=1.27..1.27 rows=27 width=14) (actual time=0.085..0.085 rows=27 loops=3)
                                      Buckets: 1024  Batches: 1  Memory Usage: 10kB
                                      Buffers: shared hit=3
                                      ->  Seq Scan on town tw  (cost=0.00..1.27 rows=27 width=14) (actual time=0.073..0.075 rows=27 loops=3)
                                            Buffers: shared hit=3
                          ->  Hash  (cost=23.10..23.10 rows=1310 width=34) (actual time=0.047..0.048 rows=5 loops=3)
                                Buckets: 2048  Batches: 1  Memory Usage: 17kB
                                Buffers: shared hit=3
                                ->  Seq Scan on region r  (cost=0.00..23.10 rows=1310 width=34) (actual time=0.010..0.011 rows=5 loops=3)
                                      Buffers: shared hit=3
                    ->  Hash  (cost=1.07..1.07 rows=7 width=10) (actual time=1197.989..1197.989 rows=7 loops=3)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          Buffers: shared hit=3
                          ->  Seq Scan on flat_type ft  (cost=0.00..1.07 rows=7 width=10) (actual time=1197.743..1197.757 rows=7 loops=3)
                                Buffers: shared hit=3
Planning:
  Buffers: shared hit=303 read=4
Planning Time: 2.954 ms
JIT:
  Functions: 591
  Options: Inlining true, Optimization true, Expressions true, Deforming true
  Timing: Generation 33.013 ms, Inlining 158.310 ms, Optimization 1856.026 ms, Emission 1579.001 ms, Total 3626.350 ms
Execution Time: 6992.719 ms
```

### all sales in 2025 by town (large): planner's choice

```
HashAggregate  (cost=1321.30..1321.63 rows=27 width=50) (actual time=16.808..16.816 rows=26 loops=1)
  Group Key: tw.town_name
  Batches: 1  Memory Usage: 32kB
  Buffers: shared hit=309
  ->  Hash Join  (cost=299.53..1133.17 rows=25084 width=16) (actual time=1.474..12.945 rows=25084 loops=1)
        Hash Cond: (s.town_id = tw.town_id)
        Buffers: shared hit=309
        ->  Hash Join  (cost=297.93..1055.38 rows=25084 width=8) (actual time=1.465..10.168 rows=25084 loops=1)
              Hash Cond: (b.street_id = s.street_id)
              Buffers: shared hit=308
              ->  Hash Join  (cost=280.50..971.63 rows=25084 width=10) (actual time=1.369..7.235 rows=25084 loops=1)
                    Hash Cond: (t.block_id = b.block_id)
                    Buffers: shared hit=304
                    ->  Seq Scan on resale_transaction_y2025 t  (cost=0.00..625.26 rows=25084 width=10) (actual time=0.001..2.419 rows=25084 loops=1)
                          Filter: ((sale_month >= '2025-01-01'::date) AND (sale_month < '2026-01-01'::date))
                          Buffers: shared hit=249
                    ->  Hash  (cost=155.22..155.22 rows=10022 width=8) (actual time=1.364..1.364 rows=10022 loops=1)
                          Buckets: 16384  Batches: 1  Memory Usage: 520kB
                          Buffers: shared hit=55
                          ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=8) (actual time=0.001..0.635 rows=10022 loops=1)
                                Buffers: shared hit=55
              ->  Hash  (cost=9.97..9.97 rows=597 width=6) (actual time=0.095..0.095 rows=597 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 31kB
                    Buffers: shared hit=4
                    ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=6) (actual time=0.002..0.040 rows=597 loops=1)
                          Buffers: shared hit=4
        ->  Hash  (cost=1.27..1.27 rows=27 width=12) (actual time=0.008..0.008 rows=27 loops=1)
              Buckets: 1024  Batches: 1  Memory Usage: 10kB
              Buffers: shared hit=1
              ->  Seq Scan on town tw  (cost=0.00..1.27 rows=27 width=12) (actual time=0.003..0.005 rows=27 loops=1)
                    Buffers: shared hit=1
Planning:
  Buffers: shared hit=18
Planning Time: 0.262 ms
Execution Time: 16.839 ms
```

### all sales in 2025 by town (large): hash join

```
HashAggregate  (cost=1321.30..1321.63 rows=27 width=50) (actual time=16.922..16.930 rows=26 loops=1)
  Group Key: tw.town_name
  Batches: 1  Memory Usage: 32kB
  Buffers: shared hit=309
  ->  Hash Join  (cost=299.53..1133.17 rows=25084 width=16) (actual time=1.430..12.945 rows=25084 loops=1)
        Hash Cond: (s.town_id = tw.town_id)
        Buffers: shared hit=309
        ->  Hash Join  (cost=297.93..1055.38 rows=25084 width=8) (actual time=1.419..10.081 rows=25084 loops=1)
              Hash Cond: (b.street_id = s.street_id)
              Buffers: shared hit=308
              ->  Hash Join  (cost=280.50..971.63 rows=25084 width=10) (actual time=1.331..7.054 rows=25084 loops=1)
                    Hash Cond: (t.block_id = b.block_id)
                    Buffers: shared hit=304
                    ->  Seq Scan on resale_transaction_y2025 t  (cost=0.00..625.26 rows=25084 width=10) (actual time=0.001..2.358 rows=25084 loops=1)
                          Filter: ((sale_month >= '2025-01-01'::date) AND (sale_month < '2026-01-01'::date))
                          Buffers: shared hit=249
                    ->  Hash  (cost=155.22..155.22 rows=10022 width=8) (actual time=1.325..1.326 rows=10022 loops=1)
                          Buckets: 16384  Batches: 1  Memory Usage: 520kB
                          Buffers: shared hit=55
                          ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=8) (actual time=0.001..0.539 rows=10022 loops=1)
                                Buffers: shared hit=55
              ->  Hash  (cost=9.97..9.97 rows=597 width=6) (actual time=0.087..0.088 rows=597 loops=1)
                    Buckets: 1024  Batches: 1  Memory Usage: 31kB
                    Buffers: shared hit=4
                    ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=6) (actual time=0.002..0.045 rows=597 loops=1)
                          Buffers: shared hit=4
        ->  Hash  (cost=1.27..1.27 rows=27 width=12) (actual time=0.009..0.009 rows=27 loops=1)
              Buckets: 1024  Batches: 1  Memory Usage: 10kB
              Buffers: shared hit=1
              ->  Seq Scan on town tw  (cost=0.00..1.27 rows=27 width=12) (actual time=0.003..0.006 rows=27 loops=1)
                    Buffers: shared hit=1
Planning Time: 0.158 ms
Execution Time: 16.950 ms
```

### all sales in 2025 by town (large): merge join

```
HashAggregate  (cost=3077.02..3077.35 rows=27 width=50) (actual time=15.660..15.670 rows=26 loops=1)
  Group Key: tw.town_name
  Batches: 1  Memory Usage: 32kB
  Buffers: shared hit=9975
  ->  Merge Join  (cost=1492.40..2888.89 rows=25084 width=16) (actual time=4.936..11.867 rows=25084 loops=1)
        Merge Cond: (t.block_id = b.block_id)
        Buffers: shared hit=9975
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t  (cost=0.29..957.97 rows=25084 width=10) (actual time=0.006..2.076 rows=25084 loops=1)
              Index Cond: ((sale_month >= '2025-01-01'::date) AND (sale_month < '2026-01-01'::date))
              Heap Fetches: 0
              Buffers: shared hit=114
        ->  Sort  (cost=1492.03..1517.09 rows=10022 width=14) (actual time=4.929..5.916 rows=27083 loops=1)
              Sort Key: b.block_id
              Sort Method: quicksort  Memory: 786kB
              Buffers: shared hit=9861
              ->  Merge Join  (cost=76.31..826.02 rows=10022 width=14) (actual time=0.260..3.767 rows=10022 loops=1)
                    Merge Cond: (b.street_id = s.street_id)
                    Buffers: shared hit=9861
                    ->  Index Scan using block_street_id_block_no_lease_commence_year_key on block b  (cost=0.29..574.61 rows=10022 width=8) (actual time=0.002..1.760 rows=10022 loops=1)
                          Buffers: shared hit=9856
                    ->  Sort  (cost=76.02..77.52 rows=597 width=14) (actual time=0.257..0.601 rows=10018 loops=1)
                          Sort Key: s.street_id
                          Sort Method: quicksort  Memory: 49kB
                          Buffers: shared hit=5
                          ->  Merge Join  (cost=39.41..48.50 rows=597 width=14) (actual time=0.104..0.193 rows=597 loops=1)
                                Merge Cond: (s.town_id = tw.town_id)
                                Buffers: shared hit=5
                                ->  Sort  (cost=37.50..38.99 rows=597 width=6) (actual time=0.096..0.128 rows=597 loops=1)
                                      Sort Key: s.town_id
                                      Sort Method: quicksort  Memory: 43kB
                                      Buffers: shared hit=4
                                      ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=6) (actual time=0.003..0.039 rows=597 loops=1)
                                            Buffers: shared hit=4
                                ->  Sort  (cost=1.91..1.98 rows=27 width=12) (actual time=0.007..0.009 rows=27 loops=1)
                                      Sort Key: tw.town_id
                                      Sort Method: quicksort  Memory: 26kB
                                      Buffers: shared hit=1
                                      ->  Seq Scan on town tw  (cost=0.00..1.27 rows=27 width=12) (actual time=0.002..0.003 rows=27 loops=1)
                                            Buffers: shared hit=1
Planning:
  Buffers: shared hit=18
Planning Time: 0.229 ms
Execution Time: 15.695 ms
```

### all sales in 2025 by town (large): nested loop

```
HashAggregate  (cost=5335.14..5335.48 rows=27 width=50) (actual time=19.907..19.915 rows=26 loops=1)
  Group Key: tw.town_name
  Batches: 1  Memory Usage: 32kB
  Buffers: shared hit=22029
  ->  Nested Loop  (cost=0.72..5147.01 rows=25084 width=16) (actual time=0.015..15.990 rows=25084 loops=1)
        Buffers: shared hit=22029
        ->  Nested Loop  (cost=0.43..832.54 rows=10022 width=14) (actual time=0.012..5.902 rows=10022 loops=1)
              Buffers: shared hit=1900
              ->  Nested Loop  (cost=0.29..582.30 rows=10022 width=6) (actual time=0.009..3.583 rows=10022 loops=1)
                    Buffers: shared hit=1846
                    ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=8) (actual time=0.003..0.494 rows=10022 loops=1)
                          Buffers: shared hit=55
                    ->  Memoize  (cost=0.29..0.31 rows=1 width=6) (actual time=0.000..0.000 rows=1 loops=10022)
                          Cache Key: b.street_id
                          Cache Mode: logical
                          Hits: 9425  Misses: 597  Evictions: 0  Overflows: 0  Memory Usage: 62kB
                          Buffers: shared hit=1791
                          ->  Index Scan using street_pkey on street s  (cost=0.28..0.30 rows=1 width=6) (actual time=0.001..0.001 rows=1 loops=597)
                                Index Cond: (street_id = b.street_id)
                                Buffers: shared hit=1791
              ->  Memoize  (cost=0.15..0.19 rows=1 width=12) (actual time=0.000..0.000 rows=1 loops=10022)
                    Cache Key: s.town_id
                    Cache Mode: logical
                    Hits: 9995  Misses: 27  Evictions: 0  Overflows: 0  Memory Usage: 3kB
                    Buffers: shared hit=54
                    ->  Index Scan using town_pkey on town tw  (cost=0.14..0.18 rows=1 width=12) (actual time=0.001..0.001 rows=1 loops=27)
                          Index Cond: (town_id = s.town_id)
                          Buffers: shared hit=54
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t  (cost=0.29..0.40 rows=3 width=10) (actual time=0.001..0.001 rows=3 loops=10022)
              Index Cond: ((block_id = b.block_id) AND (sale_month >= '2025-01-01'::date) AND (sale_month < '2026-01-01'::date))
              Heap Fetches: 0
              Buffers: shared hit=20129
Planning Time: 0.191 ms
Execution Time: 19.940 ms
```

### one building's sales, all years (selective): planner's choice

```
Nested Loop  (cost=0.85..200.49 rows=773 width=24) (actual time=0.009..0.235 rows=849 loops=1)
  Buffers: shared hit=125
  ->  Nested Loop  (cost=0.56..16.62 rows=1 width=18) (actual time=0.005..0.005 rows=1 loops=1)
        Buffers: shared hit=6
        ->  Index Scan using block_pkey on block b  (cost=0.29..8.30 rows=1 width=8) (actual time=0.002..0.003 rows=1 loops=1)
              Index Cond: (block_id = 8046)
              Buffers: shared hit=3
        ->  Index Scan using street_pkey on street s  (cost=0.28..8.29 rows=1 width=18) (actual time=0.001..0.001 rows=1 loops=1)
              Index Cond: (street_id = b.street_id)
              Buffers: shared hit=3
  ->  Append  (cost=0.29..176.14 rows=773 width=14) (actual time=0.003..0.175 rows=849 loops=1)
        Buffers: shared hit=119
        ->  Index Only Scan using resale_transaction_y1990_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1990 t_1  (cost=0.29..4.92 rows=36 width=14) (actual time=0.003..0.006 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1991_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1991 t_2  (cost=0.29..4.58 rows=17 width=14) (actual time=0.002..0.003 rows=17 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1992_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1992 t_3  (cost=0.29..4.78 rows=28 width=14) (actual time=0.002..0.004 rows=28 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1993_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1993 t_4  (cost=0.29..4.76 rows=27 width=14) (actual time=0.003..0.004 rows=27 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1994_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1994 t_5  (cost=0.29..5.11 rows=47 width=14) (actual time=0.002..0.006 rows=47 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y1995_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1995 t_6  (cost=0.29..5.04 rows=43 width=14) (actual time=0.002..0.004 rows=43 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1996_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1996 t_7  (cost=0.29..4.90 rows=35 width=14) (actual time=0.002..0.004 rows=34 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1997_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1997 t_8  (cost=0.29..5.09 rows=46 width=14) (actual time=0.002..0.005 rows=45 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1998_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1998 t_9  (cost=0.29..4.85 rows=32 width=14) (actual time=0.002..0.004 rows=41 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1999_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1999 t_10  (cost=0.41..5.54 rows=64 width=14) (actual time=0.002..0.007 rows=57 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=5
        ->  Index Only Scan using resale_transaction_y2000_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2000 t_11  (cost=0.29..4.39 rows=6 width=14) (actual time=0.002..0.003 rows=18 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2001_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2001 t_12  (cost=0.29..4.39 rows=6 width=14) (actual time=0.002..0.003 rows=18 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2002_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2002 t_13  (cost=0.29..4.38 rows=5 width=14) (actual time=0.002..0.003 rows=16 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2003_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2003 t_14  (cost=0.29..4.92 rows=36 width=14) (actual time=0.004..0.006 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2004_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2004 t_15  (cost=0.29..4.92 rows=36 width=14) (actual time=0.002..0.004 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2005_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2005 t_16  (cost=0.29..4.81 rows=30 width=14) (actual time=0.003..0.005 rows=30 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2006_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2006 t_17  (cost=0.29..4.74 rows=26 width=14) (actual time=0.001..0.003 rows=26 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2007_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2007 t_18  (cost=0.29..4.72 rows=25 width=14) (actual time=0.001..0.003 rows=25 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2008_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2008 t_19  (cost=0.29..4.65 rows=21 width=14) (actual time=0.002..0.003 rows=21 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2009_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2009 t_20  (cost=0.29..4.78 rows=28 width=14) (actual time=0.002..0.004 rows=28 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2010_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2010 t_21  (cost=0.29..4.81 rows=30 width=14) (actual time=0.001..0.003 rows=31 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2011_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2011 t_22  (cost=0.29..4.62 rows=19 width=14) (actual time=0.001..0.003 rows=19 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2012_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2012 t_23  (cost=0.29..4.55 rows=15 width=14) (actual time=0.001..0.003 rows=15 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2013_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2013 t_24  (cost=0.29..4.48 rows=11 width=14) (actual time=0.001..0.002 rows=11 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2014_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2014 t_25  (cost=0.29..4.55 rows=15 width=14) (actual time=0.001..0.002 rows=15 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2015_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2015 t_26  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=8 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2016_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2016 t_27  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=8 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2017_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2017 t_28  (cost=0.29..4.65 rows=21 width=14) (actual time=0.002..0.003 rows=21 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2018_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2018 t_29  (cost=0.29..4.51 rows=13 width=14) (actual time=0.002..0.003 rows=13 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2019_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2019 t_30  (cost=0.29..4.57 rows=16 width=14) (actual time=0.002..0.003 rows=16 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2020_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2020 t_31  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=6 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2021_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2021 t_32  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=4 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2022_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2022 t_33  (cost=0.29..4.34 rows=3 width=14) (actual time=0.002..0.002 rows=10 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2023_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2023 t_34  (cost=0.29..4.34 rows=3 width=14) (actual time=0.002..0.002 rows=12 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2024_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2024 t_35  (cost=0.29..4.34 rows=3 width=14) (actual time=0.002..0.002 rows=12 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t_36  (cost=0.29..4.53 rows=14 width=14) (actual time=0.002..0.003 rows=14 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2026_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2026 t_37  (cost=0.29..4.34 rows=3 width=14) (actual time=0.002..0.002 rows=5 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=24) (actual time=0.001..0.001 rows=0 loops=1)
              Filter: (block_id = 8046)
Planning:
  Buffers: shared hit=16
Planning Time: 0.743 ms
Execution Time: 0.308 ms
```

### one building's sales, all years (selective): hash join

```
Nested Loop  (cost=10000000008.60..10000000203.74 rows=773 width=24) (actual time=0.019..0.286 rows=849 loops=1)
  Buffers: shared hit=126
  ->  Hash Join  (cost=8.31..19.86 rows=1 width=18) (actual time=0.015..0.068 rows=1 loops=1)
        Hash Cond: (s.street_id = b.street_id)
        Buffers: shared hit=7
        ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=18) (actual time=0.003..0.030 rows=597 loops=1)
              Buffers: shared hit=4
        ->  Hash  (cost=8.30..8.30 rows=1 width=8) (actual time=0.004..0.004 rows=1 loops=1)
              Buckets: 1024  Batches: 1  Memory Usage: 9kB
              Buffers: shared hit=3
              ->  Index Scan using block_pkey on block b  (cost=0.29..8.30 rows=1 width=8) (actual time=0.002..0.003 rows=1 loops=1)
                    Index Cond: (block_id = 8046)
                    Buffers: shared hit=3
  ->  Append  (cost=0.29..176.14 rows=773 width=14) (actual time=0.002..0.163 rows=849 loops=1)
        Buffers: shared hit=119
        ->  Index Only Scan using resale_transaction_y1990_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1990 t_1  (cost=0.29..4.92 rows=36 width=14) (actual time=0.002..0.005 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1991_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1991 t_2  (cost=0.29..4.58 rows=17 width=14) (actual time=0.001..0.003 rows=17 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1992_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1992 t_3  (cost=0.29..4.78 rows=28 width=14) (actual time=0.001..0.003 rows=28 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1993_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1993 t_4  (cost=0.29..4.76 rows=27 width=14) (actual time=0.002..0.004 rows=27 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1994_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1994 t_5  (cost=0.29..5.11 rows=47 width=14) (actual time=0.002..0.005 rows=47 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y1995_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1995 t_6  (cost=0.29..5.04 rows=43 width=14) (actual time=0.002..0.005 rows=43 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1996_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1996 t_7  (cost=0.29..4.90 rows=35 width=14) (actual time=0.002..0.004 rows=34 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1997_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1997 t_8  (cost=0.29..5.09 rows=46 width=14) (actual time=0.002..0.005 rows=45 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1998_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1998 t_9  (cost=0.29..4.85 rows=32 width=14) (actual time=0.002..0.004 rows=41 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1999_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1999 t_10  (cost=0.41..5.54 rows=64 width=14) (actual time=0.002..0.006 rows=57 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=5
        ->  Index Only Scan using resale_transaction_y2000_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2000 t_11  (cost=0.29..4.39 rows=6 width=14) (actual time=0.001..0.003 rows=18 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2001_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2001 t_12  (cost=0.29..4.39 rows=6 width=14) (actual time=0.001..0.003 rows=18 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2002_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2002 t_13  (cost=0.29..4.38 rows=5 width=14) (actual time=0.002..0.003 rows=16 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2003_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2003 t_14  (cost=0.29..4.92 rows=36 width=14) (actual time=0.004..0.006 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2004_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2004 t_15  (cost=0.29..4.92 rows=36 width=14) (actual time=0.002..0.004 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2005_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2005 t_16  (cost=0.29..4.81 rows=30 width=14) (actual time=0.002..0.004 rows=30 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2006_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2006 t_17  (cost=0.29..4.74 rows=26 width=14) (actual time=0.003..0.004 rows=26 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2007_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2007 t_18  (cost=0.29..4.72 rows=25 width=14) (actual time=0.001..0.003 rows=25 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2008_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2008 t_19  (cost=0.29..4.65 rows=21 width=14) (actual time=0.002..0.003 rows=21 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2009_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2009 t_20  (cost=0.29..4.78 rows=28 width=14) (actual time=0.002..0.003 rows=28 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2010_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2010 t_21  (cost=0.29..4.81 rows=30 width=14) (actual time=0.001..0.003 rows=31 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2011_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2011 t_22  (cost=0.29..4.62 rows=19 width=14) (actual time=0.001..0.003 rows=19 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2012_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2012 t_23  (cost=0.29..4.55 rows=15 width=14) (actual time=0.001..0.002 rows=15 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2013_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2013 t_24  (cost=0.29..4.48 rows=11 width=14) (actual time=0.001..0.002 rows=11 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2014_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2014 t_25  (cost=0.29..4.55 rows=15 width=14) (actual time=0.001..0.002 rows=15 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2015_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2015 t_26  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=8 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2016_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2016 t_27  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=8 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2017_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2017 t_28  (cost=0.29..4.65 rows=21 width=14) (actual time=0.001..0.003 rows=21 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2018_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2018 t_29  (cost=0.29..4.51 rows=13 width=14) (actual time=0.001..0.003 rows=13 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2019_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2019 t_30  (cost=0.29..4.57 rows=16 width=14) (actual time=0.001..0.003 rows=16 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2020_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2020 t_31  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=6 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2021_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2021 t_32  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=4 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2022_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2022 t_33  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=10 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2023_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2023 t_34  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=12 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2024_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2024 t_35  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=12 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t_36  (cost=0.29..4.53 rows=14 width=14) (actual time=0.001..0.002 rows=14 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2026_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2026 t_37  (cost=0.29..4.34 rows=3 width=14) (actual time=0.002..0.002 rows=5 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=24) (actual time=0.001..0.001 rows=0 loops=1)
              Filter: (block_id = 8046)
Planning:
  Buffers: shared hit=4
Planning Time: 0.690 ms
Execution Time: 0.360 ms
```

### one building's sales, all years (selective): merge join

```
Nested Loop  (cost=10000000008.87..10000000225.92 rows=773 width=24) (actual time=0.026..0.228 rows=849 loops=1)
  Buffers: shared hit=125
  ->  Merge Join  (cost=8.59..42.05 rows=1 width=18) (actual time=0.022..0.024 rows=1 loops=1)
        Merge Cond: (s.street_id = b.street_id)
        Buffers: shared hit=6
        ->  Index Scan using street_pkey on street s  (cost=0.28..32.23 rows=597 width=18) (actual time=0.004..0.008 rows=68 loops=1)
              Buffers: shared hit=3
        ->  Sort  (cost=8.31..8.32 rows=1 width=8) (actual time=0.007..0.007 rows=1 loops=1)
              Sort Key: b.street_id
              Sort Method: quicksort  Memory: 25kB
              Buffers: shared hit=3
              ->  Index Scan using block_pkey on block b  (cost=0.29..8.30 rows=1 width=8) (actual time=0.002..0.003 rows=1 loops=1)
                    Index Cond: (block_id = 8046)
                    Buffers: shared hit=3
  ->  Append  (cost=0.29..176.14 rows=773 width=14) (actual time=0.003..0.153 rows=849 loops=1)
        Buffers: shared hit=119
        ->  Index Only Scan using resale_transaction_y1990_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1990 t_1  (cost=0.29..4.92 rows=36 width=14) (actual time=0.002..0.004 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1991_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1991 t_2  (cost=0.29..4.58 rows=17 width=14) (actual time=0.002..0.003 rows=17 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1992_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1992 t_3  (cost=0.29..4.78 rows=28 width=14) (actual time=0.002..0.004 rows=28 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1993_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1993 t_4  (cost=0.29..4.76 rows=27 width=14) (actual time=0.002..0.004 rows=27 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1994_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1994 t_5  (cost=0.29..5.11 rows=47 width=14) (actual time=0.002..0.005 rows=47 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y1995_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1995 t_6  (cost=0.29..5.04 rows=43 width=14) (actual time=0.002..0.004 rows=43 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1996_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1996 t_7  (cost=0.29..4.90 rows=35 width=14) (actual time=0.002..0.004 rows=34 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1997_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1997 t_8  (cost=0.29..5.09 rows=46 width=14) (actual time=0.002..0.005 rows=45 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1998_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1998 t_9  (cost=0.29..4.85 rows=32 width=14) (actual time=0.002..0.004 rows=41 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1999_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1999 t_10  (cost=0.41..5.54 rows=64 width=14) (actual time=0.002..0.006 rows=57 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=5
        ->  Index Only Scan using resale_transaction_y2000_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2000 t_11  (cost=0.29..4.39 rows=6 width=14) (actual time=0.001..0.002 rows=18 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2001_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2001 t_12  (cost=0.29..4.39 rows=6 width=14) (actual time=0.001..0.002 rows=18 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2002_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2002 t_13  (cost=0.29..4.38 rows=5 width=14) (actual time=0.002..0.003 rows=16 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2003_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2003 t_14  (cost=0.29..4.92 rows=36 width=14) (actual time=0.003..0.005 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2004_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2004 t_15  (cost=0.29..4.92 rows=36 width=14) (actual time=0.002..0.004 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2005_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2005 t_16  (cost=0.29..4.81 rows=30 width=14) (actual time=0.002..0.005 rows=30 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2006_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2006 t_17  (cost=0.29..4.74 rows=26 width=14) (actual time=0.001..0.003 rows=26 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2007_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2007 t_18  (cost=0.29..4.72 rows=25 width=14) (actual time=0.001..0.003 rows=25 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2008_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2008 t_19  (cost=0.29..4.65 rows=21 width=14) (actual time=0.001..0.003 rows=21 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2009_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2009 t_20  (cost=0.29..4.78 rows=28 width=14) (actual time=0.002..0.003 rows=28 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2010_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2010 t_21  (cost=0.29..4.81 rows=30 width=14) (actual time=0.001..0.003 rows=31 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2011_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2011 t_22  (cost=0.29..4.62 rows=19 width=14) (actual time=0.001..0.002 rows=19 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2012_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2012 t_23  (cost=0.29..4.55 rows=15 width=14) (actual time=0.001..0.002 rows=15 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2013_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2013 t_24  (cost=0.29..4.48 rows=11 width=14) (actual time=0.001..0.002 rows=11 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2014_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2014 t_25  (cost=0.29..4.55 rows=15 width=14) (actual time=0.001..0.002 rows=15 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2015_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2015 t_26  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=8 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2016_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2016 t_27  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=8 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2017_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2017 t_28  (cost=0.29..4.65 rows=21 width=14) (actual time=0.001..0.003 rows=21 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2018_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2018 t_29  (cost=0.29..4.51 rows=13 width=14) (actual time=0.001..0.002 rows=13 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2019_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2019 t_30  (cost=0.29..4.57 rows=16 width=14) (actual time=0.001..0.002 rows=16 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2020_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2020 t_31  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=6 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2021_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2021 t_32  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.001 rows=4 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2022_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2022 t_33  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=10 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2023_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2023 t_34  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=12 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2024_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2024 t_35  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=12 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t_36  (cost=0.29..4.53 rows=14 width=14) (actual time=0.001..0.002 rows=14 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2026_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2026 t_37  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=5 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=24) (actual time=0.001..0.001 rows=0 loops=1)
              Filter: (block_id = 8046)
Planning:
  Buffers: shared hit=16
Planning Time: 0.750 ms
Execution Time: 0.304 ms
```

### one building's sales, all years (selective): nested loop

```
Nested Loop  (cost=0.85..200.49 rows=773 width=24) (actual time=0.008..0.225 rows=849 loops=1)
  Buffers: shared hit=125
  ->  Nested Loop  (cost=0.56..16.62 rows=1 width=18) (actual time=0.004..0.005 rows=1 loops=1)
        Buffers: shared hit=6
        ->  Index Scan using block_pkey on block b  (cost=0.29..8.30 rows=1 width=8) (actual time=0.002..0.003 rows=1 loops=1)
              Index Cond: (block_id = 8046)
              Buffers: shared hit=3
        ->  Index Scan using street_pkey on street s  (cost=0.28..8.29 rows=1 width=18) (actual time=0.001..0.001 rows=1 loops=1)
              Index Cond: (street_id = b.street_id)
              Buffers: shared hit=3
  ->  Append  (cost=0.29..176.14 rows=773 width=14) (actual time=0.002..0.166 rows=849 loops=1)
        Buffers: shared hit=119
        ->  Index Only Scan using resale_transaction_y1990_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1990 t_1  (cost=0.29..4.92 rows=36 width=14) (actual time=0.002..0.005 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1991_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1991 t_2  (cost=0.29..4.58 rows=17 width=14) (actual time=0.001..0.003 rows=17 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1992_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1992 t_3  (cost=0.29..4.78 rows=28 width=14) (actual time=0.002..0.004 rows=28 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1993_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1993 t_4  (cost=0.29..4.76 rows=27 width=14) (actual time=0.002..0.004 rows=27 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1994_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1994 t_5  (cost=0.29..5.11 rows=47 width=14) (actual time=0.002..0.006 rows=47 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y1995_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1995 t_6  (cost=0.29..5.04 rows=43 width=14) (actual time=0.002..0.005 rows=43 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1996_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1996 t_7  (cost=0.29..4.90 rows=35 width=14) (actual time=0.002..0.004 rows=34 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1997_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1997 t_8  (cost=0.29..5.09 rows=46 width=14) (actual time=0.002..0.005 rows=45 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1998_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1998 t_9  (cost=0.29..4.85 rows=32 width=14) (actual time=0.002..0.004 rows=41 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y1999_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1999 t_10  (cost=0.41..5.54 rows=64 width=14) (actual time=0.002..0.006 rows=57 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=5
        ->  Index Only Scan using resale_transaction_y2000_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2000 t_11  (cost=0.29..4.39 rows=6 width=14) (actual time=0.001..0.002 rows=18 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2001_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2001 t_12  (cost=0.29..4.39 rows=6 width=14) (actual time=0.002..0.003 rows=18 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2002_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2002 t_13  (cost=0.29..4.38 rows=5 width=14) (actual time=0.002..0.003 rows=16 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2003_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2003 t_14  (cost=0.29..4.92 rows=36 width=14) (actual time=0.004..0.006 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2004_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2004 t_15  (cost=0.29..4.92 rows=36 width=14) (actual time=0.002..0.004 rows=36 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2005_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2005 t_16  (cost=0.29..4.81 rows=30 width=14) (actual time=0.002..0.004 rows=30 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2006_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2006 t_17  (cost=0.29..4.74 rows=26 width=14) (actual time=0.001..0.003 rows=26 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2007_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2007 t_18  (cost=0.29..4.72 rows=25 width=14) (actual time=0.001..0.003 rows=25 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2008_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2008 t_19  (cost=0.29..4.65 rows=21 width=14) (actual time=0.002..0.003 rows=21 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2009_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2009 t_20  (cost=0.29..4.78 rows=28 width=14) (actual time=0.002..0.003 rows=28 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2010_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2010 t_21  (cost=0.29..4.81 rows=30 width=14) (actual time=0.001..0.003 rows=31 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2011_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2011 t_22  (cost=0.29..4.62 rows=19 width=14) (actual time=0.001..0.003 rows=19 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2012_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2012 t_23  (cost=0.29..4.55 rows=15 width=14) (actual time=0.001..0.002 rows=15 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2013_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2013 t_24  (cost=0.29..4.48 rows=11 width=14) (actual time=0.001..0.002 rows=11 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2014_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2014 t_25  (cost=0.29..4.55 rows=15 width=14) (actual time=0.001..0.002 rows=15 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2015_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2015 t_26  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=8 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2016_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2016 t_27  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=8 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2017_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2017 t_28  (cost=0.29..4.65 rows=21 width=14) (actual time=0.001..0.003 rows=21 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2018_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2018 t_29  (cost=0.29..4.51 rows=13 width=14) (actual time=0.001..0.003 rows=13 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=4
        ->  Index Only Scan using resale_transaction_y2019_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2019 t_30  (cost=0.29..4.57 rows=16 width=14) (actual time=0.001..0.002 rows=16 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2020_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2020 t_31  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=6 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2021_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2021 t_32  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=4 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2022_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2022 t_33  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=10 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2023_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2023 t_34  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=12 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2024_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2024 t_35  (cost=0.29..4.34 rows=3 width=14) (actual time=0.001..0.002 rows=12 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t_36  (cost=0.29..4.53 rows=14 width=14) (actual time=0.001..0.002 rows=14 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Index Only Scan using resale_transaction_y2026_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2026 t_37  (cost=0.29..4.34 rows=3 width=14) (actual time=0.002..0.002 rows=5 loops=1)
              Index Cond: (block_id = 8046)
              Heap Fetches: 0
              Buffers: shared hit=3
        ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=24) (actual time=0.001..0.001 rows=0 loops=1)
              Filter: (block_id = 8046)
Planning:
  Buffers: shared hit=4
Planning Time: 0.699 ms
Execution Time: 0.296 ms
```

