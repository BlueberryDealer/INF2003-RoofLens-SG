-- 010: only VERIFIED addresses get a location
--
-- 04_check_geocodes.sql found that some road_mismatch rows were genuinely wrong
-- matches (e.g. HOLLAND DR blocks placed on Holland Grove Drive / Moonbeam Drive,
-- SEMBAWANG RD on Sembong Road). An unverified location is worse than none:
-- with none, the ranking scores that factor as neutral; with a wrong one, every
-- distance computed from it is wrong.
--
-- Policy: location IS NOT NULL  <=>  geocode_status = 'ok'.
-- road_mismatch rows stay in the table (with their status) for transparency,
-- but without a location.

-- One transaction: if anything fails, NOTHING is applied. (Without BEGIN/COMMIT,
-- psql commits each statement as it goes, and a failure halfway leaves the table
-- half-migrated. Version 1 of this file did exactly that.)
BEGIN;

-- IF EXISTS: safe to re-run, including on a database where a failed earlier
-- attempt already dropped the old constraint.
ALTER TABLE silver.address_location DROP CONSTRAINT IF EXISTS address_location_check;
ALTER TABLE silver.address_location DROP CONSTRAINT IF EXISTS address_location_verified_only;

-- Existing rows were loaded under 009's rules (road_mismatch rows had a location).
-- Bring them in line BEFORE adding the rule, or adding it fails.
UPDATE silver.address_location SET location = NULL WHERE geocode_status <> 'ok';

ALTER TABLE silver.address_location
    ADD CONSTRAINT address_location_verified_only CHECK ((geocode_status = 'ok') = (location IS NOT NULL));

CREATE OR REPLACE PROCEDURE silver.load_address_locations()
LANGUAGE plpgsql AS $$
DECLARE
    n_rows BIGINT;
    n_unmatched BIGINT;
BEGIN
    TRUNCATE silver.address_location;

    INSERT INTO silver.address_location
        (street_id, block_no, geocode_status, postal_code, matched_road, location)
    SELECT st.street_id,
           upper(trim(g.block_no)),
           g.status,
           CASE WHEN g.postal ~ '^[0-9]{6}$' THEN g.postal END,
           nullif(trim(g.matched_road), ''),
           CASE WHEN g.status = 'ok' THEN       -- 009 also placed road_mismatch rows
               ST_SetSRID(ST_MakePoint(g.longitude::float8, g.latitude::float8), 4326)::geography
           END
    FROM bronze.block_geocode_raw g
    JOIN silver.street st ON st.street_name = upper(trim(g.street_name));
    GET DIAGNOSTICS n_rows = ROW_COUNT;

    SELECT count(*) INTO n_unmatched
    FROM bronze.block_geocode_raw g
    WHERE NOT EXISTS (SELECT 1 FROM silver.street st WHERE st.street_name = upper(trim(g.street_name)));

    ANALYZE silver.address_location;
    RAISE NOTICE 'silver.load_address_locations: % addresses loaded, % with unknown street skipped',
        n_rows, n_unmatched;
END;
$$;

COMMIT;
