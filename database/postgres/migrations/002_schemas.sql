-- 002: medallion layers as Postgres schemas
--
-- A schema is a namespace inside one database. Using one per layer means
--   * a table's layer is visible in its name: bronze.resale_raw, silver.block
--   * we can GRANT per layer later (e.g. the app role reads gold, never bronze)
--   * one connection can still JOIN across layers when the ETL needs to

CREATE SCHEMA IF NOT EXISTS bronze;   -- raw data exactly as downloaded
CREATE SCHEMA IF NOT EXISTS silver;   -- cleaned, typed, normalised (BCNF), constrained
CREATE SCHEMA IF NOT EXISTS gold;     -- denormalised, query-shaped (star schema, materialized views)

COMMENT ON SCHEMA bronze IS 'Raw ingested data, all TEXT, never modified after load';
COMMENT ON SCHEMA silver IS 'Cleaned, typed and normalised core data with full integrity constraints';
COMMENT ON SCHEMA gold   IS 'Denormalised read models for analytics and the app';
