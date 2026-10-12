-- 004: silver layer for HDB resale transactions (snowflake, BCNF)
--
-- Every structural choice here is backed by a profiling result
-- (database/postgres/analysis/01 and 02):
--
--   street -> town holds (0 violations, 597 streets)   => town lives on street, not block
--   (block, street) -> lease year FAILS for 3 addresses => a block is a BUILDING:
--        identity = (street, block_no, lease_commence_year)
--   flat_model -/-> flat_type (11 models span types)    => two independent dimensions
--   remaining_lease = 99 - (sale yr - lease yr) +/-1    => derived, computed in a view, not stored
--   'month' = approval date before Mar 2012, registration date after.
--        sale_month -> date_basis, and sale_month is not a key, so storing
--        date_basis on the fact table would violate BCNF => computed in the view
--   Lineage (source file name) repeated on ~1M rows cost ~190 MB in v1 of this
--        migration => normalised into its own source_file dimension

-- ---------------------------------------------------------------- dimensions

CREATE TABLE silver.town (
    town_id    SMALLSERIAL PRIMARY KEY,
    town_name  TEXT NOT NULL UNIQUE
);

CREATE TABLE silver.street (
    street_id    SERIAL   PRIMARY KEY,
    street_name  TEXT     NOT NULL UNIQUE,
    town_id      SMALLINT NOT NULL REFERENCES silver.town (town_id)
);

CREATE TABLE silver.block (
    block_id             SERIAL   PRIMARY KEY,
    street_id            INTEGER  NOT NULL REFERENCES silver.street (street_id),
    block_no             TEXT     NOT NULL,                  -- TEXT: blocks like '406A' exist
    lease_commence_year  SMALLINT NOT NULL CHECK (lease_commence_year BETWEEN 1960 AND 2100),
    -- One address can host two buildings over time (e.g. 21 Teban Gdns Rd: 1978 and 2013),
    -- so the lease year is part of the building's natural key.
    UNIQUE (street_id, block_no, lease_commence_year)
);

CREATE TABLE silver.flat_type (
    flat_type_id  SMALLSERIAL PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE                     -- 7 values after cleaning
);

CREATE TABLE silver.flat_model (
    flat_model_id  SMALLSERIAL PRIMARY KEY,
    name           TEXT NOT NULL UNIQUE                    -- 21 values after cleaning
);

-- Lineage dimension: one row per source CSV. Stores the file NAME (stable
-- across reloads) rather than bronze's load_id (which changes on every reload).
CREATE TABLE silver.source_file (
    source_file_id  SMALLSERIAL PRIMARY KEY,
    file_name       TEXT NOT NULL UNIQUE
);

-- ---------------------------------------------------------------- fact

CREATE TABLE silver.resale_transaction (
    txn_id          BIGSERIAL     PRIMARY KEY,
    block_id        INTEGER       NOT NULL REFERENCES silver.block (block_id),
    flat_type_id    SMALLINT      NOT NULL REFERENCES silver.flat_type (flat_type_id),
    flat_model_id   SMALLINT      NOT NULL REFERENCES silver.flat_model (flat_model_id),

    sale_month      DATE          NOT NULL CHECK (extract(day FROM sale_month) = 1),
    storey_low      SMALLINT      NOT NULL CHECK (storey_low >= 1),
    storey_high     SMALLINT      NOT NULL,
    floor_area_sqm  NUMERIC(6,1)  NOT NULL CHECK (floor_area_sqm > 0 AND floor_area_sqm < 400),
    resale_price    NUMERIC(12,2) NOT NULL CHECK (resale_price > 0),

    -- Generated column: always consistent with its inputs, can never be stale.
    -- nullif() so a zero area is reported by the CHECK above, not as a division error.
    price_per_sqm   NUMERIC(10,2) GENERATED ALWAYS AS (round(resale_price / nullif(floor_area_sqm, 0), 2)) STORED,

    -- Identical-looking rows are kept: without unit numbers we cannot tell a true
    -- duplicate from two identical flats selling in the same month.
    is_possible_duplicate BOOLEAN NOT NULL DEFAULT false,

    -- Lineage back to the exact bronze line this row came from.
    source_file_id  SMALLINT      NOT NULL REFERENCES silver.source_file (source_file_id),
    source_row_num  INTEGER       NOT NULL,

    CHECK (storey_high >= storey_low),
    UNIQUE (source_file_id, source_row_num)
);
-- Deliberately NO secondary indexes yet. The benchmark phase adds them one at a
-- time so we can measure each index's effect with EXPLAIN ANALYZE.

-- ---------------------------------------------------------------- data corrections

-- Corrections are rules matched on business values, not row ids, so they keep
-- working after bronze is reloaded. Every correction carries its evidence.
CREATE TABLE silver.data_correction (
    correction_id  SERIAL PRIMARY KEY,
    block_no       TEXT NOT NULL,
    street_name    TEXT NOT NULL,
    field          TEXT NOT NULL CHECK (field IN ('lease_commence_date')),
    old_value      TEXT NOT NULL,
    new_value      TEXT NOT NULL,
    reason         TEXT NOT NULL,
    UNIQUE (block_no, street_name, field, old_value)
);

INSERT INTO silver.data_correction (block_no, street_name, field, old_value, new_value, reason) VALUES
('37', 'TEBAN GDNS RD', 'lease_commence_date', '1981', '1966',
 'Single sale (Jan 2025) inside a run of 20 sales (2004-2026) recorded as 1966. '
 'Its own remaining_lease (40 years) matches 1966, not 1981 (diff -15).'),
('114', 'JURONG EAST ST 13', 'lease_commence_date', '1981', '1982',
 'Same building: 1981 on all sales to Oct 2014, 1982 on all sales from Apr 2015, same flat types. '
 'Judgement call: newer HDB records are taken as authoritative.');

-- ---------------------------------------------------------------- reconstruction view

-- Joins the snowflake back into one wide row per transaction.
-- Derived attributes (Week 2) are computed here, never stored:
--   date_basis            (determined by sale_month)
--   remaining_lease_years (determined by sale_month + lease_commence_year)
CREATE VIEW silver.v_resale_detail AS
SELECT t.txn_id,
       t.sale_month,
       CASE WHEN t.sale_month < DATE '2012-03-01' THEN 'approval' ELSE 'registration' END AS date_basis,
       tw.town_name,
       s.street_name,
       b.block_no,
       b.lease_commence_year,
       99 - (extract(year FROM t.sale_month)::int - b.lease_commence_year) AS remaining_lease_years,
       ft.name  AS flat_type,
       fm.name  AS flat_model,
       t.storey_low,
       t.storey_high,
       t.floor_area_sqm,
       t.resale_price,
       t.price_per_sqm,
       t.is_possible_duplicate,
       sf.file_name AS source_file,
       t.source_row_num
FROM silver.resale_transaction t
JOIN silver.block      b  ON b.block_id       = t.block_id
JOIN silver.street     s  ON s.street_id      = b.street_id
JOIN silver.town       tw ON tw.town_id       = s.town_id
JOIN silver.flat_type  ft ON ft.flat_type_id  = t.flat_type_id
JOIN silver.flat_model fm ON fm.flat_model_id = t.flat_model_id
JOIN silver.source_file sf ON sf.source_file_id = t.source_file_id;
