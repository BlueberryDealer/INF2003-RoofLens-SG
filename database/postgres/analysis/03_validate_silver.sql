-- Validate the bronze -> silver decomposition.
-- Run AFTER  CALL silver.load_resale();  (the full load, no slice)
--   docker exec -i rooflens-postgres psql -U rooflens -d rooflens < database/postgres/analysis/03_validate_silver.sql > docs/database-design/evidence/validate_silver.txt
--
-- Week 4: a decomposition is LOSSLESS if joining the pieces back together gives
-- exactly the original relation: no rows lost, no spurious rows added.
-- We test that literally, two ways.

\echo '=== 1. Row counts: bronze vs silver vs reconstructed join ==='
-- Lost rows would make the join smaller; spurious tuples would make it bigger.
SELECT (SELECT count(*) FROM bronze.resale_raw)         AS bronze_rows,
       (SELECT count(*) FROM silver.resale_transaction) AS silver_fact_rows,
       (SELECT count(*) FROM silver.v_resale_detail)    AS reconstructed_rows;

\echo '=== 2. Field-by-field: does every reconstructed row equal its bronze source? ==='
-- Joins each reconstructed row back to the exact bronze line it came from
-- (lineage) and compares the CLEANED bronze value with the silver value.
-- Every count should be 0, except lease_year, which should equal the number of
-- rows our two data corrections touched (section 3).
SELECT
    count(*)                                                                    AS compared_rows,
    count(*) FILTER (WHERE d.town_name   <> upper(trim(r.town)))                AS town_mismatch,
    count(*) FILTER (WHERE d.street_name <> upper(trim(r.street_name)))         AS street_mismatch,
    count(*) FILTER (WHERE d.block_no    <> upper(trim(r.block)))               AS block_mismatch,
    count(*) FILTER (WHERE d.lease_commence_year <> trim(r.lease_commence_date)::int) AS lease_year_mismatch,
    count(*) FILTER (WHERE d.flat_type   <> replace(upper(trim(r.flat_type)), '-', ' ')) AS type_mismatch,
    count(*) FILTER (WHERE d.flat_model  <> upper(trim(r.flat_model)))          AS model_mismatch,
    count(*) FILTER (WHERE to_char(d.sale_month, 'YYYY-MM') <> r.month)         AS month_mismatch,
    count(*) FILTER (WHERE d.storey_low || ' TO ' || d.storey_high
                           <> regexp_replace(r.storey_range, '(^|TO )0', '\1', 'g')) AS storey_mismatch,
    count(*) FILTER (WHERE d.floor_area_sqm <> r.floor_area_sqm::numeric)       AS area_mismatch,
    count(*) FILTER (WHERE d.resale_price   <> r.resale_price::numeric)         AS price_mismatch
FROM silver.v_resale_detail d
JOIN bronze.load_log  l ON l.source_file = d.source_file
JOIN bronze.resale_raw r ON r._load_id = l.load_id AND r._row_num = d.source_row_num;

\echo '=== 3. Data corrections: how many rows each one changed ==='
SELECT c.block_no, c.street_name, c.old_value, c.new_value, count(r.*) AS rows_corrected
FROM silver.data_correction c
LEFT JOIN bronze.resale_raw r
       ON upper(trim(r.block)) = c.block_no
      AND upper(trim(r.street_name)) = c.street_name
      AND trim(r.lease_commence_date) = c.old_value
GROUP BY c.correction_id, c.block_no, c.street_name, c.old_value, c.new_value
ORDER BY c.correction_id;

\echo '=== 4. Dimension sizes (compare with profile section G) ==='
SELECT (SELECT count(*) FROM silver.town)       AS towns,
       (SELECT count(*) FROM silver.street)     AS streets,
       (SELECT count(*) FROM silver.block)      AS blocks,
       (SELECT count(*) FROM silver.flat_type)  AS flat_types,
       (SELECT count(*) FROM silver.flat_model) AS flat_models;

\echo '=== 5. Buildings sharing an address (expect exactly one: 21 TEBAN GDNS RD) ==='
SELECT s.street_name, b.block_no, array_agg(b.lease_commence_year ORDER BY b.lease_commence_year) AS lease_years
FROM silver.block b JOIN silver.street s USING (street_id)
GROUP BY s.street_name, b.block_no
HAVING count(*) > 1;

\echo '=== 6. Storage: what normalisation saved ==='
SELECT 'bronze.resale_raw' AS relation, pg_size_pretty(pg_total_relation_size('bronze.resale_raw')) AS size
UNION ALL
SELECT 'silver (all tables)', pg_size_pretty(
         pg_total_relation_size('silver.resale_transaction') + pg_total_relation_size('silver.block')
       + pg_total_relation_size('silver.street') + pg_total_relation_size('silver.town')
       + pg_total_relation_size('silver.flat_type') + pg_total_relation_size('silver.flat_model')
       + pg_total_relation_size('silver.source_file'));
