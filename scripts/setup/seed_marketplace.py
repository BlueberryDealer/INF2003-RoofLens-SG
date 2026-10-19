"""Create demo sellers, buyers, listings, viewings and offers (migration 021).

Usage (repo root, Postgres running, migration 021 applied, venv active):
    python scripts/setup/seed_marketplace.py              # 400 listings
    python scripts/setup/seed_marketplace.py --listings 1000

The resale records are real, but who is selling now is not public, so this
data is SYNTHETIC (the project FAQ allows generated user data). It is built
from real buildings: every listing is a flat type that really sold in that
building, on a floor and with a floor area seen in its sales, at an asking
price near its recent median.

Demo accounts (all end in @demo.rooflens; re-running replaces them):
    demo-seller@demo.rooflens   owns 3 listings with offers and viewings
    demo-buyer@demo.rooflens    has viewings and offers on other listings
Their password is DEMO_PASSWORD from .env (never committed). If it is not set,
a random one is generated and printed once.

Runs as the admin user, which owns the tables, so row-level security does not
apply; the constraints and triggers still do (that is why the slots and status
changes below follow the rules).
"""

from __future__ import annotations

import argparse
import os
import random
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from psycopg import errors
from psycopg.types.range import Range

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect  # noqa: E402

SGT = timezone(timedelta(hours=8))
NOTES = [
    "Well-kept unit, move-in condition.", "Renovated kitchen and bathrooms.", "Unblocked view, breezy.",
    "Near the lift lobby.", "Original condition, priced to sell.", "Corner unit, quiet.",
    "Bright and windy, no west sun.", "Short walk to the bus stop.", None, None,
]


def slot(days: int, hhmm: tuple[int, int]) -> Range:
    day = datetime.now(SGT).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days)
    start = day.replace(hour=hhmm[0], minute=hhmm[1])
    return Range(start, start + timedelta(minutes=30), "[)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listings", type=int, default=400)
    ap.add_argument("--seed", type=int, default=2003)
    args = ap.parse_args()
    rnd = random.Random(args.seed)

    load_dotenv(REPO_ROOT / ".env")
    password = os.getenv("DEMO_PASSWORD")
    generated = not password
    if generated:
        password = secrets.token_urlsafe(9)
    elif len(password) < 8:
        sys.exit("DEMO_PASSWORD in .env must be at least 8 characters (the same rule as every account).")

    with connect() as pg:
        pg.execute("DELETE FROM app.app_user WHERE email LIKE '%%@demo.rooflens'")   # cascades to their rows

        def user(email: str, name: str) -> int:
            return pg.execute("SELECT app.register_user(%s, %s, %s)", (email, name, password)).fetchone()[0]

        demo_seller = user("demo-seller@demo.rooflens", "Demo Seller")
        demo_buyer = user("demo-buyer@demo.rooflens", "Demo Buyer")
        sellers = [user(f"seller{i}@demo.rooflens", f"Seller {i}") for i in range(1, 61)]
        buyers = [user(f"buyer{i}@demo.rooflens", f"Buyer {i}") for i in range(1, 41)]

        # Real (building, flat type) pairs with recent sales, plus a floor and an
        # area that actually occur in that building's sales.
        candidates = pg.execute("""
            SELECT bs.block_id, bs.flat_type_id, bs.median_price,
                   (SELECT t.storey_low + floor(random() * (t.storey_high - t.storey_low + 1))::int
                    FROM silver.resale_transaction t
                    WHERE t.block_id = bs.block_id AND t.flat_type_id = bs.flat_type_id
                    ORDER BY t.sale_month DESC LIMIT 1) AS storey,
                   (SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY t.floor_area_sqm)
                    FROM silver.resale_transaction t
                    WHERE t.block_id = bs.block_id AND t.flat_type_id = bs.flat_type_id) AS area
            FROM gold.block_recent_stats bs
            WHERE bs.txn_count >= 3
            ORDER BY md5(bs.block_id::text || bs.flat_type_id::text || %s)
            LIMIT %s
        """, (str(args.seed), args.listings)).fetchall()

        listings = []
        for i, (block_id, ft, median, storey, area) in enumerate(candidates):
            seller = demo_seller if i < 3 else rnd.choice(sellers)
            asking = round(float(median) * rnd.uniform(0.96, 1.10), -3)
            lid = pg.execute("""
                INSERT INTO app.listing (seller_id, block_id, flat_type_id, storey, floor_area_sqm, asking_price, description)
                VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING listing_id
            """, (seller, block_id, ft, storey, area, asking, rnd.choice(NOTES))).fetchone()[0]
            listings.append((lid, seller, asking))

        offers = viewings = accepted = 0
        times = [(h, m) for h in range(10, 20) for m in (0, 30)]
        for i, (lid, seller, asking) in enumerate(listings):
            people = [b for b in buyers + [demo_buyer] if b != seller]
            if i < 3:                                       # the demo seller's flats get activity
                n_offers, n_views = 3, 3
            else:
                n_offers, n_views = rnd.choice([0, 0, 1, 1, 2, 3]), rnd.choice([0, 1, 1, 2, 3])
            if 3 <= i < 13:                                 # the demo buyer is busy too
                people = [demo_buyer] + people
            for b in people[:n_views] if i < 13 else rnd.sample(people, n_views):
                for _ in range(5):                          # find a free slot for this buyer and flat
                    try:
                        with pg.transaction():
                            pg.execute("INSERT INTO app.viewing (listing_id, buyer_id, slot) VALUES (%s, %s, %s)",
                                       (lid, b, slot(rnd.randint(1, 10), rnd.choice(times))))
                        viewings += 1
                        break
                    except errors.ExclusionViolation:      # the constraint at work: try another time
                        continue
            for b in people[:n_offers] if i < 13 else rnd.sample(people, n_offers):
                pg.execute("INSERT INTO app.offer (listing_id, buyer_id, amount) VALUES (%s, %s, %s)",
                           (lid, b, round(asking * rnd.uniform(0.92, 1.0), -3)))
                offers += 1
            # About 1 in 10 other listings already has an accepted offer.
            if i >= 13 and n_offers and rnd.random() < 0.1:
                pg.execute("""UPDATE app.offer SET status = 'accepted'
                              WHERE offer_id = (SELECT max(offer_id) FROM app.offer WHERE listing_id = %s)""", (lid,))
                pg.execute("UPDATE app.offer SET status = 'rejected' WHERE listing_id = %s AND status = 'pending'", (lid,))
                pg.execute("UPDATE app.listing SET status = 'under_offer' WHERE listing_id = %s", (lid,))
                accepted += 1
        pg.commit()

    print(f"{len(listings)} listings, {viewings} viewings, {offers} offers ({accepted} accepted) "
          f"from {len(sellers) + 1} sellers and {len(buyers) + 1} buyers.")
    print("Log in as demo-seller@demo.rooflens or demo-buyer@demo.rooflens", end="")
    print(f" with password {password}  (add DEMO_PASSWORD={password} to .env to keep it)" if generated
          else " with DEMO_PASSWORD from .env.")


if __name__ == "__main__":
    main()
