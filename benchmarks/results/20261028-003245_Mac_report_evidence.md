# Report evidence (Mac, PostgreSQL 16.4 (Debian 16.4-1.pgdg110+2), 2026-10-28 00:32)


## C. The three showcase queries (EXPLAIN ANALYZE on the full data)

| query | execution (ms) | rows | plan operations |
|---|---|---|---|
| 1. Explainable ranking: gold.rank_blocks() (CTEs, percent_rank() window functions, PostGIS distances) | 91 | 20 | Subquery Scan, Limit, Result, Sort, Nested Loop, Incremental Sort, HashAggregate, Nested Loop Left Join, Hash Join, Seq Scan, Hash, Index Scan, Memoize, Aggregate, Values Scan |
| 2. Comparable sales: gold.sale_comparable_premium's query (self-join on ranges, median per sale) | 22,581 | 49,172 | GroupAggregate, Hash Join, Nested Loop, Result, Limit, Append, Index Only Scan Backward, Bitmap Heap Scan, Bitmap Index Scan, Index Scan, Seq Scan, Hash, Sort, Merge Join, CTE Scan, Materialize |
| 3. OLAP cube: gold.market_cube's query (ROLLUP and CUBE, 12 grouping sets in one pass) | 7,037 | 6,909 | GroupAggregate, Gather Merge, Sort, Hash Join, Hash Left Join, Parallel Append, Parallel Seq Scan, Hash, Seq Scan |

## Plans

### 1. Explainable ranking: gold.rank_blocks() (CTEs, percent_rank() window functions, PostGIS distances)

```
Subquery Scan on rank_blocks  (cost=3991.95..3995.55 rows=20 width=369) (actual time=76.845..77.319 rows=20 loops=1)
  Buffers: shared hit=16727
  ->  Limit  (cost=3991.95..3995.35 rows=20 width=385) (actual time=76.837..77.295 rows=20 loops=1)
        Buffers: shared hit=16727
        ->  Result  (cost=3991.95..4174.19 rows=1072 width=385) (actual time=76.763..77.197 rows=20 loops=1)
              Buffers: shared hit=16727
              ->  Sort  (cost=3991.95..3994.63 rows=1072 width=393) (actual time=75.142..75.196 rows=20 loops=1)
                    Sort Key: (row_number() OVER (?))
                    Sort Method: top-N heapsort  Memory: 35kB
                    Buffers: shared hit=16727
                    ->  WindowAgg  (cost=3880.35..3963.43 rows=1072 width=393) (actual time=74.206..74.717 rows=1364 loops=1)
                          Buffers: shared hit=16724
                          ->  Sort  (cost=3880.35..3883.03 rows=1072 width=306) (actual time=74.030..74.147 rows=1364 loops=1)
                                Sort Key: (((((((((((('1'::double precision * (CASE WHEN ((c.premium_pct IS NULL)) THEN '50'::double precision WHEN (count(c.premium_pct) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END)) + ('1'::double precision * (CASE WHEN ((c.commute_min IS NULL)) THEN '50'::double precision WHEN (count(c.commute_min) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.mrt_m IS NULL)) THEN '50'::double precision WHEN (count(c.mrt_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.school_m IS NULL)) THEN '50'::double precision WHEN (count(c.school_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.hawker_m IS NULL)) THEN '50'::double precision WHEN (count(c.hawker_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.park_m IS NULL)) THEN '50'::double precision WHEN (count(c.park_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.remaining_lease IS NULL)) THEN '50'::double precision WHEN (count(c.remaining_lease) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.clinic_m IS NULL)) THEN '50'::double precision WHEN (count(c.clinic_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.preschool_m IS NULL)) THEN '50'::double precision WHEN (count(c.preschool_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) + ('1'::double precision * (CASE WHEN ((c.market_m IS NULL)) THEN '50'::double precision WHEN (count(c.market_m) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END))) / '10'::double precision)) DESC, (CASE WHEN ((c.premium_pct IS NULL)) THEN '50'::double precision WHEN (count(c.premium_pct) OVER (?) = 1) THEN '100'::double precision ELSE ('50'::double precision * (((percent_rank() OVER (?)) + '1'::double precision) - (percent_rank() OVER (?)))) END) DESC, c.txn_count DESC, c.block_id, c.flat_type
                                Sort Method: quicksort  Memory: 517kB
                                Buffers: shared hit=16724
                                ->  Nested Loop  (cost=2593.08..3826.39 rows=1072 width=306) (actual time=60.041..73.413 rows=1364 loops=1)
                                      Buffers: shared hit=16715
                                      ->  WindowAgg  (cost=2592.20..2804.14 rows=1072 width=240) (actual time=58.998..59.974 rows=1364 loops=1)
                                            Buffers: shared hit=16715
                                            ->  WindowAgg  (cost=2592.20..2659.42 rows=1072 width=320) (actual time=57.435..58.150 rows=1364 loops=1)
                                                  Buffers: shared hit=16715
                                                  ->  Incremental Sort  (cost=2592.20..2640.66 rows=1072 width=312) (actual time=57.210..57.368 rows=1364 loops=1)
                                                        Sort Key: ((c.premium_pct IS NULL)), c.premium_pct
                                                        Presorted Key: ((c.premium_pct IS NULL))
                                                        Full-sort Groups: 2  Sort Method: quicksort  Average Memory: 46kB  Peak Memory: 46kB
                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 496kB  Peak Memory: 496kB
                                                        Buffers: shared hit=16715
                                                        ->  WindowAgg  (cost=2557.19..2578.63 rows=1072 width=312) (actual time=55.659..56.370 rows=1364 loops=1)
                                                              Buffers: shared hit=16707
                                                              ->  Sort  (cost=2557.19..2559.87 rows=1072 width=304) (actual time=55.480..55.585 rows=1364 loops=1)
                                                                    Sort Key: ((c.premium_pct IS NULL)), c.premium_pct DESC
                                                                    Sort Method: quicksort  Memory: 487kB
                                                                    Buffers: shared hit=16707
                                                                    ->  WindowAgg  (cost=2436.01..2503.23 rows=1072 width=304) (actual time=53.630..54.275 rows=1364 loops=1)
                                                                          Buffers: shared hit=16707
                                                                          ->  Incremental Sort  (cost=2436.01..2484.47 rows=1072 width=296) (actual time=53.465..53.559 rows=1364 loops=1)
                                                                                Sort Key: ((c.commute_min IS NULL)), c.commute_min
                                                                                Presorted Key: ((c.commute_min IS NULL))
                                                                                Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 45kB  Peak Memory: 45kB
                                                                                Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 476kB  Peak Memory: 476kB
                                                                                Buffers: shared hit=16707
                                                                                ->  WindowAgg  (cost=2401.00..2422.44 rows=1072 width=296) (actual time=52.272..52.906 rows=1364 loops=1)
                                                                                      Buffers: shared hit=16704
                                                                                      ->  Sort  (cost=2401.00..2403.68 rows=1072 width=288) (actual time=52.110..52.205 rows=1364 loops=1)
                                                                                            Sort Key: ((c.commute_min IS NULL)), c.commute_min DESC
                                                                                            Sort Method: quicksort  Memory: 465kB
                                                                                            Buffers: shared hit=16704
                                                                                            ->  WindowAgg  (cost=2279.83..2347.04 rows=1072 width=288) (actual time=51.009..51.643 rows=1364 loops=1)
                                                                                                  Buffers: shared hit=16704
                                                                                                  ->  Incremental Sort  (cost=2279.83..2328.28 rows=1072 width=280) (actual time=50.840..50.937 rows=1364 loops=1)
                                                                                                        Sort Key: ((c.mrt_m IS NULL)), c.mrt_m
                                                                                                        Presorted Key: ((c.mrt_m IS NULL))
                                                                                                        Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 44kB  Peak Memory: 44kB
                                                                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 455kB  Peak Memory: 455kB
                                                                                                        Buffers: shared hit=16704
                                                                                                        ->  WindowAgg  (cost=2244.81..2266.25 rows=1072 width=280) (actual time=49.679..50.322 rows=1364 loops=1)
                                                                                                              Buffers: shared hit=16704
                                                                                                              ->  Sort  (cost=2244.81..2247.49 rows=1072 width=272) (actual time=49.512..49.609 rows=1364 loops=1)
                                                                                                                    Sort Key: ((c.mrt_m IS NULL)), c.mrt_m DESC
                                                                                                                    Sort Method: quicksort  Memory: 444kB
                                                                                                                    Buffers: shared hit=16704
                                                                                                                    ->  WindowAgg  (cost=2123.64..2190.85 rows=1072 width=272) (actual time=48.035..48.666 rows=1364 loops=1)
                                                                                                                          Buffers: shared hit=16704
                                                                                                                          ->  Incremental Sort  (cost=2123.64..2172.09 rows=1072 width=264) (actual time=47.866..47.963 rows=1364 loops=1)
                                                                                                                                Sort Key: ((c.school_m IS NULL)), c.school_m
                                                                                                                                Presorted Key: ((c.school_m IS NULL))
                                                                                                                                Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 43kB  Peak Memory: 43kB
                                                                                                                                Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 433kB  Peak Memory: 433kB
                                                                                                                                Buffers: shared hit=16704
                                                                                                                                ->  WindowAgg  (cost=2088.62..2110.06 rows=1072 width=264) (actual time=46.752..47.377 rows=1364 loops=1)
                                                                                                                                      Buffers: shared hit=16704
                                                                                                                                      ->  Sort  (cost=2088.62..2091.30 rows=1072 width=256) (actual time=46.558..46.654 rows=1364 loops=1)
                                                                                                                                            Sort Key: ((c.school_m IS NULL)), c.school_m DESC
                                                                                                                                            Sort Method: quicksort  Memory: 423kB
                                                                                                                                            Buffers: shared hit=16704
                                                                                                                                            ->  WindowAgg  (cost=1967.45..2034.67 rows=1072 width=256) (actual time=45.105..45.705 rows=1364 loops=1)
                                                                                                                                                  Buffers: shared hit=16704
                                                                                                                                                  ->  Incremental Sort  (cost=1967.45..2015.91 rows=1072 width=248) (actual time=44.873..44.967 rows=1364 loops=1)
                                                                                                                                                        Sort Key: ((c.hawker_m IS NULL)), c.hawker_m
                                                                                                                                                        Presorted Key: ((c.hawker_m IS NULL))
                                                                                                                                                        Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 42kB  Peak Memory: 42kB
                                                                                                                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 412kB  Peak Memory: 412kB
                                                                                                                                                        Buffers: shared hit=16704
                                                                                                                                                        ->  WindowAgg  (cost=1932.43..1953.87 rows=1072 width=248) (actual time=43.713..44.304 rows=1364 loops=1)
                                                                                                                                                              Buffers: shared hit=16704
                                                                                                                                                              ->  Sort  (cost=1932.43..1935.11 rows=1072 width=240) (actual time=43.501..43.597 rows=1364 loops=1)
                                                                                                                                                                    Sort Key: ((c.hawker_m IS NULL)), c.hawker_m DESC
                                                                                                                                                                    Sort Method: quicksort  Memory: 402kB
                                                                                                                                                                    Buffers: shared hit=16704
                                                                                                                                                                    ->  WindowAgg  (cost=1811.26..1878.48 rows=1072 width=240) (actual time=42.013..42.597 rows=1364 loops=1)
                                                                                                                                                                          Buffers: shared hit=16704
                                                                                                                                                                          ->  Incremental Sort  (cost=1811.26..1859.72 rows=1072 width=232) (actual time=41.840..41.935 rows=1364 loops=1)
                                                                                                                                                                                Sort Key: ((c.park_m IS NULL)), c.park_m
                                                                                                                                                                                Presorted Key: ((c.park_m IS NULL))
                                                                                                                                                                                Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 41kB  Peak Memory: 41kB
                                                                                                                                                                                Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 391kB  Peak Memory: 391kB
                                                                                                                                                                                Buffers: shared hit=16704
                                                                                                                                                                                ->  WindowAgg  (cost=1776.24..1797.68 rows=1072 width=232) (actual time=40.793..41.366 rows=1364 loops=1)
                                                                                                                                                                                      Buffers: shared hit=16704
                                                                                                                                                                                      ->  Sort  (cost=1776.24..1778.92 rows=1072 width=224) (actual time=40.623..40.719 rows=1364 loops=1)
                                                                                                                                                                                            Sort Key: ((c.park_m IS NULL)), c.park_m DESC
                                                                                                                                                                                            Sort Method: quicksort  Memory: 380kB
                                                                                                                                                                                            Buffers: shared hit=16704
                                                                                                                                                                                            ->  WindowAgg  (cost=1655.07..1722.29 rows=1072 width=224) (actual time=39.128..39.701 rows=1364 loops=1)
                                                                                                                                                                                                  Buffers: shared hit=16704
                                                                                                                                                                                                  ->  Incremental Sort  (cost=1655.07..1703.53 rows=1072 width=216) (actual time=38.967..39.059 rows=1364 loops=1)
                                                                                                                                                                                                        Sort Key: ((c.clinic_m IS NULL)), c.clinic_m
                                                                                                                                                                                                        Presorted Key: ((c.clinic_m IS NULL))
                                                                                                                                                                                                        Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 40kB  Peak Memory: 40kB
                                                                                                                                                                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 370kB  Peak Memory: 370kB
                                                                                                                                                                                                        Buffers: shared hit=16704
                                                                                                                                                                                                        ->  WindowAgg  (cost=1620.05..1641.49 rows=1072 width=216) (actual time=37.922..38.500 rows=1364 loops=1)
                                                                                                                                                                                                              Buffers: shared hit=16704
                                                                                                                                                                                                              ->  Sort  (cost=1620.05..1622.73 rows=1072 width=208) (actual time=37.730..37.827 rows=1364 loops=1)
                                                                                                                                                                                                                    Sort Key: ((c.clinic_m IS NULL)), c.clinic_m DESC
                                                                                                                                                                                                                    Sort Method: quicksort  Memory: 359kB
                                                                                                                                                                                                                    Buffers: shared hit=16704
                                                                                                                                                                                                                    ->  WindowAgg  (cost=1498.88..1566.10 rows=1072 width=208) (actual time=36.249..36.808 rows=1364 loops=1)
                                                                                                                                                                                                                          Buffers: shared hit=16704
                                                                                                                                                                                                                          ->  Incremental Sort  (cost=1498.88..1547.34 rows=1072 width=200) (actual time=36.074..36.172 rows=1364 loops=1)
                                                                                                                                                                                                                                Sort Key: ((c.preschool_m IS NULL)), c.preschool_m
                                                                                                                                                                                                                                Presorted Key: ((c.preschool_m IS NULL))
                                                                                                                                                                                                                                Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 39kB  Peak Memory: 39kB
                                                                                                                                                                                                                                Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 348kB  Peak Memory: 348kB
                                                                                                                                                                                                                                Buffers: shared hit=16704
                                                                                                                                                                                                                                ->  WindowAgg  (cost=1463.87..1485.31 rows=1072 width=200) (actual time=35.071..35.647 rows=1364 loops=1)
                                                                                                                                                                                                                                      Buffers: shared hit=16704
                                                                                                                                                                                                                                      ->  Sort  (cost=1463.87..1466.55 rows=1072 width=192) (actual time=34.894..34.996 rows=1364 loops=1)
                                                                                                                                                                                                                                            Sort Key: ((c.preschool_m IS NULL)), c.preschool_m DESC
                                                                                                                                                                                                                                            Sort Method: quicksort  Memory: 338kB
                                                                                                                                                                                                                                            Buffers: shared hit=16704
                                                                                                                                                                                                                                            ->  WindowAgg  (cost=1342.69..1409.91 rows=1072 width=192) (actual time=33.518..34.067 rows=1364 loops=1)
                                                                                                                                                                                                                                                  Buffers: shared hit=16704
                                                                                                                                                                                                                                                  ->  Incremental Sort  (cost=1342.69..1391.15 rows=1072 width=184) (actual time=33.336..33.431 rows=1364 loops=1)
                                                                                                                                                                                                                                                        Sort Key: ((c.market_m IS NULL)), c.market_m
                                                                                                                                                                                                                                                        Presorted Key: ((c.market_m IS NULL))
                                                                                                                                                                                                                                                        Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 38kB  Peak Memory: 38kB
                                                                                                                                                                                                                                                        Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 327kB  Peak Memory: 327kB
                                                                                                                                                                                                                                                        Buffers: shared hit=16704
                                                                                                                                                                                                                                                        ->  WindowAgg  (cost=1307.68..1329.12 rows=1072 width=184) (actual time=32.294..32.896 rows=1364 loops=1)
                                                                                                                                                                                                                                                              Buffers: shared hit=16704
                                                                                                                                                                                                                                                              ->  Sort  (cost=1307.68..1310.36 rows=1072 width=176) (actual time=32.117..32.210 rows=1364 loops=1)
                                                                                                                                                                                                                                                                    Sort Key: ((c.market_m IS NULL)), c.market_m DESC
                                                                                                                                                                                                                                                                    Sort Method: quicksort  Memory: 316kB
                                                                                                                                                                                                                                                                    Buffers: shared hit=16704
                                                                                                                                                                                                                                                                    ->  WindowAgg  (cost=1186.51..1253.72 rows=1072 width=176) (actual time=30.601..31.149 rows=1364 loops=1)
                                                                                                                                                                                                                                                                          Buffers: shared hit=16704
                                                                                                                                                                                                                                                                          ->  Incremental Sort  (cost=1186.51..1234.96 rows=1072 width=168) (actual time=30.428..30.521 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                Sort Key: ((c.remaining_lease IS NULL)), c.remaining_lease
                                                                                                                                                                                                                                                                                Presorted Key: ((c.remaining_lease IS NULL))
                                                                                                                                                                                                                                                                                Full-sort Groups: 1  Sort Method: quicksort  Average Memory: 37kB  Peak Memory: 37kB
                                                                                                                                                                                                                                                                                Pre-sorted Groups: 1  Sort Method: quicksort  Average Memory: 306kB  Peak Memory: 306kB
                                                                                                                                                                                                                                                                                Buffers: shared hit=16704
                                                                                                                                                                                                                                                                                ->  WindowAgg  (cost=1151.49..1172.93 rows=1072 width=168) (actual time=29.132..29.732 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                      Buffers: shared hit=16704
                                                                                                                                                                                                                                                                                      ->  Sort  (cost=1151.49..1154.17 rows=1072 width=160) (actual time=28.688..28.777 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                            Sort Key: ((c.remaining_lease IS NULL)), c.remaining_lease DESC
                                                                                                                                                                                                                                                                                            Sort Method: quicksort  Memory: 295kB
                                                                                                                                                                                                                                                                                            Buffers: shared hit=16704
                                                                                                                                                                                                                                                                                            ->  Subquery Scan on c  (cost=1054.65..1097.53 rows=1072 width=160) (actual time=26.751..27.635 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                  Buffers: shared hit=16704
                                                                                                                                                                                                                                                                                                  ->  HashAggregate  (cost=1054.65..1086.81 rows=1072 width=190) (actual time=26.747..27.463 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                        Group Key: bs.block_id, tw.town_name, b.block_no, st.street_name, bs.txn_count, bs.median_price, cp.median_premium_pct, bs.anchor_month, b.lease_commence_year, minutes, ff.median_area, ff.floor_bands, (st_distance(location, geog, true)), (count(*))
                                                                                                                                                                                                                                                                                                        Batches: 1  Memory Usage: 841kB
                                                                                                                                                                                                                                                                                                        Buffers: shared hit=16704
                                                                                                                                                                                                                                                                                                        ->  Nested Loop Left Join  (cost=19.83..979.61 rows=1072 width=125) (actual time=1.667..18.719 rows=9548 loops=1)
                                                                                                                                                                                                                                                                                                              Buffers: shared hit=16704
                                                                                                                                                                                                                                                                                                              ->  Nested Loop Left Join  (cost=19.83..958.17 rows=1072 width=119) (actual time=1.295..14.837 rows=9548 loops=1)
                                                                                                                                                                                                                                                                                                                    Buffers: shared hit=16704
                                                                                                                                                                                                                                                                                                                    ->  Nested Loop Left Join  (cost=19.83..947.45 rows=1072 width=111) (actual time=1.294..12.974 rows=9548 loops=1)
                                                                                                                                                                                                                                                                                                                          Buffers: shared hit=16704
                                                                                                                                                                                                                                                                                                                          ->  Nested Loop Left Join  (cost=19.54..749.71 rows=153 width=100) (actual time=1.289..9.048 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                                                Buffers: shared hit=12445
                                                                                                                                                                                                                                                                                                                                ->  Nested Loop Left Join  (cost=19.25..672.73 rows=153 width=70) (actual time=1.282..7.372 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                                                      Join Filter: false
                                                                                                                                                                                                                                                                                                                                      Buffers: shared hit=8353
                                                                                                                                                                                                                                                                                                                                      ->  Nested Loop  (cost=19.25..671.20 rows=153 width=68) (actual time=1.274..7.064 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                                                            Buffers: shared hit=8353
                                                                                                                                                                                                                                                                                                                                            ->  Nested Loop Left Join  (cost=19.10..662.63 rows=153 width=60) (actual time=1.070..6.338 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                                                                  Buffers: shared hit=8303
                                                                                                                                                                                                                                                                                                                                                  ->  Hash Join  (cost=18.82..591.37 rows=153 width=54) (actual time=1.062..4.713 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                                                                        Hash Cond: (b.street_id = st.street_id)
                                                                                                                                                                                                                                                                                                                                                        Buffers: shared hit=4214
                                                                                                                                                                                                                                                                                                                                                        ->  Nested Loop  (cost=1.38..573.53 rows=153 width=42) (actual time=0.930..4.287 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                                                                              Buffers: shared hit=4210
                                                                                                                                                                                                                                                                                                                                                              ->  Hash Join  (cost=1.10..375.74 rows=459 width=32) (actual time=0.603..2.283 rows=1364 loops=1)
                                                                                                                                                                                                                                                                                                                                                                    Hash Cond: (bs.flat_type_id = ft.flat_type_id)
                                                                                                                                                                                                                                                                                                                                                                    Buffers: shared hit=118
                                                                                                                                                                                                                                                                                                                                                                    ->  Seq Scan on block_recent_stats bs  (cost=0.00..361.11 rows=3210 width=24) (actual time=0.114..1.309 rows=3320 loops=1)
                                                                                                                                                                                                                                                                                                                                                                          Filter: ((txn_count >= 3) AND (median_price >= '0'::numeric) AND (median_price <= '600000'::numeric))
                                                                                                                                                                                                                                                                                                                                                                          Rows Removed by Filter: 10629
                                                                                                                                                                                                                                                                                                                                                                          Buffers: shared hit=117
                                                                                                                                                                                                                                                                                                                                                                    ->  Hash  (cost=1.09..1.09 rows=1 width=10) (actual time=0.127..0.140 rows=1 loops=1)
                                                                                                                                                                                                                                                                                                                                                                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                                                                                                                                                                                                                                                                                                                                                                          Buffers: shared hit=1
                                                                                                                                                                                                                                                                                                                                                                          ->  Seq Scan on flat_type ft  (cost=0.00..1.09 rows=1 width=10) (actual time=0.042..0.043 rows=1 loops=1)
                                                                                                                                                                                                                                                                                                                                                                                Filter: (name = '4 ROOM'::text)
                                                                                                                                                                                                                                                                                                                                                                                Rows Removed by Filter: 6
                                                                                                                                                                                                                                                                                                                                                                                Buffers: shared hit=1
                                                                                                                                                                                                                                                                                                                                                              ->  Index Scan using block_pkey on block b  (cost=0.29..0.42 rows=1 width=14) (actual time=0.001..0.001 rows=1 loops=1364)
                                                                                                                                                                                                                                                                                                                                                                    Index Cond: (block_id = bs.block_id)
                                                                                                                                                                                                                                                                                                                                                                    Filter: ((99 - ((EXTRACT(year FROM bs.anchor_month))::integer - lease_commence_year)) >= 0)
                                                                                                                                                                                                                                                                                                                                                                    Buffers: shared hit=4092
                                                                                                                                                                                                                                                                                                                                                        ->  Hash  (cost=9.97..9.97 rows=597 width=20) (actual time=0.099..0.100 rows=597 loops=1)
                                                                                                                                                                                                                                                                                                                                                              Buckets: 1024  Batches: 1  Memory Usage: 40kB
                                                                                                                                                                                                                                                                                                                                                              Buffers: shared hit=4
                                                                                                                                                                                                                                                                                                                                                              ->  Seq Scan on street st  (cost=0.00..9.97 rows=597 width=20) (actual time=0.004..0.042 rows=597 loops=1)
                                                                                                                                                                                                                                                                                                                                                                    Buffers: shared hit=4
                                                                                                                                                                                                                                                                                                                                                  ->  Index Scan using block_comparable_premium_block_id_flat_type_id_idx on block_comparable_premium cp  (cost=0.29..0.47 rows=1 width=12) (actual time=0.001..0.001 rows=1 loops=1364)
                                                                                                                                                                                                                                                                                                                                                        Index Cond: ((block_id = bs.block_id) AND (flat_type_id = bs.flat_type_id))
                                                                                                                                                                                                                                                                                                                                                        Buffers: shared hit=4089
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
                                                                                                                                                                                                                                                                                                                                ->  Index Scan using block_type_floor_facts_block_id_flat_type_id_idx on block_type_floor_facts ff  (cost=0.29..0.50 rows=1 width=36) (actual time=0.001..0.001 rows=1 loops=1364)
                                                                                                                                                                                                                                                                                                                                      Index Cond: ((block_id = bs.block_id) AND (flat_type_id = bs.flat_type_id))
                                                                                                                                                                                                                                                                                                                                      Buffers: shared hit=4092
                                                                                                                                                                                                                                                                                                                          ->  Index Scan using block_amenity_nearest_pkey on block_amenity_nearest an  (cost=0.29..1.22 rows=7 width=15) (actual time=0.001..0.002 rows=7 loops=1364)
                                                                                                                                                                                                                                                                                                                                Index Cond: (block_id = bs.block_id)
                                                                                                                                                                                                                                                                                                                                Buffers: shared hit=4259
                                                                                                                                                                                                                                                                                                                    ->  Result  (cost=0.00..0.00 rows=0 width=8) (actual time=0.000..0.000 rows=0 loops=9548)
                                                                                                                                                                                                                                                                                                                          One-Time Filter: false
                                                                                                                                                                                                                                                                                                              ->  Aggregate  (cost=0.00..0.01 rows=1 width=8) (actual time=0.000..0.000 rows=1 loops=9548)
                                                                                                                                                                                                                                                                                                                    ->  Result  (cost=0.00..0.00 rows=0 width=0) (actual time=0.000..0.000 rows=0 loops=9548)
                                                                                                                                                                                                                                                                                                                          One-Time Filter: false
                                      ->  Aggregate  (cost=0.87..0.88 rows=1 width=96) (actual time=0.009..0.009 rows=1 loops=1364)
                                            ->  Sort  (cost=0.29..0.32 rows=10 width=73) (actual time=0.005..0.006 rows=10 loops=1364)
                                                  Sort Key: (((("*VALUES*".column2)::double precision * ("*VALUES*".column3 - '50'::double precision)) / '10'::double precision)) DESC
                                                  Sort Method: quicksort  Memory: 25kB
                                                  ->  Values Scan on "*VALUES*"  (cost=0.00..0.12 rows=10 width=73) (actual time=0.000..0.004 rows=10 loops=1364)
Planning:
  Buffers: shared hit=2482
Planning Time: 30.274 ms
Execution Time: 90.861 ms
```

### 2. Comparable sales: gold.sale_comparable_premium's query (self-join on ranges, median per sale)

```
GroupAggregate  (cost=232667.02..234020.64 rows=10985 width=86) (actual time=16311.037..22453.497 rows=49172 loops=1)
  Group Key: r.txn_id, r.block_id, r.flat_type_id, r.price_per_sqm
  Filter: (count(*) >= 5)
  Rows Removed by Filter: 208
  Buffers: shared hit=839, temp read=214453 written=214759
  CTE recent
    ->  Hash Join  (cost=361.31..25518.91 rows=329553 width=29) (actual time=171.264..195.415 rows=49513 loops=1)
          Hash Cond: (b.street_id = st.street_id)
          Buffers: shared hit=839
          ->  Hash Join  (cost=343.88..24630.26 rows=329553 width=31) (actual time=2.771..21.165 rows=49513 loops=1)
                Hash Cond: (t.block_id = b.block_id)
                Buffers: shared hit=835
                ->  Nested Loop  (cost=63.38..23484.32 rows=329553 width=25) (actual time=1.344..13.226 rows=49513 loops=1)
                      Buffers: shared hit=780
                      ->  Result  (cost=10.79..10.80 rows=1 width=4) (actual time=0.238..0.286 rows=1 loops=1)
                            Buffers: shared hit=5
                            InitPlan 1 (returns $0)
                              ->  Limit  (cost=10.77..10.79 rows=1 width=4) (actual time=0.154..0.199 rows=1 loops=1)
                                    Buffers: shared hit=5
                                    ->  Append  (cost=10.77..26035.57 rows=988658 width=4) (actual time=0.146..0.190 rows=1 loops=1)
                                          Buffers: shared hit=5
                                          ->  Index Only Scan Backward using resale_transaction_y2027_sale_month_idx on resale_transaction_y2027 resale_transaction_38  (cost=0.12..8.14 rows=1 width=4) (actual time=0.062..0.063 rows=0 loops=1)
                                                Index Cond: (sale_month IS NOT NULL)
                                                Heap Fetches: 0
                                                Buffers: shared hit=2
                                          ->  Index Only Scan Backward using resale_transaction_y2026_sale_month_idx on resale_transaction_y2026 resale_transaction_37  (cost=0.29..437.08 rows=20388 width=4) (actual time=0.031..0.031 rows=1 loops=1)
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
                      ->  Append  (cost=52.59..20177.97 rows=329555 width=29) (actual time=1.065..9.740 rows=49513 loops=1)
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
                            ->  Bitmap Heap Scan on resale_transaction_y2024 t_35  (cost=108.19..523.34 rows=9277 width=29) (actual time=0.663..1.529 rows=4041 loops=1)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  Heap Blocks: exact=276
                                  Buffers: shared hit=281
                                  ->  Bitmap Index Scan on resale_transaction_y2024_sale_month_idx  (cost=0.00..105.87 rows=9277 width=0) (actual time=0.308..0.308 rows=4041 loops=1)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                                        Buffers: shared hit=5
                            ->  Index Scan using resale_transaction_y2025_sale_month_idx on resale_transaction_y2025 t_36  (cost=0.29..264.61 rows=8361 width=30) (actual time=0.058..2.965 rows=25084 loops=1)
                                  Index Cond: (sale_month > (($0) - '2 years'::interval))
                                  Buffers: shared hit=272
                            ->  Bitmap Heap Scan on resale_transaction_y2026 t_37  (cost=80.96..385.90 rows=6796 width=30) (actual time=0.344..2.199 rows=20388 loops=1)
                                  Recheck Cond: (sale_month > (($0) - '2 years'::interval))
                                  Heap Blocks: exact=203
                                  Buffers: shared hit=222
                                  ->  Bitmap Index Scan on resale_transaction_y2026_sale_month_idx  (cost=0.00..79.26 rows=6796 width=0) (actual time=0.261..0.261 rows=20388 loops=1)
                                        Index Cond: (sale_month > (($0) - '2 years'::interval))
                                        Buffers: shared hit=19
                            ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=48) (actual time=0.003..0.003 rows=0 loops=1)
                                  Filter: (sale_month > (($0) - '2 years'::interval))
                ->  Hash  (cost=155.22..155.22 rows=10022 width=10) (actual time=1.320..1.321 rows=10022 loops=1)
                      Buckets: 16384  Batches: 1  Memory Usage: 559kB
                      Buffers: shared hit=55
                      ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=10) (actual time=0.033..0.587 rows=10022 loops=1)
                            Buffers: shared hit=55
          ->  Hash  (cost=9.97..9.97 rows=597 width=6) (actual time=168.427..168.427 rows=597 loops=1)
                Buckets: 1024  Batches: 1  Memory Usage: 32kB
                Buffers: shared hit=4
                ->  Seq Scan on street st  (cost=0.00..9.97 rows=597 width=6) (actual time=168.293..168.347 rows=597 loops=1)
                      Buffers: shared hit=4
  ->  Sort  (cost=207148.10..207231.49 rows=33353 width=46) (actual time=16309.874..17200.595 rows=15415671 loops=1)
        Sort Key: r.txn_id, r.block_id, r.flat_type_id, r.price_per_sqm
        Sort Method: external merge  Disk: 571896kB
        Buffers: shared hit=839, temp read=214453 written=214759
        ->  Merge Join  (cost=92741.68..204642.37 rows=33353 width=46) (actual time=226.892..12021.754 rows=15415671 loops=1)
              Merge Cond: ((r.town_id = c.town_id) AND (r.flat_type_id = c.flat_type_id))
              Join Filter: ((c.block_id <> r.block_id) AND (c.floor_area_sqm >= (r.floor_area_sqm * 0.9)) AND (c.floor_area_sqm <= (r.floor_area_sqm * 1.1)) AND (c.lease_commence_year >= (r.lease_commence_year - 5)) AND (c.lease_commence_year <= (r.lease_commence_year + 5)))
              Rows Removed by Join Filter: 26036936
              Buffers: shared hit=839
              ->  Sort  (cost=46934.34..47758.22 rows=329553 width=48) (actual time=213.719..226.386 rows=49513 loops=1)
                    Sort Key: r.town_id, r.flat_type_id
                    Sort Method: quicksort  Memory: 3956kB
                    Buffers: shared hit=839
                    ->  CTE Scan on recent r  (cost=0.00..6591.06 rows=329553 width=48) (actual time=171.364..206.165 rows=49513 loops=1)
                          Buffers: shared hit=839
              ->  Materialize  (cost=45807.34..47455.11 rows=329553 width=40) (actual time=12.532..1398.001 rows=41452602 loops=1)
                    ->  Sort  (cost=45807.34..46631.22 rows=329553 width=40) (actual time=12.498..18.366 rows=49513 loops=1)
                          Sort Key: c.town_id, c.flat_type_id
                          Sort Method: quicksort  Memory: 3704kB
                          ->  CTE Scan on recent c  (cost=0.00..6591.06 rows=329553 width=40) (actual time=0.100..3.970 rows=49513 loops=1)
Planning:
  Buffers: shared hit=5011
Planning Time: 9.781 ms
JIT:
  Functions: 272
  Options: Inlining false, Optimization false, Expressions true, Deforming true
  Timing: Generation 12.191 ms, Inlining 0.000 ms, Optimization 12.997 ms, Emission 155.293 ms, Total 180.481 ms
Execution Time: 22581.220 ms
```

### 3. OLAP cube: gold.market_cube's query (ROLLUP and CUBE, 12 grouping sets in one pass)

```
GroupAggregate  (cost=83296.86..1044042.20 rows=3830023 width=226) (actual time=1657.202..7024.003 rows=6909 loops=1)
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
  Buffers: shared hit=10263, temp read=55668 written=57012
  ->  Gather Merge  (cost=83296.86..197978.25 rows=984673 width=71) (actual time=1656.108..1851.988 rows=984657 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=10263, temp read=6999 written=7021
        ->  Sort  (cost=82296.83..83322.53 rows=410280 width=71) (actual time=1564.940..1628.633 rows=328219 loops=3)
              Sort Key: (COALESCE(r.region_name, 'UNASSIGNED'::text)), ft.name, ((EXTRACT(year FROM t.sale_month))::integer)
              Sort Method: external merge  Disk: 15728kB
              Buffers: shared hit=10263, temp read=6999 written=7021
              Worker 0:  Sort Method: external merge  Disk: 20096kB
              Worker 1:  Sort Method: external merge  Disk: 20168kB
              ->  Hash Join  (cost=340.17..27217.92 rows=410280 width=71) (actual time=1193.300..1442.859 rows=328219 loops=3)
                    Hash Cond: (t.flat_type_id = ft.flat_type_id)
                    Buffers: shared hit=10169
                    ->  Hash Left Join  (cost=339.01..25487.73 rows=410280 width=65) (actual time=2.515..219.307 rows=328219 loops=3)
                          Hash Cond: (tw.region_id = r.region_id)
                          Buffers: shared hit=10104
                          ->  Hash Join  (cost=299.53..24367.79 rows=410280 width=35) (actual time=2.400..185.721 rows=328219 loops=3)
                                Hash Cond: (s.town_id = tw.town_id)
                                Buffers: shared hit=10101
                                ->  Hash Join  (cost=297.93..23120.14 rows=410280 width=25) (actual time=2.223..151.628 rows=328219 loops=3)
                                      Hash Cond: (b.street_id = s.street_id)
                                      Buffers: shared hit=10098
                                      ->  Hash Join  (cost=280.50..22018.08 rows=410280 width=27) (actual time=2.012..117.295 rows=328219 loops=3)
                                            Hash Cond: (t.block_id = b.block_id)
                                            Buffers: shared hit=10062
                                            ->  Parallel Append  (cost=0.00..20660.14 rows=410282 width=27) (actual time=0.373..75.903 rows=328219 loops=3)
                                                  Buffers: shared hit=9897
                                                  ->  Parallel Seq Scan on resale_transaction_y1999 t_10  (cost=0.00..1092.81 rows=33783 width=27) (actual time=0.417..9.635 rows=57414 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 368
                                                        Buffers: shared hit=584
                                                  ->  Parallel Seq Scan on resale_transaction_y1998 t_9  (cost=0.00..965.09 rows=29906 width=27) (actual time=0.433..8.689 rows=50843 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 252
                                                        Buffers: shared hit=515
                                                  ->  Parallel Seq Scan on resale_transaction_y2001 t_12  (cost=0.00..719.26 rows=22282 width=27) (actual time=0.085..6.188 rows=37879 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 176
                                                        Buffers: shared hit=384
                                                  ->  Parallel Seq Scan on resale_transaction_y2002 t_13  (cost=0.00..683.06 rows=21143 width=27) (actual time=0.088..5.941 rows=35948 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 150
                                                        Buffers: shared hit=365
                                                  ->  Parallel Seq Scan on resale_transaction_y2000 t_11  (cost=0.00..659.16 rows=20419 width=27) (actual time=0.084..5.664 rows=34716 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 146
                                                        Buffers: shared hit=352
                                                  ->  Parallel Seq Scan on resale_transaction_y1996 t_7  (cost=0.00..656.69 rows=20457 width=27) (actual time=0.090..5.712 rows=34772 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 147
                                                        Buffers: shared hit=349
                                                  ->  Parallel Seq Scan on resale_transaction_y2010 t_21  (cost=0.00..656.32 rows=20459 width=27) (actual time=0.082..5.616 rows=34779 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 75
                                                        Buffers: shared hit=349
                                                  ->  Parallel Seq Scan on resale_transaction_y1997 t_8  (cost=0.00..597.77 rows=18591 width=27) (actual time=0.070..5.223 rows=31602 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 157
                                                        Buffers: shared hit=318
                                                  ->  Parallel Seq Scan on resale_transaction_y2009 t_20  (cost=0.00..573.72 rows=17884 width=27) (actual time=0.071..5.221 rows=30401 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 81
                                                        Buffers: shared hit=305
                                                  ->  Parallel Seq Scan on resale_transaction_y2005 t_16  (cost=0.00..565.90 rows=17634 width=27) (actual time=0.063..4.767 rows=29977 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 68
                                                        Buffers: shared hit=301
                                                  ->  Parallel Seq Scan on resale_transaction_y2004 t_15  (cost=0.00..547.72 rows=17094 width=27) (actual time=0.079..4.639 rows=29060 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 52
                                                        Buffers: shared hit=291
                                                  ->  Parallel Seq Scan on resale_transaction_y2003 t_14  (cost=0.00..546.72 rows=17023 width=27) (actual time=0.069..4.653 rows=28939 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 64
                                                        Buffers: shared hit=291
                                                  ->  Parallel Seq Scan on resale_transaction_y2021 t_32  (cost=0.00..544.40 rows=17059 width=27) (actual time=0.098..4.615 rows=29001 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 86
                                                        Buffers: shared hit=288
                                                  ->  Parallel Seq Scan on resale_transaction_y2024 t_35  (cost=0.00..521.44 rows=16344 width=27) (actual time=0.084..4.442 rows=27784 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 48
                                                        Buffers: shared hit=276
                                                  ->  Parallel Seq Scan on resale_transaction_y2006 t_17  (cost=0.00..517.78 rows=16089 width=27) (actual time=0.087..4.695 rows=27351 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 76
                                                        Buffers: shared hit=276
                                                  ->  Parallel Seq Scan on resale_transaction_y1995 t_6  (cost=0.00..514.51 rows=15998 width=27) (actual time=0.072..4.529 rows=27196 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 93
                                                        Buffers: shared hit=274
                                                  ->  Parallel Seq Scan on resale_transaction_y2008 t_19  (cost=0.00..513.41 rows=16009 width=27) (actual time=0.071..4.471 rows=27216 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 46
                                                        Buffers: shared hit=273
                                                  ->  Parallel Seq Scan on resale_transaction_y2007 t_18  (cost=0.00..508.96 rows=15848 width=27) (actual time=0.070..4.323 rows=26942 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 40
                                                        Buffers: shared hit=271
                                                  ->  Parallel Seq Scan on resale_transaction_y2022 t_33  (cost=0.00..500.59 rows=15682 width=27) (actual time=0.067..4.401 rows=26660 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 60
                                                        Buffers: shared hit=265
                                                  ->  Parallel Seq Scan on resale_transaction_y1994 t_5  (cost=0.00..496.32 rows=15437 width=27) (actual time=0.073..4.294 rows=26243 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 130
                                                        Buffers: shared hit=264
                                                  ->  Parallel Seq Scan on resale_transaction_y2023 t_34  (cost=0.00..482.13 rows=15127 width=27) (actual time=0.090..4.661 rows=25716 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 38
                                                        Buffers: shared hit=255
                                                  ->  Parallel Seq Scan on resale_transaction_y2025 t_36  (cost=0.00..470.22 rows=14734 width=28) (actual time=0.074..4.151 rows=25048 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 36
                                                        Buffers: shared hit=249
                                                  ->  Parallel Seq Scan on resale_transaction_y2020 t_31  (cost=0.00..436.67 rows=13683 width=27) (actual time=0.073..1.413 rows=7754 loops=3)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 24
                                                        Buffers: shared hit=231
                                                  ->  Parallel Seq Scan on resale_transaction_y2012 t_23  (cost=0.00..436.62 rows=13632 width=27) (actual time=0.107..3.982 rows=23174 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 24
                                                        Buffers: shared hit=232
                                                  ->  Parallel Seq Scan on resale_transaction_y2011 t_22  (cost=0.00..420.49 rows=13084 width=27) (actual time=0.077..3.801 rows=22243 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 38
                                                        Buffers: shared hit=224
                                                  ->  Parallel Seq Scan on resale_transaction_y2019 t_30  (cost=0.00..415.61 rows=13021 width=27) (actual time=0.068..3.814 rows=22136 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 50
                                                        Buffers: shared hit=220
                                                  ->  Parallel Seq Scan on resale_transaction_y2018 t_29  (cost=0.00..404.14 rows=12662 width=27) (actual time=0.074..3.687 rows=21525 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 36
                                                        Buffers: shared hit=214
                                                  ->  Parallel Seq Scan on resale_transaction_y2017 t_28  (cost=0.00..383.91 rows=11855 width=27) (actual time=0.071..3.559 rows=20153 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 356
                                                        Buffers: shared hit=204
                                                  ->  Parallel Seq Scan on resale_transaction_y2026 t_37  (cost=0.00..382.83 rows=11980 width=28) (actual time=0.070..3.339 rows=20366 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 22
                                                        Buffers: shared hit=203
                                                  ->  Parallel Seq Scan on resale_transaction_y2016 t_27  (cost=0.00..362.88 rows=11384 width=27) (actual time=0.074..3.359 rows=19353 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 20
                                                        Buffers: shared hit=192
                                                  ->  Parallel Seq Scan on resale_transaction_y1993 t_4  (cost=0.00..340.61 rows=10609 width=27) (actual time=0.060..3.004 rows=18036 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 80
                                                        Buffers: shared hit=181
                                                  ->  Parallel Seq Scan on resale_transaction_y2015 t_26  (cost=0.00..333.80 rows=10442 width=27) (actual time=0.070..3.060 rows=17752 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 28
                                                        Buffers: shared hit=177
                                                  ->  Parallel Seq Scan on resale_transaction_y2013 t_24  (cost=0.00..302.97 rows=9456 width=27) (actual time=0.078..2.846 rows=16075 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 22
                                                        Buffers: shared hit=161
                                                  ->  Parallel Seq Scan on resale_transaction_y2014 t_25  (cost=0.00..300.69 rows=9202 width=27) (actual time=0.076..2.713 rows=15644 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 452
                                                        Buffers: shared hit=160
                                                  ->  Parallel Seq Scan on resale_transaction_y1992 t_3  (cost=0.00..273.63 rows=8464 width=27) (actual time=0.068..2.476 rows=14388 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 115
                                                        Buffers: shared hit=146
                                                  ->  Parallel Seq Scan on resale_transaction_y1991 t_2  (cost=0.00..243.01 rows=7478 width=27) (actual time=0.065..2.198 rows=12712 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 143
                                                        Buffers: shared hit=130
                                                  ->  Parallel Seq Scan on resale_transaction_y1990 t_1  (cost=0.00..236.89 rows=7266 width=27) (actual time=0.105..2.166 rows=12352 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                                        Rows Removed by Filter: 153
                                                        Buffers: shared hit=127
                                                  ->  Parallel Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=56) (actual time=0.000..0.001 rows=0 loops=1)
                                                        Filter: (NOT is_possible_duplicate)
                                            ->  Hash  (cost=155.22..155.22 rows=10022 width=8) (actual time=1.326..1.345 rows=10022 loops=3)
                                                  Buckets: 16384  Batches: 1  Memory Usage: 520kB
                                                  Buffers: shared hit=165
                                                  ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=8) (actual time=0.019..0.566 rows=10022 loops=3)
                                                        Buffers: shared hit=165
                                      ->  Hash  (cost=9.97..9.97 rows=597 width=6) (actual time=0.119..0.120 rows=597 loops=3)
                                            Buckets: 1024  Batches: 1  Memory Usage: 31kB
                                            Buffers: shared hit=12
                                            ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=6) (actual time=0.029..0.066 rows=597 loops=3)
                                                  Buffers: shared hit=12
                                ->  Hash  (cost=1.27..1.27 rows=27 width=14) (actual time=0.083..0.083 rows=27 loops=3)
                                      Buckets: 1024  Batches: 1  Memory Usage: 10kB
                                      Buffers: shared hit=3
                                      ->  Seq Scan on town tw  (cost=0.00..1.27 rows=27 width=14) (actual time=0.073..0.074 rows=27 loops=3)
                                            Buffers: shared hit=3
                          ->  Hash  (cost=23.10..23.10 rows=1310 width=34) (actual time=0.043..0.043 rows=5 loops=3)
                                Buckets: 2048  Batches: 1  Memory Usage: 17kB
                                Buffers: shared hit=3
                                ->  Seq Scan on region r  (cost=0.00..23.10 rows=1310 width=34) (actual time=0.007..0.008 rows=5 loops=3)
                                      Buffers: shared hit=3
                    ->  Hash  (cost=1.07..1.07 rows=7 width=10) (actual time=1190.437..1190.437 rows=7 loops=3)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          Buffers: shared hit=3
                          ->  Seq Scan on flat_type ft  (cost=0.00..1.07 rows=7 width=10) (actual time=1190.136..1190.216 rows=7 loops=3)
                                Buffers: shared hit=3
Planning:
  Buffers: shared hit=317
Planning Time: 3.410 ms
JIT:
  Functions: 591
  Options: Inlining true, Optimization true, Expressions true, Deforming true
  Timing: Generation 33.386 ms, Inlining 160.628 ms, Optimization 1874.972 ms, Emission 1534.876 ms, Total 3603.862 ms
Execution Time: 7036.511 ms
```

