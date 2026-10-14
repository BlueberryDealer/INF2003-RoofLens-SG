-- 008: affordability = premium vs COMPARABLE sales, not vs the town median
--
-- Why: testing the top-10 ranking on real data showed the town median compares
-- unlike flats. Price per sqm falls as flats get bigger, and it varies with flat
-- age and location within a town. One top result had 8.8 sqm larger flats than
-- its town; another had 13.4 sqm SMALLER flats yet looked 20% cheaper, so size
-- alone didn't explain it. A town median controls for neither size nor age.
--
-- Comparable sales for a sale S:
--   same town, same flat type, in the same 24-month window,
--   floor area within +/-10% of S, lease start within +/-5 years of S,
--   and from a DIFFERENT building (otherwise a block with many sales is
--   mostly compared with itself and its premium is dragged towards 0).
-- S's premium = S's price per sqm vs the median price per sqm of its comparables.
-- Requires >= 5 comparables; otherwise S has no premium (not a guess).
-- A building's premium = the median of its sales' premiums.
--
--   CALL gold.refresh();   -- now also rebuilds these views

-- ---------------------------------------------------------------- per-sale premium

CREATE MATERIALIZED VIEW gold.sale_comparable_premium AS
WITH anchor AS (
    SELECT max(sale_month) AS anchor_month FROM silver.resale_transaction
),
recent AS (
    SELECT t.txn_id, t.block_id, t.flat_type_id, st.town_id,
           t.floor_area_sqm, t.price_per_sqm, b.lease_commence_year
    FROM silver.resale_transaction t
    JOIN silver.block  b  ON b.block_id  = t.block_id
    JOIN silver.street st ON st.street_id = b.street_id
    CROSS JOIN anchor a
    WHERE t.sale_month > a.anchor_month - INTERVAL '24 months'
)
-- Self-join: every recent sale (r) against every other recent sale (c) that
-- qualifies as comparable. The equality conditions (town, flat type) let the
-- planner hash-join within groups; the range conditions then filter pairs.
SELECT r.txn_id,
       r.block_id,
       r.flat_type_id,
       count(*)                                                                   AS n_comparables,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY c.price_per_sqm)::numeric(10,2) AS comparable_median_psm,
       round((r.price_per_sqm
              / percentile_cont(0.5) WITHIN GROUP (ORDER BY c.price_per_sqm)::numeric - 1) * 100, 2)
                                                                                  AS premium_pct
FROM recent r
JOIN recent c
  ON  c.town_id      = r.town_id
  AND c.flat_type_id = r.flat_type_id
  AND c.block_id    <> r.block_id
  AND c.floor_area_sqm      BETWEEN r.floor_area_sqm * 0.9 AND r.floor_area_sqm * 1.1
  AND c.lease_commence_year BETWEEN r.lease_commence_year - 5 AND r.lease_commence_year + 5
GROUP BY r.txn_id, r.block_id, r.flat_type_id, r.price_per_sqm
HAVING count(*) >= 5;

CREATE UNIQUE INDEX ON gold.sale_comparable_premium (txn_id);
CREATE INDEX ON gold.sale_comparable_premium (block_id, flat_type_id);

-- ---------------------------------------------------------------- per-building premium

CREATE MATERIALIZED VIEW gold.block_comparable_premium AS
SELECT block_id,
       flat_type_id,
       count(*)                                                               AS n_sales_scored,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY premium_pct)::numeric(6,2) AS median_premium_pct
FROM gold.sale_comparable_premium
GROUP BY block_id, flat_type_id;

CREATE UNIQUE INDEX ON gold.block_comparable_premium (block_id, flat_type_id);

-- ---------------------------------------------------------------- refresh order

-- block_comparable_premium is built FROM sale_comparable_premium, so order matters.
CREATE OR REPLACE PROCEDURE gold.refresh()
LANGUAGE plpgsql AS $$
BEGIN
    REFRESH MATERIALIZED VIEW gold.block_recent_stats;
    REFRESH MATERIALIZED VIEW gold.town_recent_stats;
    REFRESH MATERIALIZED VIEW gold.sale_comparable_premium;
    REFRESH MATERIALIZED VIEW gold.block_comparable_premium;
    RAISE NOTICE 'gold.refresh: done';
END;
$$;

-- ---------------------------------------------------------------- ranking, updated
-- Same signature and output as 007; only the affordability input changes:
-- premium_pct now comes from gold.block_comparable_premium.
-- A building with no comparable-based premium scores 50 on affordability
-- and lists "price vs comparable flats" under missing.

CREATE OR REPLACE FUNCTION gold.rank_blocks(
    p_flat_type        TEXT,
    p_budget_max       NUMERIC,
    p_min_lease        INTEGER DEFAULT 0,
    p_towns            TEXT[]  DEFAULT NULL,
    p_hub_id           INTEGER DEFAULT NULL,
    w_affordability    NUMERIC DEFAULT 1,
    w_commute          NUMERIC DEFAULT 1,
    w_mrt              NUMERIC DEFAULT 1,
    w_schools          NUMERIC DEFAULT 1,
    w_food             NUMERIC DEFAULT 1,
    w_green            NUMERIC DEFAULT 1,
    w_lease            NUMERIC DEFAULT 1,
    p_min_txns         INTEGER DEFAULT 3,
    p_limit            INTEGER DEFAULT 20
)
RETURNS TABLE (
    rank             BIGINT,
    block_id         INTEGER,
    town             TEXT,
    address          TEXT,
    txn_count        BIGINT,
    median_price     NUMERIC,
    premium_pct      NUMERIC,
    remaining_lease  INTEGER,
    total_score      NUMERIC,
    scores           JSONB,
    strengths        TEXT[],
    weakness         TEXT,
    missing          TEXT[]
)
LANGUAGE sql STABLE
AS $$
WITH
w AS (
    SELECT CASE WHEN tot = 0 THEN 1 ELSE wa END AS wa, CASE WHEN tot = 0 THEN 1 ELSE wc END AS wc,
           CASE WHEN tot = 0 THEN 1 ELSE wm END AS wm, CASE WHEN tot = 0 THEN 1 ELSE ws END AS ws,
           CASE WHEN tot = 0 THEN 1 ELSE wf END AS wf, CASE WHEN tot = 0 THEN 1 ELSE wg END AS wg,
           CASE WHEN tot = 0 THEN 1 ELSE wl END AS wl
    FROM (SELECT greatest(w_affordability, 0) AS wa, greatest(w_commute, 0) AS wc,
                 greatest(w_mrt, 0) AS wm, greatest(w_schools, 0) AS ws,
                 greatest(w_food, 0) AS wf, greatest(w_green, 0) AS wg,
                 greatest(w_lease, 0) AS wl,
                 greatest(w_affordability, 0) + greatest(w_commute, 0) + greatest(w_mrt, 0)
               + greatest(w_schools, 0) + greatest(w_food, 0) + greatest(w_green, 0)
               + greatest(w_lease, 0) AS tot) raw
),
candidates AS (
    SELECT bs.block_id, tw.town_name, b.block_no || ' ' || st.street_name AS address,
           bs.txn_count, bs.median_price,
           cp.median_premium_pct                                                       AS premium_pct,
           99 - (extract(year FROM bs.anchor_month)::int - b.lease_commence_year)      AS remaining_lease,
           hc.minutes                                                                   AS commute_min,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'mrt')                    AS mrt_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'school')                 AS school_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'hawker')                 AS hawker_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'park')                   AS park_m
    FROM gold.block_recent_stats bs
    JOIN silver.flat_type ft ON ft.flat_type_id = bs.flat_type_id
    JOIN silver.block     b  ON b.block_id  = bs.block_id
    JOIN silver.street    st ON st.street_id = b.street_id
    JOIN silver.town      tw ON tw.town_id  = st.town_id
    LEFT JOIN gold.block_comparable_premium cp
           ON cp.block_id = bs.block_id AND cp.flat_type_id = bs.flat_type_id
    LEFT JOIN silver.block_hub_commute hc ON hc.block_id = bs.block_id AND hc.hub_id = p_hub_id
    LEFT JOIN gold.block_amenity_nearest an ON an.block_id = bs.block_id
    WHERE ft.name = upper(p_flat_type)
      AND bs.txn_count    >= p_min_txns
      AND bs.median_price <= p_budget_max
      AND 99 - (extract(year FROM bs.anchor_month)::int - b.lease_commence_year) >= p_min_lease
      AND (p_towns IS NULL OR tw.town_name = ANY (SELECT upper(x) FROM unnest(p_towns) x))
    GROUP BY bs.block_id, tw.town_name, b.block_no, st.street_name, bs.txn_count,
             bs.median_price, cp.median_premium_pct, bs.anchor_month,
             b.lease_commence_year, hc.minutes
),
scored AS (
    SELECT c.*,
      CASE WHEN premium_pct IS NULL THEN 50 WHEN count(premium_pct) OVER () = 1 THEN 100
           ELSE 100 * percent_rank() OVER (PARTITION BY premium_pct IS NULL ORDER BY premium_pct DESC) END AS s_aff,
      CASE WHEN commute_min IS NULL THEN 50 WHEN count(commute_min) OVER () = 1 THEN 100
           ELSE 100 * percent_rank() OVER (PARTITION BY commute_min IS NULL ORDER BY commute_min DESC) END AS s_com,
      CASE WHEN mrt_m IS NULL THEN 50 WHEN count(mrt_m) OVER () = 1 THEN 100
           ELSE 100 * percent_rank() OVER (PARTITION BY mrt_m IS NULL ORDER BY mrt_m DESC) END AS s_mrt,
      CASE WHEN school_m IS NULL THEN 50 WHEN count(school_m) OVER () = 1 THEN 100
           ELSE 100 * percent_rank() OVER (PARTITION BY school_m IS NULL ORDER BY school_m DESC) END AS s_sch,
      CASE WHEN hawker_m IS NULL THEN 50 WHEN count(hawker_m) OVER () = 1 THEN 100
           ELSE 100 * percent_rank() OVER (PARTITION BY hawker_m IS NULL ORDER BY hawker_m DESC) END AS s_food,
      CASE WHEN park_m IS NULL THEN 50 WHEN count(park_m) OVER () = 1 THEN 100
           ELSE 100 * percent_rank() OVER (PARTITION BY park_m IS NULL ORDER BY park_m DESC) END AS s_green,
      CASE WHEN remaining_lease IS NULL THEN 50 WHEN count(remaining_lease) OVER () = 1 THEN 100
           ELSE 100 * percent_rank() OVER (PARTITION BY remaining_lease IS NULL ORDER BY remaining_lease ASC) END AS s_lease
    FROM candidates c
),
totals AS (
    SELECT s.*, w.*,
           (w.wa * s_aff + w.wc * s_com + w.wm * s_mrt + w.ws * s_sch
          + w.wf * s_food + w.wg * s_green + w.wl * s_lease)
          / (w.wa + w.wc + w.wm + w.ws + w.wf + w.wg + w.wl)                 AS total,
           (w.wa + w.wc + w.wm + w.ws + w.wf + w.wg + w.wl)                  AS wsum
    FROM scored s CROSS JOIN w
)
SELECT
    row_number() OVER (ORDER BY t.total DESC, t.s_aff DESC, t.txn_count DESC, t.block_id) AS rank,
    t.block_id, t.town_name, t.address, t.txn_count, t.median_price, t.premium_pct,
    t.remaining_lease,
    round(t.total::numeric, 1),
    jsonb_build_object('affordability', round(t.s_aff::numeric), 'commute', round(t.s_com::numeric),
                       'mrt', round(t.s_mrt::numeric), 'schools', round(t.s_sch::numeric),
                       'food', round(t.s_food::numeric), 'green', round(t.s_green::numeric),
                       'lease', round(t.s_lease::numeric)),
    x.strengths, x.weakness, x.missing
FROM totals t
CROSS JOIN LATERAL (
    SELECT (array_agg(label ORDER BY contrib DESC) FILTER (WHERE contrib > 0 AND NOT miss))[1:2] AS strengths,
           (array_agg(label ORDER BY contrib ASC)  FILTER (WHERE contrib < 0 AND NOT miss))[1]   AS weakness,
           array_agg(label ORDER BY label)         FILTER (WHERE miss AND wt > 0)               AS missing
    FROM (VALUES
        ('price vs comparable flats', t.wa, t.s_aff,   t.premium_pct     IS NULL),
        ('commute',                   t.wc, t.s_com,   t.commute_min     IS NULL),
        ('MRT access',                t.wm, t.s_mrt,   t.mrt_m           IS NULL),
        ('schools nearby',            t.ws, t.s_sch,   t.school_m        IS NULL),
        ('hawker food nearby',        t.wf, t.s_food,  t.hawker_m        IS NULL),
        ('green space',               t.wg, t.s_green, t.park_m          IS NULL),
        ('remaining lease',           t.wl, t.s_lease, t.remaining_lease IS NULL)
    ) AS f(label, wt, score, miss)
    CROSS JOIN LATERAL (SELECT wt * (score - 50) / t.wsum AS contrib) c
) x
ORDER BY rank
LIMIT p_limit;
$$;
