-- 006: stable surrogate keys for silver dimensions
--
-- Problem found while adding tables that reference silver.block (commute times,
-- amenity distances) and MongoDB block_profiles (_id = block_id):
--   005 rebuilt EVERY silver table with TRUNCATE ... RESTART IDENTITY, so each
--   reload renumbered every block_id. Anything keyed on block_id would then
--   point at the wrong building, or the TRUNCATE would fail on the foreign keys.
--
-- Fix: dimensions are insert-only. A row is added only if its NATURAL key is new
-- (INSERT ... ON CONFLICT DO NOTHING), so an existing building keeps its
-- block_id forever. Only the fact table is truncated and rebuilt.
--
-- This replaces the 005 procedure (same name and signature, so callers don't change).

CREATE OR REPLACE PROCEDURE silver.load_resale(
    p_town        TEXT DEFAULT NULL,   -- e.g. 'TAMPINES'; NULL = all towns
    p_from_month  TEXT DEFAULT NULL    -- 'YYYY-MM'; NULL = from the beginning
)
LANGUAGE plpgsql
AS $$
DECLARE
    n_rows BIGINT;
    bad    TEXT;
BEGIN
    -- Only the fact table is rebuilt. Dimension ids must survive reloads.
    TRUNCATE silver.resale_transaction RESTART IDENTITY;

    -- 1. Clean every bronze row ONCE into a typed staging table. (Unchanged from 005.)
    IF to_regclass('pg_temp.src') IS NOT NULL THEN DROP TABLE pg_temp.src; END IF;
    CREATE TEMP TABLE src AS
    SELECT
        upper(trim(r.town))                                   AS town_name,
        upper(trim(r.street_name))                            AS street_name,
        upper(trim(r.block))                                  AS block_no,
        coalesce(c.new_value, trim(r.lease_commence_date))::smallint
                                                              AS lease_commence_year,
        replace(upper(trim(r.flat_type)), '-', ' ')           AS flat_type,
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

    -- 2. Guard the FD street -> town explicitly. In 005 a violation surfaced as a
    --    unique-key error; with ON CONFLICT DO NOTHING it would be silently skipped,
    --    so we now check it ourselves and fail with a clear message.
    SELECT string_agg(street_name, ', ') INTO bad FROM (
        SELECT street_name FROM src GROUP BY street_name HAVING count(DISTINCT town_name) > 1
        UNION
        SELECT s.street_name FROM src s
        JOIN silver.street st USING (street_name)
        JOIN silver.town   t  ON t.town_id = st.town_id
        WHERE t.town_name <> s.town_name
    ) v;
    IF bad IS NOT NULL THEN
        RAISE EXCEPTION 'FD street -> town violated for: %', bad;
    END IF;

    -- 3. Dimensions: insert only rows whose natural key is new.
    INSERT INTO silver.town (town_name)
    SELECT DISTINCT town_name FROM src ORDER BY 1
    ON CONFLICT (town_name) DO NOTHING;

    INSERT INTO silver.street (street_name, town_id)
    SELECT DISTINCT s.street_name, t.town_id
    FROM src s JOIN silver.town t USING (town_name)
    ORDER BY 1
    ON CONFLICT (street_name) DO NOTHING;

    INSERT INTO silver.block (street_id, block_no, lease_commence_year)
    SELECT DISTINCT st.street_id, s.block_no, s.lease_commence_year
    FROM src s JOIN silver.street st USING (street_name)
    ON CONFLICT (street_id, block_no, lease_commence_year) DO NOTHING;

    INSERT INTO silver.flat_type (name) SELECT DISTINCT flat_type FROM src ORDER BY 1
    ON CONFLICT (name) DO NOTHING;
    INSERT INTO silver.flat_model (name) SELECT DISTINCT flat_model FROM src ORDER BY 1
    ON CONFLICT (name) DO NOTHING;
    INSERT INTO silver.source_file (file_name) SELECT DISTINCT source_file FROM src ORDER BY 1
    ON CONFLICT (file_name) DO NOTHING;

    -- 4. Fact table. (Unchanged from 005.)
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

    ANALYZE silver.town, silver.street, silver.block, silver.flat_type,
            silver.flat_model, silver.source_file, silver.resale_transaction;

    RAISE NOTICE 'silver.load_resale: % transactions loaded (town=%, from=%)',
        n_rows, coalesce(p_town, 'ALL'), coalesce(p_from_month, 'start');
END;
$$;
