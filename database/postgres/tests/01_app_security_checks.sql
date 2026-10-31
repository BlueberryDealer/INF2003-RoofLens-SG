-- Tests for migration 018: constraints, privileges and row-level security of the
-- `app` schema, run AS the API's role (rooflens_app).
--
-- Run (as the superuser, who switches role inside the script):
--   docker exec -i rooflens-postgres psql -U rooflens -d rooflens -q < database/postgres/tests/01_app_security_checks.sql
--
-- Each test either expects success or expects Postgres to refuse with a specific
-- SQLSTATE (23505 unique, 23503 foreign key, 23514 check, 42501 privilege/RLS).
-- Test users use the domain @test.rooflens and are removed before and after.

\set ON_ERROR_STOP on
SET client_min_messages = warning;

DELETE FROM app.app_user WHERE email LIKE '%@test.rooflens';

CREATE TEMP TABLE t_result (n serial, name text, ok boolean, detail text);
CREATE TEMP TABLE t_ctx (k text PRIMARY KEY, v text);
GRANT INSERT, SELECT ON t_result, t_ctx TO rooflens_app;
GRANT USAGE ON SEQUENCE t_result_n_seq TO rooflens_app;

-- expect(name, sql, sqlstate or NULL for success)
CREATE FUNCTION pg_temp.expect(p_name text, p_sql text, p_state text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    EXECUTE p_sql;
    INSERT INTO t_result (name, ok, detail)
    VALUES (p_name, p_state IS NULL, CASE WHEN p_state IS NULL THEN 'ok' ELSE 'expected ' || p_state || ', but it succeeded' END);
EXCEPTION WHEN OTHERS THEN
    INSERT INTO t_result (name, ok, detail)
    VALUES (p_name, SQLSTATE = coalesce(p_state, '-'), SQLSTATE || ' ' || SQLERRM);
END;
$$;
CREATE FUNCTION pg_temp.check(p_name text, p_cond boolean, p_detail text) RETURNS void
LANGUAGE sql AS $$ INSERT INTO t_result (name, ok, detail) VALUES (p_name, coalesce(p_cond, false), p_detail) $$;
GRANT EXECUTE ON FUNCTION pg_temp.expect(text, text, text), pg_temp.check(text, boolean, text) TO rooflens_app;

-- A building + flat type that has recent sales (so the trigger has a median to snapshot).
INSERT INTO t_ctx SELECT 'block', block_id::text FROM gold.block_recent_stats ORDER BY block_id, flat_type_id LIMIT 1;
INSERT INTO t_ctx SELECT 'ft', flat_type_id::text FROM gold.block_recent_stats ORDER BY block_id, flat_type_id LIMIT 1;

\o /dev/null
SET ROLE rooflens_app;

-- ------------------------------------------------------------------ registration and login
INSERT INTO t_ctx VALUES ('a', app.register_user('ann@test.rooflens', 'Ann', 'correct horse 1')::text);
INSERT INTO t_ctx VALUES ('b', app.register_user('bob@test.rooflens', 'Bob', 'correct horse 2')::text);
SELECT pg_temp.check('register returns ids', (SELECT count(*) FROM t_ctx WHERE k IN ('a','b') AND v IS NOT NULL) = 2, 'two users');
SELECT pg_temp.expect('duplicate email, different case -> 23505',
    $$SELECT app.register_user('ANN@test.rooflens', 'Ann2', 'whatever123')$$, '23505');
SELECT pg_temp.expect('malformed email -> 23514',
    $$SELECT app.register_user('not-an-email', 'X', 'whatever123')$$, '23514');
SELECT pg_temp.expect('password under 8 chars -> 23514',
    $$SELECT app.register_user('cat@test.rooflens', 'Cat', 'short')$$, '23514');
SELECT pg_temp.check('login with right password',
    app.authenticate('Ann@Test.Rooflens', 'correct horse 1') = (SELECT v::int FROM t_ctx WHERE k = 'a'), 'case-insensitive email');
SELECT pg_temp.check('login with wrong password -> NULL',
    app.authenticate('ann@test.rooflens', 'wrong password') IS NULL, 'no user id');
SELECT pg_temp.check('login with unknown email -> NULL (same answer)',
    app.authenticate('nobody@test.rooflens', 'whatever') IS NULL, 'no user id');

-- ------------------------------------------------------------------ column and table privileges
SELECT pg_temp.expect('cannot read password_hash -> 42501',
    $$SELECT password_hash FROM app.app_user$$, '42501');
SELECT pg_temp.expect('cannot insert users directly -> 42501',
    $$INSERT INTO app.app_user (email, display_name, password_hash) VALUES ('x@test.rooflens','X','x')$$, '42501');
SELECT pg_temp.expect('cannot change email -> 42501',
    $$UPDATE app.app_user SET email = 'z@test.rooflens'$$, '42501');
SELECT pg_temp.expect('cannot read bronze -> 42501',
    $$SELECT 1 FROM bronze.resale_raw LIMIT 1$$, '42501');
SELECT pg_temp.expect('cannot write silver -> 42501',
    $$INSERT INTO silver.town (town_name) VALUES ('NOWHERE')$$, '42501');
SELECT pg_temp.expect('cannot run the load procedure -> 42501',
    $$CALL silver.load_resale()$$, '42501');
SELECT pg_temp.check('cannot run the yearly load, remove a year or run the other loaders (no EXECUTE)',
    NOT has_function_privilege('rooflens_app', 'silver.load_resale_year(integer,text,numeric,bigint,bigint,bigint)', 'EXECUTE')
    AND NOT has_function_privilege('rooflens_app', 'silver.ensure_resale_partitions(integer,integer)', 'EXECUTE')
    AND NOT has_function_privilege('rooflens_app', 'silver.remove_resale_year(integer,boolean,bigint,text)', 'EXECUTE')
    AND NOT has_function_privilege('rooflens_app', 'silver.load_amenities()', 'EXECUTE')
    AND NOT has_function_privilege('rooflens_app', 'silver.load_hub_commute()', 'EXECUTE')
    AND NOT has_function_privilege('rooflens_app', 'gold.refresh(boolean)', 'EXECUTE'), 'a loader is executable');
SELECT pg_temp.expect('can call the ranking function',
    $$SELECT count(*) FROM gold.rank_blocks('4 ROOM', 600000)$$, NULL);

-- ------------------------------------------------------------------ row-level security, no user set
SELECT pg_temp.check('without app.user_id, no users visible',
    (SELECT count(*) FROM app.app_user) = 0, 'RLS hides all rows');
SELECT pg_temp.expect('without app.user_id, cannot add to a watchlist -> 42501',
    format($$INSERT INTO app.watchlist (user_id, block_id, flat_type_id) VALUES (%s, %s, %s)$$,
           (SELECT v FROM t_ctx WHERE k='a'), (SELECT v FROM t_ctx WHERE k='block'), (SELECT v FROM t_ctx WHERE k='ft')),
    '42501');

-- ------------------------------------------------------------------ as Ann
SELECT set_config('app.user_id', (SELECT v FROM t_ctx WHERE k = 'a'), false);
SELECT pg_temp.check('Ann sees only herself', (SELECT count(*) FROM app.app_user) = 1, 'one row');
SELECT pg_temp.expect('Ann adds a building to her watchlist',
    format($$INSERT INTO app.watchlist (user_id, block_id, flat_type_id, target_price, note) VALUES (%s, %s, %s, 10000000, 'near parents')$$,
           (SELECT v FROM t_ctx WHERE k='a'), (SELECT v FROM t_ctx WHERE k='block'), (SELECT v FROM t_ctx WHERE k='ft')),
    NULL);
SELECT pg_temp.check('trigger snapshot the median', (SELECT added_median IS NOT NULL FROM app.watchlist), 'added_median set by the database');
SELECT pg_temp.check('view: alert fires when median <= target',
    (SELECT alert_triggered FROM app.v_watchlist_status), 'target 10,000,000');
SELECT pg_temp.expect('same building twice -> 23505',
    format($$INSERT INTO app.watchlist (user_id, block_id, flat_type_id) VALUES (%s, %s, %s)$$,
           (SELECT v FROM t_ctx WHERE k='a'), (SELECT v FROM t_ctx WHERE k='block'), (SELECT v FROM t_ctx WHERE k='ft')),
    '23505');
SELECT pg_temp.expect('unknown building -> 23503',
    format($$INSERT INTO app.watchlist (user_id, block_id, flat_type_id) VALUES (%s, -1, %s)$$,
           (SELECT v FROM t_ctx WHERE k='a'), (SELECT v FROM t_ctx WHERE k='ft')),
    '23503');
SELECT pg_temp.expect('negative target price -> 23514',
    $$UPDATE app.watchlist SET target_price = -5$$, '23514');
SELECT pg_temp.expect('Ann cannot add to Bob''s watchlist -> 42501',
    format($$INSERT INTO app.watchlist (user_id, block_id, flat_type_id) VALUES (%s, %s, %s)$$,
           (SELECT v FROM t_ctx WHERE k='b'), (SELECT v FROM t_ctx WHERE k='block'), (SELECT v FROM t_ctx WHERE k='ft')),
    '42501');
SELECT pg_temp.expect('saved search without budget -> 23514',
    format($$INSERT INTO app.saved_search (user_id, name, params) VALUES (%s, 'x', '{"flat_type": "4 ROOM"}')$$,
           (SELECT v FROM t_ctx WHERE k='a')), '23514');
SELECT pg_temp.expect('saved search with valid params',
    format($$INSERT INTO app.saved_search (user_id, name, params) VALUES (%s, 'Tampines 4-room', '{"flat_type": "4 ROOM", "budget_max": 600000}')$$,
           (SELECT v FROM t_ctx WHERE k='a')), NULL);
SELECT pg_temp.expect('same search name twice -> 23505',
    format($$INSERT INTO app.saved_search (user_id, name, params) VALUES (%s, 'Tampines 4-room', '{"flat_type": "5 ROOM", "budget_max": 1}')$$,
           (SELECT v FROM t_ctx WHERE k='a')), '23505');

-- ------------------------------------------------------------------ as Bob
SELECT set_config('app.user_id', (SELECT v FROM t_ctx WHERE k = 'b'), false);
SELECT pg_temp.check('Bob cannot see Ann''s watchlist', (SELECT count(*) FROM app.watchlist) = 0, 'table');
SELECT pg_temp.check('...nor through the view', (SELECT count(*) FROM app.v_watchlist_status) = 0, 'security_invoker view');
SELECT pg_temp.check('...nor her saved searches', (SELECT count(*) FROM app.saved_search) = 0, 'table');
UPDATE app.watchlist SET note = 'hacked';      -- no WHERE: a buggy endpoint
DELETE FROM app.watchlist;
DELETE FROM app.app_user;

-- ------------------------------------------------------------------ back to Ann
SELECT set_config('app.user_id', (SELECT v FROM t_ctx WHERE k = 'a'), false);
SELECT pg_temp.check('Bob''s UPDATE/DELETE without WHERE did not touch Ann''s row',
    (SELECT note FROM app.watchlist) = 'near parents', 'RLS on UPDATE and DELETE');
SELECT pg_temp.check('Bob''s DELETE FROM app_user only removed Bob',
    (SELECT count(*) FROM app.app_user) = 1, 'Ann still exists');
SELECT pg_temp.expect('Ann deletes her account', $$DELETE FROM app.app_user$$, NULL);

RESET ROLE;
SELECT pg_temp.check('account delete cascaded to watchlist and searches',
    NOT EXISTS (SELECT 1 FROM app.watchlist w WHERE w.user_id = (SELECT v::int FROM t_ctx WHERE k = 'a'))
    AND NOT EXISTS (SELECT 1 FROM app.saved_search s WHERE s.user_id = (SELECT v::int FROM t_ctx WHERE k = 'a')),
    'ON DELETE CASCADE');
SELECT pg_temp.check('Bob deleted his own account earlier; no test users left',
    NOT EXISTS (SELECT 1 FROM app.app_user WHERE email LIKE '%@test.rooflens'), 'both deletes were self-deletes');

DELETE FROM app.app_user WHERE email LIKE '%@test.rooflens';
\o
\echo
SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS result, name, detail FROM t_result ORDER BY n;
SELECT count(*) FILTER (WHERE ok) || ' passed, ' || count(*) FILTER (WHERE NOT ok) || ' failed' AS summary FROM t_result;
