"""Accounts, watchlist and saved searches: CRUD on Postgres' `app` schema.

Everything a logged-in user touches runs inside postgres.as_user(user_id), so
Postgres' row-level security (migration 018) decides which rows exist for this
request. The queries below still say WHERE user_id = ... where it reads clearly,
but they would be safe without it: that is the point of doing it in the database.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from app.auth import create_token, current_user
from app.db import mongo, postgres
from app.services import reviews

router = APIRouter(prefix="/api", tags=["accounts & watchlist"])


# ---------------------------------------------------------------- request bodies
# Only shapes are checked here. The RULES (email format, unique email, password
# length, positive prices, note length, valid building) are enforced by Postgres
# constraints, so the same rules hold whoever writes to the database.

class Register(BaseModel):
    email: str
    display_name: str
    password: str


class Login(BaseModel):
    email: str
    password: str


class MeUpdate(BaseModel):
    display_name: str


class WatchAdd(BaseModel):
    block_id: int
    flat_type_id: int
    target_price: float | None = None
    note: str | None = None


class WatchUpdate(BaseModel):
    target_price: float | None = None     # send null to clear it
    note: str | None = None


class SearchAdd(BaseModel):
    name: str
    params: dict[str, Any] = Field(examples=[{"flat_type": "4 ROOM", "budget_max": 600000, "towns": ["TAMPINES"]}])


class SearchUpdate(BaseModel):
    name: str | None = None
    params: dict[str, Any] | None = None


# ---------------------------------------------------------------- accounts

@router.post("/auth/register", status_code=201)
def register(body: Register):
    """Creates the user through app.register_user(): Postgres hashes the password
    (bcrypt) and checks the rules; duplicate email -> 409, bad email -> 400."""
    with postgres.read() as conn:
        user_id = conn.execute("SELECT app.register_user(%s, %s, %s) AS id",
                               (body.email, body.display_name, body.password)).fetchone()["id"]
    return {"user_id": user_id, "token": create_token(user_id)}


@router.post("/auth/login")
def login(body: Login):
    """app.authenticate() returns the user id or NULL. The API never sees a hash
    (its role may not even SELECT password_hash)."""
    with postgres.read() as conn:
        user_id = conn.execute("SELECT app.authenticate(%s, %s) AS id",
                               (body.email, body.password)).fetchone()["id"]
    if user_id is None:
        raise HTTPException(401, detail="wrong email or password")   # same message for both
    return {"user_id": user_id, "token": create_token(user_id)}


@router.get("/me")
def me(user_id: int = Depends(current_user)):
    with postgres.as_user(user_id) as conn:
        row = conn.execute("SELECT user_id, email, display_name, created_at FROM app.app_user").fetchone()
    if row is None:                                    # account deleted after the token was issued
        raise HTTPException(401, detail="account no longer exists")
    return row


@router.patch("/me")
def update_me(body: MeUpdate, user_id: int = Depends(current_user)):
    with postgres.as_user(user_id) as conn:
        return conn.execute("UPDATE app.app_user SET display_name = %s WHERE user_id = %s "
                            "RETURNING user_id, email, display_name", (body.display_name, user_id)).fetchone()


@router.delete("/me", status_code=204, dependencies=[Depends(mongo.require)])
def delete_me(user_id: int = Depends(current_user)):
    """Deleting an account spans BOTH databases, in one Postgres transaction:
    1. lock the account row (FOR UPDATE). This waits for any MongoDB write still
       running under auth.account_locked, and makes new ones wait until we finish;
    2. MongoDB: all the user's reviews and helpful votes, in one transaction,
       keeping building summaries correct;
    3. only if that succeeds, the Postgres user, whose watchlist, saved searches,
       listings, viewings and offers follow by ON DELETE CASCADE.
    If MongoDB fails, the Postgres transaction rolls back and nothing is deleted.
    Writes that waited then find the account gone and get 401."""
    with postgres.as_user(user_id) as conn:
        conn.execute("SELECT 1 FROM app.app_user WHERE user_id = %s FOR UPDATE", (user_id,))
        reviews.delete_user_reviews(mongo.client, mongo.db, user_id=user_id)
        conn.execute("DELETE FROM app.app_user WHERE user_id = %s", (user_id,))
    return Response(status_code=204)


# ---------------------------------------------------------------- watchlist (M:N user x building)

def _watch_row(conn, user_id: int, block_id: int, flat_type_id: int) -> dict:
    row = conn.execute("SELECT * FROM app.v_watchlist_status WHERE user_id = %s AND block_id = %s "
                       "AND flat_type_id = %s", (user_id, block_id, flat_type_id)).fetchone()
    if row is None:
        raise HTTPException(404, detail="not in your watchlist")
    return row


@router.get("/me/watchlist")
def watchlist(user_id: int = Depends(current_user)):
    """The view adds the current median from gold, the change since saving, and
    whether the target price has been reached (alert_triggered)."""
    with postgres.as_user(user_id) as conn:
        return conn.execute("SELECT * FROM app.v_watchlist_status ORDER BY added_at DESC").fetchall()


@router.post("/me/watchlist", status_code=201)
def watch_add(body: WatchAdd, user_id: int = Depends(current_user)):
    """Already saved -> 409 (composite primary key); unknown building -> 404
    (foreign key); a trigger records the median at the moment of saving."""
    with postgres.as_user(user_id) as conn:
        conn.execute("INSERT INTO app.watchlist (user_id, block_id, flat_type_id, target_price, note) "
                     "VALUES (%s, %s, %s, %s, %s)",
                     (user_id, body.block_id, body.flat_type_id, body.target_price, body.note))
        return _watch_row(conn, user_id, body.block_id, body.flat_type_id)


@router.patch("/me/watchlist/{block_id}/{flat_type_id}")
def watch_update(block_id: int, flat_type_id: int, body: WatchUpdate, user_id: int = Depends(current_user)):
    """Updates only the fields sent. Negative price or 500+ character note -> 400 (CHECK)."""
    fields = body.model_dump(exclude_unset=True)       # {"note": ...} if only note was sent
    if not fields:
        raise HTTPException(400, detail="nothing to update")
    # Column names come from this fixed whitelist (the model's fields), never from
    # user input, and are quoted with sql.Identifier; values are bind parameters.
    assignments = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in fields)
    with postgres.as_user(user_id) as conn:
        cur = conn.execute(sql.SQL("UPDATE app.watchlist SET {} WHERE user_id = %s AND block_id = %s "
                                   "AND flat_type_id = %s").format(assignments),
                           (*fields.values(), user_id, block_id, flat_type_id))
        if cur.rowcount == 0:
            raise HTTPException(404, detail="not in your watchlist")
        return _watch_row(conn, user_id, block_id, flat_type_id)


@router.delete("/me/watchlist/{block_id}/{flat_type_id}", status_code=204)
def watch_delete(block_id: int, flat_type_id: int, user_id: int = Depends(current_user)):
    with postgres.as_user(user_id) as conn:
        cur = conn.execute("DELETE FROM app.watchlist WHERE user_id = %s AND block_id = %s AND flat_type_id = %s",
                           (user_id, block_id, flat_type_id))
    if cur.rowcount == 0:
        raise HTTPException(404, detail="not in your watchlist")
    return Response(status_code=204)


@router.get("/me/alerts")
def alerts(user_id: int = Depends(current_user)):
    """Price alerts are DERIVED by the view (current median <= target), not stored:
    they update themselves whenever gold is refreshed."""
    with postgres.as_user(user_id) as conn:
        return conn.execute("SELECT * FROM app.v_watchlist_status WHERE alert_triggered "
                            "ORDER BY change_since_added_pct").fetchall()


# ---------------------------------------------------------------- saved searches (JSONB)

@router.get("/me/searches")
def searches(user_id: int = Depends(current_user)):
    with postgres.as_user(user_id) as conn:
        return conn.execute("SELECT search_id, name, params, created_at FROM app.saved_search "
                            "ORDER BY created_at DESC").fetchall()


@router.post("/me/searches", status_code=201)
def search_add(body: SearchAdd, user_id: int = Depends(current_user)):
    """params is stored as JSONB; a CHECK requires flat_type and a numeric
    budget_max (400 otherwise). Same name twice -> 409."""
    with postgres.as_user(user_id) as conn:
        return conn.execute("INSERT INTO app.saved_search (user_id, name, params) VALUES (%s, %s, %s) "
                            "RETURNING search_id, name, params, created_at",
                            (user_id, body.name, Jsonb(body.params))).fetchone()


@router.patch("/me/searches/{search_id}")
def search_update(search_id: int, body: SearchUpdate, user_id: int = Depends(current_user)):
    """Rename a saved search or replace its filters. The same CHECKs apply as on
    saving (400), the same unique name per user (409); someone else's -> 404 (RLS)."""
    fields = body.model_dump(exclude_unset=True, exclude_none=True)
    if not fields:
        raise HTTPException(400, detail="nothing to update")
    if "params" in fields:
        fields["params"] = Jsonb(fields["params"])
    # Column names from the model's fixed fields, quoted as identifiers; values are bind parameters.
    assignments = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in fields)
    with postgres.as_user(user_id) as conn:
        row = conn.execute(sql.SQL("UPDATE app.saved_search SET {} WHERE search_id = %s "
                                   "RETURNING search_id, name, params, created_at").format(assignments),
                           (*fields.values(), search_id)).fetchone()
    if row is None:                                    # missing, or someone else's (RLS hides it)
        raise HTTPException(404, detail="no such saved search")
    return row


@router.delete("/me/searches/{search_id}", status_code=204)
def search_delete(search_id: int, user_id: int = Depends(current_user)):
    with postgres.as_user(user_id) as conn:
        cur = conn.execute("DELETE FROM app.saved_search WHERE search_id = %s", (search_id,))
    if cur.rowcount == 0:                              # missing, or someone else's (RLS hides it)
        raise HTTPException(404, detail="no such saved search")
    return Response(status_code=204)
