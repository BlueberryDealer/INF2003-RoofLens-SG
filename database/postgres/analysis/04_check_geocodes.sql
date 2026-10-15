-- Check the geocoding results BEFORE anything depends on them.
-- Run after: load_bronze_geocodes.py + CALL silver.load_address_locations();
--   docker exec -i rooflens-postgres psql -U rooflens -d rooflens < database/postgres/analysis/04_check_geocodes.sql > docs/database-design/evidence/geocode_check.txt

\echo '=== 1. Status counts ==='
SELECT geocode_status, count(*) FROM silver.address_location GROUP BY 1 ORDER BY 2 DESC;

\echo '=== 2. Hypothesis: not_found addresses are old, demolished blocks ==='
-- If true, their LAST sale should be long ago. If many sold recently, the
-- hypothesis is wrong and the lookup itself is failing for live addresses.
WITH sales AS (
    SELECT b.street_id, b.block_no, max(t.sale_month) AS last_sale, count(*) AS n_sales
    FROM silver.resale_transaction t JOIN silver.block b USING (block_id)
    GROUP BY b.street_id, b.block_no
)
SELECT CASE WHEN extract(year FROM s.last_sale) < 2000 THEN 'a) last sale before 2000'
            WHEN extract(year FROM s.last_sale) < 2015 THEN 'b) last sale 2000-2014'
            WHEN extract(year FROM s.last_sale) < 2024 THEN 'c) last sale 2015-2023'
            ELSE 'd) sold in 2024 or later' END AS last_sale_period,
       count(*) AS not_found_addresses,
       sum(s.n_sales) AS sales_affected
FROM silver.address_location a JOIN sales s USING (street_id, block_no)
WHERE a.geocode_status = 'not_found'
GROUP BY 1 ORDER BY 1;

\echo '--- not_found addresses that still sold recently (2024+): inspect these'
SELECT s.street_name, a.block_no, max(t.sale_month) AS last_sale
FROM silver.address_location a
JOIN silver.street s USING (street_id)
JOIN silver.block b ON b.street_id = a.street_id AND b.block_no = a.block_no
JOIN silver.resale_transaction t ON t.block_id = b.block_id
WHERE a.geocode_status = 'not_found'
GROUP BY s.street_name, a.block_no
HAVING max(t.sale_month) >= DATE '2024-01-01'
ORDER BY 1, 2 LIMIT 30;

\echo '=== 3. road_mismatch: HDB street name vs what OneMap matched ==='
SELECT s.street_name AS hdb_street, a.block_no, a.matched_road AS onemap_road
FROM silver.address_location a JOIN silver.street s USING (street_id)
WHERE a.geocode_status = 'road_mismatch'
ORDER BY 1, 2;

\echo '=== 4. Spatial sanity: blocks far from their NEAREST neighbour on the same street ==='
-- A wrongly placed point is far from EVERY other block on its street. A block at
-- the end of a long road (Bedok North Rd, Jln Bukit Merah) still has a neighbour
-- close by, so it is not flagged. (Version 1 measured distance to the street's
-- centre, which flagged long roads instead of wrong points.)
-- ORDER BY ... <-> ... LIMIT 1 is a nearest-neighbour search answered by the GiST index.
SELECT s.street_name, a.block_no, round(nn.d) AS metres_to_nearest_same_street_block
FROM silver.address_location a
JOIN silver.street s USING (street_id)
CROSS JOIN LATERAL (
    SELECT ST_Distance(a.location, o.location) AS d
    FROM silver.address_location o
    WHERE o.street_id = a.street_id AND o.block_no <> a.block_no AND o.location IS NOT NULL
    ORDER BY o.location <-> a.location
    LIMIT 1
) nn
WHERE a.location IS NOT NULL AND nn.d > 1000
ORDER BY nn.d DESC;

\echo '=== 5. What matters for the app: recent sales with a location ==='
SELECT count(*) AS recent_sales,
       count(*) FILTER (WHERE v.location IS NOT NULL) AS with_location,
       round(100.0 * count(*) FILTER (WHERE v.location IS NOT NULL) / count(*), 2) AS coverage_pct
FROM silver.resale_transaction t
JOIN silver.v_block_location v USING (block_id)
WHERE t.sale_month > (SELECT max(sale_month) FROM silver.resale_transaction) - INTERVAL '24 months';

\echo '=== 6. Postal check: HDB postal codes end in the block number ==='
-- Independent of the spatial check: a wrong match on the SAME street a few
-- hundred metres away passes check 4 but usually fails this one.
-- Known legitimate exceptions: Pinnacle@Duxton lettered blocks (085101, 085201, ...),
-- Queen's Rd old numbering. Anything else listed here deserves a look.
WITH chk AS (
    SELECT a.*, s.street_name,
           right(a.postal_code, 3) = lpad(right(regexp_replace(a.block_no, '[^0-9]', '', 'g'), 3), 3, '0') AS ok_postal
    FROM silver.address_location a JOIN silver.street s USING (street_id)
    WHERE a.postal_code IS NOT NULL AND a.geocode_status IN ('ok', 'rejected')
)
SELECT count(*) FILTER (WHERE ok_postal) AS postal_matches_block,
       count(*) FILTER (WHERE NOT ok_postal) AS postal_differs,
       round(100.0 * count(*) FILTER (WHERE ok_postal) / count(*), 2) AS match_pct
FROM chk;

SELECT street_name, block_no, postal_code, geocode_status
FROM (
    SELECT a.*, s.street_name,
           right(a.postal_code, 3) = lpad(right(regexp_replace(a.block_no, '[^0-9]', '', 'g'), 3), 3, '0') AS ok_postal
    FROM silver.address_location a JOIN silver.street s USING (street_id)
    WHERE a.postal_code IS NOT NULL AND a.geocode_status IN ('ok', 'rejected')
) x
WHERE NOT ok_postal
ORDER BY geocode_status DESC, street_name, block_no;
