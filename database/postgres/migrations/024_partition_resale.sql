-- 024: split silver.resale_transaction into one partition per year
--
-- The prof's feedback: "tables should partition into sub-tables as they get big".
-- The fact table holds every HDB resale since 1990 (~1M rows) and grows by
-- ~27,000 rows a year (~2,000 a month). Declarative RANGE partitioning on sale_month makes it a
-- PARENT table with no rows of its own and one CHILD table per year
-- (silver.resale_transaction_y1990 ... _y2027). Queries keep using the parent
-- name; Postgres routes each row to its year and, when a query says which
-- months it wants, skips the other years entirely ("partition pruning").
--
-- What it should buy (benchmarks/partition_experiment.py measures each):
--   * queries on recent months (the 2-year stats, the 10-year trend, a
--     building's recent sales) read only those years' partitions and indexes
--   * removing a year of data is DETACH/DROP PARTITION: a catalogue change,
--     instead of a DELETE of ~40,000 rows plus the vacuum that follows
--   * each year's indexes are small; old years never change, so they stay
--     compact and fully visible (good for index-only scans)
-- What it costs:
--   * a query that does NOT filter on sale_month (e.g. "highest floor ever sold
--     in this building") has to probe every year's index: ~38 small lookups
--     instead of one, plus more planning work
--   * a primary key or unique constraint must include the partition key, so
--     PRIMARY KEY (txn_id) becomes (txn_id, sale_month) and
--     UNIQUE (source_file_id, source_row_num) becomes (..., sale_month).
--     txn_id still comes from one sequence and stays unique in practice; and
--     a source row always has the same sale_month, so the second key still
--     means "each source row is loaded once". Postgres cannot enforce
--     uniqueness ACROSS partitions on columns that exclude the partition key -
--     a real limit of partitioning, worth stating.
--
-- No DEFAULT partition, on purpose: a row for a year without a partition fails
-- loudly ("no partition of relation found for row") instead of piling up in a
-- catch-all. silver.load_resale() now creates any missing years first
-- (silver.ensure_resale_partitions()), so normal loads never hit that.
--
-- How the switch works: a table cannot be turned into a partitioned table in
-- place. So: remember every view and materialized view that depends on it
-- (8 of them, two levels deep), drop them, build the partitioned table, copy
-- every row (ids unchanged), swap the names, and recreate the views from their
-- saved definitions with their indexes, options, owners and grants. All in one
-- transaction: if anything fails, nothing has changed.
--
-- Takes about a minute on the full data (copy + index build + refilling the
-- materialized views). Re-running it is safe: it does nothing if the table is
-- already partitioned. The materialized views are rebuilt WITH DATA; run
-- scripts/etl/sync_mongo.py afterwards only if you also reloaded data.

BEGIN;
SET LOCAL lock_timeout = '10s';              -- stop the API first if this times out

-- ------------------------------------------------------------------ partition helpers
-- Creates the yearly partitions p_from..p_to that don't exist yet.
CREATE OR REPLACE FUNCTION silver.ensure_resale_partitions(p_from INTEGER, p_to INTEGER)
RETURNS INTEGER
LANGUAGE plpgsql AS $$
DECLARE
    y     INTEGER;
    added INTEGER := 0;
BEGIN
    FOR y IN p_from .. p_to LOOP
        IF to_regclass(format('silver.resale_transaction_y%s', y)) IS NULL THEN
            EXECUTE format('CREATE TABLE silver.resale_transaction_y%s PARTITION OF silver.resale_transaction
                            FOR VALUES FROM (%L) TO (%L)', y, make_date(y, 1, 1), make_date(y + 1, 1, 1));
            added := added + 1;
        END IF;
    END LOOP;
    RETURN added;
END;
$$;

-- ------------------------------------------------------------------ the switch
DO $$
DECLARE
    d       RECORD;
    stmt    TEXT;
    y_min   INTEGER;
    y_max   INTEGER;
    n_old   BIGINT;
    n_new   BIGINT;
BEGIN
    IF (SELECT relkind FROM pg_class WHERE oid = 'silver.resale_transaction'::regclass) = 'p' THEN
        RAISE NOTICE '024: silver.resale_transaction is already partitioned, nothing to do';
        RETURN;
    END IF;

    -- 1. Remember the dependent views / materialized views, deepest level kept per object.
    CREATE TEMP TABLE dep ON COMMIT DROP AS
    WITH RECURSIVE deps(oid, lvl) AS (
        SELECT c.oid, 1
        FROM pg_depend dp JOIN pg_rewrite rw ON rw.oid = dp.objid JOIN pg_class c ON c.oid = rw.ev_class
        WHERE dp.refobjid = 'silver.resale_transaction'::regclass AND c.oid <> dp.refobjid
        UNION
        SELECT c.oid, deps.lvl + 1
        FROM deps JOIN pg_depend dp ON dp.refobjid = deps.oid
        JOIN pg_rewrite rw ON rw.oid = dp.objid JOIN pg_class c ON c.oid = rw.ev_class
        WHERE c.oid <> deps.oid
    )
    SELECT c.oid, max(x.lvl) AS lvl, c.relkind,
           format('%I.%I', n.nspname, c.relname) AS fq,
           rtrim(pg_get_viewdef(c.oid, true), ';') AS def,
           c.reloptions,
           pg_get_userbyid(c.relowner) AS owner,
           obj_description(c.oid, 'pg_class') AS comment,
           ARRAY(SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i WHERE i.indrelid = c.oid) AS indexes,
           ARRAY(SELECT format('GRANT %s ON %I.%I TO %s', a.privilege_type, n.nspname, c.relname,
                               CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(pg_get_userbyid(a.grantee)) END)
                 FROM aclexplode(c.relacl) a WHERE a.grantee <> c.relowner) AS grants
    FROM deps x JOIN pg_class c ON c.oid = x.oid JOIN pg_namespace n ON n.oid = c.relnamespace
    GROUP BY c.oid, n.nspname, c.relname, c.relkind, c.reloptions, c.relowner, c.relacl;

    RAISE NOTICE '024: % dependent views to rebuild: %', (SELECT count(*) FROM dep),
                 (SELECT string_agg(fq, ', ' ORDER BY lvl, fq) FROM dep);

    -- 2. The partitioned table, same columns and rules as before.
    CREATE TABLE silver.resale_transaction_new (
        txn_id                BIGINT        NOT NULL DEFAULT nextval('silver.resale_transaction_txn_id_seq'),
        block_id              INTEGER       NOT NULL REFERENCES silver.block (block_id),
        flat_type_id          SMALLINT      NOT NULL REFERENCES silver.flat_type (flat_type_id),
        flat_model_id         SMALLINT      NOT NULL REFERENCES silver.flat_model (flat_model_id),
        sale_month            DATE          NOT NULL CHECK (extract(day FROM sale_month) = 1),
        storey_low            SMALLINT      NOT NULL CHECK (storey_low >= 1),
        storey_high           SMALLINT      NOT NULL,
        floor_area_sqm        NUMERIC(6,1)  NOT NULL CHECK (floor_area_sqm > 0 AND floor_area_sqm < 400),
        resale_price          NUMERIC(12,2) NOT NULL CHECK (resale_price > 0),
        price_per_sqm         NUMERIC(10,2) GENERATED ALWAYS AS (round(resale_price / nullif(floor_area_sqm, 0), 2)) STORED,
        is_possible_duplicate BOOLEAN       NOT NULL DEFAULT false,
        source_file_id        SMALLINT      NOT NULL REFERENCES silver.source_file (source_file_id),
        source_row_num        INTEGER       NOT NULL,
        CHECK (storey_high >= storey_low),
        PRIMARY KEY (txn_id, sale_month),
        UNIQUE (source_file_id, source_row_num, sale_month)
    ) PARTITION BY RANGE (sale_month);

    -- 3. One partition per year: the data's first year up to next year.
    SELECT extract(year FROM min(sale_month))::int, extract(year FROM max(sale_month))::int, count(*)
      INTO y_min, y_max, n_old FROM silver.resale_transaction;
    y_min := coalesce(y_min, 1990);
    y_max := greatest(coalesce(y_max, 0), extract(year FROM now())::int) + 1;
    FOR stmt IN SELECT generate_series(y_min, y_max)::text LOOP
        EXECUTE format('CREATE TABLE silver.resale_transaction_y%s PARTITION OF silver.resale_transaction_new
                        FOR VALUES FROM (%L) TO (%L)', stmt, make_date(stmt::int, 1, 1), make_date(stmt::int + 1, 1, 1));
    END LOOP;

    -- 4. Copy every row, ids unchanged (Postgres routes each to its year).
    INSERT INTO silver.resale_transaction_new (
        txn_id, block_id, flat_type_id, flat_model_id, sale_month, storey_low, storey_high,
        floor_area_sqm, resale_price, is_possible_duplicate, source_file_id, source_row_num)
    SELECT txn_id, block_id, flat_type_id, flat_model_id, sale_month, storey_low, storey_high,
           floor_area_sqm, resale_price, is_possible_duplicate, source_file_id, source_row_num
    FROM silver.resale_transaction;
    GET DIAGNOSTICS n_new = ROW_COUNT;
    IF n_new <> n_old THEN
        RAISE EXCEPTION '024: copied % rows but the table has %', n_new, n_old;
    END IF;

    -- 5. Swap: dependents out, old table out (its sequence moves to the new one), names swapped.
    FOR d IN SELECT * FROM dep ORDER BY lvl DESC LOOP
        EXECUTE format('DROP %s %s', CASE d.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, d.fq);
    END LOOP;
    ALTER SEQUENCE silver.resale_transaction_txn_id_seq OWNED BY silver.resale_transaction_new.txn_id;
    FOR stmt IN
        SELECT format('GRANT %s ON silver.resale_transaction_new TO %s', a.privilege_type,
                      CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(pg_get_userbyid(a.grantee)) END)
        FROM pg_class c, aclexplode(c.relacl) a
        WHERE c.oid = 'silver.resale_transaction'::regclass AND a.grantee <> c.relowner
    LOOP
        EXECUTE stmt;
    END LOOP;
    DROP TABLE silver.resale_transaction;
    ALTER TABLE silver.resale_transaction_new RENAME TO resale_transaction;
    FOR stmt IN SELECT conname FROM pg_constraint WHERE conrelid = 'silver.resale_transaction'::regclass
                                                    AND conname LIKE 'resale_transaction_new%' LOOP
        EXECUTE format('ALTER TABLE silver.resale_transaction RENAME CONSTRAINT %I TO %I',
                       stmt, replace(stmt, 'resale_transaction_new', 'resale_transaction'));
    END LOOP;

    -- 6. The secondary indexes of migration 017. Created on the parent, they are
    --    created on every partition (one small index per year).
    CALL silver.create_resale_indexes();

    -- 7. The dependents, shallowest first, as they were.
    FOR d IN SELECT * FROM dep ORDER BY lvl, fq LOOP
        EXECUTE format('CREATE %s %s%s AS %s',
                       CASE d.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, d.fq,
                       CASE WHEN d.reloptions IS NULL THEN '' ELSE ' WITH (' || array_to_string(d.reloptions, ', ') || ')' END,
                       d.def);
        FOREACH stmt IN ARRAY d.indexes LOOP EXECUTE stmt; END LOOP;
        FOREACH stmt IN ARRAY d.grants  LOOP EXECUTE stmt; END LOOP;
        EXECUTE format('ALTER %s %s OWNER TO %I',
                       CASE d.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, d.fq, d.owner);
        IF d.comment IS NOT NULL THEN
            EXECUTE format('COMMENT ON %s %s IS %L',
                           CASE d.relkind WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'VIEW' END, d.fq, d.comment);
        END IF;
    END LOOP;

    RAISE NOTICE '024: % rows in % yearly partitions (% to %)', n_new, y_max - y_min + 1, y_min, y_max;
END;
$$;

-- ------------------------------------------------------------------ loading
-- The loader now makes sure every year in bronze has a partition before it
-- inserts (plus next year, so a new year's first file never fails).
CREATE OR REPLACE PROCEDURE silver.load_resale(p_town TEXT DEFAULT NULL, p_from_month TEXT DEFAULT NULL)
LANGUAGE plpgsql AS $$
DECLARE
    y_min INTEGER;
    y_max INTEGER;
BEGIN
    SELECT min(left(month, 4))::int, max(left(month, 4))::int INTO y_min, y_max FROM bronze.resale_raw;
    PERFORM silver.ensure_resale_partitions(coalesce(y_min, 1990),
                                            greatest(coalesce(y_max, 0), extract(year FROM now())::int) + 1);
    CALL silver.drop_resale_indexes();
    CALL silver.load_resale_core(p_town, p_from_month);
    CALL silver.create_resale_indexes();
    -- The index-only scans need the visibility map; autovacuum will set it,
    -- but run VACUUM silver.resale_transaction after a reload (VACUUM cannot
    -- run inside a procedure) to get them immediately.
END;
$$;

ANALYZE silver.resale_transaction;

COMMIT;
