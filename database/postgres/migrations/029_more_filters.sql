-- 029: "More filters" for the search, like HDB's Find a Flat page
--
--   floor range      HDB's bands: 1-5, 6-10, 11-15, 16-20, 21-25, 26-30, above 30
--   floor area       median floor area of the building's recent sales of that type
--   near a school    within 1 km (or 2 km) of a chosen primary school: the distances
--                    used for Primary 1 registration priority
--   for sale now     only flats with a listing on the market
--
--   SELECT * FROM gold.rank_blocks('4 ROOM', 650000, p_floor_bands => '{3,4}',
--                                  p_school_id => 1234, p_school_m => 1000);
--
-- Floor bands and floor area come from a new gold view, one row per
-- (building, flat type), so the ranking never scans the sales partitions. Its
-- floor_bands column is an ARRAY (e.g. {1,2,3}), and the filter is the array
-- overlap operator &&: "does this building sell any of the floors I ticked".
-- A recorded storey range such as "04 TO 06" covers bands 1 and 2, so both count.
--
-- rank_blocks() keeps every earlier parameter in the same position (callers that
-- pass them by position still work) and gains the new ones at the end, plus four
-- output columns at the end (SELECT r.* in the API keeps working).

BEGIN;

-- ---------------------------------------------------------------- gold: floors and area per (building, flat type)

CREATE MATERIALIZED VIEW gold.block_type_floor_facts AS
WITH anchor AS (SELECT max(sale_month) AS anchor_month FROM silver.resale_transaction),
recent AS (
    SELECT t.block_id, t.flat_type_id, t.storey_low, t.storey_high, t.floor_area_sqm
    FROM silver.resale_transaction t CROSS JOIN anchor a
    WHERE t.sale_month > a.anchor_month - INTERVAL '24 months'      -- same window as block_recent_stats
),
bands AS (    -- every band a recorded storey range touches ("04 TO 06" -> bands 1 and 2)
    SELECT r.block_id, r.flat_type_id, array_agg(DISTINCT band ORDER BY band)::smallint[] AS floor_bands
    FROM recent r
    CROSS JOIN LATERAL generate_series(least(7, (r.storey_low - 1) / 5 + 1),
                                       least(7, (r.storey_high - 1) / 5 + 1)) AS band
    GROUP BY r.block_id, r.flat_type_id
),
area AS (     -- one value per sale (not per band), so the median is not skewed
    SELECT block_id, flat_type_id,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY floor_area_sqm)::numeric(6,1) AS median_area
    FROM recent GROUP BY block_id, flat_type_id
)
SELECT a.block_id, a.flat_type_id, b.floor_bands, a.median_area
FROM area a JOIN bands b USING (block_id, flat_type_id);

CREATE UNIQUE INDEX ON gold.block_type_floor_facts (block_id, flat_type_id);   -- for REFRESH ... CONCURRENTLY
GRANT SELECT ON gold.block_type_floor_facts TO rooflens_app;

-- gold.refresh() now also refreshes it (same order as 027, new view last).
CREATE OR REPLACE PROCEDURE gold.refresh(p_concurrently BOOLEAN DEFAULT false)
LANGUAGE plpgsql AS $$
DECLARE
    v    TEXT;
    mode TEXT := CASE WHEN p_concurrently THEN 'CONCURRENTLY ' ELSE '' END;
BEGIN
    FOREACH v IN ARRAY ARRAY['gold.block_recent_stats', 'gold.town_recent_stats', 'gold.sale_comparable_premium',
                             'gold.block_comparable_premium',          -- built from the one above
                             'gold.market_monthly', 'gold.block_sale_facts', 'gold.market_cube',
                             'gold.block_type_floor_facts'] LOOP
        EXECUTE 'REFRESH MATERIALIZED VIEW ' || mode || v;
    END LOOP;
    RAISE NOTICE 'gold.refresh: done (%)', CASE WHEN p_concurrently THEN 'concurrently' ELSE 'blocking' END;
END;
$$;
REVOKE EXECUTE ON PROCEDURE gold.refresh(BOOLEAN) FROM PUBLIC;

-- Primary schools for the "near a school" picker: name and id only.
CREATE VIEW silver.v_primary_school AS
SELECT a.amenity_id AS school_id, a.name
FROM silver.amenity a JOIN silver.school s USING (amenity_id)
WHERE s.is_primary;
GRANT SELECT ON silver.v_primary_school TO rooflens_app;

-- ---------------------------------------------------------------- ranking with the new filters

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
    p_budget_min       NUMERIC DEFAULT 0,
    -- "More filters" (migration 029), all off by default
    p_floor_bands      SMALLINT[] DEFAULT NULL,   -- 1 = floors 1-5, 2 = 6-10, ... 7 = above 30
    p_area_min         NUMERIC DEFAULT NULL,      -- median floor area (sqm) of recent sales
    p_area_max         NUMERIC DEFAULT NULL,
    p_school_id        INTEGER DEFAULT NULL,      -- silver.amenity id of a primary school
    p_school_m         INTEGER DEFAULT 1000,      -- ... within this many metres (1 km / 2 km)
    p_for_sale         BOOLEAN DEFAULT false      -- only flats listed for sale now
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
    flat_type        TEXT,
    commute_min      SMALLINT,         -- estimated minutes to p_hub_id; NULL without a hub
    median_area      NUMERIC,          -- median floor area (sqm) of the recent sales
    floor_bands      SMALLINT[],       -- floor bands sold in the last 24 months
    chosen_school_m  INTEGER,          -- metres to p_school_id; NULL without one
    for_sale         BIGINT            -- listings of this flat type on the market now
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
           ff.median_area, ff.floor_bands,
           round(sd.d)::int                                                             AS chosen_school_m,
           coalesce(ls.n, 0)                                                            AS for_sale,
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
    LEFT JOIN gold.block_type_floor_facts ff ON ff.block_id = bs.block_id AND ff.flat_type_id = bs.flat_type_id
    -- distance to the chosen school, only computed when one is chosen
    LEFT JOIN LATERAL (SELECT ST_Distance(al.location, sa.geog) AS d
                       FROM silver.address_location al, silver.amenity sa
                       WHERE p_school_id IS NOT NULL AND sa.amenity_id = p_school_id
                         AND al.street_id = b.street_id AND al.block_no = b.block_no) sd ON true
    -- flats on the market now (open or under offer), only counted when asked for
    LEFT JOIN LATERAL (SELECT count(*) AS n FROM app.listing l
                       WHERE p_for_sale AND l.block_id = bs.block_id AND l.flat_type_id = bs.flat_type_id
                         AND l.status IN ('open', 'under_offer')) ls ON true
    LEFT JOIN gold.block_amenity_nearest an ON an.block_id = bs.block_id
    WHERE (p_flat_type IS NULL OR ft.name = upper(p_flat_type))
      AND bs.txn_count    >= p_min_txns
      AND bs.median_price BETWEEN p_budget_min AND p_budget_max
      AND 99 - (extract(year FROM bs.anchor_month)::int - b.lease_commence_year) >= p_min_lease
      AND (p_towns IS NULL OR tw.town_name = ANY (SELECT upper(x) FROM unnest(p_towns) x))
      AND (p_floor_bands IS NULL OR ff.floor_bands && p_floor_bands)      -- arrays overlap
      AND (p_area_min IS NULL OR ff.median_area >= p_area_min)
      AND (p_area_max IS NULL OR ff.median_area <= p_area_max)
      AND (p_school_id IS NULL OR sd.d <= p_school_m)
      AND (NOT p_for_sale OR ls.n > 0)
    GROUP BY bs.block_id, ft.name, tw.town_name, b.block_no, st.street_name, bs.txn_count,
             bs.median_price, cp.median_premium_pct, bs.anchor_month,
             b.lease_commence_year, hc.minutes, ff.median_area, ff.floor_bands, sd.d, ls.n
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
    x.strengths, x.weakness, x.missing, t.flat_type, t.commute_min,
    t.median_area, t.floor_bands, t.chosen_school_m, t.for_sale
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
  'Ranks (building, flat type) pairs within a price range; p_flat_type NULL = all flat types. Scores 0-100 per factor, weighted. '
  'With p_hub_id, commute uses the estimated minutes in silver.block_hub_commute (migration 028). '
  'Migration 029 adds filters: floor bands, floor area, distance to a primary school, flats for sale.';

COMMIT;
