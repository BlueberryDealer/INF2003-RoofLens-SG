-- Check silver amenities and the nearest-amenity distances before the ranking uses them.
--   docker exec -i rooflens-postgres psql -U rooflens -d rooflens < database/postgres/analysis/06_check_amenities.sql > docs/database-design/evidence/amenity_check.txt

\echo '=== 1. Loaded vs counted for ranking ==='
SELECT a.amenity_type, count(*) AS loaded,
       (SELECT count(*) FROM silver.v_ranked_amenity r
        WHERE r.rank_type = CASE a.amenity_type WHEN 'mrt_exit' THEN 'mrt' ELSE a.amenity_type END) AS counted_for_ranking
FROM silver.amenity a GROUP BY a.amenity_type ORDER BY 1;

\echo '=== 2. Schools: did every MOE school get a location? ==='
SELECT (SELECT count(*) FROM bronze.reference_feature WHERE dataset = 'school') AS moe_schools,
       (SELECT count(*) FROM silver.school) AS schools_with_location;

\echo '=== 3. Cross-check: park area we computed vs area declared in the file ==='
-- Two independent measurements of the same thing. Large disagreement would mean
-- a broken polygon or a coordinate-system mistake.
SELECT count(*) AS parks,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY area_ha / nullif(declared_area_ha, 0))::numeric, 4) AS median_ratio,
       count(*) FILTER (WHERE abs(area_ha / nullif(declared_area_ha, 0) - 1) > 0.05) AS differ_over_5pct
FROM silver.park;

\echo '=== 4. Cross-check: hawker point vs its SVY21 address point (EPSG:3414) ==='
-- The file gives each centre twice: as a GeoJSON point (WGS84) and as SVY21
-- grid coordinates (LANDX/LANDYADDRESSPOINT). Converting SVY21 to WGS84 should
-- land within a few metres of the point.
WITH h AS (
    SELECT a.name, a.geog,
           ST_Transform(ST_SetSRID(ST_MakePoint((r.properties->>'LANDXADDRESSPOINT')::float8,
                                                (r.properties->>'LANDYADDRESSPOINT')::float8), 3414), 4326)::geography AS svy
    FROM silver.amenity a
    JOIN bronze.reference_feature r ON r.dataset = 'hawker' AND a.source_key = 'hawker:' || (r.properties->>'OBJECTID')
)
SELECT count(*) AS centres,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY ST_Distance(geog, svy))::numeric, 1) AS median_gap_m,
       round(max(ST_Distance(geog, svy))::numeric, 1) AS max_gap_m,
       count(*) FILTER (WHERE ST_Distance(geog, svy) > 100) AS over_100m
FROM h;

\echo '=== 5. Distance distributions (metres): do they look like Singapore? ==='
SELECT amenity_type, count(*) AS buildings,
       percentile_cont(0.1) WITHIN GROUP (ORDER BY distance_m) AS p10,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY distance_m) AS median,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY distance_m) AS p90,
       max(distance_m) AS max
FROM gold.block_amenity_nearest GROUP BY 1 ORDER BY 1;

\echo '=== 6. Farthest buildings from an MRT exit (sanity: should be known MRT-poor areas) ==='
SELECT v.town_name, v.block_no || ' ' || v.street_name AS address, n.distance_m
FROM gold.block_amenity_nearest n JOIN silver.v_block_location v USING (block_id)
WHERE n.amenity_type = 'mrt'
ORDER BY n.distance_m DESC LIMIT 10;
