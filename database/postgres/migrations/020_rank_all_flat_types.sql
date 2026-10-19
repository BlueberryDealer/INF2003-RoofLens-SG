-- 020: "All flat types" in the ranking (p_flat_type NULL)
--
-- Until now the ranking needed one flat type, because every price is the median
-- price of ONE flat type in ONE building (a block's 3-room and 5-room flats sell
-- for very different amounts). Buyers expect "All flat types", as on the HDB
-- portal, so the ranked unit becomes a (building, flat type) pair:
--   * p_flat_type NULL -> every flat type; one row per building per flat type
--     that has enough recent sales. A building can appear more than once.
--   * The price range applies to each pair's own median price.
--   * Mixing types stays fair: "value for money" (premium_pct) already compares
--     each pair with comparable flats OF THE SAME TYPE nearby, never 3-room
--     prices with 5-room prices. Location and lease scores are per building.
--   * A new output column, flat_type, says which flat type each row is.
--
-- The output columns change, and CREATE OR REPLACE cannot change a function's
-- result type, so the 019 version is dropped and recreated in one transaction.
-- flat_type is added as the LAST column, so code reading the earlier columns
-- (including SELECT r.* in the API) is unaffected.

BEGIN;

DROP FUNCTION IF EXISTS gold.rank_blocks(TEXT, NUMERIC, INTEGER, TEXT[], INTEGER,
    NUMERIC, NUMERIC, NUMERIC, NUMERIC, NUMERIC, NUMERIC, NUMERIC, INTEGER, INTEGER, NUMERIC);

CREATE FUNCTION gold.rank_blocks(
    p_flat_type        TEXT,             -- NULL = all flat types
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
    p_limit            INTEGER DEFAULT 20,
    p_budget_min       NUMERIC DEFAULT 0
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
    missing          TEXT[],
    flat_type        TEXT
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
    SELECT bs.block_id, ft.name AS flat_type, tw.town_name, b.block_no || ' ' || st.street_name AS address,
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
    WHERE (p_flat_type IS NULL OR ft.name = upper(p_flat_type))
      AND bs.txn_count    >= p_min_txns
      AND bs.median_price BETWEEN p_budget_min AND p_budget_max
      AND 99 - (extract(year FROM bs.anchor_month)::int - b.lease_commence_year) >= p_min_lease
      AND (p_towns IS NULL OR tw.town_name = ANY (SELECT upper(x) FROM unnest(p_towns) x))
    GROUP BY bs.block_id, ft.name, tw.town_name, b.block_no, st.street_name, bs.txn_count,
             bs.median_price, cp.median_premium_pct, bs.anchor_month,
             b.lease_commence_year, hc.minutes
),
scored AS (
    SELECT c.*,
      CASE WHEN premium_pct IS NULL THEN 50 WHEN count(premium_pct) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY premium_pct IS NULL ORDER BY premium_pct DESC)
                + 1 - percent_rank() OVER (PARTITION BY premium_pct IS NULL ORDER BY premium_pct ASC)) END AS s_aff,
      CASE WHEN commute_min IS NULL THEN 50 WHEN count(commute_min) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY commute_min IS NULL ORDER BY commute_min DESC)
                + 1 - percent_rank() OVER (PARTITION BY commute_min IS NULL ORDER BY commute_min ASC)) END AS s_com,
      CASE WHEN mrt_m IS NULL THEN 50 WHEN count(mrt_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY mrt_m IS NULL ORDER BY mrt_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY mrt_m IS NULL ORDER BY mrt_m ASC)) END AS s_mrt,
      CASE WHEN school_m IS NULL THEN 50 WHEN count(school_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY school_m IS NULL ORDER BY school_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY school_m IS NULL ORDER BY school_m ASC)) END AS s_sch,
      CASE WHEN hawker_m IS NULL THEN 50 WHEN count(hawker_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY hawker_m IS NULL ORDER BY hawker_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY hawker_m IS NULL ORDER BY hawker_m ASC)) END AS s_food,
      CASE WHEN park_m IS NULL THEN 50 WHEN count(park_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY park_m IS NULL ORDER BY park_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY park_m IS NULL ORDER BY park_m ASC)) END AS s_green,
      CASE WHEN remaining_lease IS NULL THEN 50 WHEN count(remaining_lease) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY remaining_lease IS NULL ORDER BY remaining_lease ASC)
                + 1 - percent_rank() OVER (PARTITION BY remaining_lease IS NULL ORDER BY remaining_lease DESC)) END AS s_lease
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
    row_number() OVER (ORDER BY t.total DESC, t.s_aff DESC, t.txn_count DESC, t.block_id, t.flat_type) AS rank,
    t.block_id, t.town_name, t.address, t.txn_count, t.median_price, t.premium_pct,
    t.remaining_lease,
    round(t.total::numeric, 1),
    jsonb_build_object('affordability', round(t.s_aff::numeric), 'commute', round(t.s_com::numeric),
                       'mrt', round(t.s_mrt::numeric), 'schools', round(t.s_sch::numeric),
                       'food', round(t.s_food::numeric), 'green', round(t.s_green::numeric),
                       'lease', round(t.s_lease::numeric)),
    x.strengths, x.weakness, x.missing, t.flat_type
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

COMMENT ON FUNCTION gold.rank_blocks IS
  'Ranks (building, flat type) pairs within a price range; p_flat_type NULL = all flat types. Scores 0-100 per factor, weighted.';

COMMIT;
