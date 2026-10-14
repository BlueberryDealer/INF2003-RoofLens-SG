-- 007: ranking — the scoring rules, implemented inside the database.
-- Rules and rationale: docs/database-design/ranking-rules.md
--
--   CALL gold.refresh();      -- after every silver.load_resale()
--   SELECT * FROM gold.rank_blocks('4 ROOM', 650000);
--   SELECT * FROM gold.rank_blocks('4 ROOM', 650000, p_min_lease => 60,
--                                  p_towns => ARRAY['TAMPINES','BEDOK'],
--                                  w_affordability => 3, w_lease => 1);

-- ---------------------------------------------------------------- inputs to come
-- Filled by the geocoding / amenity steps. Empty for now: the ranking treats
-- missing values as neutral, so it already works on price and lease alone.

CREATE TABLE silver.employment_hub (
    hub_id  SMALLSERIAL PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE                -- e.g. 'Raffles Place', 'one-north'
);

-- M:N between buildings and hubs, with an attribute on the relationship (Week 2).
CREATE TABLE silver.block_hub_commute (
    block_id  INTEGER  NOT NULL REFERENCES silver.block (block_id),
    hub_id    SMALLINT NOT NULL REFERENCES silver.employment_hub (hub_id),
    minutes   SMALLINT NOT NULL CHECK (minutes BETWEEN 0 AND 300),
    PRIMARY KEY (block_id, hub_id)
);

-- Distance from each building to the nearest amenity of each type (derived -> gold).
CREATE TABLE gold.block_amenity_nearest (
    block_id      INTEGER NOT NULL REFERENCES silver.block (block_id),
    amenity_type  TEXT    NOT NULL CHECK (amenity_type IN ('mrt', 'school', 'hawker', 'park')),
    distance_m    INTEGER NOT NULL CHECK (distance_m >= 0),
    PRIMARY KEY (block_id, amenity_type)
);

-- ---------------------------------------------------------------- recent market stats
-- "Recent" = the 24 months up to the LATEST month in the data, not up to today,
-- so results are reproducible: the same data always gives the same ranking.

CREATE MATERIALIZED VIEW gold.block_recent_stats AS
WITH anchor AS (SELECT max(sale_month) AS anchor_month FROM silver.resale_transaction)
SELECT t.block_id,
       t.flat_type_id,
       count(*)                                                           AS txn_count,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY t.resale_price)::numeric(12,2)  AS median_price,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY t.price_per_sqm)::numeric(10,2) AS median_psm,
       max(t.sale_month)                                                  AS last_sale_month,
       a.anchor_month
FROM silver.resale_transaction t
CROSS JOIN anchor a
WHERE t.sale_month > a.anchor_month - INTERVAL '24 months'
GROUP BY t.block_id, t.flat_type_id, a.anchor_month;

-- A unique index lets the view be refreshed CONCURRENTLY (readers never blocked).
CREATE UNIQUE INDEX ON gold.block_recent_stats (block_id, flat_type_id);

-- Town benchmark: median over all TRANSACTIONS in the town (not a median of
-- block medians, which would let a block with 1 sale count as much as one with 50).
CREATE MATERIALIZED VIEW gold.town_recent_stats AS
WITH anchor AS (SELECT max(sale_month) AS anchor_month FROM silver.resale_transaction)
SELECT s.town_id,
       t.flat_type_id,
       count(*)                                                           AS txn_count,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY t.price_per_sqm)::numeric(10,2) AS median_psm
FROM silver.resale_transaction t
JOIN silver.block  b ON b.block_id  = t.block_id
JOIN silver.street s ON s.street_id = b.street_id
CROSS JOIN anchor a
WHERE t.sale_month > a.anchor_month - INTERVAL '24 months'
GROUP BY s.town_id, t.flat_type_id;

CREATE UNIQUE INDEX ON gold.town_recent_stats (town_id, flat_type_id);

CREATE OR REPLACE PROCEDURE gold.refresh()
LANGUAGE plpgsql AS $$
BEGIN
    REFRESH MATERIALIZED VIEW gold.block_recent_stats;
    REFRESH MATERIALIZED VIEW gold.town_recent_stats;
    RAISE NOTICE 'gold.refresh: done';
END;
$$;

-- ---------------------------------------------------------------- the ranking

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
-- Rule 4: negative weights are treated as 0; if every weight is 0, weight equally.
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
-- Rule 1: candidates = buildings with enough recent sales of this flat type.
-- Rule 2: hard filters EXCLUDE (they never just lower a score).
candidates AS (
    SELECT bs.block_id, tw.town_name, b.block_no || ' ' || st.street_name AS address,
           bs.txn_count, bs.median_price,
           round((bs.median_psm / ts.median_psm - 1) * 100, 1)                         AS premium_pct,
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
    JOIN gold.town_recent_stats ts ON ts.town_id = tw.town_id AND ts.flat_type_id = bs.flat_type_id
    LEFT JOIN silver.block_hub_commute hc ON hc.block_id = bs.block_id AND hc.hub_id = p_hub_id
    LEFT JOIN gold.block_amenity_nearest an ON an.block_id = bs.block_id
    WHERE ft.name = upper(p_flat_type)
      AND bs.txn_count    >= p_min_txns
      AND bs.median_price <= p_budget_max
      AND 99 - (extract(year FROM bs.anchor_month)::int - b.lease_commence_year) >= p_min_lease
      AND (p_towns IS NULL OR tw.town_name = ANY (SELECT upper(x) FROM unnest(p_towns) x))
    GROUP BY bs.block_id, tw.town_name, b.block_no, st.street_name, bs.txn_count,
             bs.median_price, bs.median_psm, ts.median_psm, bs.anchor_month,
             b.lease_commence_year, hc.minutes
),
-- Rule 3: each factor becomes a 0-100 score by its PERCENT RANK within the
-- candidate set. Lower-is-better factors rank descending. Missing values -> 50
-- (neutral). A lone non-missing value -> 100.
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
-- Rule 4: weighted mean of the sub-scores.
totals AS (
    SELECT s.*, w.*,
           (w.wa * s_aff + w.wc * s_com + w.wm * s_mrt + w.ws * s_sch
          + w.wf * s_food + w.wg * s_green + w.wl * s_lease)
          / (w.wa + w.wc + w.wm + w.ws + w.wf + w.wg + w.wl)                 AS total,
           (w.wa + w.wc + w.wm + w.ws + w.wf + w.wg + w.wl)                  AS wsum
    FROM scored s CROSS JOIN w
)
SELECT
    -- Rule 5: deterministic tie-breaks.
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
-- Rule 6: explanation. A factor's contribution = weight x (score - 50) / sum of
-- weights: how far it pulled the total above or below neutral.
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
