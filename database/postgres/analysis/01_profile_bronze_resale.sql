-- Profiling bronze.resale_raw before designing silver.
--
-- Run:  docker exec -i rooflens-postgres psql -U rooflens -d rooflens < database/postgres/analysis/01_profile_bronze_resale.sql > docs/database-design/evidence/profile_output.txt
--
-- Goal: base the silver schema on what the data ACTUALLY does, not on what we
-- assume it does. Save the output; the interesting results go in the report.

\echo '=== A. What did we load? ==='
SELECT l.source_file, l.row_count,
       min(r.month) AS first_month, max(r.month) AS last_month,
       count(r.remaining_lease) AS rows_with_remaining_lease
FROM bronze.load_log l
JOIN bronze.resale_raw r ON r._load_id = l.load_id
GROUP BY l.load_id, l.source_file, l.row_count
ORDER BY first_month;

\echo '=== B. Missing / blank values per column ==='
-- COUNT(col) skips NULLs (Week 3). Blank strings are not NULL, so check both.
SELECT count(*)                                              AS total_rows,
       count(*) FILTER (WHERE nullif(trim(block), '') IS NULL)          AS blank_block,
       count(*) FILTER (WHERE nullif(trim(street_name), '') IS NULL)    AS blank_street,
       count(*) FILTER (WHERE nullif(trim(resale_price), '') IS NULL)   AS blank_price,
       count(*) FILTER (WHERE nullif(trim(floor_area_sqm), '') IS NULL) AS blank_area,
       count(*) FILTER (WHERE remaining_lease IS NULL)                  AS null_remaining_lease
FROM bronze.resale_raw;

\echo '=== C. Values that will fail type casting in silver ==='
SELECT count(*) FILTER (WHERE resale_price        !~ '^\d+(\.\d+)?$') AS bad_price,
       count(*) FILTER (WHERE floor_area_sqm      !~ '^\d+(\.\d+)?$') AS bad_area,
       count(*) FILTER (WHERE lease_commence_date !~ '^\d{4}$')       AS bad_lease_year,
       count(*) FILTER (WHERE month               !~ '^\d{4}-\d{2}$') AS bad_month
FROM bronze.resale_raw;

\echo '=== D. Categorical spellings (look for inconsistent case / hyphens) ==='
SELECT 'flat_type' AS col, flat_type AS value, count(*) FROM bronze.resale_raw GROUP BY flat_type
UNION ALL
SELECT 'flat_model', flat_model, count(*) FROM bronze.resale_raw GROUP BY flat_model
UNION ALL
SELECT 'storey_range', storey_range, count(*) FROM bronze.resale_raw GROUP BY storey_range
ORDER BY col, value;

\echo '=== E. Candidate functional dependencies (Week 4) ==='
-- An FD X -> Y holds in this instance iff every X value has exactly one Y value.
-- So: GROUP BY X, HAVING COUNT(DISTINCT Y) > 1 lists every violation.
-- Remember: an instance can only DISPROVE an FD, never prove it.

\echo '--- E1. (block, street_name) -> town'
SELECT count(*) AS violating_addresses FROM (
    SELECT block, street_name FROM bronze.resale_raw
    GROUP BY block, street_name HAVING count(DISTINCT town) > 1
) v;

\echo '--- E2. street_name -> town   (if this holds, town belongs on a street table)'
SELECT street_name, array_agg(DISTINCT town) AS towns
FROM bronze.resale_raw
GROUP BY street_name HAVING count(DISTINCT town) > 1
ORDER BY street_name LIMIT 20;

\echo '--- E3. (block, street_name) -> lease_commence_date'
SELECT block, street_name, array_agg(DISTINCT lease_commence_date ORDER BY lease_commence_date) AS lease_years
FROM bronze.resale_raw
GROUP BY block, street_name HAVING count(DISTINCT lease_commence_date) > 1
ORDER BY block, street_name LIMIT 20;

\echo '--- E4. flat_model -> flat_type   (expected to FAIL: a model comes in several sizes)'
SELECT count(*) AS models_with_multiple_types FROM (
    SELECT upper(flat_model) FROM bronze.resale_raw
    GROUP BY upper(flat_model) HAVING count(DISTINCT flat_type) > 1
) v;

\echo '=== F. Exact duplicate rows (same _row_hash) ==='
SELECT count(*) AS hashes_seen_more_than_once, coalesce(sum(n - 1), 0) AS extra_rows
FROM (SELECT _row_hash, count(*) AS n FROM bronze.resale_raw GROUP BY _row_hash HAVING count(*) > 1) d;

\echo '=== G. Scale of the dimensions we are about to create ==='
SELECT count(DISTINCT town)                       AS towns,
       count(DISTINCT street_name)                AS streets,
       count(DISTINCT (block, street_name))       AS blocks,
       count(DISTINCT flat_type)                  AS flat_types,
       count(DISTINCT upper(flat_model))          AS flat_models
FROM bronze.resale_raw;
