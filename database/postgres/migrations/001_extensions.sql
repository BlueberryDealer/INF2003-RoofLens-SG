-- 001: extensions
-- PostGIS adds geometry/geography types and spatial indexes (GiST).
-- We enable it now so later migrations can use it, even though bronze doesn't.
CREATE EXTENSION IF NOT EXISTS postgis;
