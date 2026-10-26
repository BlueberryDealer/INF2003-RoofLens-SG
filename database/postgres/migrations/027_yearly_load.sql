-- 027: Yearly bulk load as an admin task, with bad rows quarantined, not fatal.
--
-- HDB publishes resale transactions continuously; we add them a year at a time
-- (scripts/admin/load_year.py). Until now every load ran silver.load_resale(),
-- which TRUNCATEs and re-inserts ALL ~1M sales to add ~27,000, and holds an
-- ACCESS EXCLUSIVE lock on the sales table for the whole run (every reader waits).
-- One malformed value ('abc' as a price) also aborted the entire load.
--
-- silver.load_resale_year(year) instead touches only that year's partition:
--
--   1. validate   each bronze row of the year (from one file, if given; bronze keeps
--                 every file ever delivered, including a rejected one) is checked with patterns BEFORE any
--                 cast (so 'abc' cannot raise an error); a row that fails gets a
--                 reason and goes to silver.resale_reject (quarantine) with its raw
--                 values. More than p_max_reject_pct % bad rows (default 1 %)
--                 aborts the load: that many usually means a changed file format.
--   2. dimensions new towns / streets / buildings / types / models, as before
--                 (the functional dependency street -> town is enforced per row:
--                 a row contradicting it is quarantined, not loaded).
--   3. stage      the good rows go into a standalone table nobody can see yet,
--                 txn_id from the main table's sequence; then the main table's
--                 indexes are built on it, and a CHECK constraint matching the
--                 partition range lets ATTACH skip its validation scan.
--   4. swap       DETACH the old partition of that year (if any), ATTACH the new
--                 one. Only this step locks the main table, for milliseconds;
--                 lock_timeout = 5 s means it gives up (and rolls back) rather
--                 than queue behind a long query and block everyone behind it.
--
-- All four steps are ONE transaction: if anything fails, nothing has changed -
-- no rejects recorded, no dimensions added, the old year still in place.
-- Readers see the old year until the commit, then the new one; never a mix.
--
-- Also: gold.refresh(p_concurrently => true) refreshes the materialised views
-- with REFRESH ... CONCURRENTLY, which never blocks readers (it builds the new
-- contents beside the old and applies the difference), at the cost of being
-- slower. All of gold's views have the unique index that requires.

BEGIN;

-- ------------------------------------------------------------------ quarantine
CREATE TABLE IF NOT EXISTS silver.resale_reject (
    reject_id       BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    load_year       SMALLINT    NOT NULL,
    source_file     TEXT        NOT NULL,
    source_row_num  INTEGER     NOT NULL,
    reason          TEXT        NOT NULL,
    raw             JSONB       NOT NULL,          -- the row exactly as delivered (bronze)
    rejected_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS resale_reject_year ON silver.resale_reject (load_year);
COMMENT ON TABLE silver.resale_reject IS
    'Rows of a yearly load that failed validation (migration 027). Replaced on each load of that year.';

-- ------------------------------------------------------------------ the yearly load
CREATE OR REPLACE PROCEDURE silver.load_resale_year(
    p_year            INTEGER,
    p_source_file     TEXT    DEFAULT NULL,        -- only this bronze file's rows (NULL = every file)
    p_max_reject_pct  NUMERIC DEFAULT 1.0,
    INOUT loaded      BIGINT  DEFAULT NULL,        -- CALL returns these as a row
    INOUT rejected    BIGINT  DEFAULT NULL,
    INOUT replaced    BIGINT  DEFAULT NULL
)
LANGUAGE plpgsql AS $$
DECLARE
    part   TEXT := format('resale_transaction_y%s', p_year);
    stage  TEXT := format('resale_transaction_y%s_new', p_year);
    y_from DATE := make_date(p_year, 1, 1);
    y_to   DATE := make_date(p_year + 1, 1, 1);
    n_raw  BIGINT;
    top    TEXT;
    idx    RECORD;
BEGIN
    -- 1. Validate. CASE tests its conditions in order and stops at the first
    --    true one, so every cast below only ever sees a value that matched its
    --    pattern first.
    DROP TABLE IF EXISTS pg_temp.yr;
    CREATE TEMP TABLE yr ON COMMIT DROP AS
    SELECT r._load_id, r._row_num, r._row_hash, l.source_file,
           to_jsonb(r) - '_load_id' - '_row_num' - '_row_hash' AS raw,
           r.month, upper(trim(r.town)) AS town_name, upper(trim(r.street_name)) AS street_name,
           upper(trim(r.block)) AS block_no, replace(upper(trim(r.flat_type)), '-', ' ') AS flat_type,
           upper(trim(r.flat_model)) AS flat_model, trim(r.storey_range) AS storey_range,
           trim(r.floor_area_sqm) AS area, trim(r.resale_price) AS price,
           coalesce(c.new_value, trim(r.lease_commence_date)) AS lease,
           CASE
             WHEN r.month !~ '^\d{4}-(0[1-9]|1[0-2])$'                     THEN 'month is not YYYY-MM'
             WHEN coalesce(trim(r.town), '') = ''                           THEN 'town missing'
             WHEN coalesce(trim(r.street_name), '') = '' OR coalesce(trim(r.block), '') = ''
                                                                            THEN 'address missing'
             WHEN coalesce(trim(r.flat_type), '') = '' OR coalesce(trim(r.flat_model), '') = ''
                                                                            THEN 'flat type or model missing'
             WHEN coalesce(trim(r.storey_range), '') !~ '^\d{1,2} TO \d{1,2}$' THEN 'storey range is not "NN TO NN"'
             WHEN split_part(trim(r.storey_range), ' TO ', 1)::int < 1
               OR split_part(trim(r.storey_range), ' TO ', 1)::int
                  > split_part(trim(r.storey_range), ' TO ', 2)::int        THEN 'storey range impossible'
             WHEN coalesce(trim(r.floor_area_sqm), '') !~ '^\d{1,4}(\.\d+)?$' THEN 'floor area is not a number'
             WHEN trim(r.floor_area_sqm)::numeric NOT BETWEEN 1 AND 399.9   THEN 'floor area out of range'
             WHEN coalesce(trim(r.resale_price), '') !~ '^\d{1,9}(\.\d+)?$' THEN 'price is not a number'
             WHEN trim(r.resale_price)::numeric <= 0                       THEN 'price must be positive'
             WHEN coalesce(c.new_value, trim(r.lease_commence_date), '') !~ '^\d{4}$' THEN 'lease start is not a year'
             WHEN coalesce(c.new_value, trim(r.lease_commence_date))::int NOT BETWEEN 1960 AND p_year
                                                                            THEN 'lease start out of range'
           END AS reason
    FROM bronze.resale_raw r
    JOIN bronze.load_log l ON l.load_id = r._load_id
    LEFT JOIN silver.data_correction c
           ON c.field = 'lease_commence_date' AND c.block_no = upper(trim(r.block))
          AND c.street_name = upper(trim(r.street_name)) AND c.old_value = trim(r.lease_commence_date)
    WHERE left(r.month, 4) = p_year::text
      AND (p_source_file IS NULL OR l.source_file = p_source_file);

    SELECT count(*) INTO n_raw FROM yr;
    IF n_raw = 0 THEN
        RAISE EXCEPTION 'no rows for % in bronze.resale_raw% (load the file first)', p_year,
            coalesce(' from ' || p_source_file, '');
    END IF;

    -- The functional dependency street -> town, row by row. A known street keeps
    -- its town: rows that contradict it are quarantined. A NEW street listed under
    -- two towns in this load takes the town most of its rows give; the others are
    -- quarantined. Either way one bad row never takes its neighbours with it.
    UPDATE yr SET reason = 'street belongs to another town'
    FROM (SELECT y.street_name,
                 coalesce(max(t.town_name), mode() WITHIN GROUP (ORDER BY y.town_name)) AS town_name
          FROM yr y
          LEFT JOIN silver.street st ON st.street_name = y.street_name
          LEFT JOIN silver.town t    ON t.town_id = st.town_id
          WHERE y.reason IS NULL
          GROUP BY y.street_name) AS owner
    WHERE yr.reason IS NULL AND yr.street_name = owner.street_name AND yr.town_name <> owner.town_name;

    SELECT count(*) INTO rejected FROM yr WHERE reason IS NOT NULL;
    IF rejected * 100.0 / n_raw > p_max_reject_pct THEN
        SELECT string_agg(format('%s x %s', n, reason), '; ' ORDER BY n DESC) INTO top
        FROM (SELECT reason, count(*) AS n FROM yr WHERE reason IS NOT NULL GROUP BY reason) x;
        RAISE EXCEPTION '% of % rows for % failed validation (more than % %%): %. Nothing was changed.',
            rejected, n_raw, p_year, p_max_reject_pct, top;
    END IF;

    DELETE FROM silver.resale_reject WHERE load_year = p_year;
    INSERT INTO silver.resale_reject (load_year, source_file, source_row_num, reason, raw)
    SELECT p_year, source_file, _row_num, reason, raw FROM yr WHERE reason IS NOT NULL;
    DELETE FROM yr WHERE reason IS NOT NULL;

    -- 2. Dimensions: only rows whose natural key is new.
    INSERT INTO silver.town (town_name) SELECT DISTINCT town_name FROM yr ORDER BY 1
    ON CONFLICT (town_name) DO NOTHING;
    INSERT INTO silver.street (street_name, town_id)
    SELECT DISTINCT y.street_name, t.town_id FROM yr y JOIN silver.town t USING (town_name) ORDER BY 1
    ON CONFLICT (street_name) DO NOTHING;
    INSERT INTO silver.block (street_id, block_no, lease_commence_year)
    SELECT DISTINCT st.street_id, y.block_no, y.lease::smallint FROM yr y JOIN silver.street st USING (street_name)
    ON CONFLICT (street_id, block_no, lease_commence_year) DO NOTHING;
    INSERT INTO silver.flat_type (name) SELECT DISTINCT flat_type FROM yr ORDER BY 1 ON CONFLICT (name) DO NOTHING;
    INSERT INTO silver.flat_model (name) SELECT DISTINCT flat_model FROM yr ORDER BY 1 ON CONFLICT (name) DO NOTHING;
    INSERT INTO silver.source_file (file_name) SELECT DISTINCT source_file FROM yr ORDER BY 1
    ON CONFLICT (file_name) DO NOTHING;

    -- 3. Stage: a standalone table shaped like the main one (same columns,
    --    defaults - txn_id from the shared sequence - CHECKs and generated column).
    EXECUTE format('DROP TABLE IF EXISTS silver.%I', stage);
    EXECUTE format('CREATE TABLE silver.%I (LIKE silver.resale_transaction '
                   'INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING GENERATED)', stage);
    EXECUTE format($q$
        INSERT INTO silver.%I (block_id, flat_type_id, flat_model_id, sale_month, storey_low, storey_high,
                               floor_area_sqm, resale_price, is_possible_duplicate, source_file_id, source_row_num)
        SELECT b.block_id, ft.flat_type_id, fm.flat_model_id, to_date(y.month || '-01', 'YYYY-MM-DD'),
               split_part(y.storey_range, ' TO ', 1)::smallint, split_part(y.storey_range, ' TO ', 2)::smallint,
               y.area::numeric(6,1), y.price::numeric(12,2),
               count(*) OVER (PARTITION BY y._row_hash) > 1, sf.source_file_id, y._row_num
        FROM yr y
        JOIN silver.street st      ON st.street_name = y.street_name
        JOIN silver.block b        ON b.street_id = st.street_id AND b.block_no = y.block_no
                                  AND b.lease_commence_year = y.lease::smallint
        JOIN silver.flat_type ft   ON ft.name = y.flat_type
        JOIN silver.flat_model fm  ON fm.name = y.flat_model
        JOIN silver.source_file sf ON sf.file_name = y.source_file
        ORDER BY 4, 1$q$, stage);                      -- physically in date order, like a fresh load
    GET DIAGNOSTICS loaded = ROW_COUNT;

    EXECUTE format('ALTER TABLE silver.%I ADD CONSTRAINT in_year CHECK (sale_month >= %L AND sale_month < %L)',
                   stage, y_from, y_to);
    -- The main table's indexes, built now on the stage, so that ATTACH adopts
    -- them instead of building them while it holds its lock. The primary key and
    -- unique constraint must exist as CONSTRAINTS to be adopted; the others as
    -- plain indexes with the same definition.
    FOR idx IN SELECT pg_get_constraintdef(oid) AS def FROM pg_constraint
               WHERE conrelid = 'silver.resale_transaction'::regclass AND contype IN ('p', 'u') LOOP
        EXECUTE format('ALTER TABLE silver.%I ADD %s', stage, idx.def);
    END LOOP;
    FOR idx IN SELECT pg_get_indexdef(i.indexrelid) AS def FROM pg_index i
               WHERE i.indrelid = 'silver.resale_transaction'::regclass
                 AND NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = i.indexrelid) LOOP
        EXECUTE regexp_replace(idx.def, '^CREATE (UNIQUE )?INDEX \S+ ON ONLY silver\.resale_transaction ',
                               'CREATE \1INDEX ON silver.' || quote_ident(stage) || ' ');
    END LOOP;
    EXECUTE format('ANALYZE silver.%I', stage);

    -- 4. Swap. The only step that locks the main table.
    SET LOCAL lock_timeout = '5s';
    replaced := 0;
    IF to_regclass('silver.' || part) IS NOT NULL THEN
        EXECUTE format('SELECT count(*) FROM silver.%I', part) INTO replaced;
        EXECUTE format('ALTER TABLE silver.resale_transaction DETACH PARTITION silver.%I', part);
        EXECUTE format('DROP TABLE silver.%I', part);
    END IF;
    EXECUTE format('ALTER TABLE silver.%I RENAME TO %I', stage, part);
    EXECUTE format('ALTER TABLE silver.resale_transaction ATTACH PARTITION silver.%I FOR VALUES FROM (%L) TO (%L)',
                   part, y_from, y_to);
    EXECUTE format('ALTER TABLE silver.%I DROP CONSTRAINT in_year', part);   -- the partition bound says the same
    FOR idx IN SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
               WHERE i.indrelid = ('silver.' || quote_ident(part))::regclass AND c.relname LIKE stage || '%' LOOP
        EXECUTE format('ALTER INDEX silver.%I RENAME TO %I', idx.relname, replace(idx.relname, stage, part));
    END LOOP;

    RAISE NOTICE 'silver.load_resale_year(%): % rows loaded, % quarantined, % replaced',
        p_year, loaded, rejected, replaced;
END;
$$;

COMMENT ON PROCEDURE silver.load_resale_year(INTEGER, TEXT, NUMERIC, BIGINT, BIGINT, BIGINT) IS
    'Replace one year of sales from bronze: validate, quarantine bad rows, stage, swap the partition (migration 027).';

-- ------------------------------------------------------------------ gold refresh without blocking readers
DROP PROCEDURE IF EXISTS gold.refresh();
CREATE OR REPLACE PROCEDURE gold.refresh(p_concurrently BOOLEAN DEFAULT false)
LANGUAGE plpgsql AS $$
DECLARE
    v    TEXT;
    mode TEXT := CASE WHEN p_concurrently THEN 'CONCURRENTLY ' ELSE '' END;
BEGIN
    FOREACH v IN ARRAY ARRAY['gold.block_recent_stats', 'gold.town_recent_stats', 'gold.sale_comparable_premium',
                             'gold.block_comparable_premium',          -- built from the one above
                             'gold.market_monthly', 'gold.block_sale_facts', 'gold.market_cube'] LOOP
        EXECUTE 'REFRESH MATERIALIZED VIEW ' || mode || v;
    END LOOP;
    RAISE NOTICE 'gold.refresh: done (%)', CASE WHEN p_concurrently THEN 'concurrently' ELSE 'blocking' END;
END;
$$;

COMMIT;
