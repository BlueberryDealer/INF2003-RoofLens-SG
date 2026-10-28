-- 030: three more kinds of amenity: CHAS clinics, pre-schools and supermarkets
--
-- They join the amenity ISA hierarchy (013) as three new disjoint subtypes, so the
-- same spatial index, nearest-distance table and ranking serve them:
--     silver.amenity  ->  mrt_exit | school | hawker_centre | park           (013)
--                         | clinic | preschool | supermarket                 (030)
--
--   data/raw/amenities/CHASClinics.geojson        load as 'clinic'       (MOH, data.gov.sg)
--   data/raw/amenities/PreSchoolsLocation.geojson load as 'preschool'    (ECDA, data.gov.sg)
--   data/raw/amenities/ListofSupermarketLicences.csv  load as 'supermarket' (NEA, data.gov.sg)
--     + data/processed/geocoded_supermarkets.csv  load as 'supermarket_geocode'
--   then CALL silver.load_amenities(); CALL gold.refresh_amenity_nearest();
--
-- data.gov.sg ships the two GeoJSON files as converted KML: every field sits in an
-- HTML table inside the 'Description' property. silver.geo_attr() reads a field
-- either way (a plain property, or a row of that table), so both versions of a
-- file load the same.
--
-- rank_blocks() gains three weights at the end (w_clinic, w_preschool,
-- w_supermarket; default 1 like the others); its output columns are unchanged.

BEGIN;

-- ---------------------------------------------------------------- reading KML-style properties

CREATE OR REPLACE FUNCTION silver.geo_attr(p JSONB, key TEXT) RETURNS TEXT
LANGUAGE sql IMMUTABLE AS $$
    SELECT nullif(trim(replace(replace(coalesce(
               p->>key,
               substring(p->>'Description' FROM '<th>' || key || '</th>\s*<td>([^<]*)</td>')),
           '&amp;', '&'), '&#39;', '''')), '')
$$;
COMMENT ON FUNCTION silver.geo_attr IS
  'A field of a data.gov.sg feature: the property itself, or the matching row of the HTML table in Description (KML conversions).';

-- ---------------------------------------------------------------- three new subtypes

ALTER TABLE silver.amenity DROP CONSTRAINT amenity_amenity_type_check;
ALTER TABLE silver.amenity ADD CONSTRAINT amenity_amenity_type_check CHECK (amenity_type IN
    ('mrt_exit', 'school', 'hawker', 'park', 'clinic', 'preschool', 'supermarket'));

CREATE TABLE silver.clinic (
    amenity_id    INTEGER PRIMARY KEY,
    amenity_type  TEXT NOT NULL DEFAULT 'clinic' CHECK (amenity_type = 'clinic'),
    hci_code      TEXT,                                -- MOH licence code
    programmes    TEXT[] NOT NULL DEFAULT '{}',        -- e.g. {CHAS, CDMP}: a multi-valued attribute
    postal_code   TEXT CHECK (postal_code ~ '^[0-9]{6}$'),
    FOREIGN KEY (amenity_id, amenity_type) REFERENCES silver.amenity (amenity_id, amenity_type) ON DELETE CASCADE
);

CREATE TABLE silver.preschool (
    amenity_id    INTEGER PRIMARY KEY,
    amenity_type  TEXT NOT NULL DEFAULT 'preschool' CHECK (amenity_type = 'preschool'),
    centre_code   TEXT,                                -- ECDA centre code
    FOREIGN KEY (amenity_id, amenity_type) REFERENCES silver.amenity (amenity_id, amenity_type) ON DELETE CASCADE
);

CREATE TABLE silver.supermarket (
    amenity_id    INTEGER PRIMARY KEY,
    amenity_type  TEXT NOT NULL DEFAULT 'supermarket' CHECK (amenity_type = 'supermarket'),
    licence_no    TEXT NOT NULL UNIQUE,                -- NEA licence number
    postal_code   TEXT CHECK (postal_code ~ '^[0-9]{6}$'),
    FOREIGN KEY (amenity_id, amenity_type) REFERENCES silver.amenity (amenity_id, amenity_type) ON DELETE CASCADE
);

GRANT SELECT ON silver.clinic, silver.preschool, silver.supermarket TO rooflens_app;

ALTER TABLE gold.block_amenity_nearest DROP CONSTRAINT block_amenity_nearest_amenity_type_check;
ALTER TABLE gold.block_amenity_nearest ADD CONSTRAINT block_amenity_nearest_amenity_type_check CHECK (amenity_type IN
    ('mrt', 'school', 'hawker', 'park', 'clinic', 'preschool', 'supermarket'));

-- ---------------------------------------------------------------- loading (013's procedure + the new types)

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

    -- CHAS clinics (MOH) and pre-schools (ECDA): GeoJSON, read with silver.geo_attr()
    -- because data.gov.sg ships them as KML-style features (fields inside 'Description').
    -- DISTINCT ON + ON CONFLICT: the same clinic can appear twice in the source.
    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT DISTINCT ON (k) 'clinic', k, coalesce(silver.geo_attr(properties, 'HCI_NAME'), 'Clinic'),
           ST_Force2D(ST_SetSRID(ST_GeomFromGeoJSON(geometry::text), 4326))::geography
    FROM (SELECT 'clinic:' || coalesce(silver.geo_attr(properties, 'HCI_CODE'), properties->>'Name') AS k, *
          FROM bronze.reference_feature WHERE dataset = 'clinic') r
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

    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT DISTINCT ON (k) 'preschool', k, coalesce(silver.geo_attr(properties, 'CENTRE_NAME'), 'Pre-school'),
           ST_Force2D(ST_SetSRID(ST_GeomFromGeoJSON(geometry::text), 4326))::geography
    FROM (SELECT 'preschool:' || coalesce(silver.geo_attr(properties, 'CENTRE_CODE'), properties->>'Name') AS k, *
          FROM bronze.reference_feature WHERE dataset = 'preschool') r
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
    SELECT DISTINCT ON (trim(s.properties->>'Licence Number'))
           trim(s.properties->>'Licence Number')                              AS licence_no,
           initcap(trim(s.properties->>'Licensee Name'))                      AS licensee,
           lpad(trim(s.properties->>'Postal Code'), 6, '0')                   AS postal,
           ST_SetSRID(ST_MakePoint((g.properties->>'longitude')::float8,
                                   (g.properties->>'latitude')::float8), 4326)::geography AS geog
    FROM bronze.reference_feature s
    JOIN bronze.reference_feature g
      ON g.dataset = 'supermarket_geocode' AND g.properties->>'status' = 'ok'
     AND g.properties->>'key' = trim(s.properties->>'Licence Number')
    WHERE s.dataset = 'supermarket'
    ORDER BY trim(s.properties->>'Licence Number');

    INSERT INTO silver.amenity (amenity_type, source_key, name, geog)
    SELECT 'supermarket', 'supermarket:' || licence_no, licensee, geog FROM smk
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
END;
$$;

-- What the ranking counts as each kind of amenity (all clinics, pre-schools and supermarkets).
CREATE OR REPLACE VIEW silver.v_ranked_amenity AS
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
FROM silver.amenity a JOIN silver.park p USING (amenity_id) WHERE p.area_ha >= 1
UNION ALL
SELECT a.amenity_id, 'clinic', a.name, a.geog FROM silver.amenity a WHERE a.amenity_type = 'clinic'
UNION ALL
SELECT a.amenity_id, 'preschool', a.name, a.geog FROM silver.amenity a WHERE a.amenity_type = 'preschool'
UNION ALL
SELECT a.amenity_id, 'supermarket', a.name, a.geog FROM silver.amenity a WHERE a.amenity_type = 'supermarket';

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
    CROSS JOIN (VALUES ('mrt'), ('school'), ('hawker'), ('park'),
                       ('clinic'), ('preschool'), ('supermarket')) AS t(rank_type)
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

REVOKE EXECUTE ON PROCEDURE silver.load_amenities(), gold.refresh_amenity_nearest() FROM PUBLIC;

-- ---------------------------------------------------------------- ranking: three more factors

DROP FUNCTION IF EXISTS gold.rank_blocks(TEXT, NUMERIC, INTEGER, TEXT[], INTEGER,
    NUMERIC, NUMERIC, NUMERIC, NUMERIC, NUMERIC, NUMERIC, NUMERIC, INTEGER, INTEGER, NUMERIC,
    SMALLINT[], NUMERIC, NUMERIC, INTEGER, INTEGER, BOOLEAN);

CREATE FUNCTION gold.rank_blocks(
    p_flat_type        TEXT,             -- NULL = all flat types
    p_budget_max       NUMERIC,
    p_min_lease        INTEGER DEFAULT 0,
    p_towns            TEXT[]  DEFAULT NULL,
    p_hub_id           INTEGER DEFAULT NULL,
    w_affordability    NUMERIC DEFAULT 1,
    w_commute          NUMERIC DEFAULT 1,
    w_mrt              NUMERIC DEFAULT 1,
    w_schools          NUMERIC DEFAULT 1,
    w_food             NUMERIC DEFAULT 1,
    w_green            NUMERIC DEFAULT 1,
    w_lease            NUMERIC DEFAULT 1,
    p_min_txns         INTEGER DEFAULT 3,
    p_limit            INTEGER DEFAULT 20,
    p_budget_min       NUMERIC DEFAULT 0,
    -- "More filters" (migration 029), all off by default
    p_floor_bands      SMALLINT[] DEFAULT NULL,   -- 1 = floors 1-5, 2 = 6-10, ... 7 = above 30
    p_area_min         NUMERIC DEFAULT NULL,      -- median floor area (sqm) of recent sales
    p_area_max         NUMERIC DEFAULT NULL,
    p_school_id        INTEGER DEFAULT NULL,      -- silver.amenity id of a primary school
    p_school_m         INTEGER DEFAULT 1000,      -- ... within this many metres (1 km / 2 km)
    p_for_sale         BOOLEAN DEFAULT false,     -- only flats listed for sale now
    -- three more amenity factors (migration 030)
    w_clinic           NUMERIC DEFAULT 1,
    w_preschool        NUMERIC DEFAULT 1,
    w_supermarket      NUMERIC DEFAULT 1
)
RETURNS TABLE (
    rank             BIGINT,
    block_id         INTEGER,
    town             TEXT,
    address          TEXT,
    txn_count        BIGINT,
    median_price     NUMERIC,
    premium_pct      NUMERIC,
    remaining_lease  INTEGER,
    total_score      NUMERIC,
    scores           JSONB,
    strengths        TEXT[],
    weakness         TEXT,
    missing          TEXT[],
    flat_type        TEXT,
    commute_min      SMALLINT,         -- estimated minutes to p_hub_id; NULL without a hub
    median_area      NUMERIC,          -- median floor area (sqm) of the recent sales
    floor_bands      SMALLINT[],       -- floor bands sold in the last 24 months
    chosen_school_m  INTEGER,          -- metres to p_school_id; NULL without one
    for_sale         BIGINT            -- listings of this flat type on the market now
)
LANGUAGE sql STABLE
AS $$
WITH
w AS (
    SELECT CASE WHEN tot = 0 THEN 1 ELSE wa END AS wa, CASE WHEN tot = 0 THEN 1 ELSE wc END AS wc,
           CASE WHEN tot = 0 THEN 1 ELSE wm END AS wm, CASE WHEN tot = 0 THEN 1 ELSE ws END AS ws,
           CASE WHEN tot = 0 THEN 1 ELSE wf END AS wf, CASE WHEN tot = 0 THEN 1 ELSE wg END AS wg,
           CASE WHEN tot = 0 THEN 1 ELSE wl END AS wl,
           CASE WHEN tot = 0 THEN 1 ELSE wcl END AS wcl, CASE WHEN tot = 0 THEN 1 ELSE wps END AS wps,
           CASE WHEN tot = 0 THEN 1 ELSE wsm END AS wsm
    FROM (SELECT greatest(w_affordability, 0) AS wa, greatest(w_commute, 0) AS wc,
                 greatest(w_mrt, 0) AS wm, greatest(w_schools, 0) AS ws,
                 greatest(w_food, 0) AS wf, greatest(w_green, 0) AS wg,
                 greatest(w_lease, 0) AS wl,
                 greatest(w_clinic, 0) AS wcl, greatest(w_preschool, 0) AS wps, greatest(w_supermarket, 0) AS wsm,
                 greatest(w_affordability, 0) + greatest(w_commute, 0) + greatest(w_mrt, 0)
               + greatest(w_schools, 0) + greatest(w_food, 0) + greatest(w_green, 0)
               + greatest(w_lease, 0) + greatest(w_clinic, 0) + greatest(w_preschool, 0)
               + greatest(w_supermarket, 0) AS tot) raw
),
candidates AS (
    SELECT bs.block_id, ft.name AS flat_type, tw.town_name, b.block_no || ' ' || st.street_name AS address,
           bs.txn_count, bs.median_price,
           cp.median_premium_pct                                                       AS premium_pct,
           99 - (extract(year FROM bs.anchor_month)::int - b.lease_commence_year)      AS remaining_lease,
           hc.minutes                                                                   AS commute_min,
           ff.median_area, ff.floor_bands,
           round(sd.d)::int                                                             AS chosen_school_m,
           coalesce(ls.n, 0)                                                            AS for_sale,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'mrt')                    AS mrt_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'school')                 AS school_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'hawker')                 AS hawker_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'park')                   AS park_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'clinic')                 AS clinic_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'preschool')              AS preschool_m,
           max(an.distance_m) FILTER (WHERE an.amenity_type = 'supermarket')            AS market_m
    FROM gold.block_recent_stats bs
    JOIN silver.flat_type ft ON ft.flat_type_id = bs.flat_type_id
    JOIN silver.block     b  ON b.block_id  = bs.block_id
    JOIN silver.street    st ON st.street_id = b.street_id
    JOIN silver.town      tw ON tw.town_id  = st.town_id
    LEFT JOIN gold.block_comparable_premium cp
           ON cp.block_id = bs.block_id AND cp.flat_type_id = bs.flat_type_id
    LEFT JOIN silver.block_hub_commute hc ON hc.block_id = bs.block_id AND hc.hub_id = p_hub_id
    LEFT JOIN gold.block_type_floor_facts ff ON ff.block_id = bs.block_id AND ff.flat_type_id = bs.flat_type_id
    -- distance to the chosen school, only computed when one is chosen
    LEFT JOIN LATERAL (SELECT ST_Distance(al.location, sa.geog) AS d
                       FROM silver.address_location al, silver.amenity sa
                       WHERE p_school_id IS NOT NULL AND sa.amenity_id = p_school_id
                         AND al.street_id = b.street_id AND al.block_no = b.block_no) sd ON true
    -- flats on the market now (open or under offer), only counted when asked for
    LEFT JOIN LATERAL (SELECT count(*) AS n FROM app.listing l
                       WHERE p_for_sale AND l.block_id = bs.block_id AND l.flat_type_id = bs.flat_type_id
                         AND l.status IN ('open', 'under_offer')) ls ON true
    LEFT JOIN gold.block_amenity_nearest an ON an.block_id = bs.block_id
    WHERE (p_flat_type IS NULL OR ft.name = upper(p_flat_type))
      AND bs.txn_count    >= p_min_txns
      AND bs.median_price BETWEEN p_budget_min AND p_budget_max
      AND 99 - (extract(year FROM bs.anchor_month)::int - b.lease_commence_year) >= p_min_lease
      AND (p_towns IS NULL OR tw.town_name = ANY (SELECT upper(x) FROM unnest(p_towns) x))
      AND (p_floor_bands IS NULL OR ff.floor_bands && p_floor_bands)      -- arrays overlap
      AND (p_area_min IS NULL OR ff.median_area >= p_area_min)
      AND (p_area_max IS NULL OR ff.median_area <= p_area_max)
      AND (p_school_id IS NULL OR sd.d <= p_school_m)
      AND (NOT p_for_sale OR ls.n > 0)
    GROUP BY bs.block_id, ft.name, tw.town_name, b.block_no, st.street_name, bs.txn_count,
             bs.median_price, cp.median_premium_pct, bs.anchor_month,
             b.lease_commence_year, hc.minutes, ff.median_area, ff.floor_bands, sd.d, ls.n
),
scored AS (
    SELECT c.*,
      CASE WHEN premium_pct IS NULL THEN 50 WHEN count(premium_pct) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY premium_pct IS NULL ORDER BY premium_pct DESC)
                + 1 - percent_rank() OVER (PARTITION BY premium_pct IS NULL ORDER BY premium_pct ASC)) END AS s_aff,
      CASE WHEN commute_min IS NULL THEN 50 WHEN count(commute_min) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY commute_min IS NULL ORDER BY commute_min DESC)
                + 1 - percent_rank() OVER (PARTITION BY commute_min IS NULL ORDER BY commute_min ASC)) END AS s_com,
      CASE WHEN mrt_m IS NULL THEN 50 WHEN count(mrt_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY mrt_m IS NULL ORDER BY mrt_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY mrt_m IS NULL ORDER BY mrt_m ASC)) END AS s_mrt,
      CASE WHEN school_m IS NULL THEN 50 WHEN count(school_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY school_m IS NULL ORDER BY school_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY school_m IS NULL ORDER BY school_m ASC)) END AS s_sch,
      CASE WHEN hawker_m IS NULL THEN 50 WHEN count(hawker_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY hawker_m IS NULL ORDER BY hawker_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY hawker_m IS NULL ORDER BY hawker_m ASC)) END AS s_food,
      CASE WHEN park_m IS NULL THEN 50 WHEN count(park_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY park_m IS NULL ORDER BY park_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY park_m IS NULL ORDER BY park_m ASC)) END AS s_green,
      CASE WHEN clinic_m IS NULL THEN 50 WHEN count(clinic_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY clinic_m IS NULL ORDER BY clinic_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY clinic_m IS NULL ORDER BY clinic_m ASC)) END AS s_clinic,
      CASE WHEN preschool_m IS NULL THEN 50 WHEN count(preschool_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY preschool_m IS NULL ORDER BY preschool_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY preschool_m IS NULL ORDER BY preschool_m ASC)) END AS s_pre,
      CASE WHEN market_m IS NULL THEN 50 WHEN count(market_m) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY market_m IS NULL ORDER BY market_m DESC)
                + 1 - percent_rank() OVER (PARTITION BY market_m IS NULL ORDER BY market_m ASC)) END AS s_market,
      CASE WHEN remaining_lease IS NULL THEN 50 WHEN count(remaining_lease) OVER () = 1 THEN 100
           ELSE 50 * (percent_rank() OVER (PARTITION BY remaining_lease IS NULL ORDER BY remaining_lease ASC)
                + 1 - percent_rank() OVER (PARTITION BY remaining_lease IS NULL ORDER BY remaining_lease DESC)) END AS s_lease
    FROM candidates c
),
totals AS (
    SELECT s.*, w.*,
           (w.wa * s_aff + w.wc * s_com + w.wm * s_mrt + w.ws * s_sch
          + w.wf * s_food + w.wg * s_green + w.wl * s_lease
          + w.wcl * s_clinic + w.wps * s_pre + w.wsm * s_market)
          / (w.wa + w.wc + w.wm + w.ws + w.wf + w.wg + w.wl + w.wcl + w.wps + w.wsm)   AS total,
           (w.wa + w.wc + w.wm + w.ws + w.wf + w.wg + w.wl + w.wcl + w.wps + w.wsm)    AS wsum
    FROM scored s CROSS JOIN w
)
SELECT
    row_number() OVER (ORDER BY t.total DESC, t.s_aff DESC, t.txn_count DESC, t.block_id, t.flat_type) AS rank,
    t.block_id, t.town_name, t.address, t.txn_count, t.median_price, t.premium_pct,
    t.remaining_lease,
    round(t.total::numeric, 1),
    jsonb_build_object('affordability', round(t.s_aff::numeric), 'commute', round(t.s_com::numeric),
                       'mrt', round(t.s_mrt::numeric), 'schools', round(t.s_sch::numeric),
                       'food', round(t.s_food::numeric), 'green', round(t.s_green::numeric),
                       'lease', round(t.s_lease::numeric), 'clinic', round(t.s_clinic::numeric),
                       'preschool', round(t.s_pre::numeric), 'supermarket', round(t.s_market::numeric)),
    x.strengths, x.weakness, x.missing, t.flat_type, t.commute_min,
    t.median_area, t.floor_bands, t.chosen_school_m, t.for_sale
FROM totals t
CROSS JOIN LATERAL (
    SELECT (array_agg(label ORDER BY contrib DESC) FILTER (WHERE contrib > 0 AND NOT miss))[1:2] AS strengths,
           (array_agg(label ORDER BY contrib ASC)  FILTER (WHERE contrib < 0 AND NOT miss))[1]   AS weakness,
           array_agg(label ORDER BY label)         FILTER (WHERE miss AND wt > 0)               AS missing
    FROM (VALUES
        ('price vs comparable flats', t.wa, t.s_aff,   t.premium_pct     IS NULL),
        ('commute',                   t.wc, t.s_com,   t.commute_min     IS NULL),
        ('MRT access',                t.wm, t.s_mrt,   t.mrt_m           IS NULL),
        ('schools nearby',            t.ws, t.s_sch,   t.school_m        IS NULL),
        ('hawker food nearby',        t.wf, t.s_food,  t.hawker_m        IS NULL),
        ('green space',               t.wg, t.s_green, t.park_m          IS NULL),
        ('remaining lease',           t.wl, t.s_lease, t.remaining_lease IS NULL),
        ('clinics nearby',            t.wcl, t.s_clinic, t.clinic_m      IS NULL),
        ('pre-schools nearby',        t.wps, t.s_pre,    t.preschool_m   IS NULL),
        ('supermarket nearby',        t.wsm, t.s_market, t.market_m      IS NULL)
    ) AS f(label, wt, score, miss)
    CROSS JOIN LATERAL (SELECT wt * (score - 50) / t.wsum AS contrib) c
) x
ORDER BY rank
LIMIT p_limit;
$$;

COMMENT ON FUNCTION gold.rank_blocks IS
  'Ranks (building, flat type) pairs within a price range; p_flat_type NULL = all flat types. Scores 0-100 per factor, weighted. '
  'With p_hub_id, commute uses the estimated minutes in silver.block_hub_commute (migration 028). '
  'Migration 029 adds filters: floor bands, floor area, distance to a primary school, flats for sale. '
  'Migration 030 adds clinics, pre-schools and supermarkets as factors.';

COMMIT;
