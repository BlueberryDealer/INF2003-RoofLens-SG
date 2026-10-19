-- 022: login checked the password of EVERY account (found while seeding 100 demo users)
--
-- Symptom: logging in took 4.4 s once about 100 accounts existed.
-- Diagnosis (auto_explain, nested statements, inside app.authenticate):
--
--   Seq Scan on app_user u  (actual time=4664 ms, rows=1)
--     Filter: ((password_hash = crypt($2, password_hash)) AND (lower(email) = lower(btrim($1))))
--     Rows Removed by Filter: 72
--
-- Migration 018 wrote both tests in ONE WHERE clause. SQL does not promise the
-- order in which AND-ed conditions are evaluated: the planner orders them by
-- estimated cost. With the email as a parameter, lower(btrim($1)) counts as two
-- function calls and crypt() as one, so crypt() went FIRST - a bcrypt hash
-- (about 60 ms by design) for every row. Login time grew with the number of
-- users (10,000 users would mean minutes), and anyone could use it to tie up
-- the server. Typed in by hand with a literal email the same query was fast,
-- which is why it hid: the constant lower(btrim('...')) was folded away.
--
-- Fix: two steps, so the order is no longer the planner's choice.
--   1. find the user by email: an index lookup (app_user_email_ci, migration 018)
--   2. check that ONE password hash
-- An unknown email still costs one bcrypt, against a throwaway hash, so the
-- response time doesn't reveal which emails have accounts (the function already
-- returns the same NULL for "no such email" and "wrong password").

BEGIN;

CREATE OR REPLACE FUNCTION app.authenticate(p_email TEXT, p_password TEXT)
RETURNS INTEGER
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
    uid  INTEGER;
    hash TEXT;
BEGIN
    SELECT u.user_id, u.password_hash INTO uid, hash
    FROM app.app_user u
    WHERE lower(u.email) = lower(btrim(p_email));           -- step 1: index lookup, at most one row
    IF uid IS NULL THEN
        PERFORM crypt(coalesce(p_password, ''), gen_salt('bf', 10));   -- same work as a real check
        RETURN NULL;
    END IF;
    RETURN CASE WHEN hash = crypt(coalesce(p_password, ''), hash) THEN uid END;   -- step 2: one bcrypt
END;
$$;

COMMIT;
