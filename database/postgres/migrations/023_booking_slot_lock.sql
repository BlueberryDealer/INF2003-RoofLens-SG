-- 023: bookings queue per slot instead of deadlocking (from benchmarks/concurrency.py)
--
-- Measured on the Mac, 32 buyers booking the SAME slot at the same instant, 20 rounds:
--
--   strategy                          correct   deadlocks   gave up   bookings/s, no conflicts
--   EXCLUDE constraint only (021)     yes       4,887       93        5,351
--   lock the listing row (FOR UPDATE) yes       0           0           220
--   advisory lock on (listing, slot)  yes       0           0         3,760
--
-- Why the constraint deadlocks: an exclusion constraint INSERTS the row and then
-- checks it against the others. Two buyers of one slot each find the other's
-- uncommitted row and wait for that transaction to finish - a cycle. Postgres
-- breaks it by aborting one (40P01). Nobody is double-booked, but the losers get
-- an error instead of "slot taken", and under a pile-up some never get an answer.
-- Locking the whole listing fixes that but makes every booking of the listing
-- queue, even for different slots (220/s).
--
-- Fix: before inserting, take a transaction-level ADVISORY lock on exactly
-- (listing, slot). An advisory lock is a lock on a number the application
-- chooses, held until COMMIT/ROLLBACK. Buyers of the same slot now queue one
-- after another: the first inserts and commits; the next one's insert then meets
-- a COMMITTED row and gets the clean 23P01 "slot taken". Buyers of other slots
-- lock other numbers and never wait. The exclusion constraint stays as the
-- guarantee; the lock only makes the losers lose politely.
--
-- Key: (listing_id, slot number) where slot number = start time / 30 minutes
-- since 1970 - the same for every session whatever its time zone, and it fits
-- in the 32-bit key that the two-key form of pg_advisory_xact_lock takes.

BEGIN;

CREATE OR REPLACE FUNCTION app.book_viewing(p_listing INTEGER, p_start TIMESTAMPTZ)
RETURNS app.viewing
LANGUAGE plpgsql AS $$
DECLARE
    me    INTEGER := app.current_user_id();
    l     app.listing;
    local TIMESTAMP := p_start AT TIME ZONE 'Asia/Singapore';
    v     app.viewing;
BEGIN
    IF me IS NULL THEN
        RAISE EXCEPTION 'log in to book a viewing' USING ERRCODE = 'RL401';
    END IF;
    SELECT * INTO l FROM app.listing WHERE listing_id = p_listing;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'listing % not found', p_listing USING ERRCODE = 'RL404';
    ELSIF l.seller_id = me THEN
        RAISE EXCEPTION 'you can''t book a viewing of your own flat' USING ERRCODE = 'RL403';
    ELSIF l.status <> 'open' THEN
        RAISE EXCEPTION 'this flat is no longer taking viewings' USING ERRCODE = 'RL409';
    ELSIF p_start <= now() THEN
        RAISE EXCEPTION 'choose a time in the future' USING ERRCODE = 'RL400';
    ELSIF p_start > now() + interval '30 days' THEN
        RAISE EXCEPTION 'viewings can be booked up to 30 days ahead' USING ERRCODE = 'RL400';
    ELSIF extract(minute FROM local) NOT IN (0, 30) OR extract(second FROM local) <> 0
          OR extract(hour FROM local) NOT BETWEEN 10 AND 19 THEN
        RAISE EXCEPTION 'viewings start on the hour or half hour, 10:00 to 19:30' USING ERRCODE = 'RL400';
    END IF;

    -- Queue behind anyone booking this same slot of this same flat (released at commit).
    PERFORM pg_advisory_xact_lock(p_listing, (extract(epoch FROM p_start) / 1800)::int);

    INSERT INTO app.viewing (listing_id, buyer_id, slot)
    VALUES (p_listing, me, tstzrange(p_start, p_start + interval '30 minutes'))
    RETURNING * INTO v;
    RETURN v;
END;
$$;

COMMIT;
