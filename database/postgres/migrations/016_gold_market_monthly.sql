-- 016: precomputed monthly market figures (the SQL counterpart of MongoDB's
-- market_snapshots buckets)
--
-- Why: the first benchmark compared Postgres computing a 10-year trend LIVE from
-- ~1M sales against MongoDB reading PRECOMPUTED yearly buckets. That mixes two
-- effects: precomputation and the data model. With this view, the trend
-- benchmark has three variants, like block_detail:
--   pg_silver (live)  vs  pg_gold (this view)  vs  mongo_buckets
-- so the effect of precomputing and the effect of the document model can be
-- measured separately.
--
--   CALL gold.refresh();   -- now refreshes this view too

BEGIN;

CREATE MATERIALIZED VIEW gold.market_monthly AS
SELECT s.town_id,
       t.flat_type_id,
       t.sale_month,
       count(*)                                                                      AS txn_count,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY t.resale_price)::numeric(12,2)   AS median_price,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY t.price_per_sqm)::numeric(10,2)  AS median_psm
FROM silver.resale_transaction t
JOIN silver.block  b ON b.block_id  = t.block_id
JOIN silver.street s ON s.street_id = b.street_id
GROUP BY s.town_id, t.flat_type_id, t.sale_month;

-- Serves "this town + flat type, from month X" as one index range scan, and
-- allows REFRESH ... CONCURRENTLY.
CREATE UNIQUE INDEX ON gold.market_monthly (town_id, flat_type_id, sale_month);

CREATE OR REPLACE PROCEDURE gold.refresh()
LANGUAGE plpgsql AS $$
BEGIN
    REFRESH MATERIALIZED VIEW gold.block_recent_stats;
    REFRESH MATERIALIZED VIEW gold.town_recent_stats;
    REFRESH MATERIALIZED VIEW gold.sale_comparable_premium;
    REFRESH MATERIALIZED VIEW gold.block_comparable_premium;   -- built from the one above
    REFRESH MATERIALIZED VIEW gold.market_monthly;
    RAISE NOTICE 'gold.refresh: done';
END;
$$;

COMMIT;
