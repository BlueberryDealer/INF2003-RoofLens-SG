-- 012: bronze table for reference datasets (amenities and similar)
--
-- One generic table instead of one per dataset: GeoJSON features and CSV rows
-- are stored exactly as received, properties and geometry as JSON documents.
-- We don't yet know each file's exact fields, so bronze must not assume them;
-- silver extracts the fields once profiling (analysis/05) shows what they are.
--
--   python scripts/etl/load_bronze_reference.py <dataset> <file>

BEGIN;

CREATE TABLE bronze.reference_feature (
    dataset     TEXT    NOT NULL,          -- e.g. 'hawker', 'mrt_exit', 'park', 'school'
    properties  JSONB   NOT NULL,          -- GeoJSON properties, or a CSV row as {column: value}
    geometry    JSONB,                     -- GeoJSON geometry; NULL for CSV rows
    _load_id    BIGINT  NOT NULL REFERENCES bronze.load_log (load_id) ON DELETE CASCADE,
    _row_num    INTEGER NOT NULL,
    PRIMARY KEY (_load_id, _row_num)
);

CREATE INDEX ON bronze.reference_feature (dataset);

COMMIT;
