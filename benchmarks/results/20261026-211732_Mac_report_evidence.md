# Report evidence (Mac, PostgreSQL 16.4 (Debian 16.4-1.pgdg110+2), 2026-10-26 21:17)


## D. B+-trees from the inside (pageinspect)

| index | what | rows | pages | height | root fan-out | internal fan-out | avg keys per leaf |
|---|---|---|---|---|---|---|---|
| bench_ev.sales_btree | all sales in ONE table (txn_id) | 988,657 | 2,714 | 3 | 10 | 284 | 364 |
| silver.resale_transaction_y2025_pkey | one yearly partition (2025) of the real table | 25,084 | 99 | 2 | 97 | - | 256 |
| bronze.resale_raw_pkey | raw rows (_load_id, _row_num) | 988,657 | 3,809 | 3 | 19 | 204 | 260 |
| silver.block_pkey | buildings | 10,022 | 30 | 2 | 28 | - | 346 |
| app.app_user_email_ci | accounts, lower(email) | 102 | 2 | 1 | 119 | - | 102 |

height = levels from root to leaf = pages read by one lookup in the index. Each full internal page points to a few hundred pages below it (internal fan-out), so each level multiplies the reachable keys by a few hundred: a million keys need 3 levels, a billion 4 or 5. The root only has as many entries as there are pages below it, so its fan-out is small. A yearly partition's tree is one level shorter, but a query without a date filter must descend all 38 of them.

## F. Join algorithms: the same query, three ways

| query | method | execution (ms) | joins used |
|---|---|---|---|
| all ~1M sales by town (large) | planner's choice | 246.5 | 3 x Hash Join |
| all ~1M sales by town (large) | hash join | 249.0 | 3 x Hash Join |
| all ~1M sales by town (large) | merge join | 276.5 | 3 x Merge Join |
| all ~1M sales by town (large) | nested loop | 381.1 | 3 x Nested Loop |
| one street's sales (YISHUN RING RD) (selective) | planner's choice | 9.0 | 2 x Nested Loop |
| one street's sales (YISHUN RING RD) (selective) | hash join | 81.4 | 2 x Hash Join |
| one street's sales (YISHUN RING RD) (selective) | merge join | 201.7 | 2 x Merge Join |
| one street's sales (YISHUN RING RD) (selective) | nested loop | 9.2 | 2 x Nested Loop |

Hash join: build a hash table on the smaller input, probe it with each row of the larger (cost ~ both inputs once). Merge join: both inputs sorted on the key, then walked together. Nested loop: for each outer row, look the inner up (with an index, ~ outer rows x index height). The planner estimates each from statistics and picks the cheapest: hash for the large join, nested loop with index lookups when one side is a single street.

## Plans

### all ~1M sales by town (large): planner's choice

```
Finalize GroupAggregate  (cost=25584.34..25591.52 rows=27 width=50) (actual time=241.730..246.413 rows=27 loops=1)
  Group Key: tw.town_name
  Buffers: shared hit=10155
  ->  Gather Merge  (cost=25584.34..25590.64 rows=54 width=50) (actual time=241.715..246.370 rows=81 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=10155
        ->  Sort  (cost=24584.32..24584.39 rows=27 width=50) (actual time=226.522..226.562 rows=27 loops=3)
              Sort Key: tw.town_name
              Sort Method: quicksort  Memory: 28kB
              Buffers: shared hit=10155
              Worker 0:  Sort Method: quicksort  Memory: 28kB
              Worker 1:  Sort Method: quicksort  Memory: 28kB
              ->  Partial HashAggregate  (cost=24583.34..24583.68 rows=27 width=50) (actual time=225.663..225.801 rows=27 loops=3)
                    Group Key: tw.town_name
                    Batches: 1  Memory Usage: 32kB
                    Buffers: shared hit=10137
                    Worker 0:  Batches: 1  Memory Usage: 32kB
                    Worker 1:  Batches: 1  Memory Usage: 32kB
                    ->  Hash Join  (cost=299.53..21493.78 rows=411941 width=16) (actual time=2.358..170.872 rows=329552 loops=3)
                          Hash Cond: (s.town_id = tw.town_id)
                          Buffers: shared hit=10137
                          ->  Hash Join  (cost=297.93..20241.09 rows=411941 width=8) (actual time=1.794..131.490 rows=329552 loops=3)
                                Hash Cond: (b.street_id = s.street_id)
                                Buffers: shared hit=10104
                                ->  Hash Join  (cost=280.50..19134.64 rows=411941 width=10) (actual time=1.683..91.081 rows=329552 loops=3)
                                      Hash Cond: (t.block_id = b.block_id)
                                      Buffers: shared hit=10062
                                      ->  Parallel Append  (cost=0.00..17772.34 rows=411943 width=10) (actual time=0.069..45.434 rows=329552 loops=3)
                                            Buffers: shared hit=9897
                                            ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=20) (actual time=0.003..0.003 rows=0 loops=1)
                                            ->  Parallel Seq Scan on resale_transaction_y1999 t_10  (cost=0.00..923.89 rows=33989 width=10) (actual time=0.037..5.194 rows=57782 loops=1)
                                                  Buffers: shared hit=584
                                            ->  Parallel Seq Scan on resale_transaction_y1998 t_9  (cost=0.00..815.56 rows=30056 width=10) (actual time=0.035..4.636 rows=51095 loops=1)
                                                  Buffers: shared hit=515
                                            ->  Parallel Seq Scan on resale_transaction_y2001 t_12  (cost=0.00..607.85 rows=22385 width=10) (actual time=0.002..3.262 rows=38055 loops=1)
                                                  Buffers: shared hit=384
                                            ->  Parallel Seq Scan on resale_transaction_y2002 t_13  (cost=0.00..577.34 rows=21234 width=10) (actual time=0.004..3.098 rows=36098 loops=1)
                                                  Buffers: shared hit=365
                                            ->  Parallel Seq Scan on resale_transaction_y2000 t_11  (cost=0.00..557.07 rows=20507 width=10) (actual time=0.002..2.922 rows=34862 loops=1)
                                                  Buffers: shared hit=352
                                            ->  Parallel Seq Scan on resale_transaction_y1996 t_7  (cost=0.00..554.41 rows=20541 width=10) (actual time=0.003..2.888 rows=34919 loops=1)
                                                  Buffers: shared hit=349
                                            ->  Parallel Seq Scan on resale_transaction_y2010 t_21  (cost=0.00..554.02 rows=20502 width=10) (actual time=0.002..2.978 rows=34854 loops=1)
                                                  Buffers: shared hit=349
                                            ->  Parallel Seq Scan on resale_transaction_y1997 t_8  (cost=0.00..504.82 rows=18682 width=10) (actual time=0.003..2.587 rows=31759 loops=1)
                                                  Buffers: shared hit=318
                                            ->  Parallel Seq Scan on resale_transaction_y2009 t_20  (cost=0.00..484.31 rows=17931 width=10) (actual time=0.003..2.453 rows=30482 loops=1)
                                                  Buffers: shared hit=305
                                            ->  Parallel Seq Scan on resale_transaction_y2005 t_16  (cost=0.00..477.74 rows=17674 width=10) (actual time=0.002..2.465 rows=30045 loops=1)
                                                  Buffers: shared hit=301
                                            ->  Parallel Seq Scan on resale_transaction_y2004 t_15  (cost=0.00..462.25 rows=17125 width=10) (actual time=0.002..2.261 rows=29112 loops=1)
                                                  Buffers: shared hit=291
                                            ->  Parallel Seq Scan on resale_transaction_y2003 t_14  (cost=0.00..461.61 rows=17061 width=10) (actual time=0.002..2.314 rows=29003 loops=1)
                                                  Buffers: shared hit=291
                                            ->  Parallel Seq Scan on resale_transaction_y2021 t_32  (cost=0.00..459.10 rows=17110 width=10) (actual time=0.001..2.297 rows=29087 loops=1)
                                                  Buffers: shared hit=288
                                            ->  Parallel Seq Scan on resale_transaction_y2024 t_35  (cost=0.00..439.72 rows=16372 width=10) (actual time=0.001..2.176 rows=27832 loops=1)
                                                  Buffers: shared hit=276
                                            ->  Parallel Seq Scan on resale_transaction_y2006 t_17  (cost=0.00..437.34 rows=16134 width=10) (actual time=0.003..2.143 rows=27427 loops=1)
                                                  Buffers: shared hit=276
                                            ->  Parallel Seq Scan on resale_transaction_y1995 t_6  (cost=0.00..434.52 rows=16052 width=10) (actual time=0.001..2.145 rows=27289 loops=1)
                                                  Buffers: shared hit=274
                                            ->  Parallel Seq Scan on resale_transaction_y2008 t_19  (cost=0.00..433.36 rows=16036 width=10) (actual time=0.002..2.104 rows=27262 loops=1)
                                                  Buffers: shared hit=273
                                            ->  Parallel Seq Scan on resale_transaction_y2007 t_18  (cost=0.00..429.72 rows=15872 width=10) (actual time=0.002..2.088 rows=26982 loops=1)
                                                  Buffers: shared hit=271
                                            ->  Parallel Seq Scan on resale_transaction_y2022 t_33  (cost=0.00..422.18 rows=15718 width=10) (actual time=0.002..0.678 rows=8907 loops=3)
                                                  Buffers: shared hit=265
                                            ->  Parallel Seq Scan on resale_transaction_y1994 t_5  (cost=0.00..419.14 rows=15514 width=10) (actual time=0.002..0.978 rows=13186 loops=2)
                                                  Buffers: shared hit=264
                                            ->  Parallel Seq Scan on resale_transaction_y2023 t_34  (cost=0.00..406.49 rows=15149 width=10) (actual time=0.001..1.863 rows=25754 loops=1)
                                                  Buffers: shared hit=255
                                            ->  Parallel Seq Scan on resale_transaction_y2025 t_36  (cost=0.00..396.55 rows=14755 width=10) (actual time=0.001..1.802 rows=25084 loops=1)
                                                  Buffers: shared hit=249
                                            ->  Parallel Seq Scan on resale_transaction_y2012 t_23  (cost=0.00..368.46 rows=13646 width=10) (actual time=0.001..1.684 rows=23198 loops=1)
                                                  Buffers: shared hit=232
                                            ->  Parallel Seq Scan on resale_transaction_y2020 t_31  (cost=0.00..368.25 rows=13725 width=10) (actual time=0.001..1.704 rows=23333 loops=1)
                                                  Buffers: shared hit=231
                                            ->  Parallel Seq Scan on resale_transaction_y2011 t_22  (cost=0.00..355.06 rows=13106 width=10) (actual time=0.001..1.628 rows=22281 loops=1)
                                                  Buffers: shared hit=224
                                            ->  Parallel Seq Scan on resale_transaction_y2019 t_30  (cost=0.00..350.51 rows=13051 width=10) (actual time=0.001..1.625 rows=22186 loops=1)
                                                  Buffers: shared hit=220
                                            ->  Parallel Seq Scan on resale_transaction_y2018 t_29  (cost=0.00..340.83 rows=12683 width=10) (actual time=0.001..1.588 rows=21561 loops=1)
                                                  Buffers: shared hit=214
                                            ->  Parallel Seq Scan on resale_transaction_y2017 t_28  (cost=0.00..324.64 rows=12064 width=10) (actual time=0.001..1.495 rows=20509 loops=1)
                                                  Buffers: shared hit=204
                                            ->  Parallel Seq Scan on resale_transaction_y2026 t_37  (cost=0.00..322.93 rows=11993 width=10) (actual time=0.002..1.508 rows=20388 loops=1)
                                                  Buffers: shared hit=203
                                            ->  Parallel Seq Scan on resale_transaction_y2016 t_27  (cost=0.00..305.96 rows=11396 width=10) (actual time=0.002..1.469 rows=19373 loops=1)
                                                  Buffers: shared hit=192
                                            ->  Parallel Seq Scan on resale_transaction_y1993 t_4  (cost=0.00..287.56 rows=10656 width=10) (actual time=0.001..1.363 rows=18116 loops=1)
                                                  Buffers: shared hit=181
                                            ->  Parallel Seq Scan on resale_transaction_y2015 t_26  (cost=0.00..281.59 rows=10459 width=10) (actual time=0.001..1.394 rows=17780 loops=1)
                                                  Buffers: shared hit=177
                                            ->  Parallel Seq Scan on resale_transaction_y2013 t_24  (cost=0.00..255.69 rows=9469 width=10) (actual time=0.001..1.238 rows=16097 loops=1)
                                                  Buffers: shared hit=161
                                            ->  Parallel Seq Scan on resale_transaction_y2014 t_25  (cost=0.00..254.68 rows=9468 width=10) (actual time=0.002..1.253 rows=16096 loops=1)
                                                  Buffers: shared hit=160
                                            ->  Parallel Seq Scan on resale_transaction_y1992 t_3  (cost=0.00..231.31 rows=8531 width=10) (actual time=0.002..1.143 rows=14503 loops=1)
                                                  Buffers: shared hit=146
                                            ->  Parallel Seq Scan on resale_transaction_y1991 t_2  (cost=0.00..205.62 rows=7562 width=10) (actual time=0.002..1.028 rows=12855 loops=1)
                                                  Buffers: shared hit=130
                                            ->  Parallel Seq Scan on resale_transaction_y1990 t_1  (cost=0.00..200.56 rows=7356 width=10) (actual time=0.001..1.026 rows=12505 loops=1)
                                                  Buffers: shared hit=127
                                      ->  Hash  (cost=155.22..155.22 rows=10022 width=8) (actual time=1.449..1.458 rows=10022 loops=3)
                                            Buckets: 16384  Batches: 1  Memory Usage: 520kB
                                            Buffers: shared hit=165
                                            ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=8) (actual time=0.006..0.614 rows=10022 loops=3)
                                                  Buffers: shared hit=165
                                ->  Hash  (cost=9.97..9.97 rows=597 width=6) (actual time=0.094..0.094 rows=597 loops=3)
                                      Buckets: 1024  Batches: 1  Memory Usage: 31kB
                                      Buffers: shared hit=12
                                      ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=6) (actual time=0.006..0.046 rows=597 loops=3)
                                            Buffers: shared hit=12
                          ->  Hash  (cost=1.27..1.27 rows=27 width=12) (actual time=0.324..0.325 rows=27 loops=3)
                                Buckets: 1024  Batches: 1  Memory Usage: 10kB
                                Buffers: shared hit=3
                                ->  Seq Scan on town tw  (cost=0.00..1.27 rows=27 width=12) (actual time=0.140..0.142 rows=27 loops=3)
                                      Buffers: shared hit=3
Planning:
  Buffers: shared hit=22
Planning Time: 0.762 ms
Execution Time: 246.481 ms
```

### all ~1M sales by town (large): hash join

```
Finalize GroupAggregate  (cost=25584.34..25591.52 rows=27 width=50) (actual time=244.341..248.899 rows=27 loops=1)
  Group Key: tw.town_name
  Buffers: shared hit=10155
  ->  Gather Merge  (cost=25584.34..25590.64 rows=54 width=50) (actual time=244.322..248.854 rows=81 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=10155
        ->  Sort  (cost=24584.32..24584.39 rows=27 width=50) (actual time=229.066..229.109 rows=27 loops=3)
              Sort Key: tw.town_name
              Sort Method: quicksort  Memory: 28kB
              Buffers: shared hit=10155
              Worker 0:  Sort Method: quicksort  Memory: 28kB
              Worker 1:  Sort Method: quicksort  Memory: 28kB
              ->  Partial HashAggregate  (cost=24583.34..24583.68 rows=27 width=50) (actual time=228.186..228.330 rows=27 loops=3)
                    Group Key: tw.town_name
                    Batches: 1  Memory Usage: 32kB
                    Buffers: shared hit=10137
                    Worker 0:  Batches: 1  Memory Usage: 32kB
                    Worker 1:  Batches: 1  Memory Usage: 32kB
                    ->  Hash Join  (cost=299.53..21493.78 rows=411941 width=16) (actual time=2.296..174.345 rows=329552 loops=3)
                          Hash Cond: (s.town_id = tw.town_id)
                          Buffers: shared hit=10137
                          ->  Hash Join  (cost=297.93..20241.09 rows=411941 width=8) (actual time=1.734..132.033 rows=329552 loops=3)
                                Hash Cond: (b.street_id = s.street_id)
                                Buffers: shared hit=10104
                                ->  Hash Join  (cost=280.50..19134.64 rows=411941 width=10) (actual time=1.628..91.062 rows=329552 loops=3)
                                      Hash Cond: (t.block_id = b.block_id)
                                      Buffers: shared hit=10062
                                      ->  Parallel Append  (cost=0.00..17772.34 rows=411943 width=10) (actual time=0.069..45.656 rows=329552 loops=3)
                                            Buffers: shared hit=9897
                                            ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=20) (actual time=0.003..0.003 rows=0 loops=1)
                                            ->  Parallel Seq Scan on resale_transaction_y1999 t_10  (cost=0.00..923.89 rows=33989 width=10) (actual time=0.034..4.924 rows=57782 loops=1)
                                                  Buffers: shared hit=584
                                            ->  Parallel Seq Scan on resale_transaction_y1998 t_9  (cost=0.00..815.56 rows=30056 width=10) (actual time=0.037..4.527 rows=51095 loops=1)
                                                  Buffers: shared hit=515
                                            ->  Parallel Seq Scan on resale_transaction_y2001 t_12  (cost=0.00..607.85 rows=22385 width=10) (actual time=0.002..3.072 rows=38055 loops=1)
                                                  Buffers: shared hit=384
                                            ->  Parallel Seq Scan on resale_transaction_y2002 t_13  (cost=0.00..577.34 rows=21234 width=10) (actual time=0.004..2.956 rows=36098 loops=1)
                                                  Buffers: shared hit=365
                                            ->  Parallel Seq Scan on resale_transaction_y2000 t_11  (cost=0.00..557.07 rows=20507 width=10) (actual time=0.002..2.775 rows=34862 loops=1)
                                                  Buffers: shared hit=352
                                            ->  Parallel Seq Scan on resale_transaction_y1996 t_7  (cost=0.00..554.41 rows=20541 width=10) (actual time=0.003..2.801 rows=34919 loops=1)
                                                  Buffers: shared hit=349
                                            ->  Parallel Seq Scan on resale_transaction_y2010 t_21  (cost=0.00..554.02 rows=20502 width=10) (actual time=0.002..2.742 rows=34854 loops=1)
                                                  Buffers: shared hit=349
                                            ->  Parallel Seq Scan on resale_transaction_y1997 t_8  (cost=0.00..504.82 rows=18682 width=10) (actual time=0.003..2.534 rows=31759 loops=1)
                                                  Buffers: shared hit=318
                                            ->  Parallel Seq Scan on resale_transaction_y2009 t_20  (cost=0.00..484.31 rows=17931 width=10) (actual time=0.003..2.538 rows=30482 loops=1)
                                                  Buffers: shared hit=305
                                            ->  Parallel Seq Scan on resale_transaction_y2005 t_16  (cost=0.00..477.74 rows=17674 width=10) (actual time=0.003..2.525 rows=30045 loops=1)
                                                  Buffers: shared hit=301
                                            ->  Parallel Seq Scan on resale_transaction_y2004 t_15  (cost=0.00..462.25 rows=17125 width=10) (actual time=0.005..2.314 rows=29112 loops=1)
                                                  Buffers: shared hit=291
                                            ->  Parallel Seq Scan on resale_transaction_y2003 t_14  (cost=0.00..461.61 rows=17061 width=10) (actual time=0.002..2.339 rows=29003 loops=1)
                                                  Buffers: shared hit=291
                                            ->  Parallel Seq Scan on resale_transaction_y2021 t_32  (cost=0.00..459.10 rows=17110 width=10) (actual time=0.003..2.343 rows=29087 loops=1)
                                                  Buffers: shared hit=288
                                            ->  Parallel Seq Scan on resale_transaction_y2024 t_35  (cost=0.00..439.72 rows=16372 width=10) (actual time=0.002..2.205 rows=27832 loops=1)
                                                  Buffers: shared hit=276
                                            ->  Parallel Seq Scan on resale_transaction_y2006 t_17  (cost=0.00..437.34 rows=16134 width=10) (actual time=0.005..2.301 rows=27427 loops=1)
                                                  Buffers: shared hit=276
                                            ->  Parallel Seq Scan on resale_transaction_y1995 t_6  (cost=0.00..434.52 rows=16052 width=10) (actual time=0.003..2.180 rows=27289 loops=1)
                                                  Buffers: shared hit=274
                                            ->  Parallel Seq Scan on resale_transaction_y2008 t_19  (cost=0.00..433.36 rows=16036 width=10) (actual time=0.002..2.127 rows=27262 loops=1)
                                                  Buffers: shared hit=273
                                            ->  Parallel Seq Scan on resale_transaction_y2007 t_18  (cost=0.00..429.72 rows=15872 width=10) (actual time=0.002..2.099 rows=26982 loops=1)
                                                  Buffers: shared hit=271
                                            ->  Parallel Seq Scan on resale_transaction_y2022 t_33  (cost=0.00..422.18 rows=15718 width=10) (actual time=0.002..0.693 rows=8907 loops=3)
                                                  Buffers: shared hit=265
                                            ->  Parallel Seq Scan on resale_transaction_y1994 t_5  (cost=0.00..419.14 rows=15514 width=10) (actual time=0.002..0.996 rows=13186 loops=2)
                                                  Buffers: shared hit=264
                                            ->  Parallel Seq Scan on resale_transaction_y2023 t_34  (cost=0.00..406.49 rows=15149 width=10) (actual time=0.002..1.964 rows=25754 loops=1)
                                                  Buffers: shared hit=255
                                            ->  Parallel Seq Scan on resale_transaction_y2025 t_36  (cost=0.00..396.55 rows=14755 width=10) (actual time=0.002..1.883 rows=25084 loops=1)
                                                  Buffers: shared hit=249
                                            ->  Parallel Seq Scan on resale_transaction_y2012 t_23  (cost=0.00..368.46 rows=13646 width=10) (actual time=0.002..1.970 rows=23198 loops=1)
                                                  Buffers: shared hit=232
                                            ->  Parallel Seq Scan on resale_transaction_y2020 t_31  (cost=0.00..368.25 rows=13725 width=10) (actual time=0.002..1.799 rows=23333 loops=1)
                                                  Buffers: shared hit=231
                                            ->  Parallel Seq Scan on resale_transaction_y2011 t_22  (cost=0.00..355.06 rows=13106 width=10) (actual time=0.002..1.715 rows=22281 loops=1)
                                                  Buffers: shared hit=224
                                            ->  Parallel Seq Scan on resale_transaction_y2019 t_30  (cost=0.00..350.51 rows=13051 width=10) (actual time=0.001..1.756 rows=22186 loops=1)
                                                  Buffers: shared hit=220
                                            ->  Parallel Seq Scan on resale_transaction_y2018 t_29  (cost=0.00..340.83 rows=12683 width=10) (actual time=0.001..1.601 rows=21561 loops=1)
                                                  Buffers: shared hit=214
                                            ->  Parallel Seq Scan on resale_transaction_y2017 t_28  (cost=0.00..324.64 rows=12064 width=10) (actual time=0.001..1.521 rows=20509 loops=1)
                                                  Buffers: shared hit=204
                                            ->  Parallel Seq Scan on resale_transaction_y2026 t_37  (cost=0.00..322.93 rows=11993 width=10) (actual time=0.002..1.530 rows=20388 loops=1)
                                                  Buffers: shared hit=203
                                            ->  Parallel Seq Scan on resale_transaction_y2016 t_27  (cost=0.00..305.96 rows=11396 width=10) (actual time=0.002..1.465 rows=19373 loops=1)
                                                  Buffers: shared hit=192
                                            ->  Parallel Seq Scan on resale_transaction_y1993 t_4  (cost=0.00..287.56 rows=10656 width=10) (actual time=0.001..1.369 rows=18116 loops=1)
                                                  Buffers: shared hit=181
                                            ->  Parallel Seq Scan on resale_transaction_y2015 t_26  (cost=0.00..281.59 rows=10459 width=10) (actual time=0.001..1.343 rows=17780 loops=1)
                                                  Buffers: shared hit=177
                                            ->  Parallel Seq Scan on resale_transaction_y2013 t_24  (cost=0.00..255.69 rows=9469 width=10) (actual time=0.002..1.224 rows=16097 loops=1)
                                                  Buffers: shared hit=161
                                            ->  Parallel Seq Scan on resale_transaction_y2014 t_25  (cost=0.00..254.68 rows=9468 width=10) (actual time=0.002..1.259 rows=16096 loops=1)
                                                  Buffers: shared hit=160
                                            ->  Parallel Seq Scan on resale_transaction_y1992 t_3  (cost=0.00..231.31 rows=8531 width=10) (actual time=0.002..1.135 rows=14503 loops=1)
                                                  Buffers: shared hit=146
                                            ->  Parallel Seq Scan on resale_transaction_y1991 t_2  (cost=0.00..205.62 rows=7562 width=10) (actual time=0.001..1.025 rows=12855 loops=1)
                                                  Buffers: shared hit=130
                                            ->  Parallel Seq Scan on resale_transaction_y1990 t_1  (cost=0.00..200.56 rows=7356 width=10) (actual time=0.001..1.008 rows=12505 loops=1)
                                                  Buffers: shared hit=127
                                      ->  Hash  (cost=155.22..155.22 rows=10022 width=8) (actual time=1.399..1.409 rows=10022 loops=3)
                                            Buckets: 16384  Batches: 1  Memory Usage: 520kB
                                            Buffers: shared hit=165
                                            ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=8) (actual time=0.005..0.611 rows=10022 loops=3)
                                                  Buffers: shared hit=165
                                ->  Hash  (cost=9.97..9.97 rows=597 width=6) (actual time=0.090..0.090 rows=597 loops=3)
                                      Buckets: 1024  Batches: 1  Memory Usage: 31kB
                                      Buffers: shared hit=12
                                      ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=6) (actual time=0.006..0.043 rows=597 loops=3)
                                            Buffers: shared hit=12
                          ->  Hash  (cost=1.27..1.27 rows=27 width=12) (actual time=0.323..0.323 rows=27 loops=3)
                                Buckets: 1024  Batches: 1  Memory Usage: 10kB
                                Buffers: shared hit=3
                                ->  Seq Scan on town tw  (cost=0.00..1.27 rows=27 width=12) (actual time=0.138..0.140 rows=27 loops=3)
                                      Buffers: shared hit=3
Planning:
  Buffers: shared hit=4
Planning Time: 0.678 ms
Execution Time: 248.970 ms
```

### all ~1M sales by town (large): merge join

```
Finalize GroupAggregate  (cost=77053.58..77060.75 rows=27 width=50) (actual time=275.776..275.890 rows=27 loops=1)
  Group Key: tw.town_name
  Buffers: shared hit=39520, temp read=2672 written=2685
  ->  Gather Merge  (cost=77053.58..77059.88 rows=54 width=50) (actual time=275.766..275.852 rows=81 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=39520, temp read=2672 written=2685
        ->  Sort  (cost=76053.55..76053.62 rows=27 width=50) (actual time=238.371..238.383 rows=27 loops=3)
              Sort Key: tw.town_name
              Sort Method: quicksort  Memory: 28kB
              Buffers: shared hit=39520, temp read=2672 written=2685
              Worker 0:  Sort Method: quicksort  Memory: 28kB
              Worker 1:  Sort Method: quicksort  Memory: 28kB
              ->  Partial HashAggregate  (cost=76052.57..76052.91 rows=27 width=50) (actual time=237.907..238.023 rows=27 loops=3)
                    Group Key: tw.town_name
                    Batches: 1  Memory Usage: 32kB
                    Buffers: shared hit=39502, temp read=2672 written=2685
                    Worker 0:  Batches: 1  Memory Usage: 32kB
                    Worker 1:  Batches: 1  Memory Usage: 32kB
                    ->  Merge Join  (cost=64724.54..72963.01 rows=411941 width=16) (actual time=101.629..190.228 rows=329552 loops=3)
                          Merge Cond: (t.block_id = b.block_id)
                          Buffers: shared hit=39502, temp read=2672 written=2685
                          ->  Sort  (cost=63232.32..64262.18 rows=411943 width=10) (actual time=95.633..121.307 rows=329552 loops=3)
                                Sort Key: t.block_id
                                Sort Method: external merge  Disk: 8096kB
                                Buffers: shared hit=9907, temp read=2672 written=2685
                                Worker 0:  Sort Method: external merge  Disk: 6568kB
                                Worker 1:  Sort Method: external merge  Disk: 6712kB
                                ->  Parallel Append  (cost=0.00..17772.34 rows=411943 width=10) (actual time=0.207..43.271 rows=329552 loops=3)
                                      Buffers: shared hit=9897
                                      ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=20) (actual time=0.100..0.101 rows=0 loops=1)
                                      ->  Parallel Seq Scan on resale_transaction_y1999 t_10  (cost=0.00..923.89 rows=33989 width=10) (actual time=0.231..4.908 rows=57782 loops=1)
                                            Buffers: shared hit=584
                                      ->  Parallel Seq Scan on resale_transaction_y1998 t_9  (cost=0.00..815.56 rows=30056 width=10) (actual time=0.143..4.599 rows=51095 loops=1)
                                            Buffers: shared hit=515
                                      ->  Parallel Seq Scan on resale_transaction_y2001 t_12  (cost=0.00..607.85 rows=22385 width=10) (actual time=0.002..3.090 rows=38055 loops=1)
                                            Buffers: shared hit=384
                                      ->  Parallel Seq Scan on resale_transaction_y2002 t_13  (cost=0.00..577.34 rows=21234 width=10) (actual time=0.003..2.801 rows=36098 loops=1)
                                            Buffers: shared hit=365
                                      ->  Parallel Seq Scan on resale_transaction_y2000 t_11  (cost=0.00..557.07 rows=20507 width=10) (actual time=0.005..2.705 rows=34862 loops=1)
                                            Buffers: shared hit=352
                                      ->  Parallel Seq Scan on resale_transaction_y1996 t_7  (cost=0.00..554.41 rows=20541 width=10) (actual time=0.004..2.666 rows=34919 loops=1)
                                            Buffers: shared hit=349
                                      ->  Parallel Seq Scan on resale_transaction_y2010 t_21  (cost=0.00..554.02 rows=20502 width=10) (actual time=0.002..2.695 rows=34854 loops=1)
                                            Buffers: shared hit=349
                                      ->  Parallel Seq Scan on resale_transaction_y1997 t_8  (cost=0.00..504.82 rows=18682 width=10) (actual time=0.004..2.383 rows=31759 loops=1)
                                            Buffers: shared hit=318
                                      ->  Parallel Seq Scan on resale_transaction_y2009 t_20  (cost=0.00..484.31 rows=17931 width=10) (actual time=0.003..2.309 rows=30482 loops=1)
                                            Buffers: shared hit=305
                                      ->  Parallel Seq Scan on resale_transaction_y2005 t_16  (cost=0.00..477.74 rows=17674 width=10) (actual time=0.003..2.233 rows=30045 loops=1)
                                            Buffers: shared hit=301
                                      ->  Parallel Seq Scan on resale_transaction_y2004 t_15  (cost=0.00..462.25 rows=17125 width=10) (actual time=0.003..2.206 rows=29112 loops=1)
                                            Buffers: shared hit=291
                                      ->  Parallel Seq Scan on resale_transaction_y2003 t_14  (cost=0.00..461.61 rows=17061 width=10) (actual time=0.002..2.161 rows=29003 loops=1)
                                            Buffers: shared hit=291
                                      ->  Parallel Seq Scan on resale_transaction_y2021 t_32  (cost=0.00..459.10 rows=17110 width=10) (actual time=0.002..2.178 rows=29087 loops=1)
                                            Buffers: shared hit=288
                                      ->  Parallel Seq Scan on resale_transaction_y2024 t_35  (cost=0.00..439.72 rows=16372 width=10) (actual time=0.003..2.027 rows=27832 loops=1)
                                            Buffers: shared hit=276
                                      ->  Parallel Seq Scan on resale_transaction_y2006 t_17  (cost=0.00..437.34 rows=16134 width=10) (actual time=0.003..2.080 rows=27427 loops=1)
                                            Buffers: shared hit=276
                                      ->  Parallel Seq Scan on resale_transaction_y1995 t_6  (cost=0.00..434.52 rows=16052 width=10) (actual time=0.002..1.972 rows=27289 loops=1)
                                            Buffers: shared hit=274
                                      ->  Parallel Seq Scan on resale_transaction_y2008 t_19  (cost=0.00..433.36 rows=16036 width=10) (actual time=0.002..2.012 rows=27262 loops=1)
                                            Buffers: shared hit=273
                                      ->  Parallel Seq Scan on resale_transaction_y2007 t_18  (cost=0.00..429.72 rows=15872 width=10) (actual time=0.002..1.956 rows=26982 loops=1)
                                            Buffers: shared hit=271
                                      ->  Parallel Seq Scan on resale_transaction_y2022 t_33  (cost=0.00..422.18 rows=15718 width=10) (actual time=0.002..0.638 rows=8907 loops=3)
                                            Buffers: shared hit=265
                                      ->  Parallel Seq Scan on resale_transaction_y1994 t_5  (cost=0.00..419.14 rows=15514 width=10) (actual time=0.002..1.872 rows=26373 loops=1)
                                            Buffers: shared hit=264
                                      ->  Parallel Seq Scan on resale_transaction_y2023 t_34  (cost=0.00..406.49 rows=15149 width=10) (actual time=0.002..1.837 rows=25754 loops=1)
                                            Buffers: shared hit=255
                                      ->  Parallel Seq Scan on resale_transaction_y2025 t_36  (cost=0.00..396.55 rows=14755 width=10) (actual time=0.002..1.791 rows=25084 loops=1)
                                            Buffers: shared hit=249
                                      ->  Parallel Seq Scan on resale_transaction_y2012 t_23  (cost=0.00..368.46 rows=13646 width=10) (actual time=0.002..1.675 rows=23198 loops=1)
                                            Buffers: shared hit=232
                                      ->  Parallel Seq Scan on resale_transaction_y2020 t_31  (cost=0.00..368.25 rows=13725 width=10) (actual time=0.001..1.651 rows=23333 loops=1)
                                            Buffers: shared hit=231
                                      ->  Parallel Seq Scan on resale_transaction_y2011 t_22  (cost=0.00..355.06 rows=13106 width=10) (actual time=0.002..1.593 rows=22281 loops=1)
                                            Buffers: shared hit=224
                                      ->  Parallel Seq Scan on resale_transaction_y2019 t_30  (cost=0.00..350.51 rows=13051 width=10) (actual time=0.001..1.577 rows=22186 loops=1)
                                            Buffers: shared hit=220
                                      ->  Parallel Seq Scan on resale_transaction_y2018 t_29  (cost=0.00..340.83 rows=12683 width=10) (actual time=0.001..1.537 rows=21561 loops=1)
                                            Buffers: shared hit=214
                                      ->  Parallel Seq Scan on resale_transaction_y2017 t_28  (cost=0.00..324.64 rows=12064 width=10) (actual time=0.002..1.467 rows=20509 loops=1)
                                            Buffers: shared hit=204
                                      ->  Parallel Seq Scan on resale_transaction_y2026 t_37  (cost=0.00..322.93 rows=11993 width=10) (actual time=0.002..1.457 rows=20388 loops=1)
                                            Buffers: shared hit=203
                                      ->  Parallel Seq Scan on resale_transaction_y2016 t_27  (cost=0.00..305.96 rows=11396 width=10) (actual time=0.002..1.386 rows=19373 loops=1)
                                            Buffers: shared hit=192
                                      ->  Parallel Seq Scan on resale_transaction_y1993 t_4  (cost=0.00..287.56 rows=10656 width=10) (actual time=0.001..1.291 rows=18116 loops=1)
                                            Buffers: shared hit=181
                                      ->  Parallel Seq Scan on resale_transaction_y2015 t_26  (cost=0.00..281.59 rows=10459 width=10) (actual time=0.002..1.287 rows=17780 loops=1)
                                            Buffers: shared hit=177
                                      ->  Parallel Seq Scan on resale_transaction_y2013 t_24  (cost=0.00..255.69 rows=9469 width=10) (actual time=0.001..1.162 rows=16097 loops=1)
                                            Buffers: shared hit=161
                                      ->  Parallel Seq Scan on resale_transaction_y2014 t_25  (cost=0.00..254.68 rows=9468 width=10) (actual time=0.001..1.164 rows=16096 loops=1)
                                            Buffers: shared hit=160
                                      ->  Parallel Seq Scan on resale_transaction_y1992 t_3  (cost=0.00..231.31 rows=8531 width=10) (actual time=0.002..1.052 rows=14503 loops=1)
                                            Buffers: shared hit=146
                                      ->  Parallel Seq Scan on resale_transaction_y1991 t_2  (cost=0.00..205.62 rows=7562 width=10) (actual time=0.002..1.002 rows=12855 loops=1)
                                            Buffers: shared hit=130
                                      ->  Parallel Seq Scan on resale_transaction_y1990 t_1  (cost=0.00..200.56 rows=7356 width=10) (actual time=0.003..0.970 rows=12505 loops=1)
                                            Buffers: shared hit=127
                          ->  Sort  (cost=1492.03..1517.09 rows=10022 width=14) (actual time=5.904..19.580 rows=329736 loops=3)
                                Sort Key: b.block_id
                                Sort Method: quicksort  Memory: 786kB
                                Buffers: shared hit=29595
                                Worker 0:  Sort Method: quicksort  Memory: 786kB
                                Worker 1:  Sort Method: quicksort  Memory: 786kB
                                ->  Merge Join  (cost=76.31..826.02 rows=10022 width=14) (actual time=0.578..4.513 rows=10022 loops=3)
                                      Merge Cond: (b.street_id = s.street_id)
                                      Buffers: shared hit=29595
                                      ->  Index Scan using block_street_id_block_no_lease_commence_year_key on block b  (cost=0.29..574.61 rows=10022 width=8) (actual time=0.068..2.082 rows=10022 loops=3)
                                            Buffers: shared hit=29570
                                      ->  Sort  (cost=76.02..77.52 rows=597 width=14) (actual time=0.493..0.845 rows=10018 loops=3)
                                            Sort Key: s.street_id
                                            Sort Method: quicksort  Memory: 49kB
                                            Buffers: shared hit=25
                                            Worker 0:  Sort Method: quicksort  Memory: 49kB
                                            Worker 1:  Sort Method: quicksort  Memory: 49kB
                                            ->  Merge Join  (cost=39.41..48.50 rows=597 width=14) (actual time=0.311..0.428 rows=597 loops=3)
                                                  Merge Cond: (s.town_id = tw.town_id)
                                                  Buffers: shared hit=25
                                                  ->  Sort  (cost=37.50..38.99 rows=597 width=6) (actual time=0.228..0.253 rows=597 loops=3)
                                                        Sort Key: s.town_id
                                                        Sort Method: quicksort  Memory: 43kB
                                                        Buffers: shared hit=22
                                                        Worker 0:  Sort Method: quicksort  Memory: 43kB
                                                        Worker 1:  Sort Method: quicksort  Memory: 43kB
                                                        ->  Seq Scan on street s  (cost=0.00..9.97 rows=597 width=6) (actual time=0.011..0.048 rows=597 loops=3)
                                                              Buffers: shared hit=12
                                                  ->  Sort  (cost=1.91..1.98 rows=27 width=12) (actual time=0.019..0.020 rows=27 loops=3)
                                                        Sort Key: tw.town_id
                                                        Sort Method: quicksort  Memory: 26kB
                                                        Buffers: shared hit=3
                                                        Worker 0:  Sort Method: quicksort  Memory: 26kB
                                                        Worker 1:  Sort Method: quicksort  Memory: 26kB
                                                        ->  Seq Scan on town tw  (cost=0.00..1.27 rows=27 width=12) (actual time=0.011..0.012 rows=27 loops=3)
                                                              Buffers: shared hit=3
Planning:
  Buffers: shared hit=22
Planning Time: 0.785 ms
Execution Time: 276.497 ms
```

### all ~1M sales by town (large): nested loop

```
Finalize GroupAggregate  (cost=55491.38..55498.55 rows=27 width=50) (actual time=376.093..381.061 rows=27 loops=1)
  Group Key: tw.town_name
  Buffers: shared hit=103905
  ->  Gather Merge  (cost=55491.38..55497.68 rows=54 width=50) (actual time=376.080..381.018 rows=81 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=103905
        ->  Sort  (cost=54491.35..54491.42 rows=27 width=50) (actual time=360.491..360.504 rows=27 loops=3)
              Sort Key: tw.town_name
              Sort Method: quicksort  Memory: 28kB
              Buffers: shared hit=103905
              Worker 0:  Sort Method: quicksort  Memory: 28kB
              Worker 1:  Sort Method: quicksort  Memory: 28kB
              ->  Partial HashAggregate  (cost=54490.37..54490.71 rows=27 width=50) (actual time=359.620..359.732 rows=27 loops=3)
                    Group Key: tw.town_name
                    Batches: 1  Memory Usage: 32kB
                    Buffers: shared hit=103887
                    Worker 0:  Batches: 1  Memory Usage: 32kB
                    Worker 1:  Batches: 1  Memory Usage: 32kB
                    ->  Nested Loop  (cost=0.73..51400.81 rows=411941 width=16) (actual time=0.705..304.740 rows=329552 loops=3)
                          Buffers: shared hit=103887
                          ->  Nested Loop  (cost=0.58..41309.94 rows=411941 width=8) (actual time=0.631..222.468 rows=329552 loops=3)
                                Buffers: shared hit=103723
                                ->  Nested Loop  (cost=0.30..30844.93 rows=411941 width=10) (actual time=0.622..140.315 rows=329552 loops=3)
                                      Buffers: shared hit=98417
                                      ->  Parallel Append  (cost=0.00..17772.34 rows=411943 width=10) (actual time=0.200..46.716 rows=329552 loops=3)
                                            Buffers: shared hit=9897
                                            ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=20) (actual time=0.091..0.091 rows=0 loops=1)
                                            ->  Parallel Seq Scan on resale_transaction_y1999 t_10  (cost=0.00..923.89 rows=33989 width=10) (actual time=0.225..5.470 rows=57782 loops=1)
                                                  Buffers: shared hit=584
                                            ->  Parallel Seq Scan on resale_transaction_y1998 t_9  (cost=0.00..815.56 rows=30056 width=10) (actual time=0.138..4.855 rows=51095 loops=1)
                                                  Buffers: shared hit=515
                                            ->  Parallel Seq Scan on resale_transaction_y2001 t_12  (cost=0.00..607.85 rows=22385 width=10) (actual time=0.003..3.376 rows=38055 loops=1)
                                                  Buffers: shared hit=384
                                            ->  Parallel Seq Scan on resale_transaction_y2002 t_13  (cost=0.00..577.34 rows=21234 width=10) (actual time=0.005..3.147 rows=36098 loops=1)
                                                  Buffers: shared hit=365
                                            ->  Parallel Seq Scan on resale_transaction_y2000 t_11  (cost=0.00..557.07 rows=20507 width=10) (actual time=0.005..2.937 rows=34862 loops=1)
                                                  Buffers: shared hit=352
                                            ->  Parallel Seq Scan on resale_transaction_y1996 t_7  (cost=0.00..554.41 rows=20541 width=10) (actual time=0.002..2.931 rows=34919 loops=1)
                                                  Buffers: shared hit=349
                                            ->  Parallel Seq Scan on resale_transaction_y2010 t_21  (cost=0.00..554.02 rows=20502 width=10) (actual time=0.002..2.902 rows=34854 loops=1)
                                                  Buffers: shared hit=349
                                            ->  Parallel Seq Scan on resale_transaction_y1997 t_8  (cost=0.00..504.82 rows=18682 width=10) (actual time=0.003..2.611 rows=31759 loops=1)
                                                  Buffers: shared hit=318
                                            ->  Parallel Seq Scan on resale_transaction_y2009 t_20  (cost=0.00..484.31 rows=17931 width=10) (actual time=0.004..2.590 rows=30482 loops=1)
                                                  Buffers: shared hit=305
                                            ->  Parallel Seq Scan on resale_transaction_y2005 t_16  (cost=0.00..477.74 rows=17674 width=10) (actual time=0.003..2.514 rows=30045 loops=1)
                                                  Buffers: shared hit=301
                                            ->  Parallel Seq Scan on resale_transaction_y2004 t_15  (cost=0.00..462.25 rows=17125 width=10) (actual time=0.002..2.373 rows=29112 loops=1)
                                                  Buffers: shared hit=291
                                            ->  Parallel Seq Scan on resale_transaction_y2003 t_14  (cost=0.00..461.61 rows=17061 width=10) (actual time=0.002..2.373 rows=29003 loops=1)
                                                  Buffers: shared hit=291
                                            ->  Parallel Seq Scan on resale_transaction_y2021 t_32  (cost=0.00..459.10 rows=17110 width=10) (actual time=0.002..2.420 rows=29087 loops=1)
                                                  Buffers: shared hit=288
                                            ->  Parallel Seq Scan on resale_transaction_y2024 t_35  (cost=0.00..439.72 rows=16372 width=10) (actual time=0.004..2.340 rows=27832 loops=1)
                                                  Buffers: shared hit=276
                                            ->  Parallel Seq Scan on resale_transaction_y2006 t_17  (cost=0.00..437.34 rows=16134 width=10) (actual time=0.003..2.240 rows=27427 loops=1)
                                                  Buffers: shared hit=276
                                            ->  Parallel Seq Scan on resale_transaction_y1995 t_6  (cost=0.00..434.52 rows=16052 width=10) (actual time=0.002..2.238 rows=27289 loops=1)
                                                  Buffers: shared hit=274
                                            ->  Parallel Seq Scan on resale_transaction_y2008 t_19  (cost=0.00..433.36 rows=16036 width=10) (actual time=0.002..2.174 rows=27262 loops=1)
                                                  Buffers: shared hit=273
                                            ->  Parallel Seq Scan on resale_transaction_y2007 t_18  (cost=0.00..429.72 rows=15872 width=10) (actual time=0.002..2.164 rows=26982 loops=1)
                                                  Buffers: shared hit=271
                                            ->  Parallel Seq Scan on resale_transaction_y2022 t_33  (cost=0.00..422.18 rows=15718 width=10) (actual time=0.002..2.144 rows=26720 loops=1)
                                                  Buffers: shared hit=265
                                            ->  Parallel Seq Scan on resale_transaction_y1994 t_5  (cost=0.00..419.14 rows=15514 width=10) (actual time=0.002..2.159 rows=26373 loops=1)
                                                  Buffers: shared hit=264
                                            ->  Parallel Seq Scan on resale_transaction_y2023 t_34  (cost=0.00..406.49 rows=15149 width=10) (actual time=0.002..0.679 rows=8585 loops=3)
                                                  Buffers: shared hit=255
                                            ->  Parallel Seq Scan on resale_transaction_y2025 t_36  (cost=0.00..396.55 rows=14755 width=10) (actual time=0.002..1.913 rows=25084 loops=1)
                                                  Buffers: shared hit=249
                                            ->  Parallel Seq Scan on resale_transaction_y2012 t_23  (cost=0.00..368.46 rows=13646 width=10) (actual time=0.002..1.796 rows=23198 loops=1)
                                                  Buffers: shared hit=232
                                            ->  Parallel Seq Scan on resale_transaction_y2020 t_31  (cost=0.00..368.25 rows=13725 width=10) (actual time=0.002..1.813 rows=23333 loops=1)
                                                  Buffers: shared hit=231
                                            ->  Parallel Seq Scan on resale_transaction_y2011 t_22  (cost=0.00..355.06 rows=13106 width=10) (actual time=0.002..1.744 rows=22281 loops=1)
                                                  Buffers: shared hit=224
                                            ->  Parallel Seq Scan on resale_transaction_y2019 t_30  (cost=0.00..350.51 rows=13051 width=10) (actual time=0.001..1.724 rows=22186 loops=1)
                                                  Buffers: shared hit=220
                                            ->  Parallel Seq Scan on resale_transaction_y2018 t_29  (cost=0.00..340.83 rows=12683 width=10) (actual time=0.001..1.676 rows=21561 loops=1)
                                                  Buffers: shared hit=214
                                            ->  Parallel Seq Scan on resale_transaction_y2017 t_28  (cost=0.00..324.64 rows=12064 width=10) (actual time=0.002..1.574 rows=20509 loops=1)
                                                  Buffers: shared hit=204
                                            ->  Parallel Seq Scan on resale_transaction_y2026 t_37  (cost=0.00..322.93 rows=11993 width=10) (actual time=0.002..1.628 rows=20388 loops=1)
                                                  Buffers: shared hit=203
                                            ->  Parallel Seq Scan on resale_transaction_y2016 t_27  (cost=0.00..305.96 rows=11396 width=10) (actual time=0.002..1.501 rows=19373 loops=1)
                                                  Buffers: shared hit=192
                                            ->  Parallel Seq Scan on resale_transaction_y1993 t_4  (cost=0.00..287.56 rows=10656 width=10) (actual time=0.002..1.404 rows=18116 loops=1)
                                                  Buffers: shared hit=181
                                            ->  Parallel Seq Scan on resale_transaction_y2015 t_26  (cost=0.00..281.59 rows=10459 width=10) (actual time=0.002..1.430 rows=17780 loops=1)
                                                  Buffers: shared hit=177
                                            ->  Parallel Seq Scan on resale_transaction_y2013 t_24  (cost=0.00..255.69 rows=9469 width=10) (actual time=0.002..1.343 rows=16097 loops=1)
                                                  Buffers: shared hit=161
                                            ->  Parallel Seq Scan on resale_transaction_y2014 t_25  (cost=0.00..254.68 rows=9468 width=10) (actual time=0.002..1.320 rows=16096 loops=1)
                                                  Buffers: shared hit=160
                                            ->  Parallel Seq Scan on resale_transaction_y1992 t_3  (cost=0.00..231.31 rows=8531 width=10) (actual time=0.002..1.157 rows=14503 loops=1)
                                                  Buffers: shared hit=146
                                            ->  Parallel Seq Scan on resale_transaction_y1991 t_2  (cost=0.00..205.62 rows=7562 width=10) (actual time=0.002..1.048 rows=12855 loops=1)
                                                  Buffers: shared hit=130
                                            ->  Parallel Seq Scan on resale_transaction_y1990 t_1  (cost=0.00..200.56 rows=7356 width=10) (actual time=0.004..1.115 rows=12505 loops=1)
                                                  Buffers: shared hit=127
                                      ->  Memoize  (cost=0.30..0.31 rows=1 width=8) (actual time=0.000..0.000 rows=1 loops=988657)
                                            Cache Key: t.block_id
                                            Cache Mode: logical
                                            Hits: 317779  Misses: 10007  Evictions: 0  Overflows: 0  Memory Usage: 1056kB
                                            Buffers: shared hit=88520
                                            Worker 0:  Hits: 320826  Misses: 9858  Evictions: 0  Overflows: 0  Memory Usage: 1040kB
                                            Worker 1:  Hits: 320546  Misses: 9641  Evictions: 0  Overflows: 0  Memory Usage: 1017kB
                                            ->  Index Scan using block_pkey on block b  (cost=0.29..0.30 rows=1 width=8) (actual time=0.001..0.001 rows=1 loops=29506)
                                                  Index Cond: (block_id = t.block_id)
                                                  Buffers: shared hit=88520
                                ->  Memoize  (cost=0.29..0.31 rows=1 width=6) (actual time=0.000..0.000 rows=1 loops=988657)
                                      Cache Key: b.street_id
                                      Cache Mode: logical
                                      Hits: 327189  Misses: 597  Evictions: 0  Overflows: 0  Memory Usage: 62kB
                                      Buffers: shared hit=5306
                                      Worker 0:  Hits: 330096  Misses: 588  Evictions: 0  Overflows: 0  Memory Usage: 61kB
                                      Worker 1:  Hits: 329604  Misses: 583  Evictions: 0  Overflows: 0  Memory Usage: 61kB
                                      ->  Index Scan using street_pkey on street s  (cost=0.28..0.30 rows=1 width=6) (actual time=0.001..0.001 rows=1 loops=1768)
                                            Index Cond: (street_id = b.street_id)
                                            Buffers: shared hit=5306
                          ->  Memoize  (cost=0.15..0.19 rows=1 width=12) (actual time=0.000..0.000 rows=1 loops=988657)
                                Cache Key: s.town_id
                                Cache Mode: logical
                                Hits: 327759  Misses: 27  Evictions: 0  Overflows: 0  Memory Usage: 3kB
                                Buffers: shared hit=164
                                Worker 0:  Hits: 330657  Misses: 27  Evictions: 0  Overflows: 0  Memory Usage: 3kB
                                Worker 1:  Hits: 330160  Misses: 27  Evictions: 0  Overflows: 0  Memory Usage: 3kB
                                ->  Index Scan using town_pkey on town tw  (cost=0.14..0.18 rows=1 width=12) (actual time=0.001..0.001 rows=1 loops=81)
                                      Index Cond: (town_id = s.town_id)
                                      Buffers: shared hit=164
Planning:
  Buffers: shared hit=4
Planning Time: 0.686 ms
Execution Time: 381.145 ms
```

### one street's sales (YISHUN RING RD) (selective): planner's choice

```
Nested Loop  (cost=4.98..353.83 rows=1677 width=14) (actual time=0.041..8.451 rows=18393 loops=1)
  Buffers: shared hit=11179
  ->  Nested Loop  (cost=4.69..49.59 rows=17 width=8) (actual time=0.017..0.071 rows=147 loops=1)
        Buffers: shared hit=55
        ->  Index Scan using street_street_name_key on street s  (cost=0.28..8.29 rows=1 width=4) (actual time=0.005..0.006 rows=1 loops=1)
              Index Cond: (street_name = 'YISHUN RING RD'::text)
              Buffers: shared hit=3
        ->  Bitmap Heap Scan on block b  (cost=4.42..41.13 rows=17 width=12) (actual time=0.011..0.051 rows=147 loops=1)
              Recheck Cond: (s.street_id = street_id)
              Heap Blocks: exact=50
              Buffers: shared hit=52
              ->  Bitmap Index Scan on block_street_id_block_no_lease_commence_year_key  (cost=0.00..4.41 rows=17 width=0) (actual time=0.006..0.006 rows=147 loops=1)
                    Index Cond: (street_id = s.street_id)
                    Buffers: shared hit=2
  ->  Append  (cost=0.29..16.27 rows=163 width=14) (actual time=0.006..0.049 rows=125 loops=147)
        Buffers: shared hit=11124
        ->  Index Only Scan using resale_transaction_y1990_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1990 t_1  (cost=0.29..0.38 rows=4 width=14) (actual time=0.001..0.001 rows=1 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y1991_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1991 t_2  (cost=0.29..0.38 rows=4 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y1992_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1992 t_3  (cost=0.29..0.38 rows=4 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y1993_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1993 t_4  (cost=0.29..0.39 rows=4 width=14) (actual time=0.001..0.001 rows=4 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y1994_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1994 t_5  (cost=0.29..0.44 rows=6 width=14) (actual time=0.001..0.001 rows=5 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y1995_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1995 t_6  (cost=0.29..0.44 rows=6 width=14) (actual time=0.001..0.001 rows=5 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=301
        ->  Index Only Scan using resale_transaction_y1996_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1996 t_7  (cost=0.29..0.48 rows=7 width=14) (actual time=0.001..0.001 rows=6 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y1997_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1997 t_8  (cost=0.29..0.45 rows=6 width=14) (actual time=0.001..0.001 rows=6 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y1998_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1998 t_9  (cost=0.29..0.56 rows=10 width=14) (actual time=0.001..0.002 rows=9 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=300
        ->  Index Only Scan using resale_transaction_y1999_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1999 t_10  (cost=0.41..0.70 rows=10 width=14) (actual time=0.001..0.002 rows=9 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=447
        ->  Index Only Scan using resale_transaction_y2000_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2000 t_11  (cost=0.29..0.46 rows=6 width=14) (actual time=0.001..0.001 rows=5 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y2001_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2001 t_12  (cost=0.29..0.47 rows=6 width=14) (actual time=0.001..0.001 rows=4 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2002_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2002 t_13  (cost=0.29..0.46 rows=6 width=14) (actual time=0.001..0.001 rows=4 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y2003_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2003 t_14  (cost=0.29..0.43 rows=5 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2004_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2004 t_15  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=299
        ->  Index Only Scan using resale_transaction_y2005_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2005 t_16  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2006_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2006 t_17  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y2007_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2007 t_18  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=299
        ->  Index Only Scan using resale_transaction_y2008_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2008 t_19  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2009_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2009 t_20  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2010_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2010 t_21  (cost=0.29..0.44 rows=5 width=14) (actual time=0.001..0.001 rows=4 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2011_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2011 t_22  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2012_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2012 t_23  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2013_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2013 t_24  (cost=0.29..0.37 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2014_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2014 t_25  (cost=0.29..0.37 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2015_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2015 t_26  (cost=0.29..0.37 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2016_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2016 t_27  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2017_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2017 t_28  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y2018_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2018 t_29  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2019_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2019 t_30  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y2020_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2020 t_31  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2021_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2021 t_32  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y2022_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2022 t_33  (cost=0.29..0.39 rows=3 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2023_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2023 t_34  (cost=0.29..0.39 rows=3 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2024_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2024 t_35  (cost=0.29..0.39 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t_36  (cost=0.29..0.39 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2026_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2026 t_37  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=24) (actual time=0.000..0.000 rows=0 loops=147)
              Filter: (block_id = b.block_id)
Planning:
  Buffers: shared hit=22
Planning Time: 0.577 ms
Execution Time: 9.026 ms
```

### one street's sales (YISHUN RING RD) (selective): hash join

```
Gather  (cost=1190.23..20682.05 rows=1677 width=14) (actual time=1.531..80.803 rows=18393 loops=1)
  Workers Planned: 2
  Workers Launched: 2
  Buffers: shared hit=10173
  ->  Hash Join  (cost=190.23..19514.35 rows=699 width=14) (actual time=2.457..62.776 rows=6131 loops=3)
        Hash Cond: (t.block_id = b.block_id)
        Buffers: shared hit=10173
        ->  Parallel Append  (cost=0.00..17772.34 rows=411943 width=14) (actual time=0.209..42.952 rows=329552 loops=3)
              Buffers: shared hit=9897
              ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=24) (actual time=0.110..0.110 rows=0 loops=1)
              ->  Parallel Seq Scan on resale_transaction_y1999 t_10  (cost=0.00..923.89 rows=33989 width=14) (actual time=0.137..4.841 rows=57782 loops=1)
                    Buffers: shared hit=584
              ->  Parallel Seq Scan on resale_transaction_y1998 t_9  (cost=0.00..815.56 rows=30056 width=14) (actual time=0.227..4.470 rows=51095 loops=1)
                    Buffers: shared hit=515
              ->  Parallel Seq Scan on resale_transaction_y2001 t_12  (cost=0.00..607.85 rows=22385 width=14) (actual time=0.002..2.907 rows=38055 loops=1)
                    Buffers: shared hit=384
              ->  Parallel Seq Scan on resale_transaction_y2002 t_13  (cost=0.00..577.34 rows=21234 width=14) (actual time=0.006..2.775 rows=36098 loops=1)
                    Buffers: shared hit=365
              ->  Parallel Seq Scan on resale_transaction_y2000 t_11  (cost=0.00..557.07 rows=20507 width=14) (actual time=0.013..2.648 rows=34862 loops=1)
                    Buffers: shared hit=352
              ->  Parallel Seq Scan on resale_transaction_y1996 t_7  (cost=0.00..554.41 rows=20541 width=14) (actual time=0.003..2.657 rows=34919 loops=1)
                    Buffers: shared hit=349
              ->  Parallel Seq Scan on resale_transaction_y2010 t_21  (cost=0.00..554.02 rows=20502 width=14) (actual time=0.002..2.578 rows=34854 loops=1)
                    Buffers: shared hit=349
              ->  Parallel Seq Scan on resale_transaction_y1997 t_8  (cost=0.00..504.82 rows=18682 width=14) (actual time=0.003..2.394 rows=31759 loops=1)
                    Buffers: shared hit=318
              ->  Parallel Seq Scan on resale_transaction_y2009 t_20  (cost=0.00..484.31 rows=17931 width=14) (actual time=0.003..2.254 rows=30482 loops=1)
                    Buffers: shared hit=305
              ->  Parallel Seq Scan on resale_transaction_y2005 t_16  (cost=0.00..477.74 rows=17674 width=14) (actual time=0.002..2.269 rows=30045 loops=1)
                    Buffers: shared hit=301
              ->  Parallel Seq Scan on resale_transaction_y2004 t_15  (cost=0.00..462.25 rows=17125 width=14) (actual time=0.002..2.146 rows=29112 loops=1)
                    Buffers: shared hit=291
              ->  Parallel Seq Scan on resale_transaction_y2003 t_14  (cost=0.00..461.61 rows=17061 width=14) (actual time=0.002..2.166 rows=29003 loops=1)
                    Buffers: shared hit=291
              ->  Parallel Seq Scan on resale_transaction_y2021 t_32  (cost=0.00..459.10 rows=17110 width=14) (actual time=0.001..2.143 rows=29087 loops=1)
                    Buffers: shared hit=288
              ->  Parallel Seq Scan on resale_transaction_y2024 t_35  (cost=0.00..439.72 rows=16372 width=14) (actual time=0.003..2.059 rows=27832 loops=1)
                    Buffers: shared hit=276
              ->  Parallel Seq Scan on resale_transaction_y2006 t_17  (cost=0.00..437.34 rows=16134 width=14) (actual time=0.003..1.963 rows=27427 loops=1)
                    Buffers: shared hit=276
              ->  Parallel Seq Scan on resale_transaction_y1995 t_6  (cost=0.00..434.52 rows=16052 width=14) (actual time=0.002..1.941 rows=27289 loops=1)
                    Buffers: shared hit=274
              ->  Parallel Seq Scan on resale_transaction_y2008 t_19  (cost=0.00..433.36 rows=16036 width=14) (actual time=0.001..0.647 rows=9087 loops=3)
                    Buffers: shared hit=273
              ->  Parallel Seq Scan on resale_transaction_y2007 t_18  (cost=0.00..429.72 rows=15872 width=14) (actual time=0.001..0.961 rows=13491 loops=2)
                    Buffers: shared hit=271
              ->  Parallel Seq Scan on resale_transaction_y2022 t_33  (cost=0.00..422.18 rows=15718 width=14) (actual time=0.001..1.825 rows=26720 loops=1)
                    Buffers: shared hit=265
              ->  Parallel Seq Scan on resale_transaction_y1994 t_5  (cost=0.00..419.14 rows=15514 width=14) (actual time=0.001..1.803 rows=26373 loops=1)
                    Buffers: shared hit=264
              ->  Parallel Seq Scan on resale_transaction_y2023 t_34  (cost=0.00..406.49 rows=15149 width=14) (actual time=0.001..1.768 rows=25754 loops=1)
                    Buffers: shared hit=255
              ->  Parallel Seq Scan on resale_transaction_y2025 t_36  (cost=0.00..396.55 rows=14755 width=14) (actual time=0.001..1.722 rows=25084 loops=1)
                    Buffers: shared hit=249
              ->  Parallel Seq Scan on resale_transaction_y2012 t_23  (cost=0.00..368.46 rows=13646 width=14) (actual time=0.001..1.592 rows=23198 loops=1)
                    Buffers: shared hit=232
              ->  Parallel Seq Scan on resale_transaction_y2020 t_31  (cost=0.00..368.25 rows=13725 width=14) (actual time=0.001..1.620 rows=23333 loops=1)
                    Buffers: shared hit=231
              ->  Parallel Seq Scan on resale_transaction_y2011 t_22  (cost=0.00..355.06 rows=13106 width=14) (actual time=0.001..1.563 rows=22281 loops=1)
                    Buffers: shared hit=224
              ->  Parallel Seq Scan on resale_transaction_y2019 t_30  (cost=0.00..350.51 rows=13051 width=14) (actual time=0.001..1.532 rows=22186 loops=1)
                    Buffers: shared hit=220
              ->  Parallel Seq Scan on resale_transaction_y2018 t_29  (cost=0.00..340.83 rows=12683 width=14) (actual time=0.001..1.519 rows=21561 loops=1)
                    Buffers: shared hit=214
              ->  Parallel Seq Scan on resale_transaction_y2017 t_28  (cost=0.00..324.64 rows=12064 width=14) (actual time=0.001..1.442 rows=20509 loops=1)
                    Buffers: shared hit=204
              ->  Parallel Seq Scan on resale_transaction_y2026 t_37  (cost=0.00..322.93 rows=11993 width=14) (actual time=0.001..1.438 rows=20388 loops=1)
                    Buffers: shared hit=203
              ->  Parallel Seq Scan on resale_transaction_y2016 t_27  (cost=0.00..305.96 rows=11396 width=14) (actual time=0.001..1.389 rows=19373 loops=1)
                    Buffers: shared hit=192
              ->  Parallel Seq Scan on resale_transaction_y1993 t_4  (cost=0.00..287.56 rows=10656 width=14) (actual time=0.002..1.327 rows=18116 loops=1)
                    Buffers: shared hit=181
              ->  Parallel Seq Scan on resale_transaction_y2015 t_26  (cost=0.00..281.59 rows=10459 width=14) (actual time=0.001..1.291 rows=17780 loops=1)
                    Buffers: shared hit=177
              ->  Parallel Seq Scan on resale_transaction_y2013 t_24  (cost=0.00..255.69 rows=9469 width=14) (actual time=0.001..1.163 rows=16097 loops=1)
                    Buffers: shared hit=161
              ->  Parallel Seq Scan on resale_transaction_y2014 t_25  (cost=0.00..254.68 rows=9468 width=14) (actual time=0.001..1.183 rows=16096 loops=1)
                    Buffers: shared hit=160
              ->  Parallel Seq Scan on resale_transaction_y1992 t_3  (cost=0.00..231.31 rows=8531 width=14) (actual time=0.001..1.079 rows=14503 loops=1)
                    Buffers: shared hit=146
              ->  Parallel Seq Scan on resale_transaction_y1991 t_2  (cost=0.00..205.62 rows=7562 width=14) (actual time=0.001..1.001 rows=12855 loops=1)
                    Buffers: shared hit=130
              ->  Parallel Seq Scan on resale_transaction_y1990 t_1  (cost=0.00..200.56 rows=7356 width=14) (actual time=0.003..0.984 rows=12505 loops=1)
                    Buffers: shared hit=127
        ->  Hash  (cost=190.02..190.02 rows=17 width=8) (actual time=1.792..1.821 rows=147 loops=3)
              Buckets: 1024  Batches: 1  Memory Usage: 14kB
              Buffers: shared hit=176
              ->  Hash Join  (cost=8.30..190.02 rows=17 width=8) (actual time=0.715..1.804 rows=147 loops=3)
                    Hash Cond: (b.street_id = s.street_id)
                    Buffers: shared hit=176
                    ->  Seq Scan on block b  (cost=0.00..155.22 rows=10022 width=12) (actual time=0.006..0.448 rows=10022 loops=3)
                          Buffers: shared hit=165
                    ->  Hash  (cost=8.29..8.29 rows=1 width=4) (actual time=0.516..0.526 rows=1 loops=3)
                          Buckets: 1024  Batches: 1  Memory Usage: 9kB
                          Buffers: shared hit=11
                          ->  Index Scan using street_street_name_key on street s  (cost=0.28..8.29 rows=1 width=4) (actual time=0.272..0.272 rows=1 loops=3)
                                Index Cond: (street_name = 'YISHUN RING RD'::text)
                                Buffers: shared hit=11
Planning:
  Buffers: shared hit=4
Planning Time: 0.638 ms
Execution Time: 81.423 ms
```

### one street's sales (YISHUN RING RD) (selective): merge join

```
Merge Join  (cost=626.73..67366.03 rows=1677 width=14) (actual time=7.440..201.126 rows=18393 loops=1)
  Merge Cond: (t.block_id = b.block_id)
  Buffers: shared hit=14165
  ->  Merge Append  (cost=11.89..64267.08 rows=988658 width=14) (actual time=0.124..159.515 rows=986695 loops=1)
        Sort Key: t.block_id
        Buffers: shared hit=4626
        ->  Index Only Scan using resale_transaction_y1990_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1990 t_1  (cost=0.29..431.86 rows=12505 width=14) (actual time=0.004..0.965 rows=12495 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=61
        ->  Index Only Scan using resale_transaction_y1991_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1991 t_2  (cost=0.29..441.11 rows=12855 width=14) (actual time=0.003..1.063 rows=12845 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=62
        ->  Index Only Scan using resale_transaction_y1992_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1992 t_3  (cost=0.29..493.83 rows=14503 width=14) (actual time=0.003..1.201 rows=14491 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=69
        ->  Index Only Scan using resale_transaction_y1993_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1993 t_4  (cost=0.29..612.03 rows=18116 width=14) (actual time=0.003..1.494 rows=18094 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=85
        ->  Index Only Scan using resale_transaction_y1994_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1994 t_5  (cost=0.29..887.88 rows=26373 width=14) (actual time=0.006..2.159 rows=26346 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=123
        ->  Index Only Scan using resale_transaction_y1995_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1995 t_6  (cost=0.29..925.62 rows=27289 width=14) (actual time=0.003..2.215 rows=27258 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=129
        ->  Index Only Scan using resale_transaction_y1996_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1996 t_7  (cost=0.29..1172.08 rows=34919 width=14) (actual time=0.003..2.830 rows=34839 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=162
        ->  Index Only Scan using resale_transaction_y1997_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1997 t_8  (cost=0.29..1072.67 rows=31759 width=14) (actual time=0.003..2.392 rows=31691 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=148
        ->  Index Only Scan using resale_transaction_y1998_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1998 t_9  (cost=0.29..1730.71 rows=51095 width=14) (actual time=0.003..3.787 rows=51010 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=241
        ->  Index Only Scan using resale_transaction_y1999_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1999 t_10  (cost=0.41..1971.14 rows=57782 width=14) (actual time=0.003..4.359 rows=57678 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=275
        ->  Index Only Scan using resale_transaction_y2000_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2000 t_11  (cost=0.29..1187.22 rows=34862 width=14) (actual time=0.003..2.658 rows=34799 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=166
        ->  Index Only Scan using resale_transaction_y2001_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2001 t_12  (cost=0.29..1299.12 rows=38055 width=14) (actual time=0.003..2.831 rows=37992 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=182
        ->  Index Only Scan using resale_transaction_y2002_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2002 t_13  (cost=0.29..1237.76 rows=36098 width=14) (actual time=0.003..2.681 rows=36030 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=173
        ->  Index Only Scan using resale_transaction_y2003_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2003 t_14  (cost=0.29..983.33 rows=29003 width=14) (actual time=0.003..2.206 rows=28955 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=137
        ->  Index Only Scan using resale_transaction_y2004_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2004 t_15  (cost=0.29..980.97 rows=29112 width=14) (actual time=0.003..2.202 rows=29068 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=136
        ->  Index Only Scan using resale_transaction_y2005_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2005 t_16  (cost=0.29..1014.96 rows=30045 width=14) (actual time=0.003..2.267 rows=29982 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=141
        ->  Index Only Scan using resale_transaction_y2006_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2006 t_17  (cost=0.29..935.69 rows=27427 width=14) (actual time=0.004..2.091 rows=27373 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=131
        ->  Index Only Scan using resale_transaction_y2007_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2007 t_18  (cost=0.29..917.02 rows=26982 width=14) (actual time=0.003..2.065 rows=26943 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=128
        ->  Index Only Scan using resale_transaction_y2008_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2008 t_19  (cost=0.29..925.22 rows=27262 width=14) (actual time=0.003..2.047 rows=27216 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=128
        ->  Index Only Scan using resale_transaction_y2009_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2009 t_20  (cost=0.29..1029.52 rows=30482 width=14) (actual time=0.003..2.289 rows=30418 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=143
        ->  Index Only Scan using resale_transaction_y2010_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2010 t_21  (cost=0.29..1179.10 rows=34854 width=14) (actual time=0.003..2.641 rows=34781 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=163
        ->  Index Only Scan using resale_transaction_y2011_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2011 t_22  (cost=0.29..754.50 rows=22281 width=14) (actual time=0.003..1.727 rows=22234 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=105
        ->  Index Only Scan using resale_transaction_y2012_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2012 t_23  (cost=0.29..788.26 rows=23198 width=14) (actual time=0.003..1.764 rows=23138 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=109
        ->  Index Only Scan using resale_transaction_y2013_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2013 t_24  (cost=0.29..545.74 rows=16097 width=14) (actual time=0.003..1.240 rows=16051 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=76
        ->  Index Only Scan using resale_transaction_y2014_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2014 t_25  (cost=0.29..541.73 rows=16096 width=14) (actual time=0.003..1.274 rows=16053 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=75
        ->  Index Only Scan using resale_transaction_y2015_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2015 t_26  (cost=0.29..594.99 rows=17780 width=14) (actual time=0.003..1.415 rows=17739 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=82
        ->  Index Only Scan using resale_transaction_y2016_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2016 t_27  (cost=0.29..646.88 rows=19373 width=14) (actual time=0.003..1.495 rows=19332 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=89
        ->  Index Only Scan using resale_transaction_y2017_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2017 t_28  (cost=0.29..687.92 rows=20509 width=14) (actual time=0.003..1.598 rows=20471 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=95
        ->  Index Only Scan using resale_transaction_y2018_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2018 t_29  (cost=0.29..719.70 rows=21561 width=14) (actual time=0.003..1.670 rows=21523 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=99
        ->  Index Only Scan using resale_transaction_y2019_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2019 t_30  (cost=0.29..741.08 rows=22186 width=14) (actual time=0.003..1.714 rows=22149 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=102
        ->  Index Only Scan using resale_transaction_y2020_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2020 t_31  (cost=0.29..778.28 rows=23333 width=14) (actual time=0.003..1.795 rows=23260 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=107
        ->  Index Only Scan using resale_transaction_y2021_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2021 t_32  (cost=0.29..964.59 rows=29087 width=14) (actual time=0.003..2.225 rows=28992 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=132
        ->  Index Only Scan using resale_transaction_y2022_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2022 t_33  (cost=0.29..889.09 rows=26720 width=14) (actual time=0.004..2.067 rows=26649 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=121
        ->  Index Only Scan using resale_transaction_y2023_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2023 t_34  (cost=0.29..854.60 rows=25754 width=14) (actual time=0.003..1.981 rows=25694 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=117
        ->  Index Only Scan using resale_transaction_y2024_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2024 t_35  (cost=0.29..925.77 rows=27832 width=14) (actual time=0.003..2.168 rows=27782 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=126
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t_36  (cost=0.29..832.55 rows=25084 width=14) (actual time=0.004..1.926 rows=25030 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=114
        ->  Index Only Scan using resale_transaction_y2026_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2026 t_37  (cost=0.29..678.11 rows=20388 width=14) (actual time=0.003..1.597 rows=20330 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=93
        ->  Index Only Scan using resale_transaction_y2027_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2027 t_38  (cost=0.12..8.14 rows=1 width=24) (actual time=0.001..0.001 rows=0 loops=1)
              Heap Fetches: 0
              Buffers: shared hit=1
  ->  Sort  (cost=608.50..608.54 rows=17 width=8) (actual time=2.659..3.262 rows=18201 loops=1)
        Sort Key: b.block_id
        Sort Method: quicksort  Memory: 29kB
        Buffers: shared hit=9539
        ->  Merge Join  (cost=8.59..608.15 rows=17 width=8) (actual time=2.589..2.640 rows=147 loops=1)
              Merge Cond: (b.street_id = s.street_id)
              Buffers: shared hit=9539
              ->  Index Scan using block_street_id_block_no_lease_commence_year_key on block b  (cost=0.29..574.61 rows=10022 width=12) (actual time=0.003..2.210 rows=9689 loops=1)
                    Buffers: shared hit=9536
              ->  Sort  (cost=8.30..8.31 rows=1 width=4) (actual time=0.008..0.009 rows=1 loops=1)
                    Sort Key: s.street_id
                    Sort Method: quicksort  Memory: 25kB
                    Buffers: shared hit=3
                    ->  Index Scan using street_street_name_key on street s  (cost=0.28..8.29 rows=1 width=4) (actual time=0.006..0.006 rows=1 loops=1)
                          Index Cond: (street_name = 'YISHUN RING RD'::text)
                          Buffers: shared hit=3
Planning:
  Buffers: shared hit=22
Planning Time: 0.653 ms
Execution Time: 201.724 ms
```

### one street's sales (YISHUN RING RD) (selective): nested loop

```
Nested Loop  (cost=4.98..353.83 rows=1677 width=14) (actual time=0.040..8.632 rows=18393 loops=1)
  Buffers: shared hit=11179
  ->  Nested Loop  (cost=4.69..49.59 rows=17 width=8) (actual time=0.017..0.074 rows=147 loops=1)
        Buffers: shared hit=55
        ->  Index Scan using street_street_name_key on street s  (cost=0.28..8.29 rows=1 width=4) (actual time=0.006..0.006 rows=1 loops=1)
              Index Cond: (street_name = 'YISHUN RING RD'::text)
              Buffers: shared hit=3
        ->  Bitmap Heap Scan on block b  (cost=4.42..41.13 rows=17 width=12) (actual time=0.010..0.052 rows=147 loops=1)
              Recheck Cond: (s.street_id = street_id)
              Heap Blocks: exact=50
              Buffers: shared hit=52
              ->  Bitmap Index Scan on block_street_id_block_no_lease_commence_year_key  (cost=0.00..4.41 rows=17 width=0) (actual time=0.006..0.006 rows=147 loops=1)
                    Index Cond: (street_id = s.street_id)
                    Buffers: shared hit=2
  ->  Append  (cost=0.29..16.27 rows=163 width=14) (actual time=0.006..0.050 rows=125 loops=147)
        Buffers: shared hit=11124
        ->  Index Only Scan using resale_transaction_y1990_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1990 t_1  (cost=0.29..0.38 rows=4 width=14) (actual time=0.001..0.001 rows=1 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y1991_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1991 t_2  (cost=0.29..0.38 rows=4 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y1992_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1992 t_3  (cost=0.29..0.38 rows=4 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y1993_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1993 t_4  (cost=0.29..0.39 rows=4 width=14) (actual time=0.001..0.001 rows=4 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y1994_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1994 t_5  (cost=0.29..0.44 rows=6 width=14) (actual time=0.001..0.001 rows=5 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y1995_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1995 t_6  (cost=0.29..0.44 rows=6 width=14) (actual time=0.001..0.001 rows=5 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=301
        ->  Index Only Scan using resale_transaction_y1996_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1996 t_7  (cost=0.29..0.48 rows=7 width=14) (actual time=0.001..0.001 rows=6 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y1997_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1997 t_8  (cost=0.29..0.45 rows=6 width=14) (actual time=0.001..0.001 rows=6 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y1998_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1998 t_9  (cost=0.29..0.56 rows=10 width=14) (actual time=0.001..0.002 rows=9 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=300
        ->  Index Only Scan using resale_transaction_y1999_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y1999 t_10  (cost=0.41..0.70 rows=10 width=14) (actual time=0.001..0.002 rows=9 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=447
        ->  Index Only Scan using resale_transaction_y2000_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2000 t_11  (cost=0.29..0.46 rows=6 width=14) (actual time=0.001..0.001 rows=5 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y2001_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2001 t_12  (cost=0.29..0.47 rows=6 width=14) (actual time=0.001..0.001 rows=4 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2002_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2002 t_13  (cost=0.29..0.46 rows=6 width=14) (actual time=0.001..0.001 rows=4 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y2003_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2003 t_14  (cost=0.29..0.43 rows=5 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2004_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2004 t_15  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=299
        ->  Index Only Scan using resale_transaction_y2005_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2005 t_16  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2006_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2006 t_17  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y2007_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2007 t_18  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=299
        ->  Index Only Scan using resale_transaction_y2008_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2008 t_19  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2009_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2009 t_20  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2010_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2010 t_21  (cost=0.29..0.44 rows=5 width=14) (actual time=0.001..0.001 rows=4 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2011_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2011 t_22  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2012_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2012 t_23  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2013_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2013 t_24  (cost=0.29..0.37 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2014_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2014 t_25  (cost=0.29..0.37 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2015_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2015 t_26  (cost=0.29..0.37 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2016_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2016 t_27  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2017_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2017 t_28  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y2018_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2018 t_29  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2019_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2019 t_30  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=297
        ->  Index Only Scan using resale_transaction_y2020_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2020 t_31  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2021_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2021 t_32  (cost=0.29..0.41 rows=4 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y2022_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2022 t_33  (cost=0.29..0.39 rows=3 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2023_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2023 t_34  (cost=0.29..0.39 rows=3 width=14) (actual time=0.001..0.001 rows=3 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=296
        ->  Index Only Scan using resale_transaction_y2024_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2024 t_35  (cost=0.29..0.39 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Index Only Scan using resale_transaction_y2025_block_id_sale_month_flat_type__idx on resale_transaction_y2025 t_36  (cost=0.29..0.39 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=295
        ->  Index Only Scan using resale_transaction_y2026_block_id_sale_month_flat_type_id_r_idx on resale_transaction_y2026 t_37  (cost=0.29..0.38 rows=3 width=14) (actual time=0.001..0.001 rows=2 loops=147)
              Index Cond: (block_id = b.block_id)
              Heap Fetches: 0
              Buffers: shared hit=298
        ->  Seq Scan on resale_transaction_y2027 t_38  (cost=0.00..0.00 rows=1 width=24) (actual time=0.000..0.000 rows=0 loops=147)
              Filter: (block_id = b.block_id)
Planning:
  Buffers: shared hit=4
Planning Time: 0.530 ms
Execution Time: 9.210 ms
```

