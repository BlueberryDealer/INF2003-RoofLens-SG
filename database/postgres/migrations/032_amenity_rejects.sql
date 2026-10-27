-- 032: set aside amenities whose location is outside Singapore
--
-- MOH's CHAS clinic file has at least one clinic placed in the sea (a Taman Jurong
-- clinic at latitude 1.016). silver.amenity's CHECK rejected it, which correctly
-- rolled back the WHOLE amenity load. Like bad resale rows (silver.resale_reject,
-- migration 027), such rows are now kept aside with the reason, and the rest loads.

BEGIN;

-- The same Singapore box as amenity_geog_check (013) and address_location (009).
CREATE OR REPLACE FUNCTION silver.in_singapore(g geometry) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
    SELECT ST_X(ST_Centroid(g)) BETWEEN 103.55 AND 104.10 AND ST_Y(ST_Centroid(g)) BETWEEN 1.15 AND 1.48
$$;

CREATE TABLE silver.amenity_reject (
    reject_id   BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset     TEXT NOT NULL,                 -- bronze dataset, e.g. 'clinic'
    source_key  TEXT,
    name        TEXT,
    reason      TEXT NOT NULL,
    raw         JSONB,                         -- the source properties, for checking
    rejected_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
GRANT SELECT ON silver.amenity_reject TO rooflens_app;

CREATE OR REPLACE PROCEDURE silver.load_amenities()
LANGUAGE plpgsql AS $$
BEGIN
    -- Nothing outside silver references amenity ids, so a full rebuild is safe.
    TRUNCATE silver.amenity RESTART IDENTITY CASCADE;
    TRUNCATE silver.amenity_reject;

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

    -- CHAS clinics (MOH) and pre-schools (ECDA): GeoJSON, read with silver.geo_attr()
    -- because data.gov.sg ships them as KML-style features (fields inside 'Description').
    -- DISTINCT ON + ON CONFLICT: the same clinic can appear twice in the source.
    -- A location outside Singapore is a mistake in the source file (MOH's list has a
    -- Taman Jurong clinic at latitude 1.016, in the sea): set it aside with the
    -- reason instead of letting amenity_geog_check reject the whole load.
    CREATE TEMP TABLE cl ON COMMIT DROP AS
    SELECT 'clinic:' || coalesce(silver.geo_attr(properties, 'HCI_CODE'), properties->>'Name') AS k,
           coalesce(silver.geo_attr(properties, 'HCI_NAME'), 'Clinic') AS name,
           ST_Force2D(ST_SetSRID(ST_GeomFromGeoJSON(geometry::text), 4326)) AS g, properties
    FROM bronze.reference_feature WHERE dataset = 'clinic';
    INSERT INTO silver.amenity_reject (dataset, source_key, name, reason, raw)
    SELECT 'clinic', k, name, 'location outside Singapore: ' || ST_AsText(g), properties
    FROM cl WHERE NOT silver.in_singapore(g);

    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT DISTINCT ON (k) 'clinic', k, name, g::geography
    FROM cl WHERE silver.in_singapore(g)
    ORDER BY k
    ON CONFLICT (source_key) DO NOTHING;

    INSERT INTO silver.clinic (amenity_id, hci_code, programmes, postal_code)
    SELECT DISTINCT ON (a.amenity_id) a.amenity_id, silver.geo_attr(r.properties, 'HCI_CODE'),
           coalesce(string_to_array(replace(silver.geo_attr(r.properties, 'CLINIC_PROGRAMME_CODE'), ' ', ''), ','), '{}'),
           CASE WHEN lpad(silver.geo_attr(r.properties, 'POSTAL_CD'), 6, '0') ~ '^[0-9]{6}$'
                THEN lpad(silver.geo_attr(r.properties, 'POSTAL_CD'), 6, '0') END
    FROM bronze.reference_feature r
    JOIN silver.amenity a ON a.source_key = 'clinic:' || coalesce(silver.geo_attr(r.properties, 'HCI_CODE'), r.properties->>'Name')
    WHERE r.dataset = 'clinic';

    CREATE TEMP TABLE ps ON COMMIT DROP AS
    SELECT 'preschool:' || coalesce(silver.geo_attr(properties, 'CENTRE_CODE'), properties->>'Name') AS k,
           coalesce(silver.geo_attr(properties, 'CENTRE_NAME'), 'Pre-school') AS name,
           ST_Force2D(ST_SetSRID(ST_GeomFromGeoJSON(geometry::text), 4326)) AS g, properties
    FROM bronze.reference_feature WHERE dataset = 'preschool';
    INSERT INTO silver.amenity_reject (dataset, source_key, name, reason, raw)
    SELECT 'preschool', k, name, 'location outside Singapore: ' || ST_AsText(g), properties
    FROM ps WHERE NOT silver.in_singapore(g);

    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT DISTINCT ON (k) 'preschool', k, name, g::geography
    FROM ps WHERE silver.in_singapore(g)
    ORDER BY k
    ON CONFLICT (source_key) DO NOTHING;

    INSERT INTO silver.preschool (amenity_id, centre_code)
    SELECT DISTINCT ON (a.amenity_id) a.amenity_id, silver.geo_attr(r.properties, 'CENTRE_CODE')
    FROM bronze.reference_feature r
    JOIN silver.amenity a ON a.source_key = 'preschool:' || coalesce(silver.geo_attr(r.properties, 'CENTRE_CODE'), r.properties->>'Name')
    WHERE r.dataset = 'preschool';

    -- Supermarkets (NEA licences): a CSV with postal codes, located by our OneMap
    -- postal geocode (scripts/etl/geocode_postcodes.py), as for schools.
    CREATE TEMP TABLE smk ON COMMIT DROP AS
    SELECT DISTINCT ON (licence_no) * FROM (
        SELECT trim(coalesce(s.properties->>'licence_num', s.properties->>'Licence Number'))        AS licence_no,
               initcap(trim(coalesce(s.properties->>'licensee_name', s.properties->>'Licensee Name'))) AS licensee,
               lpad(trim(coalesce(s.properties->>'postal_code', s.properties->>'Postal Code')), 6, '0') AS postal,
               ST_SetSRID(ST_MakePoint((g.properties->>'longitude')::float8,
                                       (g.properties->>'latitude')::float8), 4326)::geography AS geog
        FROM bronze.reference_feature s
        JOIN bronze.reference_feature g
          ON g.dataset = 'supermarket_geocode' AND g.properties->>'status' = 'ok'
         AND g.properties->>'key' = trim(coalesce(s.properties->>'licence_num', s.properties->>'Licence Number'))
        WHERE s.dataset = 'supermarket') x
    WHERE licence_no IS NOT NULL
    ORDER BY licence_no;

    INSERT INTO silver.amenity_reject (dataset, source_key, name, reason, raw)
    SELECT 'supermarket', 'supermarket:' || licence_no, licensee,
           'location outside Singapore: ' || ST_AsText(geog::geometry), NULL
    FROM smk WHERE NOT silver.in_singapore(geog::geometry);

    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT 'supermarket', 'supermarket:' || licence_no, licensee, geog FROM smk
    WHERE silver.in_singapore(geog::geometry)
    ON CONFLICT (source_key) DO NOTHING;

    INSERT INTO silver.supermarket (amenity_id, licence_no, postal_code)
    SELECT a.amenity_id, s.licence_no, CASE WHEN s.postal ~ '^[0-9]{6}$' THEN s.postal END
    FROM smk s JOIN silver.amenity a ON a.source_key = 'supermarket:' || s.licence_no;

    ANALYZE silver.amenity, silver.mrt_exit, silver.school, silver.hawker_centre, silver.park,
            silver.clinic, silver.preschool, silver.supermarket;
    RAISE NOTICE 'silver.load_amenities: % MRT/LRT exits, % schools, % hawker centres, % parks, '
                 '% clinics, % pre-schools, % supermarkets',
        (SELECT count(*) FROM silver.mrt_exit), (SELECT count(*) FROM silver.school),
        (SELECT count(*) FROM silver.hawker_centre), (SELECT count(*) FROM silver.park),
        (SELECT count(*) FROM silver.clinic), (SELECT count(*) FROM silver.preschool),
        (SELECT count(*) FROM silver.supermarket);
    IF EXISTS (SELECT 1 FROM silver.amenity_reject) THEN
        RAISE NOTICE 'silver.load_amenities: % set aside (see silver.amenity_reject)',
            (SELECT string_agg(n || ' ' || dataset, ', ') FROM
               (SELECT dataset, count(*) AS n FROM silver.amenity_reject GROUP BY dataset) x);
    END IF;
END;
$$;

REVOKE EXECUTE ON PROCEDURE silver.load_amenities() FROM PUBLIC;

COMMIT;
