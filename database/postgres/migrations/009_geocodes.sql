-- 009: building coordinates from OneMap (data/processed/geocoded_blocks.csv)
--
--   python scripts/etl/load_bronze_geocodes.py     -- CSV -> bronze
--   CALL silver.load_address_locations();          -- bronze -> silver (PostGIS points)
--
-- Coordinates belong to an ADDRESS (street + block number), not to a building:
-- 21 TEBAN GDNS RD has two buildings over time but one location today.
-- Buildings get their location by joining on (street_id, block_no).

-- ---------------------------------------------------------------- bronze

CREATE TABLE bronze.block_geocode_raw (
    block_no        TEXT,
    street_name     TEXT,
    status          TEXT,
    latitude        TEXT,
    longitude       TEXT,
    postal          TEXT,
    matched_blk     TEXT,
    matched_road    TEXT,
    onemap_address  TEXT,
    queried_at      TEXT,
    _load_id  BIGINT  NOT NULL REFERENCES bronze.load_log (load_id) ON DELETE CASCADE,
    _row_num  INTEGER NOT NULL,
    PRIMARY KEY (_load_id, _row_num)
);

-- ---------------------------------------------------------------- silver

CREATE TABLE silver.address_location (
    street_id       INTEGER NOT NULL REFERENCES silver.street (street_id),
    block_no        TEXT    NOT NULL,
    geocode_status  TEXT    NOT NULL CHECK (geocode_status IN ('ok', 'road_mismatch', 'not_found')),
    postal_code     TEXT    CHECK (postal_code ~ '^[0-9]{6}$'),
    matched_road    TEXT,
    -- geography = coordinates on the earth's surface; distances come out in METRES.
    location        geography(Point, 4326),
    PRIMARY KEY (street_id, block_no),
    -- A found address must have a point; a not-found one must not.
    CHECK ((geocode_status = 'not_found') = (location IS NULL)),
    -- Same Singapore bounding box as the MongoDB validator, so both databases
    -- reject a swapped [lat, lng] pair the same way.
    CHECK (location IS NULL OR (
        ST_X(location::geometry) BETWEEN 103.55 AND 104.10 AND
        ST_Y(location::geometry) BETWEEN 1.15   AND 1.48))
);

-- GiST is the index type for spatial data: it answers "what is near this point"
-- without measuring the distance to every row.
CREATE INDEX address_location_gix ON silver.address_location USING GIST (location);

CREATE VIEW silver.v_block_location AS
SELECT b.block_id, b.block_no, s.street_name, t.town_name, b.lease_commence_year,
       a.geocode_status, a.postal_code, a.location
FROM silver.block b
JOIN silver.street s ON s.street_id = b.street_id
JOIN silver.town   t ON t.town_id   = s.town_id
LEFT JOIN silver.address_location a ON a.street_id = b.street_id AND a.block_no = b.block_no;

-- ---------------------------------------------------------------- load procedure

CREATE OR REPLACE PROCEDURE silver.load_address_locations()
LANGUAGE plpgsql AS $$
DECLARE
    n_rows BIGINT;
    n_unmatched BIGINT;
BEGIN
    -- Nothing references this table, so a full rebuild is safe (unlike silver.block).
    TRUNCATE silver.address_location;

    INSERT INTO silver.address_location
        (street_id, block_no, geocode_status, postal_code, matched_road, location)
    SELECT st.street_id,
           upper(trim(g.block_no)),
           g.status,
           CASE WHEN g.postal ~ '^[0-9]{6}$' THEN g.postal END,     -- OneMap uses 'NIL' for none
           nullif(trim(g.matched_road), ''),
           CASE WHEN g.status <> 'not_found' THEN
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
