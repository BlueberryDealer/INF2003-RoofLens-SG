-- 013: silver amenities as an ISA hierarchy, and nearest-amenity distances
--
--   CALL silver.load_amenities();          -- bronze.reference_feature -> silver
--   CALL gold.refresh_amenity_nearest();   -- fills gold.block_amenity_nearest (ranking input)
--
-- Every filter below comes from analysis/05_profile_reference.sql (sections 6-9).

BEGIN;

-- ---------------------------------------------------------------- supertype

-- Week 2 ISA: Amenity is the supertype; MRT exit, school, hawker centre and park
-- are subtypes. Shared columns (name, location) live here, so ONE spatial index
-- serves "nearest amenity of any kind".
CREATE TABLE silver.amenity (
    amenity_id    SERIAL PRIMARY KEY,
    amenity_type  TEXT   NOT NULL CHECK (amenity_type IN ('mrt_exit', 'school', 'hawker', 'park')),
    source_key    TEXT   NOT NULL UNIQUE,         -- stable id from the source file
    name          TEXT   NOT NULL,
    geog          geography NOT NULL,             -- Point, or Polygon/MultiPolygon for parks
    -- Same Singapore bounding box as everywhere else (applied to the centre).
    CHECK (ST_X(ST_Centroid(geog::geometry)) BETWEEN 103.55 AND 104.10 AND
           ST_Y(ST_Centroid(geog::geometry)) BETWEEN 1.15   AND 1.48),
    -- Target for the subtypes' composite foreign keys (see below).
    UNIQUE (amenity_id, amenity_type)
);
CREATE INDEX amenity_gix ON silver.amenity USING GIST (geog);

-- ---------------------------------------------------------------- subtypes
-- Each subtype carries amenity_type pinned to its own value by a CHECK, and a
-- composite FK (amenity_id, amenity_type). So an mrt_exit row can only attach to
-- a base row whose type IS 'mrt_exit': the subtypes are DISJOINT, enforced by the
-- database rather than by convention.

CREATE TABLE silver.mrt_exit (
    amenity_id    INTEGER PRIMARY KEY,
    amenity_type  TEXT NOT NULL DEFAULT 'mrt_exit' CHECK (amenity_type = 'mrt_exit'),
    station_name  TEXT NOT NULL,
    exit_code     TEXT,
    rail_type     TEXT NOT NULL CHECK (rail_type IN ('MRT', 'LRT')),
    FOREIGN KEY (amenity_id, amenity_type) REFERENCES silver.amenity (amenity_id, amenity_type) ON DELETE CASCADE
);

CREATE TABLE silver.school (
    amenity_id    INTEGER PRIMARY KEY,
    amenity_type  TEXT NOT NULL DEFAULT 'school' CHECK (amenity_type = 'school'),
    level         TEXT NOT NULL,
    postal_code   TEXT NOT NULL CHECK (postal_code ~ '^[0-9]{6}$'),
    is_primary    BOOLEAN GENERATED ALWAYS AS (level IN ('PRIMARY', 'MIXED LEVEL (P1-S4)')) STORED,
    FOREIGN KEY (amenity_id, amenity_type) REFERENCES silver.amenity (amenity_id, amenity_type) ON DELETE CASCADE
);

CREATE TABLE silver.hawker_centre (
    amenity_id          INTEGER PRIMARY KEY,
    amenity_type        TEXT NOT NULL DEFAULT 'hawker' CHECK (amenity_type = 'hawker'),
    status              TEXT NOT NULL,
    description         TEXT,
    cooked_food_stalls  INTEGER CHECK (cooked_food_stalls >= 0),
    -- 'Under Construction' (6 centres) is the only status that isn't open.
    is_open             BOOLEAN GENERATED ALWAYS AS (status <> 'Under Construction') STORED,
    FOREIGN KEY (amenity_id, amenity_type) REFERENCES silver.amenity (amenity_id, amenity_type) ON DELETE CASCADE
);

CREATE TABLE silver.park (
    amenity_id         INTEGER PRIMARY KEY,
    amenity_type       TEXT NOT NULL DEFAULT 'park' CHECK (amenity_type = 'park'),
    area_ha            NUMERIC(10,2) NOT NULL CHECK (area_ha > 0),   -- computed from the polygon
    declared_area_ha   NUMERIC(10,2),                                -- SHAPE_1.AREA from the file
    is_nature_reserve  BOOLEAN NOT NULL,
    FOREIGN KEY (amenity_id, amenity_type) REFERENCES silver.amenity (amenity_id, amenity_type) ON DELETE CASCADE
);

-- ---------------------------------------------------------------- what counts for ranking

-- The qualification rules, in ONE place:
--   mrt    : MRT exits only. LRT (33 stations) is a feeder service, stored but not counted.
--   school : schools with primary levels (P1 registration favours living nearby).
--   hawker : open centres (not 'Under Construction').
--   park   : >= 1 ha. Playgrounds (PG, avg 0.36 ha) and open spaces (OS, avg 0.20 ha)
--            are not parks; PK/PARK average 4.6-10.7 ha.
CREATE VIEW silver.v_ranked_amenity AS
SELECT a.amenity_id, 'mrt'::text AS rank_type, a.name, a.geog
FROM silver.amenity a JOIN silver.mrt_exit m USING (amenity_id) WHERE m.rail_type = 'MRT'
UNION ALL
SELECT a.amenity_id, 'school', a.name, a.geog
FROM silver.amenity a JOIN silver.school s USING (amenity_id) WHERE s.is_primary
UNION ALL
SELECT a.amenity_id, 'hawker', a.name, a.geog
FROM silver.amenity a JOIN silver.hawker_centre h USING (amenity_id) WHERE h.is_open
UNION ALL
SELECT a.amenity_id, 'park', a.name, a.geog
FROM silver.amenity a JOIN silver.park p USING (amenity_id) WHERE p.area_ha >= 1;

-- ---------------------------------------------------------------- load procedure

CREATE OR REPLACE PROCEDURE silver.load_amenities()
LANGUAGE plpgsql AS $$
BEGIN
    -- Nothing outside silver references amenity ids, so a full rebuild is safe.
    TRUNCATE silver.amenity RESTART IDENTITY CASCADE;

    -- MRT / LRT exits
    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT 'mrt_exit', 'mrt_exit:' || (properties->>'OBJECTID'),
           (properties->>'STATION_NA') || ' ' || coalesce(properties->>'EXIT_CODE', ''),
           ST_SetSRID(ST_GeomFromGeoJSON(geometry::text), 4326)::geography
    FROM bronze.reference_feature WHERE dataset = 'mrt_exit';

    INSERT INTO silver.mrt_exit (amenity_id, station_name, exit_code, rail_type)
    SELECT a.amenity_id,
           regexp_replace(r.properties->>'STATION_NA', ' (MRT|LRT) STATION$', ''),
           r.properties->>'EXIT_CODE',
           -- 7 stations are named only by a code (CC30, DT18, NE18, ...); those are
           -- MRT line codes, so they count as MRT.
           CASE WHEN r.properties->>'STATION_NA' LIKE '% LRT STATION' THEN 'LRT' ELSE 'MRT' END
    FROM bronze.reference_feature r
    JOIN silver.amenity a ON a.source_key = 'mrt_exit:' || (r.properties->>'OBJECTID')
    WHERE r.dataset = 'mrt_exit';

    -- Hawker centres
    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT 'hawker', 'hawker:' || (properties->>'OBJECTID'), properties->>'NAME',
           ST_SetSRID(ST_GeomFromGeoJSON(geometry::text), 4326)::geography
    FROM bronze.reference_feature WHERE dataset = 'hawker';

    INSERT INTO silver.hawker_centre (amenity_id, status, description, cooked_food_stalls)
    SELECT a.amenity_id, r.properties->>'STATUS', r.properties->>'DESCRIPTION',
           CASE WHEN r.properties->>'NUMBER_OF_COOKED_FOOD_STALLS' ~ '^[0-9]+$'
                THEN (r.properties->>'NUMBER_OF_COOKED_FOOD_STALLS')::int END
    FROM bronze.reference_feature r
    JOIN silver.amenity a ON a.source_key = 'hawker:' || (r.properties->>'OBJECTID')
    WHERE r.dataset = 'hawker';

    -- Parks (polygons). ST_MakeValid repairs self-intersecting outlines, which
    -- are common in surveyed polygons and would otherwise break area and distance.
    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT 'park', 'park:' || (properties->>'OBJECTID_1'), properties->>'NAME',
           ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(geometry::text), 4326))::geography
    FROM bronze.reference_feature WHERE dataset = 'park';

    INSERT INTO silver.park (amenity_id, area_ha, declared_area_ha, is_nature_reserve)
    SELECT a.amenity_id,
           round((ST_Area(a.geog) / 10000)::numeric, 2),
           round(((r.properties->>'SHAPE_1.AREA')::numeric) / 10000, 2),
           (r.properties->>'N_RESERVE')::int = 1
    FROM bronze.reference_feature r
    JOIN silver.amenity a ON a.source_key = 'park:' || (r.properties->>'OBJECTID_1')
    WHERE r.dataset = 'park';

    -- Schools: attributes from the MOE file, coordinates from our postal geocode.
    -- Postal codes are zero-padded: the MOE CSV lost the leading 0 on 4 codes.
    CREATE TEMP TABLE sch ON COMMIT DROP AS
    SELECT trim(s.properties->>'school_name')                    AS name,
           lpad(trim(s.properties->>'postal_code'), 6, '0')       AS postal,
           s.properties->>'mainlevel_code'                        AS level,
           ST_SetSRID(ST_MakePoint((g.properties->>'longitude')::float8,
                                   (g.properties->>'latitude')::float8), 4326)::geography AS geog
    FROM bronze.reference_feature s
    JOIN bronze.reference_feature g
      ON g.dataset = 'school_geocode'
     AND g.properties->>'status' = 'ok'
     AND trim(g.properties->>'school_name') = trim(s.properties->>'school_name')
     AND lpad(g.properties->>'postal_code', 6, '0') = lpad(trim(s.properties->>'postal_code'), 6, '0')
    WHERE s.dataset = 'school';

    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT 'school', 'school:' || postal || ':' || name, name, geog FROM sch;

    INSERT INTO silver.school (amenity_id, level, postal_code)
    SELECT a.amenity_id, s.level, s.postal
    FROM sch s JOIN silver.amenity a ON a.source_key = 'school:' || s.postal || ':' || s.name;

    ANALYZE silver.amenity, silver.mrt_exit, silver.school, silver.hawker_centre, silver.park;
    RAISE NOTICE 'silver.load_amenities: % MRT/LRT exits, % schools, % hawker centres, % parks',
        (SELECT count(*) FROM silver.mrt_exit), (SELECT count(*) FROM silver.school),
        (SELECT count(*) FROM silver.hawker_centre), (SELECT count(*) FROM silver.park);
END;
$$;

-- ---------------------------------------------------------------- nearest amenity per building

-- Straight-line distance (metres) from each building to the nearest qualifying
-- amenity of each type. For parks it is the distance to the park's EDGE, so a
-- building beside or inside a park gets 0.
-- Note: straight-line, not walking distance (a stated limitation).
CREATE OR REPLACE PROCEDURE gold.refresh_amenity_nearest()
LANGUAGE plpgsql AS $$
DECLARE
    n BIGINT;
BEGIN
    -- Materialise the qualifying amenities with their own GiST index, so each
    -- nearest-neighbour lookup below is an index search, not a scan of a UNION view.
    CREATE TEMP TABLE ra ON COMMIT DROP AS SELECT rank_type, geog FROM silver.v_ranked_amenity;
    CREATE INDEX ON ra USING GIST (geog);
    ANALYZE ra;

    TRUNCATE gold.block_amenity_nearest;

    INSERT INTO gold.block_amenity_nearest (block_id, amenity_type, distance_m)
    SELECT b.block_id, t.rank_type, round(nn.d)::int
    FROM silver.v_block_location b
    CROSS JOIN (VALUES ('mrt'), ('school'), ('hawker'), ('park')) AS t(rank_type)
    CROSS JOIN LATERAL (
        -- The index's <-> ordering finds the 5 closest candidates fast; the exact
        -- distance is then computed on just those 5 (exact for polygons too).
        SELECT min(ST_Distance(b.location, c.geog)) AS d
        FROM (SELECT geog FROM ra
              WHERE ra.rank_type = t.rank_type
              ORDER BY ra.geog <-> b.location
              LIMIT 5) c
    ) nn
    WHERE b.location IS NOT NULL AND nn.d IS NOT NULL;
    GET DIAGNOSTICS n = ROW_COUNT;

    ANALYZE gold.block_amenity_nearest;
    RAISE NOTICE 'gold.refresh_amenity_nearest: % building-amenity distances', n;
END;
$$;

COMMIT;
