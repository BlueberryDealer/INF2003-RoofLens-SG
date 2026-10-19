# Partitioning experiment (BlueberryPis-MacBook-Pro.local, PostgreSQL 16.4 (Debian 16.4-1.pgdg110+2))

silver.resale_transaction: 38 yearly partitions, 1990-01 to 2026-10. Compared with an unpartitioned copy (same rows, keys and indexes). Median of 30 runs; each query planned afresh. Building 8242, town 27, flat type 4, old year 2016.

| query | unpartitioned: plan + run (ms) | partitioned: plan + run (ms) | total, partitioned vs not | partitions read / in plan |
|---|---|---|---|---|
| recent_2y | 0.06 + 16.63 | 0.11 + 15.06 | 1.1x faster | 4 / 4 of 38 |
| block_recent | 0.01 + 0.01 | 0.09 + 0.01 | 4.5x slower | 4 / 4 of 38 |
| trend_10y_town | 0.11 + 4.19 | 0.46 + 8.84 | 2.2x slower | 12 / 12 of 38 |
| one_old_year | 0.02 + 2.29 | 0.04 + 1.91 | 1.2x faster | 1 / 1 of 38 |
| block_all_time | 0.03 + 0.03 | 2.09 + 0.12 | 39.4x slower | 38 / 38 of 38 |
| whole_table | 0.09 + 104.91 | 0.51 + 104.71 | 1.0x slower | 38 / 38 of 38 |

Partitions read = executed (runtime pruning can skip partitions that are in the plan). In plan < total = pruned while planning.

## Removing one year (2016, 19,373 rows), rolled back

| method | time (ms) |
|---|---|
| DELETE from the unpartitioned table | 8.3 |
| DETACH PARTITION | 3.4 |

The DELETE also leaves dead rows for VACUUM to clean up; DETACH only changes the catalogue (the detached year becomes an ordinary table that can be archived or dropped).

Total size with indexes: unpartitioned 148.0 MB, partitioned 201.3 MB.
