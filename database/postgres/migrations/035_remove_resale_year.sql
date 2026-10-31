-- 035: remove one year of sales (the "delete" of the yearly data lifecycle)
--
-- Sales are partitioned by year (migration 024), so a whole year is one table.
-- Removing it is DETACH PARTITION, a catalogue change that takes milliseconds
-- (benchmarks/FINDINGS.md B9 measured 4.2 ms, against 8.4 ms for DELETE plus the
-- VACUUM a DELETE leaves behind), instead of deleting ~25,000 rows one by one.
--
-- By default the detached year is KEPT as an ordinary table, renamed
-- silver.resale_archive_y<year>_<timestamp>, which no query of the application
-- reads: it can be attached again, or dumped and dropped. p_keep => false drops it.
-- Rows quarantined for that year stay in silver.resale_reject as an audit trail.
--
-- Run by an admin (scripts/admin/load_year.py <year> --remove), which backs up
-- first, then refreshes gold and the MongoDB read model. Like the yearly load,
-- the API role may not run it.

BEGIN;

CREATE OR REPLACE PROCEDURE silver.remove_resale_year(
    p_year        INTEGER,
    p_keep        BOOLEAN DEFAULT true,
    INOUT removed BIGINT  DEFAULT NULL,         -- CALL returns these as a row
    INOUT archive TEXT    DEFAULT NULL           -- the archive table, or NULL if dropped
)
LANGUAGE plpgsql AS $$
DECLARE
    part TEXT := 'resale_transaction_y' || p_year;
    idx  RECORD;
    n    INTEGER := 0;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_inherits
                   WHERE inhrelid = to_regclass('silver.' || quote_ident(part))
                     AND inhparent = 'silver.resale_transaction'::regclass) THEN
        RAISE EXCEPTION 'there are no sales for % to remove', p_year USING ERRCODE = 'RL404';
    END IF;
    EXECUTE format('SELECT count(*) FROM silver.%I', part) INTO removed;

    -- The only step that locks the sales table, as in the yearly load: give up
    -- (and roll back) rather than queue behind a long query and block everyone.
    SET LOCAL lock_timeout = '5s';
    EXECUTE format('ALTER TABLE silver.resale_transaction DETACH PARTITION silver.%I', part);

    IF p_keep THEN
        archive := format('resale_archive_y%s_%s', p_year, to_char(clock_timestamp(), 'YYYYMMDDHH24MISS'));
        EXECUTE format('ALTER TABLE silver.%I RENAME TO %I', part, archive);
        -- Its indexes (and so its key constraints) still carry the partition's names;
        -- rename them, so that loading this year again can create the partition anew.
        FOR idx IN SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                   WHERE i.indrelid = ('silver.' || quote_ident(archive))::regclass ORDER BY c.relname LOOP
            n := n + 1;
            EXECUTE format('ALTER INDEX silver.%I RENAME TO %I', idx.relname, archive || '_i' || n);
        END LOOP;
        archive := 'silver.' || archive;
    ELSE
        EXECUTE format('DROP TABLE silver.%I', part);
    END IF;

    RAISE NOTICE 'silver.remove_resale_year(%): % rows removed%', p_year, removed,
        CASE WHEN p_keep THEN ', kept as ' || archive ELSE ', dropped' END;
END;
$$;

COMMENT ON PROCEDURE silver.remove_resale_year(INTEGER, BOOLEAN, BIGINT, TEXT) IS
    'Remove one year of sales by detaching its partition; keep it as an archive table or drop it (migration 035).';

REVOKE EXECUTE ON PROCEDURE silver.remove_resale_year(INTEGER, BOOLEAN, BIGINT, TEXT) FROM PUBLIC;

COMMIT;
