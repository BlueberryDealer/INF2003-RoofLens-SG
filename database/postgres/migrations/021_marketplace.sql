-- 021: buyers and sellers - listings, viewing bookings and offers
--
-- The prof's feedback: "the system must handle concurrency". Until now every
-- user only ever wrote their OWN rows (watchlist, saved searches, reviews), so
-- two users never competed for the same thing. A marketplace makes them compete:
--
--   * two buyers book the SAME viewing slot at the same instant
--   * a seller accepts two offers at once (two tabs, a double click)
--   * a buyer makes an offer while the seller is accepting someone else's
--
-- Each race is closed by the database, not by application code, using a
-- different mechanism so the report can compare them
-- (benchmarks/concurrency.py runs the races with and without each one):
--
--   race                          mechanism                                   where
--   ----------------------------  ------------------------------------------  ------------------------
--   double-booked viewing slot    EXCLUDE constraint (GiST, range overlap)     viewing_no_double_booking
--   buyer in two places at once   EXCLUDE constraint                           viewing_buyer_not_twice
--   two accepted offers           partial UNIQUE index (status = 'accepted')   offer_one_accepted
--   accept vs accept              row lock: SELECT ... FOR UPDATE              app.accept_offer()
--   offer vs accept               FOR SHARE vs FOR UPDATE (lock conflict)      app.make_offer()
--   illegal status changes        state-machine triggers                       app.listing_guard(), app.offer_guard()
--
-- Errors raised by the functions use custom SQLSTATEs 'RL4xx' (xx = the HTTP
-- status), so the API can pass the database's own message straight to the user.
--
-- Data: listings, viewings and offers are SYNTHETIC (the FAQ allows generated
-- user data); scripts/setup/seed_marketplace.py creates them from real blocks.

BEGIN;

-- GiST cannot index plain integers by itself; btree_gist adds that, so one
-- index can combine "same listing" (=) with "overlapping time" (&&).
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- ------------------------------------------------------------------ listings
CREATE TABLE IF NOT EXISTS app.listing (
    listing_id      INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    seller_id       INTEGER      NOT NULL REFERENCES app.app_user (user_id) ON DELETE CASCADE,
    block_id        INTEGER      NOT NULL REFERENCES silver.block (block_id),
    flat_type_id    SMALLINT     NOT NULL REFERENCES silver.flat_type (flat_type_id),
    storey          SMALLINT     NOT NULL CONSTRAINT listing_storey_range CHECK (storey BETWEEN 1 AND 60),
    floor_area_sqm  NUMERIC(6,1) NOT NULL CONSTRAINT listing_area_range CHECK (floor_area_sqm > 0 AND floor_area_sqm < 400),
    asking_price    NUMERIC(12,2) NOT NULL CONSTRAINT listing_price_positive CHECK (asking_price > 0),
    description     TEXT         CONSTRAINT listing_description_len CHECK (char_length(description) <= 1000),
    status          TEXT         NOT NULL DEFAULT 'open'
                    CONSTRAINT listing_status_values CHECK (status IN ('open', 'under_offer', 'sold', 'withdrawn')),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now()
);
-- Partial index: the building page only ever asks for listings still on the market.
CREATE INDEX IF NOT EXISTS listing_block_active ON app.listing (block_id) WHERE status IN ('open', 'under_offer');
CREATE INDEX IF NOT EXISTS listing_seller ON app.listing (seller_id);

-- ------------------------------------------------------------------ viewings
CREATE TABLE IF NOT EXISTS app.viewing (
    viewing_id  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    listing_id  INTEGER   NOT NULL REFERENCES app.listing (listing_id) ON DELETE CASCADE,
    buyer_id    INTEGER   NOT NULL REFERENCES app.app_user (user_id) ON DELETE CASCADE,
    slot        TSTZRANGE NOT NULL,
    status      TEXT      NOT NULL DEFAULT 'booked'
                CONSTRAINT viewing_status_values CHECK (status IN ('booked', 'cancelled')),
    booked_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Slots are exactly 30 minutes, start included, end excluded: [10:00, 10:30)
    -- so back-to-back slots touch but do not overlap.
    CONSTRAINT viewing_slot_shape CHECK (upper(slot) - lower(slot) = interval '30 minutes'
                                         AND lower_inc(slot) AND NOT upper_inc(slot)),
    -- THE concurrency guarantee: no two BOOKED viewings of one flat overlap.
    -- A CHECK constraint sees one row at a time and a UNIQUE constraint only
    -- compares with "=", so neither can say this. An exclusion constraint
    -- compares every new row with the existing ones using any operators - here
    -- "same listing AND overlapping time" - through a GiST index. Two
    -- transactions inserting the same slot at the same instant: the second
    -- waits for the first, then fails with SQLSTATE 23P01. No application lock.
    CONSTRAINT viewing_no_double_booking
        EXCLUDE USING gist (listing_id WITH =, slot WITH &&) WHERE (status = 'booked'),
    -- And a buyer can't be at two viewings at the same time.
    CONSTRAINT viewing_buyer_not_twice
        EXCLUDE USING gist (buyer_id WITH =, slot WITH &&) WHERE (status = 'booked')
);

-- ------------------------------------------------------------------ offers
CREATE TABLE IF NOT EXISTS app.offer (
    offer_id    INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    listing_id  INTEGER       NOT NULL REFERENCES app.listing (listing_id) ON DELETE CASCADE,
    buyer_id    INTEGER       NOT NULL REFERENCES app.app_user (user_id) ON DELETE CASCADE,
    amount      NUMERIC(12,2) NOT NULL CONSTRAINT offer_amount_positive CHECK (amount > 0),
    status      TEXT          NOT NULL DEFAULT 'pending'
                CONSTRAINT offer_status_values CHECK (status IN ('pending', 'accepted', 'rejected', 'withdrawn')),
    created_at  TIMESTAMPTZ   NOT NULL DEFAULT now(),
    decided_at  TIMESTAMPTZ,
    CONSTRAINT offer_decided_when_closed CHECK ((status = 'pending') = (decided_at IS NULL))
);
-- At most ONE accepted offer per listing, ever: a partial unique index (unique
-- only among rows WHERE status = 'accepted'). Even if every lock below were
-- removed, the second "accept" would fail here with 23505.
CREATE UNIQUE INDEX IF NOT EXISTS offer_one_accepted ON app.offer (listing_id) WHERE status = 'accepted';
-- One open offer per buyer per listing (raise it by withdrawing and offering again).
CREATE UNIQUE INDEX IF NOT EXISTS offer_one_pending_per_buyer ON app.offer (listing_id, buyer_id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS offer_buyer ON app.offer (buyer_id);

-- ------------------------------------------------------------------ state machines (triggers)
-- Rules a CHECK constraint cannot express, because they depend on the OLD value
-- (which status changes are allowed) or on other rows (who is asking).
--
--   listing:  open -> under_offer   only when an accepted offer exists
--             open -> withdrawn
--             under_offer -> sold
--   offer:    pending -> accepted | rejected   by the seller
--             pending -> withdrawn             by the buyer
--   viewing:  booked -> cancelled              (by either; RLS decides who may)
-- With no app user set (the seeding script, an admin), any legal transition is allowed.
CREATE OR REPLACE FUNCTION app.listing_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF (OLD.status, NEW.status) NOT IN (('open', 'under_offer'), ('open', 'withdrawn'), ('under_offer', 'sold')) THEN
            RAISE EXCEPTION 'a listing cannot go from % to %', OLD.status, NEW.status
                USING ERRCODE = 'check_violation', CONSTRAINT = 'listing_status_transition';
        END IF;
        IF NEW.status = 'under_offer' AND NOT EXISTS (
               SELECT 1 FROM app.offer WHERE listing_id = NEW.listing_id AND status = 'accepted') THEN
            RAISE EXCEPTION 'a listing is under offer only once an offer is accepted'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'listing_status_transition';
        END IF;
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS listing_guard ON app.listing;
CREATE TRIGGER listing_guard BEFORE UPDATE ON app.listing
    FOR EACH ROW EXECUTE FUNCTION app.listing_guard();

-- When a listing leaves the market, open offers are turned down and upcoming
-- viewings cancelled, in the same transaction as the status change.
CREATE OR REPLACE FUNCTION app.listing_closed() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE app.offer   SET status = 'rejected'
     WHERE listing_id = NEW.listing_id AND status = 'pending';
    UPDATE app.viewing SET status = 'cancelled'
     WHERE listing_id = NEW.listing_id AND status = 'booked' AND lower(slot) > now();
    RETURN NULL;
END;
$$;
DROP TRIGGER IF EXISTS listing_closed ON app.listing;
CREATE TRIGGER listing_closed AFTER UPDATE OF status ON app.listing
    FOR EACH ROW WHEN (NEW.status IN ('sold', 'withdrawn') AND OLD.status IS DISTINCT FROM NEW.status)
    EXECUTE FUNCTION app.listing_closed();

CREATE OR REPLACE FUNCTION app.offer_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    me     INTEGER := app.current_user_id();
    seller INTEGER;
BEGIN
    IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
        RETURN NEW;
    END IF;
    IF OLD.status <> 'pending' THEN
        RAISE EXCEPTION 'this offer was already %', OLD.status
            USING ERRCODE = 'check_violation', CONSTRAINT = 'offer_status_transition';
    END IF;
    SELECT l.seller_id INTO seller FROM app.listing l WHERE l.listing_id = NEW.listing_id;
    IF me IS NOT NULL AND (
           (NEW.status IN ('accepted', 'rejected') AND me <> seller)
        OR (NEW.status = 'withdrawn' AND me <> NEW.buyer_id)) THEN
        RAISE EXCEPTION 'only the % can mark an offer %',
                        CASE WHEN NEW.status = 'withdrawn' THEN 'buyer' ELSE 'seller' END, NEW.status
            USING ERRCODE = 'RL403';
    END IF;
    NEW.decided_at := now();
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS offer_guard ON app.offer;
CREATE TRIGGER offer_guard BEFORE UPDATE ON app.offer
    FOR EACH ROW EXECUTE FUNCTION app.offer_guard();

CREATE OR REPLACE FUNCTION app.viewing_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'cancelled' AND NEW.status <> 'cancelled' THEN
        RAISE EXCEPTION 'a cancelled viewing cannot be restored; book the slot again'
            USING ERRCODE = 'check_violation', CONSTRAINT = 'viewing_status_transition';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS viewing_guard ON app.viewing;
CREATE TRIGGER viewing_guard BEFORE UPDATE ON app.viewing
    FOR EACH ROW EXECUTE FUNCTION app.viewing_guard();

-- ------------------------------------------------------------------ row-level security
-- Listings are public. Viewings and offers are visible only to the two people
-- involved: the buyer, and the seller of that listing.
ALTER TABLE app.listing ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.viewing ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.offer   ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS listing_read   ON app.listing;
DROP POLICY IF EXISTS listing_insert ON app.listing;
DROP POLICY IF EXISTS listing_update ON app.listing;
CREATE POLICY listing_read   ON app.listing FOR SELECT TO rooflens_app USING (true);
CREATE POLICY listing_insert ON app.listing FOR INSERT TO rooflens_app WITH CHECK (seller_id = app.current_user_id());
CREATE POLICY listing_update ON app.listing FOR UPDATE TO rooflens_app
    USING (seller_id = app.current_user_id()) WITH CHECK (seller_id = app.current_user_id());

-- "the seller of this listing is me"
CREATE OR REPLACE FUNCTION app.is_seller_of(p_listing INTEGER) RETURNS BOOLEAN
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (SELECT 1 FROM app.listing l
                   WHERE l.listing_id = p_listing AND l.seller_id = app.current_user_id())
$$;

DROP POLICY IF EXISTS viewing_read   ON app.viewing;
DROP POLICY IF EXISTS viewing_book   ON app.viewing;
DROP POLICY IF EXISTS viewing_change ON app.viewing;
CREATE POLICY viewing_read   ON app.viewing FOR SELECT TO rooflens_app
    USING (buyer_id = app.current_user_id() OR app.is_seller_of(listing_id));
CREATE POLICY viewing_book   ON app.viewing FOR INSERT TO rooflens_app
    WITH CHECK (buyer_id = app.current_user_id() AND NOT app.is_seller_of(listing_id));
CREATE POLICY viewing_change ON app.viewing FOR UPDATE TO rooflens_app
    USING (buyer_id = app.current_user_id() OR app.is_seller_of(listing_id));

DROP POLICY IF EXISTS offer_read   ON app.offer;
DROP POLICY IF EXISTS offer_make   ON app.offer;
DROP POLICY IF EXISTS offer_change ON app.offer;
CREATE POLICY offer_read   ON app.offer FOR SELECT TO rooflens_app
    USING (buyer_id = app.current_user_id() OR app.is_seller_of(listing_id));
CREATE POLICY offer_make   ON app.offer FOR INSERT TO rooflens_app
    WITH CHECK (buyer_id = app.current_user_id() AND NOT app.is_seller_of(listing_id));
CREATE POLICY offer_change ON app.offer FOR UPDATE TO rooflens_app
    USING (buyer_id = app.current_user_id() OR app.is_seller_of(listing_id));

-- ------------------------------------------------------------------ the operations
-- The API calls these instead of writing the tables itself, so each operation is
-- one transaction with its checks, locks and writes together (atomicity).

-- Booking a viewing takes NO lock: two buyers may race freely, and the
-- exclusion constraint lets exactly one of them in. That keeps bookings on
-- different slots fully parallel (no queueing behind a lock on the listing).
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
    INSERT INTO app.viewing (listing_id, buyer_id, slot)
    VALUES (p_listing, me, tstzrange(p_start, p_start + interval '30 minutes'))
    RETURNING * INTO v;
    RETURN v;
END;
$$;

-- Which slots of a listing are taken, WITHOUT saying by whom. Buyers can't read
-- other buyers' viewings (RLS), so this SECURITY DEFINER function runs as the
-- table owner and returns only the time ranges: the least information needed
-- to grey out a slot.
CREATE OR REPLACE FUNCTION app.taken_slots(p_listing INTEGER, p_from TIMESTAMPTZ, p_to TIMESTAMPTZ)
RETURNS SETOF TSTZRANGE
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT v.slot FROM app.viewing v
    WHERE v.listing_id = p_listing AND v.status = 'booked' AND v.slot && tstzrange(p_from, p_to)
    ORDER BY v.slot
$$;

-- Making an offer locks the listing row FOR SHARE: many buyers can hold that
-- lock at once (offers don't block each other), but it conflicts with the
-- seller's FOR UPDATE in accept_offer(). So an offer can't slip in on a listing
-- that is being accepted: it waits, then sees status 'under_offer' and is refused.
--
-- SECURITY DEFINER because locking a row needs UPDATE rights on it, which a
-- buyer (rightly) doesn't have on someone else's listing. The function is the
-- only way a buyer gets that lock, it does one thing, and it sets buyer_id
-- itself from the logged-in user. search_path is pinned so nothing can be
-- substituted for the tables it names.
CREATE OR REPLACE FUNCTION app.make_offer(p_listing INTEGER, p_amount NUMERIC)
RETURNS app.offer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
    me INTEGER := app.current_user_id();
    l  app.listing;
    o  app.offer;
BEGIN
    IF me IS NULL THEN
        RAISE EXCEPTION 'log in to make an offer' USING ERRCODE = 'RL401';
    END IF;
    SELECT * INTO l FROM app.listing WHERE listing_id = p_listing FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'listing % not found', p_listing USING ERRCODE = 'RL404';
    ELSIF l.seller_id = me THEN
        RAISE EXCEPTION 'you can''t make an offer on your own flat' USING ERRCODE = 'RL403';
    ELSIF l.status <> 'open' THEN
        RAISE EXCEPTION 'this flat is no longer taking offers' USING ERRCODE = 'RL409';
    END IF;
    INSERT INTO app.offer (listing_id, buyer_id, amount) VALUES (p_listing, me, p_amount)
    RETURNING * INTO o;
    RETURN o;
END;
$$;

-- Accepting an offer: lock the listing FOR UPDATE, then re-check and write.
-- Two accepts on one listing (two tabs, a double click): the second waits at the
-- lock; when the first commits, READ COMMITTED hands the second the NEW version
-- of the row (status 'under_offer') and it is refused. Without the lock both
-- would read 'open' and both would accept - the "lost update" anomaly - and only
-- the offer_one_accepted index would stop the second (benchmarks/concurrency.py
-- shows both outcomes).
-- SECURITY INVOKER: row-level security means only the seller can even see the
-- listing FOR UPDATE, so a buyer calling this finds nothing to accept.
CREATE OR REPLACE FUNCTION app.accept_offer(p_offer INTEGER)
RETURNS app.offer
LANGUAGE plpgsql AS $$
DECLARE
    me INTEGER := app.current_user_id();
    o  app.offer;
    l  app.listing;
BEGIN
    SELECT * INTO o FROM app.offer WHERE offer_id = p_offer;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'offer % not found', p_offer USING ERRCODE = 'RL404';
    END IF;
    SELECT * INTO l FROM app.listing WHERE listing_id = o.listing_id FOR UPDATE;
    IF NOT FOUND OR l.seller_id IS DISTINCT FROM me THEN
        RAISE EXCEPTION 'only the seller can accept an offer' USING ERRCODE = 'RL403';
    END IF;
    -- Re-read the offer AFTER getting the lock: the buyer may have withdrawn it
    -- while we waited.
    SELECT * INTO o FROM app.offer WHERE offer_id = p_offer;
    IF l.status <> 'open' THEN
        RAISE EXCEPTION 'you have already accepted an offer for this flat' USING ERRCODE = 'RL409';
    ELSIF o.status <> 'pending' THEN
        RAISE EXCEPTION 'this offer is no longer open (it was %)', o.status USING ERRCODE = 'RL409';
    END IF;
    UPDATE app.offer SET status = 'accepted' WHERE offer_id = p_offer RETURNING * INTO o;
    UPDATE app.offer SET status = 'rejected'
     WHERE listing_id = l.listing_id AND status = 'pending' AND offer_id <> p_offer;
    UPDATE app.listing SET status = 'under_offer' WHERE listing_id = l.listing_id;
    RETURN o;
END;
$$;

-- ------------------------------------------------------------------ views for the API
-- security_invoker: the views run with the CALLER's rights, so the RLS policies
-- above still decide which viewings and offers appear.
CREATE OR REPLACE VIEW app.v_listing WITH (security_invoker = true) AS
SELECT l.listing_id, l.seller_id, l.block_id, b.block_no, st.street_name, tw.town_name,
       ft.name AS flat_type, l.flat_type_id, l.storey, l.floor_area_sqm, l.asking_price,
       l.description, l.status, l.created_at, l.updated_at,
       bs.median_price,
       -- how far the asking price is from what this flat type sold for here recently
       round(100 * (l.asking_price / nullif(bs.median_price, 0) - 1), 1) AS vs_median_pct
FROM app.listing l
JOIN silver.block b      ON b.block_id = l.block_id
JOIN silver.street st    ON st.street_id = b.street_id
JOIN silver.town tw      ON tw.town_id = st.town_id
JOIN silver.flat_type ft ON ft.flat_type_id = l.flat_type_id
LEFT JOIN gold.block_recent_stats bs ON bs.block_id = l.block_id AND bs.flat_type_id = l.flat_type_id;

-- ------------------------------------------------------------------ privileges
GRANT SELECT, INSERT, UPDATE (asking_price, description, status) ON app.listing TO rooflens_app;
GRANT SELECT, INSERT (listing_id, buyer_id, slot), UPDATE (status)  ON app.viewing TO rooflens_app;
GRANT SELECT, INSERT (listing_id, buyer_id, amount), UPDATE (status) ON app.offer   TO rooflens_app;
GRANT SELECT ON app.v_listing TO rooflens_app;
REVOKE EXECUTE ON FUNCTION app.make_offer(INTEGER, NUMERIC), app.taken_slots(INTEGER, TIMESTAMPTZ, TIMESTAMPTZ) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.book_viewing(INTEGER, TIMESTAMPTZ), app.make_offer(INTEGER, NUMERIC),
                          app.accept_offer(INTEGER), app.taken_slots(INTEGER, TIMESTAMPTZ, TIMESTAMPTZ),
                          app.is_seller_of(INTEGER) TO rooflens_app;

COMMIT;
