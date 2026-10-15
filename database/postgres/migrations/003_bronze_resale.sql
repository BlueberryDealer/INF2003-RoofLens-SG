-- 003: bronze layer for HDB resale transactions
--
-- Design rules for bronze:
--   1. Every data column is TEXT. Bronze must accept every row the source
--      gives us, including malformed ones. Type casting happens in silver,
--      where a bad value can be rejected *with a reason* instead of the
--      whole load failing on row 412,077.
--   2. Bronze is append-only. We never UPDATE or "fix" a raw row; fixes are
--      silver's job. That way we can always re-derive silver from bronze.
--   3. Every row carries lineage: which file, which line, when loaded.

-- One row per file load, so we can show exactly what was ingested and when.
CREATE TABLE IF NOT EXISTS bronze.load_log (
    load_id      BIGSERIAL   PRIMARY KEY,
    source_file  TEXT        NOT NULL,
    file_sha256  TEXT        NOT NULL,   -- detects if a file changed between downloads
    row_count    INTEGER     NOT NULL,
    loaded_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Column names match the data.gov.sg CSV headers exactly.
-- remaining_lease only exists in the newer files (2015 onwards), so older
-- files leave it NULL. That NULL is meaningful: "not provided", not "zero".
CREATE TABLE IF NOT EXISTS bronze.resale_raw (
    month                TEXT,
    town                 TEXT,
    flat_type            TEXT,
    block                TEXT,
    street_name          TEXT,
    storey_range         TEXT,
    floor_area_sqm       TEXT,
    flat_model           TEXT,
    lease_commence_date  TEXT,
    remaining_lease      TEXT,
    resale_price         TEXT,

    -- lineage
    _load_id     BIGINT  NOT NULL REFERENCES bronze.load_log (load_id) ON DELETE CASCADE,
    _row_num     INTEGER NOT NULL,      -- line number within the source file (1 = first data row)

    -- Hash of the business columns. Two rows with the same hash are exact
    -- duplicates. We do NOT dedupe here (two identical flats can genuinely
    -- sell in the same month at the same price); silver decides.
    -- remaining_lease is left out on purpose: it is derivable from
    -- lease_commence_date + month, and only some files have it.
    _row_hash    TEXT GENERATED ALWAYS AS (
        md5(
            coalesce(month, '')              || '|' || coalesce(town, '')         || '|' ||
            coalesce(flat_type, '')          || '|' || coalesce(block, '')        || '|' ||
            coalesce(street_name, '')        || '|' || coalesce(storey_range, '') || '|' ||
            coalesce(floor_area_sqm, '')     || '|' || coalesce(flat_model, '')   || '|' ||
            coalesce(lease_commence_date,'') || '|' || coalesce(resale_price, '')
        )
    ) STORED,

    PRIMARY KEY (_load_id, _row_num)
);

COMMENT ON TABLE bronze.resale_raw IS
    'HDB resale flat prices from data.gov.sg, loaded verbatim. One row per CSV line.';
