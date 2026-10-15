-- 005: bronze -> silver load, as a stored procedure
--
--   CALL silver.load_resale();                          -- everything (~1M rows)
--   CALL silver.load_resale('TAMPINES', '2020-01');     -- dev slice: one town, from Jan 2020
--   CALL silver.load_resale(NULL, '2024-01');           -- all towns, recent only
--
-- Why a procedure inside the database, not Python?
--   * The transformation is set-based SQL: one INSERT ... SELECT moves a million
--     rows without them ever leaving the database.
--   * It runs as ONE transaction: if any constraint fails, silver is left exactly
--     as it was before the call. Never half-loaded.
--   * It is a database mechanism we can show and explain, which is what the
--     module assesses.
--
-- Idempotent: silver is rebuilt from bronze on every call.

CREATE OR REPLACE PROCEDURE silver.load_resale(
    p_town        TEXT DEFAULT NULL,   -- e.g. 'TAMPINES'; NULL = all towns
    p_from_month  TEXT DEFAULT NULL    -- 'YYYY-MM'; NULL = from the beginning
)
LANGUAGE plpgsql
AS $$
DECLARE
    n_rows BIGINT;
BEGIN
    TRUNCATE silver.resale_transaction, silver.block, silver.street,
             silver.town, silver.flat_type, silver.flat_model, silver.source_file
             RESTART IDENTITY;

    -- 1. Clean every bronze row ONCE into a typed staging table.
    IF to_regclass('pg_temp.src') IS NOT NULL THEN DROP TABLE pg_temp.src; END IF;
    CREATE TEMP TABLE src AS
    SELECT
        upper(trim(r.town))                                   AS town_name,
        upper(trim(r.street_name))                            AS street_name,
        upper(trim(r.block))                                  AS block_no,
        coalesce(c.new_value, trim(r.lease_commence_date))::smallint
                                                              AS lease_commence_year,
        -- 'MULTI-GENERATION' and 'MULTI GENERATION' are the same type
        replace(upper(trim(r.flat_type)), '-', ' ')           AS flat_type,
        -- 'Model A' / 'MODEL A' are the same model (34 spellings -> 21 models)
        upper(trim(r.flat_model))                             AS flat_model,
        to_date(r.month || '-01', 'YYYY-MM-DD')               AS sale_month,
        split_part(r.storey_range, ' TO ', 1)::smallint       AS storey_low,
        split_part(r.storey_range, ' TO ', 2)::smallint       AS storey_high,
        r.floor_area_sqm::numeric(6,1)                        AS floor_area_sqm,
        r.resale_price::numeric(12,2)                         AS resale_price,
        count(*) OVER (PARTITION BY r._row_hash) > 1          AS is_possible_duplicate,
        l.source_file,
        r._row_num                                            AS source_row_num
    FROM bronze.resale_raw r
    JOIN bronze.load_log  l ON l.load_id = r._load_id
    LEFT JOIN silver.data_correction c
           ON c.field       = 'lease_commence_date'
          AND c.block_no    = upper(trim(r.block))
          AND c.street_name = upper(trim(r.street_name))
          AND c.old_value   = trim(r.lease_commence_date)
    WHERE (p_town       IS NULL OR upper(trim(r.town)) = upper(p_town))
      AND (p_from_month IS NULL OR r.month >= p_from_month);

    -- 2. Dimensions, outermost first (each one's FK target must exist already).
    INSERT INTO silver.town (town_name)
    SELECT DISTINCT town_name FROM src ORDER BY 1;

    -- If street -> town ever stopped holding, the UNIQUE on street_name would
    -- make this INSERT fail loudly instead of silently picking a town.
    INSERT INTO silver.street (street_name, town_id)
    SELECT DISTINCT s.street_name, t.town_id
    FROM src s JOIN silver.town t USING (town_name)
    ORDER BY 1;

    INSERT INTO silver.block (street_id, block_no, lease_commence_year)
    SELECT DISTINCT st.street_id, s.block_no, s.lease_commence_year
    FROM src s JOIN silver.street st USING (street_name);

    INSERT INTO silver.flat_type  (name) SELECT DISTINCT flat_type  FROM src ORDER BY 1;
    INSERT INTO silver.flat_model (name) SELECT DISTINCT flat_model FROM src ORDER BY 1;
    INSERT INTO silver.source_file (file_name) SELECT DISTINCT source_file FROM src ORDER BY 1;

    -- 3. Fact table: replace every text value with its dimension key.
    INSERT INTO silver.resale_transaction (
        block_id, flat_type_id, flat_model_id, sale_month,
        storey_low, storey_high, floor_area_sqm, resale_price,
        is_possible_duplicate, source_file_id, source_row_num)
    SELECT b.block_id, ft.flat_type_id, fm.flat_model_id, s.sale_month,
           s.storey_low, s.storey_high, s.floor_area_sqm, s.resale_price,
           s.is_possible_duplicate, sf.source_file_id, s.source_row_num
    FROM src s
    JOIN silver.street     st ON st.street_name = s.street_name
    JOIN silver.block      b  ON b.street_id = st.street_id
                             AND b.block_no  = s.block_no
                             AND b.lease_commence_year = s.lease_commence_year
    JOIN silver.flat_type  ft ON ft.name = s.flat_type
    JOIN silver.flat_model fm ON fm.name = s.flat_model
    JOIN silver.source_file sf ON sf.file_name = s.source_file;

    GET DIAGNOSTICS n_rows = ROW_COUNT;
    DROP TABLE pg_temp.src;

    -- Refresh planner statistics so queries right after a load get good plans.
    ANALYZE silver.town, silver.street, silver.block, silver.flat_type,
            silver.flat_model, silver.source_file, silver.resale_transaction;

    RAISE NOTICE 'silver.load_resale: % transactions loaded (town=%, from=%)',
        n_rows, coalesce(p_town, 'ALL'), coalesce(p_from_month, 'start');
END;
$$;
