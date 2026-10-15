-- Profile the reference datasets in bronze before designing silver amenities.
--   docker exec -i rooflens-postgres psql -U rooflens -d rooflens < database/postgres/analysis/05_profile_reference.sql > docs/database-design/evidence/profile_reference.txt

\echo '=== 1. What was loaded ==='
SELECT r.dataset, l.source_file, count(*) AS features,
       string_agg(DISTINCT coalesce(r.geometry->>'type', '(no geometry)'), ', ') AS geometry_types
FROM bronze.reference_feature r JOIN bronze.load_log l ON l.load_id = r._load_id
GROUP BY r.dataset, l.source_file ORDER BY 1;

\echo '=== 2. Property keys per dataset (and how many features have each) ==='
SELECT r.dataset, k.key, count(*) AS features_with_key
FROM bronze.reference_feature r CROSS JOIN LATERAL jsonb_object_keys(r.properties) AS k(key)
GROUP BY r.dataset, k.key ORDER BY 1, 2;

\echo '=== 3. Are fields hidden inside an HTML "Description" table? ==='
-- Some government GeoJSON (converted from KML) puts every field in one HTML
-- string like <th>NAME</th><td>...</td>. If so, the <th> names listed here are
-- the real fields, and silver must parse them out.
SELECT r.dataset, m[1] AS html_field, count(*) AS features
FROM bronze.reference_feature r
CROSS JOIN LATERAL regexp_matches(coalesce(r.properties->>'Description', r.properties->>'description', ''),
                                  '<th>([^<]+)</th>', 'g') AS m
GROUP BY r.dataset, m[1] ORDER BY 1, 2;

\echo '=== 4. Coordinates: dimensions and range (Singapore is ~103.6-104.1 E, ~1.15-1.48 N) ==='
WITH pts AS (
    SELECT r.dataset, (ST_DumpPoints(ST_GeomFromGeoJSON(r.geometry::text))).geom AS p
    FROM bronze.reference_feature r WHERE r.geometry IS NOT NULL
)
SELECT dataset, max(ST_NDims(p)) AS dims,
       round(min(ST_X(p))::numeric, 3) AS min_x, round(max(ST_X(p))::numeric, 3) AS max_x,
       round(min(ST_Y(p))::numeric, 3) AS min_y, round(max(ST_Y(p))::numeric, 3) AS max_y
FROM pts GROUP BY dataset ORDER BY 1;

\echo '=== 5. Two sample records per dataset (properties, truncated) ==='
SELECT dataset, _row_num, left(properties::text, 600) AS properties
FROM (SELECT r.*, row_number() OVER (PARTITION BY dataset ORDER BY _row_num) AS n
      FROM bronze.reference_feature r) x
WHERE n <= 2 ORDER BY dataset, _row_num;

\echo '=== 6. Hawker centres: STATUS x DESCRIPTION (which ones are open?) ==='
SELECT properties->>'STATUS' AS status, properties->>'DESCRIPTION' AS description, count(*)
FROM bronze.reference_feature WHERE dataset = 'hawker'
GROUP BY 1, 2 ORDER BY 1, 3 DESC;

\echo '=== 7. MRT exits: stations, and names that are not "... MRT STATION" ==='
SELECT count(*) AS exits, count(DISTINCT properties->>'STATION_NA') AS stations
FROM bronze.reference_feature WHERE dataset = 'mrt_exit';
SELECT properties->>'STATION_NA' AS station_name, count(*) AS exits
FROM bronze.reference_feature
WHERE dataset = 'mrt_exit' AND properties->>'STATION_NA' NOT LIKE '% MRT STATION'
GROUP BY 1 ORDER BY 1 LIMIT 40;

\echo '=== 8. Parks: nature reserves, size distribution, name suffixes ==='
SELECT (properties->>'N_RESERVE') AS n_reserve,
       CASE WHEN (properties->>'SHAPE_1.AREA')::numeric <   5000 THEN 'a) < 0.5 ha'
            WHEN (properties->>'SHAPE_1.AREA')::numeric <  10000 THEN 'b) 0.5-1 ha'
            WHEN (properties->>'SHAPE_1.AREA')::numeric <  50000 THEN 'c) 1-5 ha'
            WHEN (properties->>'SHAPE_1.AREA')::numeric < 200000 THEN 'd) 5-20 ha'
            ELSE 'e) > 20 ha' END AS size_band,
       count(*)
FROM bronze.reference_feature WHERE dataset = 'park'
GROUP BY 1, 2 ORDER BY 1, 2;
SELECT regexp_replace(properties->>'NAME', '^.* ', '') AS name_suffix, count(*),
       round(avg((properties->>'SHAPE_1.AREA')::numeric) / 10000, 2) AS avg_ha
FROM bronze.reference_feature WHERE dataset = 'park'
GROUP BY 1 ORDER BY 2 DESC LIMIT 15;

\echo '=== 9. Schools: levels, and postal codes usable for geocoding ==='
SELECT properties->>'mainlevel_code' AS level, count(*)
FROM bronze.reference_feature WHERE dataset = 'school' GROUP BY 1 ORDER BY 2 DESC;
SELECT count(*) FILTER (WHERE trim(properties->>'postal_code') ~ '^[0-9]{6}$') AS valid_postal,
       count(*) FILTER (WHERE trim(properties->>'postal_code') ~ '^[0-9]{5}$')  AS lost_leading_zero,
       count(*) FILTER (WHERE trim(properties->>'postal_code') !~ '^[0-9]{5,6}$') AS other_invalid
FROM bronze.reference_feature WHERE dataset = 'school';
