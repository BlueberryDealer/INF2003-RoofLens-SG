-- Tests for migration 021 (listings, viewings, offers), run AS the API's role.
--
-- Run (as the superuser, who switches role inside the script):
--   docker exec -i rooflens-postgres psql -U rooflens -d rooflens -q < database/postgres/tests/02_marketplace_checks.sql
--
-- These are the rules in ONE session, one step after another. The same races
-- with many sessions at once are in benchmarks/concurrency.py.
--
-- Cast: Sam sells two flats (L1, L2); Ann and Bob are buyers; Cat arrives late.
-- Test users use @test.rooflens and are removed before and after.

\set ON_ERROR_STOP on
SET client_min_messages = warning;

DELETE FROM app.app_user WHERE email LIKE '%@test.rooflens';

CREATE TEMP TABLE t_result (n serial, name text, ok boolean, detail text);
CREATE TEMP TABLE t_ctx (k text PRIMARY KEY, v text);
GRANT INSERT, SELECT, UPDATE ON t_result, t_ctx TO rooflens_app;
GRANT USAGE ON SEQUENCE t_result_n_seq TO rooflens_app;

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
-- act as one of the cast
CREATE FUNCTION pg_temp.act(p_who text) RETURNS void
LANGUAGE sql AS $$ SELECT set_config('app.user_id', (SELECT v FROM t_ctx WHERE k = p_who), false) $$;
-- a time slot: day 1 = tomorrow, hh:mm in Singapore time
CREATE FUNCTION pg_temp.at(p_day int, p_hhmm text) RETURNS timestamptz
LANGUAGE sql AS $$
    SELECT ((date_trunc('day', now() AT TIME ZONE 'Asia/Singapore') + p_day * interval '1 day' + p_hhmm::interval)
            AT TIME ZONE 'Asia/Singapore')
$$;
CREATE FUNCTION pg_temp.id(p_k text) RETURNS int LANGUAGE sql AS $$ SELECT v::int FROM t_ctx WHERE k = p_k $$;
GRANT EXECUTE ON FUNCTION pg_temp.expect(text, text, text), pg_temp.check(text, boolean, text),
      pg_temp.act(text), pg_temp.at(int, text), pg_temp.id(text) TO rooflens_app;

INSERT INTO t_ctx SELECT 'block', block_id::text FROM gold.block_recent_stats ORDER BY block_id, flat_type_id LIMIT 1;
INSERT INTO t_ctx SELECT 'ft', flat_type_id::text FROM gold.block_recent_stats ORDER BY block_id, flat_type_id LIMIT 1;

\o /dev/null
SET ROLE rooflens_app;

INSERT INTO t_ctx VALUES ('sam', app.register_user('sam@test.rooflens', 'Sam', 'correct horse 1')::text),
                         ('ann', app.register_user('ann@test.rooflens', 'Ann', 'correct horse 2')::text),
                         ('bob', app.register_user('bob@test.rooflens', 'Bob', 'correct horse 3')::text),
                         ('cat', app.register_user('cat@test.rooflens', 'Cat', 'correct horse 4')::text);

-- ------------------------------------------------------------------ listings
SELECT pg_temp.act('sam');
WITH x AS (INSERT INTO app.listing (seller_id, block_id, flat_type_id, storey, floor_area_sqm, asking_price)
           VALUES (pg_temp.id('sam'), pg_temp.id('block'), pg_temp.id('ft'), 8, 92, 560000) RETURNING listing_id)
INSERT INTO t_ctx SELECT 'l1', listing_id::text FROM x;
WITH x AS (INSERT INTO app.listing (seller_id, block_id, flat_type_id, storey, floor_area_sqm, asking_price)
           VALUES (pg_temp.id('sam'), pg_temp.id('block'), pg_temp.id('ft'), 3, 92, 540000) RETURNING listing_id)
INSERT INTO t_ctx SELECT 'l2', listing_id::text FROM x;
SELECT pg_temp.check('Sam lists two flats', (SELECT count(*) FROM app.listing WHERE seller_id = pg_temp.id('sam')) = 2, 'RLS insert as self');
SELECT pg_temp.expect('asking price 0 -> 23514',
    format($$INSERT INTO app.listing (seller_id, block_id, flat_type_id, storey, floor_area_sqm, asking_price)
             VALUES (%s, %s, %s, 5, 90, 0)$$, pg_temp.id('sam'), pg_temp.id('block'), pg_temp.id('ft')), '23514');

SELECT pg_temp.act('ann');
SELECT pg_temp.expect('Ann cannot list a flat in Sam''s name -> 42501 (RLS)',
    format($$INSERT INTO app.listing (seller_id, block_id, flat_type_id, storey, floor_area_sqm, asking_price)
             VALUES (%s, %s, %s, 5, 90, 1)$$, pg_temp.id('sam'), pg_temp.id('block'), pg_temp.id('ft')), '42501');
UPDATE app.listing SET asking_price = 1;                 -- no WHERE: a buggy endpoint
SELECT pg_temp.check('Ann''s UPDATE of every listing changed nothing',
    NOT EXISTS (SELECT 1 FROM app.listing WHERE asking_price = 1), 'RLS USING on UPDATE');
SELECT pg_temp.check('...but everyone can read listings', (SELECT count(*) FROM app.v_listing WHERE seller_id = pg_temp.id('sam')) = 2, 'public');

-- ------------------------------------------------------------------ viewings
SELECT pg_temp.expect('Ann books L1 tomorrow 10:00',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l1'), pg_temp.at(1, '10:00')), NULL);
SELECT pg_temp.act('bob');
SELECT pg_temp.expect('Bob books the same slot -> 23P01 (exclusion constraint)',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l1'), pg_temp.at(1, '10:00')), '23P01');
SELECT pg_temp.expect('Bob books the next slot, 10:30 (touching is not overlapping)',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l1'), pg_temp.at(1, '10:30')), NULL);
SELECT pg_temp.expect('Bob books L2 at 10:30 too -> 23P01 (a buyer can''t be in two places)',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l2'), pg_temp.at(1, '10:30')), '23P01');
SELECT pg_temp.expect('a slot starting 10:15 -> RL400',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l1'), pg_temp.at(1, '11:15')), 'RL400');
SELECT pg_temp.expect('a slot in the past -> RL400',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l1'), pg_temp.at(-1, '11:00')), 'RL400');
SELECT pg_temp.expect('a slot at 21:00 -> RL400',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l1'), pg_temp.at(1, '21:00')), 'RL400');
SELECT pg_temp.expect('a 2-hour slot inserted directly -> 23514 (slot shape)',
    format($$INSERT INTO app.viewing (listing_id, buyer_id, slot) VALUES (%s, %s, tstzrange(%L, %L))$$,
           pg_temp.id('l1'), pg_temp.id('bob'), pg_temp.at(2, '10:00'), pg_temp.at(2, '12:00')), '23514');
SELECT pg_temp.check('Bob sees only his own viewing', (SELECT count(*) FROM app.viewing) = 1, 'RLS');
SELECT pg_temp.check('...but taken_slots() shows both slots, without names',
    (SELECT count(*) FROM app.taken_slots(pg_temp.id('l1'), now(), now() + interval '3 days')) = 2, 'SECURITY DEFINER');
SELECT pg_temp.act('sam');
SELECT pg_temp.check('Sam (seller) sees both viewings of L1', (SELECT count(*) FROM app.viewing) = 2, 'RLS seller');
SELECT pg_temp.expect('Sam books a viewing of his own flat -> RL403',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l1'), pg_temp.at(1, '15:00')), 'RL403');

-- ------------------------------------------------------------------ offers
SELECT pg_temp.act('ann');
SELECT pg_temp.expect('Ann offers 545k on L1', format($$SELECT app.make_offer(%s, 545000)$$, pg_temp.id('l1')), NULL);
SELECT pg_temp.expect('Ann offers again while her first is open -> 23505',
    format($$SELECT app.make_offer(%s, 550000)$$, pg_temp.id('l1')), '23505');
SELECT pg_temp.expect('an offer of 0 -> 23514', format($$SELECT app.make_offer(%s, 0)$$, pg_temp.id('l2')), '23514');
INSERT INTO t_ctx SELECT 'offer_ann', offer_id::text FROM app.offer WHERE listing_id = pg_temp.id('l1');
SELECT pg_temp.expect('Ann marks her own offer accepted -> RL403 (trigger)',
    format($$UPDATE app.offer SET status = 'accepted' WHERE offer_id = %s$$, pg_temp.id('offer_ann')), 'RL403');
SELECT pg_temp.expect('Ann calls accept_offer on her own offer -> RL403',
    format($$SELECT app.accept_offer(%s)$$, pg_temp.id('offer_ann')), 'RL403');
SELECT pg_temp.expect('Ann offers 520k on L2', format($$SELECT app.make_offer(%s, 520000)$$, pg_temp.id('l2')), NULL);

SELECT pg_temp.act('bob');
SELECT pg_temp.expect('Bob offers 548k on L1', format($$SELECT app.make_offer(%s, 548000)$$, pg_temp.id('l1')), NULL);
SELECT pg_temp.check('Bob sees only his own offer', (SELECT count(*) FROM app.offer) = 1, 'RLS');

SELECT pg_temp.act('sam');
SELECT pg_temp.check('Sam sees all three offers on his flats', (SELECT count(*) FROM app.offer) = 3, 'RLS seller');
SELECT pg_temp.expect('Sam accepts Ann''s offer', format($$SELECT app.accept_offer(%s)$$, pg_temp.id('offer_ann')), NULL);
SELECT pg_temp.check('...in one transaction: Bob''s offer rejected, L1 under offer',
    (SELECT status FROM app.offer WHERE listing_id = pg_temp.id('l1') AND buyer_id = pg_temp.id('bob')) = 'rejected'
    AND (SELECT status FROM app.listing WHERE listing_id = pg_temp.id('l1')) = 'under_offer', 'atomic');
SELECT pg_temp.expect('Sam accepts Bob''s (now rejected) offer -> RL409',
    format($$SELECT app.accept_offer((SELECT offer_id FROM app.offer WHERE listing_id = %s AND buyer_id = %s))$$,
           pg_temp.id('l1'), pg_temp.id('bob')), 'RL409');
SELECT pg_temp.expect('Sam puts L1 back to open directly -> 23514 (state machine)',
    format($$UPDATE app.listing SET status = 'open' WHERE listing_id = %s$$, pg_temp.id('l1')), '23514');
SELECT pg_temp.expect('Sam marks L2 under offer with no accepted offer -> 23514',
    format($$UPDATE app.listing SET status = 'under_offer' WHERE listing_id = %s$$, pg_temp.id('l2')), '23514');

SELECT pg_temp.act('cat');
SELECT pg_temp.expect('Cat offers on L1, already under offer -> RL409',
    format($$SELECT app.make_offer(%s, 600000)$$, pg_temp.id('l1')), 'RL409');
SELECT pg_temp.expect('Cat books a viewing of L1, already under offer -> RL409',
    format($$SELECT app.book_viewing(%s, %L)$$, pg_temp.id('l1'), pg_temp.at(1, '16:00')), 'RL409');

-- ------------------------------------------------------------------ closing listings
SELECT pg_temp.act('sam');
SELECT pg_temp.expect('Sam marks L1 sold', format($$UPDATE app.listing SET status = 'sold' WHERE listing_id = %s$$, pg_temp.id('l1')), NULL);
SELECT pg_temp.check('...upcoming viewings of L1 were cancelled by the trigger',
    NOT EXISTS (SELECT 1 FROM app.viewing WHERE listing_id = pg_temp.id('l1') AND status = 'booked'), 'AFTER UPDATE trigger');
SELECT pg_temp.expect('Sam withdraws L2', format($$UPDATE app.listing SET status = 'withdrawn' WHERE listing_id = %s$$, pg_temp.id('l2')), NULL);
SELECT pg_temp.check('...Ann''s open offer on L2 was turned down',
    (SELECT status FROM app.offer WHERE listing_id = pg_temp.id('l2')) = 'rejected', 'AFTER UPDATE trigger');
SELECT pg_temp.act('ann');
SELECT pg_temp.expect('Ann restores her cancelled viewing -> 23514',
    format($$UPDATE app.viewing SET status = 'booked' WHERE listing_id = %s$$, pg_temp.id('l1')), '23514');

RESET ROLE;
-- The last line of defence, even for code that skips accept_offer() entirely.
SELECT pg_temp.expect('a second accepted offer inserted directly -> 23505 (partial unique index)',
    format($$INSERT INTO app.offer (listing_id, buyer_id, amount, status, decided_at) VALUES (%s, %s, 1, 'accepted', now())$$,
           pg_temp.id('l1'), pg_temp.id('cat')), '23505');

DELETE FROM app.app_user WHERE email LIKE '%@test.rooflens';
SELECT pg_temp.check('deleting the users removed their listings, viewings and offers',
    NOT EXISTS (SELECT 1 FROM app.listing WHERE listing_id IN (pg_temp.id('l1'), pg_temp.id('l2'))), 'ON DELETE CASCADE');
\o
\echo
SELECT CASE WHEN ok THEN 'PASS' ELSE 'FAIL' END AS result, name, detail FROM t_result ORDER BY n;
SELECT count(*) FILTER (WHERE ok) || ' passed, ' || count(*) FILTER (WHERE NOT ok) || ' failed' AS summary FROM t_result;
