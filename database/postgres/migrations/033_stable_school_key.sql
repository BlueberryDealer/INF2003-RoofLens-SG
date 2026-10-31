-- 033: refer to a school by a key that survives reloads
--
-- silver.load_amenities() rebuilds silver.amenity with TRUNCATE ... RESTART
-- IDENTITY, so amenity ids change on every reload. The "near a primary school"
-- filter (029) is stored in saved searches and shared links, so it must not use
-- that id: after the next reload "school 1234" would be a different school.
-- The view now also gives each school's source_key (from the MOE file: postal code
-- + name), which is the same on every load; the API takes that key and looks up
-- the current id at query time.

BEGIN;

CREATE OR REPLACE VIEW silver.v_primary_school AS
SELECT a.amenity_id AS school_id, a.name, a.source_key AS school_key
FROM silver.amenity a JOIN silver.school s USING (amenity_id)
WHERE s.is_primary;

COMMIT;
