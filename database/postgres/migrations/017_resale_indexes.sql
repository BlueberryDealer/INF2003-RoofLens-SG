-- 017: permanent secondary indexes on silver.resale_transaction, chosen by measurement
--
-- Until now the fact table had NO secondary indexes on purpose: the benchmark
-- needed an honest baseline. benchmarks/index_experiment.py then added candidate
-- indexes one step at a time (Mac, emulated PostGIS, 30 iterations, medians):
--
--   step                                        size     block_detail   trend_10y
--   0  none                                     -        65.5 ms        69.3 ms   Seq Scan
--   1  (sale_month)                             6.7 MB    8.9 ms        39.8 ms
--   2  + (block_id, sale_month)                 26.4 MB   0.22 ms       26.9 ms
--   3  (sale_month)
--      + (block_id, sale_month) INCLUDE (flat_type_id, resale_price)
--                                               42.4 MB   0.26 ms        7.9 ms   Index Only Scan, 0 heap fetches
--
-- Why each index:
--   (sale_month)  : "latest month in the data" (max(sale_month)) was ~86% of the
--                   block query's cost; with a B-tree it is one lookup at the
--                   rightmost leaf. Also used by every "last N months" filter.
--   covering      : (block_id, sale_month) finds one building's recent sales
--                   directly; INCLUDE stores flat_type_id and resale_price in the
--                   leaf pages, so medians/trends are answered from the index
--                   alone (index-only scan) without visiting the table.
--
-- Write cost (benchmarks/write_cost.py, full reload of 988,657 rows, 3 rounds, medians):
--   no indexes                          24.9 s
--   indexes maintained during load      27.1 s  (+9%)   index 52.5 MB (page splits)
--   drop -> load -> rebuild             25.5 s  (+2%)   index 42.4 MB (compact)
-- So silver.load_resale() now drops the indexes, loads, and rebuilds them once:
-- cheaper AND ~20% smaller indexes than maintaining them row by row.
--
-- Same machine, with these indexes, the live snowflake query (pg_silver) matches
-- precomputed SQL and MongoDB for lookups (0.228 / 0.208 / 0.245 ms) but not for
-- aggregation (trend 6.8 ms vs 0.54 / 0.65 ms): precomputation still pays there.
--
-- Structure: the 006 loading logic is unchanged, renamed silver.load_resale_core().
-- silver.load_resale() keeps its name and signature (callers don't change) and
-- wraps it with the drop/rebuild. The two index procedures are also used by the
-- benchmark scripts to get a clean baseline and restore the real state afterwards.

BEGIN;

CREATE OR REPLACE PROCEDURE silver.drop_resale_indexes()
LANGUAGE sql AS $$
    DROP INDEX IF EXISTS silver.idx_resale_sale_month;
    DROP INDEX IF EXISTS silver.idx_resale_block_month_cov;
$$;

CREATE OR REPLACE PROCEDURE silver.create_resale_indexes()
LANGUAGE sql AS $$
    CREATE INDEX IF NOT EXISTS idx_resale_sale_month
        ON silver.resale_transaction (sale_month);
    CREATE INDEX IF NOT EXISTS idx_resale_block_month_cov
        ON silver.resale_transaction (block_id, sale_month)
        INCLUDE (flat_type_id, resale_price);
$$;

-- Rename 006's procedure once (skipped if this migration was already applied).
DO $$
BEGIN
    IF to_regprocedure('silver.load_resale_core(text, text)') IS NULL THEN
        ALTER PROCEDURE silver.load_resale(text, text) RENAME TO load_resale_core;
    END IF;
END;
$$;

CREATE OR REPLACE PROCEDURE silver.load_resale(
    p_town        TEXT DEFAULT NULL,
    p_from_month  TEXT DEFAULT NULL
)
LANGUAGE plpgsql
AS $$
BEGIN
    CALL silver.drop_resale_indexes();
    CALL silver.load_resale_core(p_town, p_from_month);
    CALL silver.create_resale_indexes();
    -- The index-only scans need the visibility map; autovacuum will set it,
    -- but run VACUUM silver.resale_transaction after a reload (VACUUM cannot
    -- run inside a procedure) to get them immediately.
END;
$$;

-- The experiment indexes, if a benchmark left them behind.
DROP INDEX IF EXISTS silver.bench_idx_month;
DROP INDEX IF EXISTS silver.bench_idx_block_month;
DROP INDEX IF EXISTS silver.bench_idx_covering;

CALL silver.create_resale_indexes();
ANALYZE silver.resale_transaction;

COMMIT;
