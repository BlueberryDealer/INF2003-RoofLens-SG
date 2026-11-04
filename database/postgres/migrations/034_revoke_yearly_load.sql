-- 034: the API role may not run the yearly loader
--
-- 018 revoked EXECUTE on every procedure in silver and gold FROM PUBLIC, but that
-- only covers procedures that existed then. silver.ensure_resale_partitions() (024)
-- and silver.load_resale_year() (027) were created later and kept PostgreSQL's
-- default grant to PUBLIC. rooflens_app was still refused (it has no privileges on
-- bronze or on writing silver), but it should be refused at the door, like the
-- other loaders, not halfway through.

BEGIN;

REVOKE EXECUTE ON PROCEDURE silver.load_resale_year(INTEGER, TEXT, NUMERIC, BIGINT, BIGINT, BIGINT) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION silver.ensure_resale_partitions(INTEGER, INTEGER) FROM PUBLIC;

COMMIT;
