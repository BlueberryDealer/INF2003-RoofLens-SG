-- 011: reject geocodes that fail two independent checks
--
-- 04_check_geocodes.sql runs two checks built on different evidence:
--   (4) spatial: is the block far from every other block on its street?
--   (6) postal:  HDB postal codes end in the block number (9,558 of 9,567 do).
-- The 7 postal exceptions that pass the spatial check are explainable
-- (Pinnacle@Duxton's lettered blocks; Queen's Rd's consecutive old numbering).
-- The 2 below fail BOTH checks, so their match is rejected: status 'rejected',
-- no location. Like silver.data_correction, every rejection carries its evidence.

BEGIN;

CREATE TABLE silver.geocode_rejection (
    street_name  TEXT NOT NULL,
    block_no     TEXT NOT NULL,
    reason       TEXT NOT NULL,
    PRIMARY KEY (street_name, block_no)
);

INSERT INTO silver.geocode_rejection (street_name, block_no, reason) VALUES
('UPP SERANGOON RD', '464',
 'Matched point is 4,024 m from the nearest other block on the street, and postal 534794 '
 'does not end in the block number (HDB pattern holds for 9,558/9,567 addresses).'),
('BEACH RD', '15',
 'Matched "15 BEACH ROAD BEACH CENTRE" (a named non-HDB building), 1,251 m from the nearest '
 'other block on the street, and postal 189677 does not end in the block number.');

ALTER TABLE silver.address_location DROP CONSTRAINT IF EXISTS address_location_geocode_status_check;
ALTER TABLE silver.address_location ADD CONSTRAINT address_location_geocode_status_check
    CHECK (geocode_status IN ('ok', 'road_mismatch', 'not_found', 'rejected'));

-- Apply to the rows already loaded, so no reload is needed.
UPDATE silver.address_location a
SET geocode_status = 'rejected', location = NULL
FROM silver.geocode_rejection r
JOIN silver.street s ON s.street_name = r.street_name
WHERE a.street_id = s.street_id AND a.block_no = r.block_no;

CREATE OR REPLACE PROCEDURE silver.load_address_locations()
LANGUAGE plpgsql AS $$
DECLARE
    n_rows BIGINT;
    n_unmatched BIGINT;
    n_rejected BIGINT;
BEGIN
    TRUNCATE silver.address_location;

    INSERT INTO silver.address_location
        (street_id, block_no, geocode_status, postal_code, matched_road, location)
    SELECT st.street_id,
           upper(trim(g.block_no)),
           CASE WHEN r.block_no IS NOT NULL THEN 'rejected' ELSE g.status END,
           CASE WHEN g.postal ~ '^[0-9]{6}$' THEN g.postal END,
           nullif(trim(g.matched_road), ''),
           CASE WHEN g.status = 'ok' AND r.block_no IS NULL THEN
               ST_SetSRID(ST_MakePoint(g.longitude::float8, g.latitude::float8), 4326)::geography
           END
    FROM bronze.block_geocode_raw g
    JOIN silver.street st ON st.street_name = upper(trim(g.street_name))
    LEFT JOIN silver.geocode_rejection r
           ON r.street_name = st.street_name AND r.block_no = upper(trim(g.block_no));
    GET DIAGNOSTICS n_rows = ROW_COUNT;

    SELECT count(*) INTO n_rejected FROM silver.address_location WHERE geocode_status = 'rejected';
    SELECT count(*) INTO n_unmatched
    FROM bronze.block_geocode_raw g
    WHERE NOT EXISTS (SELECT 1 FROM silver.street st WHERE st.street_name = upper(trim(g.street_name)));

    ANALYZE silver.address_location;
    RAISE NOTICE 'silver.load_address_locations: % addresses loaded (% rejected), % with unknown street skipped',
        n_rows, n_rejected, n_unmatched;
END;
$$;

COMMIT;
