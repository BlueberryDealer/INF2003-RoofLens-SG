"""Project Postgres (silver/gold) into MongoDB read models.

Usage (repo root, both databases running, venv active):
    python scripts/etl/sync_mongo.py                       # all three collections
    python scripts/etl/sync_mongo.py --only amenities      # one collection

Run it after the Postgres pipeline:
    CALL silver.load_resale(); CALL gold.refresh(); CALL gold.refresh_amenity_nearest();

Consistency rules (docs/database-design/mongodb-design.md, section 4):
  1. Postgres owns this data; MongoDB holds projections of it.
  2. Projections are only written here, never edited directly.
  3. Field-level ownership in block_profiles: this job owns every field EXCEPT
     'reviews', so it updates with $set and never replaces the whole document.
  4. Versioned and idempotent: every document gets sync.source_version = run_id;
     after a successful run, documents with an older version are stale and deleted.
     Running twice changes nothing but the version and timestamp.
  7. Reconciliation: counts are compared with Postgres at the end of the run.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from psycopg.rows import dict_row
from pymongo import MongoClient, ReplaceOne, UpdateOne
from pymongo.errors import BulkWriteError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_bronze_resale import connect  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
COLLECTIONS = ["block_profiles", "amenities", "market_snapshots"]
BATCH = 1000


def bson_safe(v):
    """psycopg returns NUMERIC as Decimal and DATE as date; BSON can store neither."""
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day, tzinfo=timezone.utc)
    if isinstance(v, dict):
        return {k: bson_safe(x) for k, x in v.items()}
    if isinstance(v, list):
        return [bson_safe(x) for x in v]
    return v


def point(lng, lat) -> dict:
    return {"type": "Point", "coordinates": [round(float(lng), 6), round(float(lat), 6)]}


# ---------------------------------------------------------------- block_profiles

def block_profile_ops(pg, sync: dict) -> list:
    blocks = pg.execute("""
        SELECT v.block_id, v.block_no, v.street_name, v.town_name, v.lease_commence_year,
               ST_X(v.location::geometry) AS lng, ST_Y(v.location::geometry) AS lat
        FROM silver.v_block_location v ORDER BY v.block_id
    """).fetchall()
    anchor = pg.execute("SELECT max(anchor_month) AS m FROM gold.block_recent_stats").fetchone()["m"]

    prices = defaultdict(list)
    for r in pg.execute("""
        SELECT bs.block_id, ft.name AS flat_type, bs.txn_count, bs.median_price, bs.median_psm,
               to_char(bs.last_sale_month, 'YYYY-MM') AS last_sale_month,
               cp.median_premium_pct AS premium_vs_comparables_pct
        FROM gold.block_recent_stats bs
        JOIN silver.flat_type ft USING (flat_type_id)
        LEFT JOIN gold.block_comparable_premium cp USING (block_id, flat_type_id)
        ORDER BY bs.block_id, ft.name
    """):
        b = r.pop("block_id")
        prices[b].append({k: v for k, v in r.items() if v is not None})

    nearest = defaultdict(dict)
    for r in pg.execute("SELECT block_id, amenity_type, distance_m FROM gold.block_amenity_nearest"):
        nearest[r["block_id"]][r["amenity_type"]] = r["distance_m"]

    ops = []
    for b in blocks:
        doc = {
            "address": {"block_no": b["block_no"], "street_name": b["street_name"], "town": b["town_name"]},
            "lease_commence_year": b["lease_commence_year"],
            "price_summary": prices.get(b["block_id"], []),
            "amenities": {"nearest_m": nearest.get(b["block_id"], {})},
            "sync": sync,
        }
        if anchor:
            # Computed pattern: a derived value stored in the read model on purpose.
            doc["remaining_lease_years"] = 99 - (anchor.year - b["lease_commence_year"])
        update = {
            "$set": bson_safe(doc),
            # 'reviews' belongs to the review write path: initialise it on insert only.
            "$setOnInsert": {"reviews": {"count": 0, "rating_sum": 0, "recent": []}},
        }
        if b["lat"] is not None:
            update["$set"]["location"] = point(b["lng"], b["lat"])
        else:
            update["$unset"] = {"location": ""}   # e.g. a geocode rejected since the last sync
        ops.append(UpdateOne({"_id": b["block_id"]}, update, upsert=True))
    return ops


# ---------------------------------------------------------------- amenities

LEVELS = {"PRIMARY": "primary", "JUNIOR COLLEGE": "junior_college",
          "CENTRALISED INSTITUTE": "centralised_institute"}


def school_level(raw: str) -> str:
    if raw in LEVELS:
        return LEVELS[raw]
    if raw.startswith("SECONDARY"):
        return "secondary"
    if raw.startswith("MIXED LEVEL"):
        return "mixed"
    raise ValueError(f"Unknown MOE school level {raw!r}: add it to LEVELS")


def amenity_ops(pg, sync: dict) -> list:
    rows = pg.execute("""
        SELECT a.source_key, a.amenity_type, a.name,
               -- ST_PointOnSurface is always INSIDE the shape (a centroid of an
               -- L-shaped park can fall outside it).
               ST_X(ST_PointOnSurface(a.geog::geometry)) AS lng,
               ST_Y(ST_PointOnSurface(a.geog::geometry)) AS lat,
               CASE WHEN a.amenity_type = 'park'
                    THEN ST_AsGeoJSON(ST_CollectionExtract(a.geog::geometry, 3), 6) END AS boundary,
               m.station_name, m.exit_code, m.rail_type,
               s.level, s.is_primary, s.postal_code,
               h.status, h.is_open, h.cooked_food_stalls,
               p.area_ha, p.is_nature_reserve,
               c.hci_code, c.programmes, c.postal_code AS clinic_postal,
               ps.centre_code, sm.licence_no, sm.postal_code AS market_postal
        FROM silver.amenity a
        LEFT JOIN silver.mrt_exit      m USING (amenity_id)
        LEFT JOIN silver.school        s USING (amenity_id)
        LEFT JOIN silver.hawker_centre h USING (amenity_id)
        LEFT JOIN silver.park          p USING (amenity_id)
        LEFT JOIN silver.clinic        c USING (amenity_id)          -- migration 030
        LEFT JOIN silver.preschool    ps USING (amenity_id)
        LEFT JOIN silver.supermarket  sm USING (amenity_id)
        ORDER BY a.source_key
    """).fetchall()
    ops = []
    for r in rows:
        t = r["amenity_type"]
        doc = {"_id": r["source_key"], "type": "mrt" if t == "mrt_exit" else t, "name": r["name"],
               "location": point(r["lng"], r["lat"]), "sync": sync}
        if t == "mrt_exit":
            doc.update(station_name=r["station_name"], rail_type=r["rail_type"])
            if r["exit_code"]:
                doc["exit_code"] = r["exit_code"]
        elif t == "school":
            doc.update(level=school_level(r["level"]), has_primary=r["is_primary"],
                       postal_code=r["postal_code"])
        elif t == "hawker":
            doc.update(status=r["status"], is_open=r["is_open"])
            if r["cooked_food_stalls"] is not None:
                doc["stalls"] = r["cooked_food_stalls"]
        elif t == "park":
            doc.update(boundary=json.loads(r["boundary"]), area_ha=r["area_ha"],
                       is_nature_reserve=r["is_nature_reserve"])
        elif t == "clinic":
            doc.update(programmes=list(r["programmes"] or []),
                       **{k: v for k, v in (("hci_code", r["hci_code"]), ("postal_code", r["clinic_postal"])) if v})
        elif t == "preschool" and r["centre_code"]:
            doc["centre_code"] = r["centre_code"]
        elif t == "supermarket":
            doc.update(licence_no=r["licence_no"], **({"postal_code": r["market_postal"]} if r["market_postal"] else {}))
        # Wholly owned by this job, so replacing the whole document is correct here.
        ops.append(ReplaceOne({"_id": doc["_id"]}, bson_safe(doc), upsert=True))
    return ops


# ---------------------------------------------------------------- market_snapshots

def market_snapshot_ops(pg, sync: dict) -> list:
    months = defaultdict(list)
    for r in pg.execute("""
        SELECT tw.town_name AS town, ft.name AS flat_type,
               extract(year FROM t.sale_month)::int AS year, extract(month FROM t.sale_month)::int AS month,
               count(*) AS txn_count,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY t.resale_price)  AS median_price,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY t.price_per_sqm) AS median_psm
        FROM silver.resale_transaction t
        JOIN silver.block b USING (block_id)
        JOIN silver.street s USING (street_id)
        JOIN silver.town tw USING (town_id)
        JOIN silver.flat_type ft USING (flat_type_id)
        GROUP BY 1, 2, 3, 4
        ORDER BY 1, 2, 3, 4
    """):
        key = (r["town"], r["flat_type"], r["year"])
        months[key].append({"month": r["month"], "txn_count": r["txn_count"],
                            "median_price": round(r["median_price"], 2),
                            "median_psm": round(r["median_psm"], 2)})
    ops = []
    for (town, ft, year), ms in months.items():
        doc = {"_id": f"{town}|{ft}|{year}", "town": town, "flat_type": ft, "year": year,
               "months": ms, "sync": sync}
        ops.append(ReplaceOne({"_id": doc["_id"]}, bson_safe(doc), upsert=True))
    return ops


BUILDERS = {"block_profiles": block_profile_ops, "amenities": amenity_ops,
            "market_snapshots": market_snapshot_ops}


# ---------------------------------------------------------------- run

def mongo_db():
    uri = (f"mongodb://{os.environ['MONGO_ROOT_USER']}:{os.environ['MONGO_ROOT_PASSWORD']}"
           f"@{os.getenv('MONGO_HOST', 'localhost')}:{os.getenv('MONGO_PORT', '27017')}/"
           f"?authSource=admin&directConnection=true")   # single-node replica set (docker-compose.yml)
    return MongoClient(uri)[os.environ["MONGO_DB"]]


def write(coll, ops: list) -> int:
    for i in range(0, len(ops), BATCH):
        try:
            coll.bulk_write(ops[i:i + BATCH], ordered=False)
        except BulkWriteError as e:
            first = e.details["writeErrors"][0]
            raise RuntimeError(
                f"{coll.name}: {len(e.details['writeErrors'])} documents rejected. First: "
                f"{first.get('errmsg')} | details: {json.dumps(first.get('errInfo', {}), default=str)[:800]}"
            ) from None
    return len(ops)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", choices=COLLECTIONS)
    args = ap.parse_args()
    load_dotenv(REPO_ROOT / ".env")
    targets = [args.only] if args.only else COLLECTIONS

    mdb = mongo_db()
    with connect() as pg:
        pg.row_factory = dict_row
        run_id = pg.execute("INSERT INTO gold.sync_run (collections) VALUES (%s) RETURNING run_id",
                            (targets,)).fetchone()["run_id"]
        pg.commit()
        sync = {"source_version": run_id, "synced_at": datetime.now(timezone.utc)}
        written, deleted = {}, {}
        try:
            for name in targets:
                ops = BUILDERS[name](pg, sync)
                written[name] = write(mdb[name], ops)
                # Rule 4: only after every write succeeded, remove what this run didn't touch.
                deleted[name] = mdb[name].delete_many({"sync.source_version": {"$lt": run_id}}).deleted_count
                print(f"  {name:<17} {written[name]:>7,} written  {deleted[name]:>5,} stale deleted")
        except Exception as e:
            pg.execute("UPDATE gold.sync_run SET status='failed', finished_at=now(), error=%s, "
                       "docs_written=%s WHERE run_id=%s", (str(e)[:2000], json.dumps(written), run_id))
            pg.commit()
            sys.exit(f"Sync run {run_id} FAILED: {e}")
        pg.execute("UPDATE gold.sync_run SET status='succeeded', finished_at=now(), "
                   "docs_written=%s, docs_deleted=%s WHERE run_id=%s",
                   (json.dumps(written), json.dumps(deleted), run_id))
        pg.commit()

        # Rule 7: reconcile counts with Postgres.
        expected = {
            "block_profiles": pg.execute("SELECT count(*) AS n FROM silver.block").fetchone()["n"],
            "amenities": pg.execute("SELECT count(*) AS n FROM silver.amenity").fetchone()["n"],
            # One bucket document per (town, flat type, year) that has any sale.
            "market_snapshots": pg.execute("""
                SELECT count(*) AS n FROM (
                    SELECT DISTINCT s.town_id, t.flat_type_id, extract(year FROM t.sale_month)
                    FROM silver.resale_transaction t
                    JOIN silver.block b USING (block_id) JOIN silver.street s USING (street_id)) x
            """).fetchone()["n"],
        }
        for name in targets:
            n = mdb[name].count_documents({"sync.source_version": run_id})
            exp = expected[name]
            print(f"  check {name:<11} MongoDB {n:,} vs Postgres {exp:,}  {'OK' if n == exp else 'MISMATCH'}")
    print(f"Sync run {run_id} succeeded.")


if __name__ == "__main__":
    main()
