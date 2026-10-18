-- 018: user-owned data (the `app` schema) and a least-privilege role for the API
--
-- Why a separate schema: bronze/silver/gold hold INGESTED data, written only by
-- the pipeline. Users, watchlists and saved searches are written by the
-- application, one row at a time. Different writer, different workload, so a
-- different schema with different privileges.
--
-- What this adds:
--   app.app_user      users; email unique case-insensitively; password hashed by
--                     pgcrypto (bcrypt) inside the database
--   app.watchlist     M:N between users and buildings (per flat type), with
--                     attributes on the relationship (target price, note)
--   app.saved_search  named search criteria as JSONB, checked by a CHECK constraint
--   app.v_watchlist_status   watchlist + current median from gold + alert flag
--   rooflens_app      the role the API connects as (password set separately, see
--                     scripts/setup/set_app_password.py; never in a migration)
--
-- Security layers (defence in depth; each one alone would stop a different bug):
--   1. Privileges: the app role can read silver/gold, write only to `app`, and
--      cannot see bronze, run the load procedures, or read password hashes
--      (column-level privileges).
--   2. Row-level security: the API sets app.user_id per transaction; Postgres
--      itself then hides and protects other users' rows, even if an endpoint
--      forgets a WHERE clause.
--   3. Registration and login only through SECURITY DEFINER functions with a
--      pinned search_path, so the API never handles password hashes.
--   4. statement_timeout and a connection limit on the role.
--
-- Also: silver.v_resale_detail gains block_id (appended), needed by the API.

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;          -- crypt(), gen_salt()

CREATE SCHEMA IF NOT EXISTS app;

-- ------------------------------------------------------------------ the app role
-- Roles are cluster-wide and are NOT included in pg_dump, so create it if missing.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rooflens_app') THEN
        CREATE ROLE rooflens_app LOGIN CONNECTION LIMIT 20;
    END IF;
END;
$$;
ALTER ROLE rooflens_app SET statement_timeout = '5s';   -- a runaway query can't hog the server

-- ------------------------------------------------------------------ session user
-- The API runs, inside each transaction:  SELECT set_config('app.user_id', '42', true)
-- Row-level security policies compare against this value.
CREATE OR REPLACE FUNCTION app.current_user_id() RETURNS INTEGER
LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.user_id', true), '')::integer
$$;

-- ------------------------------------------------------------------ tables
CREATE TABLE IF NOT EXISTS app.app_user (
    user_id        INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email          TEXT        NOT NULL
                   CONSTRAINT app_user_email_format CHECK (email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
    display_name   TEXT        NOT NULL
                   CONSTRAINT app_user_display_name_len CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 50),
    password_hash  TEXT        NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Unique on lower(email): "Ann@x.com" and "ann@x.com" are the same account.
-- An expression index, which a plain UNIQUE constraint cannot express.
CREATE UNIQUE INDEX IF NOT EXISTS app_user_email_ci ON app.app_user (lower(email));

CREATE TABLE IF NOT EXISTS app.watchlist (
    user_id       INTEGER  NOT NULL REFERENCES app.app_user (user_id) ON DELETE CASCADE,
    block_id      INTEGER  NOT NULL REFERENCES silver.block (block_id),
    flat_type_id  SMALLINT NOT NULL REFERENCES silver.flat_type (flat_type_id),
    target_price  NUMERIC(12,2) CONSTRAINT watchlist_target_positive CHECK (target_price > 0),
    note          TEXT          CONSTRAINT watchlist_note_len CHECK (char_length(note) <= 500),
    added_at      TIMESTAMPTZ   NOT NULL DEFAULT now(),
    added_median  NUMERIC(12,2),            -- set by trigger: median when added
    PRIMARY KEY (user_id, block_id, flat_type_id)
);

CREATE TABLE IF NOT EXISTS app.saved_search (
    search_id   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     INTEGER     NOT NULL REFERENCES app.app_user (user_id) ON DELETE CASCADE,
    name        TEXT        NOT NULL CONSTRAINT saved_search_name_len CHECK (char_length(btrim(name)) BETWEEN 1 AND 60),
    -- The same parameters /api/search/rank takes; the two required ones must be present.
    params      JSONB       NOT NULL CONSTRAINT saved_search_params_shape CHECK (
                    jsonb_typeof(params) = 'object'
                    AND params ? 'flat_type' AND params ? 'budget_max'
                    AND jsonb_typeof(params -> 'budget_max') = 'number'),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, name)
);

-- ------------------------------------------------------------------ trigger
-- Snapshot the building's current median when it is added to a watchlist, so the
-- view can show "change since you saved it". The database does it, not the API.
CREATE OR REPLACE FUNCTION app.watchlist_snapshot_median() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.added_at := now();
    NEW.added_median := (SELECT s.median_price FROM gold.block_recent_stats s
                         WHERE s.block_id = NEW.block_id AND s.flat_type_id = NEW.flat_type_id);
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS watchlist_snapshot_median ON app.watchlist;
CREATE TRIGGER watchlist_snapshot_median BEFORE INSERT ON app.watchlist
    FOR EACH ROW EXECUTE FUNCTION app.watchlist_snapshot_median();

-- ------------------------------------------------------------------ view
-- security_invoker: the view runs with the CALLER's rights, so row-level
-- security on app.watchlist still applies. (A normal view runs as its owner and
-- would bypass RLS: every user's watchlist would leak through it.)
CREATE OR REPLACE VIEW app.v_watchlist_status WITH (security_invoker = true) AS
SELECT w.user_id, w.block_id, w.flat_type_id,
       ft.name                    AS flat_type,
       b.block_no || ' ' || st.street_name AS address,
       tw.town_name               AS town,
       w.target_price, w.note, w.added_at, w.added_median,
       s.median_price             AS current_median,
       s.txn_count                AS recent_txn_count,
       round((s.median_price - w.added_median) / nullif(w.added_median, 0) * 100, 1) AS change_since_added_pct,
       coalesce(s.median_price <= w.target_price, false) AS alert_triggered
FROM app.watchlist w
JOIN silver.flat_type ft ON ft.flat_type_id = w.flat_type_id
JOIN silver.block     b  ON b.block_id      = w.block_id
JOIN silver.street    st ON st.street_id    = b.street_id
JOIN silver.town      tw ON tw.town_id      = st.town_id
LEFT JOIN gold.block_recent_stats s ON s.block_id = w.block_id AND s.flat_type_id = w.flat_type_id;

-- ------------------------------------------------------------------ registration / login
-- SECURITY DEFINER: runs with the owner's rights, so the app role needs no INSERT
-- on app_user and never reads password_hash. search_path is pinned so a caller
-- can't plant a fake crypt() function ahead of pgcrypto's.
CREATE OR REPLACE FUNCTION app.register_user(p_email TEXT, p_display_name TEXT, p_password TEXT)
RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
    new_id INTEGER;
BEGIN
    IF p_password IS NULL OR char_length(p_password) < 8 THEN
        RAISE EXCEPTION 'password must be at least 8 characters' USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO app.app_user (email, display_name, password_hash)
    VALUES (btrim(p_email), btrim(p_display_name), crypt(p_password, gen_salt('bf', 10)))
    RETURNING user_id INTO new_id;
    RETURN new_id;
END;
$$;

-- Returns the user_id, or NULL for a wrong email/password (same answer for both,
-- so the API can't be used to discover which emails are registered).
CREATE OR REPLACE FUNCTION app.authenticate(p_email TEXT, p_password TEXT)
RETURNS INTEGER
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT u.user_id FROM app.app_user u
    WHERE lower(u.email) = lower(btrim(p_email))
      AND u.password_hash = crypt(p_password, u.password_hash)
$$;

-- ------------------------------------------------------------------ row-level security
ALTER TABLE app.app_user     ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.watchlist    ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.saved_search ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS own_row  ON app.app_user;
DROP POLICY IF EXISTS own_rows ON app.watchlist;
DROP POLICY IF EXISTS own_rows ON app.saved_search;
CREATE POLICY own_row  ON app.app_user     TO rooflens_app
    USING (user_id = app.current_user_id());
CREATE POLICY own_rows ON app.watchlist    TO rooflens_app
    USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id());
CREATE POLICY own_rows ON app.saved_search TO rooflens_app
    USING (user_id = app.current_user_id()) WITH CHECK (user_id = app.current_user_id());

-- ------------------------------------------------------------------ privileges
-- Procedures and functions are executable by PUBLIC by default; take that away
-- for the pipeline's procedures and the auth functions, then grant what the app needs.
REVOKE EXECUTE ON ALL PROCEDURES IN SCHEMA silver, gold FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION app.register_user(TEXT, TEXT, TEXT), app.authenticate(TEXT, TEXT) FROM PUBLIC;

GRANT USAGE ON SCHEMA silver, gold, app TO rooflens_app;              -- no USAGE on bronze
GRANT SELECT ON ALL TABLES IN SCHEMA silver, gold TO rooflens_app;    -- includes views and MVs

GRANT SELECT (user_id, email, display_name, created_at),               -- not password_hash
      UPDATE (display_name),
      DELETE
   ON app.app_user TO rooflens_app;
GRANT SELECT, INSERT, DELETE, UPDATE (target_price, note) ON app.watchlist    TO rooflens_app;
GRANT SELECT, INSERT, DELETE, UPDATE (name, params)       ON app.saved_search TO rooflens_app;
GRANT SELECT ON app.v_watchlist_status TO rooflens_app;
GRANT EXECUTE ON FUNCTION app.register_user(TEXT, TEXT, TEXT), app.authenticate(TEXT, TEXT),
                          app.current_user_id() TO rooflens_app;

-- ------------------------------------------------------------------ v_resale_detail + block_id
-- Same view as 004 with block_id appended (CREATE OR REPLACE VIEW may only add
-- columns at the end). The API filters a building's sales on it.
CREATE OR REPLACE VIEW silver.v_resale_detail AS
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
       t.source_row_num,
       t.block_id
FROM silver.resale_transaction t
JOIN silver.block      b  ON b.block_id       = t.block_id
JOIN silver.street     s  ON s.street_id      = b.street_id
JOIN silver.town       tw ON tw.town_id       = s.town_id
JOIN silver.flat_type  ft ON ft.flat_type_id  = t.flat_type_id
JOIN silver.flat_model fm ON fm.flat_model_id = t.flat_model_id
JOIN silver.source_file sf ON sf.source_file_id = t.source_file_id;
GRANT SELECT ON silver.v_resale_detail TO rooflens_app;

COMMIT;
