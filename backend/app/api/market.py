"""Buying and selling: listings, viewing bookings and offers (migration 021).

The API stays thin on purpose. Each action that can race with another user is
ONE call to a Postgres function (app.book_viewing, app.make_offer,
app.accept_offer), which does its checks, locks and writes in one transaction.
Who may see or change what is decided by row-level security, as for the
watchlist. The API's job is to pass the logged-in user and translate refusals
(errors.py): a taken slot is the exclusion constraint answering 409.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import sql
from pydantic import BaseModel, Field

from app.auth import current_user, optional_user
from app.db import postgres

router = APIRouter(prefix="/api", tags=["buying & selling"])

# Public columns of a listing (seller_id is replaced by is_mine). A constant, put into the
# queries below as text; every value in those queries is a bind parameter.
LISTING = """listing_id, block_id, block_no, street_name, town_name, flat_type, flat_type_id, storey,
             floor_area_sqm, asking_price, description, status, created_at, median_price, vs_median_pct,
             seller_id = app.current_user_id() IS TRUE AS is_mine"""


class ListingAdd(BaseModel):
    block_id: int
    flat_type_id: int
    storey: int
    floor_area_sqm: float
    asking_price: float
    description: str | None = None


class ListingUpdate(BaseModel):
    asking_price: float | None = None
    description: str | None = None
    status: Literal["sold", "withdrawn"] | None = None


class ViewingAdd(BaseModel):
    starts_at: datetime = Field(description="start of a 30-minute slot, with time zone")


class OfferAdd(BaseModel):
    amount: float


# Calls to the app.* functions below cast every parameter: Postgres picks a function
# only on an exact type match, and Python sends floats as double precision.

# ---------------------------------------------------------------- listings

@router.get("/listings")
def listings(block_id: int | None = None, user_id: int | None = Depends(optional_user)):
    """Flats on the market (open or under offer), optionally in one building.
    The partial index listing_block_active covers exactly this filter."""
    with postgres.as_user(user_id) as conn:
        return conn.execute(f"""
            SELECT {LISTING} FROM app.v_listing
            WHERE status IN ('open', 'under_offer') AND (%(b)s::int IS NULL OR block_id = %(b)s)
            ORDER BY status, asking_price
        """, {"b": block_id}).fetchall()


@router.get("/listings/{listing_id}")
def listing(listing_id: int, user_id: int | None = Depends(optional_user)):
    with postgres.as_user(user_id) as conn:
        row = conn.execute(f"SELECT {LISTING} FROM app.v_listing WHERE listing_id = %s", (listing_id,)).fetchone()
    if row is None:
        raise HTTPException(404, detail=f"listing {listing_id} not found")
    return row


@router.post("/listings", status_code=201)
def add_listing(body: ListingAdd, user_id: int = Depends(current_user)):
    """seller_id comes from the token; RLS refuses any other value anyway.
    Unknown building or flat type -> 404 (foreign keys); bad values -> 400 (CHECKs)."""
    with postgres.as_user(user_id) as conn:
        new_id = conn.execute("""
            INSERT INTO app.listing (seller_id, block_id, flat_type_id, storey, floor_area_sqm, asking_price, description)
            VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING listing_id
        """, (user_id, body.block_id, body.flat_type_id, body.storey, body.floor_area_sqm,
              body.asking_price, body.description or None)).fetchone()["listing_id"]
        return conn.execute(f"SELECT {LISTING} FROM app.v_listing WHERE listing_id = %s", (new_id,)).fetchone()


@router.patch("/listings/{listing_id}")
def update_listing(listing_id: int, body: ListingUpdate, user_id: int = Depends(current_user)):
    """Change the price or description, or close the listing (sold / withdrawn).
    The status change is checked by the listing_guard trigger, and closing it
    turns down open offers and cancels upcoming viewings (listing_closed trigger)."""
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(400, detail="nothing to change")
    # Column names come from the model's fixed fields and are quoted as identifiers;
    # the values are bind parameters.
    sets = sql.SQL(", ").join(sql.SQL("{} = {}").format(sql.Identifier(k), sql.Placeholder(k)) for k in changes)
    with postgres.as_user(user_id) as conn:
        row = conn.execute(sql.SQL("UPDATE app.listing SET {} WHERE listing_id = %(id)s RETURNING listing_id")
                           .format(sets), {**changes, "id": listing_id}).fetchone()
        if row is None:                                             # RLS: not found OR not yours
            raise HTTPException(404, detail="listing not found among your listings")
        return conn.execute(f"SELECT {LISTING} FROM app.v_listing WHERE listing_id = %s", (listing_id,)).fetchone()


# ---------------------------------------------------------------- viewings

@router.get("/listings/{listing_id}/taken")
def taken_slots(listing_id: int, days: int = Query(14, ge=1, le=30)):
    """Start times already booked, without saying by whom (app.taken_slots is a
    SECURITY DEFINER function that returns only the time ranges)."""
    now = datetime.now(timezone.utc)
    with postgres.read() as conn:
        return [r["starts_at"] for r in conn.execute(
            "SELECT lower(s) AS starts_at FROM app.taken_slots(%s::int, %s::timestamptz, %s::timestamptz) s",
            (listing_id, now, now + timedelta(days=days))).fetchall()]


@router.post("/listings/{listing_id}/viewings", status_code=201)
def book_viewing(listing_id: int, body: ViewingAdd, user_id: int = Depends(current_user)):
    """Slot already taken -> 409 from the exclusion constraint viewing_no_double_booking,
    even when two buyers press the button at the same instant. A booking that lost
    a deadlock to another buyer of the same slot is retried (postgres.retrying)."""
    def attempt():
        with postgres.as_user(user_id) as conn:
            return conn.execute("""SELECT viewing_id, listing_id, lower(slot) AS starts_at, upper(slot) AS ends_at, status
                                   FROM app.book_viewing(%s::int, %s::timestamptz)""", (listing_id, body.starts_at)).fetchone()
    return postgres.retrying(attempt)


@router.post("/viewings/{viewing_id}/cancel")
def cancel_viewing(viewing_id: int, user_id: int = Depends(current_user)):
    """Buyer or seller (RLS: viewing_change). Cancelled stays cancelled (trigger)."""
    with postgres.as_user(user_id) as conn:
        row = conn.execute("UPDATE app.viewing SET status = 'cancelled' WHERE viewing_id = %s "
                           "RETURNING viewing_id, status", (viewing_id,)).fetchone()
    if row is None:
        raise HTTPException(404, detail="viewing not found")
    return row


# ---------------------------------------------------------------- offers

@router.post("/listings/{listing_id}/offers", status_code=201)
def make_offer(listing_id: int, body: OfferAdd, user_id: int = Depends(current_user)):
    with postgres.as_user(user_id) as conn:
        return conn.execute("SELECT offer_id, listing_id, amount, status, created_at FROM app.make_offer(%s::int, %s::numeric)",
                            (listing_id, body.amount)).fetchone()


@router.post("/offers/{offer_id}/accept")
def accept_offer(offer_id: int, user_id: int = Depends(current_user)):
    """Locks the listing (FOR UPDATE), accepts this offer, turns down the others and
    marks the listing under offer: all or nothing, in one transaction."""
    with postgres.as_user(user_id) as conn:
        return conn.execute("SELECT offer_id, listing_id, amount, status, decided_at FROM app.accept_offer(%s::int)",
                            (offer_id,)).fetchone()


def _set_offer(offer_id: int, user_id: int, status: str) -> dict:
    # Who may do this (seller rejects, buyer withdraws) is checked by the offer_guard trigger.
    with postgres.as_user(user_id) as conn:
        row = conn.execute("UPDATE app.offer SET status = %s WHERE offer_id = %s "
                           "RETURNING offer_id, listing_id, amount, status, decided_at", (status, offer_id)).fetchone()
    if row is None:
        raise HTTPException(404, detail="offer not found")
    return row


@router.post("/offers/{offer_id}/reject")
def reject_offer(offer_id: int, user_id: int = Depends(current_user)):
    return _set_offer(offer_id, user_id, "rejected")


@router.post("/offers/{offer_id}/withdraw")
def withdraw_offer(offer_id: int, user_id: int = Depends(current_user)):
    return _set_offer(offer_id, user_id, "withdrawn")


# ---------------------------------------------------------------- my activity

@router.get("/me/market")
def my_market(user_id: int = Depends(current_user)):
    """Everything the user is buying and selling. The queries have no user filter
    for viewings and offers: row-level security already limits them to rows where
    the user is the buyer or the seller, and the CASE splits the two roles.
    Sellers see buyers as "Buyer A", "Buyer B" (no names or emails)."""
    with postgres.as_user(user_id) as conn:
        selling = conn.execute(f"SELECT {LISTING} FROM app.v_listing WHERE seller_id = %s "
                               "ORDER BY status = 'open' DESC, created_at DESC", (user_id,)).fetchall()
        offers = conn.execute("""
            SELECT o.offer_id, o.listing_id, o.amount, o.status, o.created_at, o.decided_at,
                   o.buyer_id = %(me)s AS is_mine,
                   'Buyer ' || chr(64 + dense_rank() OVER (PARTITION BY o.listing_id ORDER BY o.buyer_id)::int) AS buyer
            FROM app.offer o ORDER BY o.created_at DESC
        """, {"me": user_id}).fetchall()
        viewings = conn.execute("""
            SELECT v.viewing_id, v.listing_id, lower(v.slot) AS starts_at, upper(v.slot) AS ends_at, v.status,
                   v.buyer_id = %(me)s AS is_mine,
                   'Buyer ' || chr(64 + dense_rank() OVER (PARTITION BY v.listing_id ORDER BY v.buyer_id)::int) AS buyer
            FROM app.viewing v ORDER BY lower(v.slot)
        """, {"me": user_id}).fetchall()
        mine = {r["listing_id"] for r in selling}
        others = sorted({r["listing_id"] for r in offers + viewings if r["is_mine"]} - mine)
        buying_listings = conn.execute(f"SELECT {LISTING} FROM app.v_listing WHERE listing_id = ANY(%s)",
                                       (others,)).fetchall() if others else []
    for r in offers + viewings:
        if r["is_mine"]:
            r.pop("buyer")                         # a buyer doesn't need their own alias
    return {
        "selling": [{**ls, "offers": [o for o in offers if o["listing_id"] == ls["listing_id"]],
                     "viewings": [v for v in viewings if v["listing_id"] == ls["listing_id"]]} for ls in selling],
        "buying": [{**ls, "offers": [o for o in offers if o["listing_id"] == ls["listing_id"] and o["is_mine"]],
                    "viewings": [v for v in viewings if v["listing_id"] == ls["listing_id"] and v["is_mine"]]}
                   for ls in buying_listings],
    }
