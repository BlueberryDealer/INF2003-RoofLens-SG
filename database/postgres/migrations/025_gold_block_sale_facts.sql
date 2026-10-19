-- 025: all-time facts per building, precomputed (fixes a regression from 024)
--
-- benchmarks/partition_experiment.py on the full data (Mac, median of 30):
--
--   "highest floor ever sold in this building"   unpartitioned 0.06 ms   partitioned 2.21 ms  (39x slower)
--
-- The query has no date filter, so after 024 it probes all 38 yearly indexes,
-- and most of the cost is planning 38 scans. The search runs it once per
-- result (30 per search, ~60 ms added) for the building illustration, and the
-- building page runs it too.
--
-- Fix: compute these per-building facts once, in the gold layer, like the
-- other precomputed answers (block_recent_stats etc.). They only change when
-- new sales are loaded, and gold.refresh() runs then. One indexed row per
-- building instead of 38 index probes. The same pattern as the rest of gold:
-- move work from every read to the (rare) load.

BEGIN;

CREATE MATERIALIZED VIEW IF NOT EXISTS gold.block_sale_facts AS
SELECT block_id,
       count(*)          AS sales_all_time,
       min(sale_month)   AS first_sale,
       max(sale_month)   AS last_sale,
       min(storey_low)   AS min_storey,
       max(storey_high)  AS max_storey
FROM silver.resale_transaction
WHERE NOT is_possible_duplicate
GROUP BY block_id;

CREATE UNIQUE INDEX IF NOT EXISTS block_sale_facts_block_id ON gold.block_sale_facts (block_id);
GRANT SELECT ON gold.block_sale_facts TO rooflens_app;

CREATE OR REPLACE PROCEDURE gold.refresh()
LANGUAGE plpgsql AS $$
BEGIN
    REFRESH MATERIALIZED VIEW gold.block_recent_stats;
    REFRESH MATERIALIZED VIEW gold.town_recent_stats;
    REFRESH MATERIALIZED VIEW gold.sale_comparable_premium;
    REFRESH MATERIALIZED VIEW gold.block_comparable_premium;   -- built from the one above
    REFRESH MATERIALIZED VIEW gold.market_monthly;
    REFRESH MATERIALIZED VIEW gold.block_sale_facts;
    RAISE NOTICE 'gold.refresh: done';
END;
$$;

COMMIT;
