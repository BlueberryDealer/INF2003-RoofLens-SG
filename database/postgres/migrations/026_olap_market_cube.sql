-- 026: a market cube for drill-down analysis (OLAP, data warehousing)
--
-- The bronze -> silver -> gold layers already form a small data warehouse:
-- silver is the snowflake schema (fact: resale_transaction; dimensions: block ->
-- street -> town, flat_type, flat_model, time), gold holds precomputed answers.
-- This adds the classic warehouse structure on top: a CUBE of aggregates over
-- four dimensions, so the classic OLAP operations are each one indexed lookup:
--
--   roll-up     town -> region -> all of Singapore      (one level up a hierarchy)
--   drill-down  the reverse                             (one level down)
--   slice       fix one dimension      (e.g. only 4-room)
--   dice        fix several            (e.g. 4-room in the East, 2015-2024)
--   pivot       break the same slice down by another dimension (by town / by year)
--
-- 1. A REGION level for the location hierarchy: the 5 URA planning regions.
--    region depends only on town (town -> region), so it belongs in silver.town
--    as a foreign key, not in the sales table (that would repeat it ~1M times
--    and could contradict the town - an update anomaly).
--
-- 2. gold.market_cube, built in ONE pass with
--        GROUP BY ROLLUP (region, town), CUBE (flat_type), ROLLUP (year)
--    which Postgres expands into the cross product of grouping sets:
--        {(region, town), (region), ()} x {(flat_type), ()} x {(year), ()}  = 12 sets
--    i.e. every combination of "this region / town or all", "this flat type or
--    all", "this year or all". GROUPING() tells a rolled-up "all" apart from a
--    real NULL; the all_* columns store it. Medians (percentile_cont) are
--    computed per grouping set - an ordered-set aggregate cannot be rolled up
--    from smaller groups (the median of medians is not the median), which is why
--    the cube is computed from the facts, not from gold.market_monthly.
--
-- The API reads the cube (a few thousand rows, one index) and can also compute
-- the same slice live from the facts for comparison (?source=live).

BEGIN;

-- ------------------------------------------------------------------ region dimension
CREATE TABLE IF NOT EXISTS silver.region (
    region_id   SMALLINT PRIMARY KEY,
    region_name TEXT NOT NULL UNIQUE
);
INSERT INTO silver.region VALUES (1, 'CENTRAL'), (2, 'EAST'), (3, 'NORTH'), (4, 'NORTH-EAST'), (5, 'WEST')
ON CONFLICT DO NOTHING;

ALTER TABLE silver.town ADD COLUMN IF NOT EXISTS region_id SMALLINT REFERENCES silver.region (region_id);

-- URA Master Plan planning regions of the HDB towns in the resale data.
UPDATE silver.town t SET region_id = m.region_id
FROM (VALUES
    ('BISHAN', 1), ('BUKIT MERAH', 1), ('BUKIT TIMAH', 1), ('CENTRAL AREA', 1), ('GEYLANG', 1),
    ('KALLANG/WHAMPOA', 1), ('MARINE PARADE', 1), ('QUEENSTOWN', 1), ('TOA PAYOH', 1),
    ('BEDOK', 2), ('PASIR RIS', 2), ('TAMPINES', 2),
    ('SEMBAWANG', 3), ('WOODLANDS', 3), ('YISHUN', 3),
    ('ANG MO KIO', 4), ('HOUGANG', 4), ('PUNGGOL', 4), ('SENGKANG', 4), ('SERANGOON', 4),
    ('BUKIT BATOK', 5), ('BUKIT PANJANG', 5), ('CHOA CHU KANG', 5), ('CLEMENTI', 5),
    ('JURONG EAST', 5), ('JURONG WEST', 5), ('LIM CHU KANG', 5), ('TENGAH', 5)
) AS m(town_name, region_id)
WHERE t.town_name = m.town_name AND t.region_id IS DISTINCT FROM m.region_id;

DO $$
DECLARE missing TEXT;
BEGIN
    SELECT string_agg(town_name, ', ') INTO missing FROM silver.town WHERE region_id IS NULL;
    IF missing IS NOT NULL THEN
        -- A new town in a future file: it shows as UNASSIGNED until mapped here.
        RAISE NOTICE '026: towns without a region (shown as UNASSIGNED): %', missing;
    END IF;
END;
$$;

GRANT SELECT ON silver.region TO rooflens_app;

-- ------------------------------------------------------------------ the cube
DROP MATERIALIZED VIEW IF EXISTS gold.market_cube;
CREATE MATERIALIZED VIEW gold.market_cube AS
WITH f AS (
    SELECT coalesce(r.region_name, 'UNASSIGNED')        AS region,
           tw.town_name                                  AS town,
           ft.name                                       AS flat_type,
           extract(year FROM t.sale_month)::int          AS year,
           t.resale_price, t.price_per_sqm, t.floor_area_sqm
    FROM silver.resale_transaction t
    JOIN silver.block b       ON b.block_id = t.block_id
    JOIN silver.street s      ON s.street_id = b.street_id
    JOIN silver.town tw       ON tw.town_id = s.town_id
    LEFT JOIN silver.region r ON r.region_id = tw.region_id
    JOIN silver.flat_type ft  ON ft.flat_type_id = t.flat_type_id
    WHERE NOT t.is_possible_duplicate
)
SELECT region, town, flat_type, year,
       GROUPING(region)    = 1 AS all_regions,
       GROUPING(town)      = 1 AS all_towns,
       GROUPING(flat_type) = 1 AS all_types,
       GROUPING(year)      = 1 AS all_years,
       count(*)                                                        AS sales,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY resale_price)::numeric)  AS median_price,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY price_per_sqm)::numeric) AS median_psm,
       round(avg(floor_area_sqm), 1)                                   AS avg_area,
       min(resale_price)                                               AS min_price,
       max(resale_price)                                               AS max_price
FROM f
GROUP BY ROLLUP (region, town), CUBE (flat_type), ROLLUP (year);

-- One row per cell. NULLS NOT DISTINCT (PostgreSQL 15+): the rolled-up NULLs
-- count as equal, so the index really is unique per cell - which also allows
-- REFRESH ... CONCURRENTLY (readers are never blocked).
CREATE UNIQUE INDEX market_cube_cell ON gold.market_cube
    (all_regions, all_towns, all_types, all_years, region, town, flat_type, year) NULLS NOT DISTINCT;
GRANT SELECT ON gold.market_cube TO rooflens_app;

-- ------------------------------------------------------------------ refresh with the rest of gold
CREATE OR REPLACE PROCEDURE gold.refresh()
LANGUAGE plpgsql AS $$
BEGIN
    REFRESH MATERIALIZED VIEW gold.block_recent_stats;
    REFRESH MATERIALIZED VIEW gold.town_recent_stats;
    REFRESH MATERIALIZED VIEW gold.sale_comparable_premium;
    REFRESH MATERIALIZED VIEW gold.block_comparable_premium;   -- built from the one above
    REFRESH MATERIALIZED VIEW gold.market_monthly;
    REFRESH MATERIALIZED VIEW gold.block_sale_facts;
    REFRESH MATERIALIZED VIEW gold.market_cube;
    RAISE NOTICE 'gold.refresh: done';
END;
$$;

COMMIT;
