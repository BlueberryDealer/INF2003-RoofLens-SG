-- Follow-up profiling: digging into what 01 found.
-- Run:  docker exec -i rooflens-postgres psql -U rooflens -d rooflens < database/postgres/analysis/02_profile_followups.sql > docs/database-design/evidence/profile_followups.txt

\echo '=== 1. The three lease-year conflicts, in detail ==='
-- Same address, two lease years. Two different buildings, or a data error?
-- If the sale dates for each lease year don't overlap, it looks like a rebuild.
SELECT block, street_name, lease_commence_date,
       min(month) AS first_sale, max(month) AS last_sale, count(*) AS sales,
       array_agg(DISTINCT flat_type) AS flat_types
FROM bronze.resale_raw
WHERE (block, street_name) IN (('114', 'JURONG EAST ST 13'), ('21', 'TEBAN GDNS RD'), ('37', 'TEBAN GDNS RD'))
GROUP BY block, street_name, lease_commence_date
ORDER BY block, street_name, lease_commence_date;

\echo '=== 2. remaining_lease formats per file ==='
SELECT l.source_file,
       count(*) FILTER (WHERE r.remaining_lease ~ '^\d+$')  AS plain_years,
       count(*) FILTER (WHERE r.remaining_lease ~ 'year')   AS years_months_text,
       min(r.remaining_lease) AS example_a, max(r.remaining_lease) AS example_b
FROM bronze.resale_raw r
JOIN bronze.load_log l ON l.load_id = r._load_id
WHERE r.remaining_lease IS NOT NULL
GROUP BY l.source_file;

\echo '=== 3. Is remaining_lease derivable from 99 - (sale year - lease year)? ==='
-- If diff is almost always 0 or -1, remaining_lease is a DERIVED attribute (Week 2)
-- and silver should compute it instead of storing it.
WITH t AS (
    SELECT substr(month, 1, 4)::int                              AS sale_year,
           lease_commence_date::int                              AS lease_year,
           substring(remaining_lease FROM '^(\d+)')::int         AS stated_years
    FROM bronze.resale_raw
    WHERE remaining_lease IS NOT NULL
)
SELECT stated_years - (99 - (sale_year - lease_year)) AS diff, count(*)
FROM t GROUP BY diff ORDER BY diff;

\echo '=== 4. When were the 5-floor storey bands used? ==='
SELECT storey_range, min(month) AS first_month, max(month) AS last_month, count(*)
FROM bronze.resale_raw
WHERE storey_range IN ('01 TO 05', '06 TO 10', '11 TO 15', '16 TO 20',
                       '21 TO 25', '26 TO 30', '31 TO 35', '36 TO 40')
GROUP BY storey_range ORDER BY storey_range;

\echo '=== 5. Where do the exact duplicates come from? ==='
WITH d AS (
    SELECT _row_hash FROM bronze.resale_raw GROUP BY _row_hash HAVING count(*) > 1
)
SELECT l.source_file, count(*) AS rows_in_duplicate_groups
FROM bronze.resale_raw r
JOIN bronze.load_log l ON l.load_id = r._load_id
WHERE r._row_hash IN (SELECT _row_hash FROM d)
GROUP BY l.source_file ORDER BY 1;
