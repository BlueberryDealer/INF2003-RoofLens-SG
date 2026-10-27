"""Building pages and market data.

If MongoDB is down, the read-model endpoints below (building page, nearby,
trend) answer from PostgreSQL instead, which holds the data the documents were
built from (mongo.first_available; the X-Data-Source header says which answered).
Only reviews have no copy in PostgreSQL, so the fallback page says they are
unavailable rather than showing zero reviews.

Several endpoints accept ?engine=mongo|pg and answer the same question from
either database, so the demo can show both side by side:
    /blocks/{id}            MongoDB read model (one document) - always MongoDB
    /blocks/{id}/sales      Postgres view over the normalised tables - always Postgres
    /blocks/{id}/nearby     $geoNear + 2dsphere   |  PostGIS ST_DWithin + GiST, KNN order
    /market/trend           yearly bucket docs     |  gold.market_monthly (materialized view)
"""

from __future__ import annotations

from typing import Literal

import psycopg
from fastapi import APIRouter, HTTPException, Query, Response
from psycopg_pool import PoolTimeout

from app.db import mongo, postgres

router = APIRouter(prefix="/api", tags=["buildings"])

AmenityType = Literal["mrt", "school", "hawker", "park", "clinic", "preschool", "supermarket"]
Engine = Literal["mongo", "pg"]

# Which amenities count, identical to the ranking's definition
# (silver.v_ranked_amenity in migration 013): MRT not LRT, primary schools,
# open hawker centres, parks of at least 1 ha.
MONGO_FILTER = {"mrt": {"type": "mrt", "rail_type": "MRT"},
                "school": {"type": "school", "has_primary": True},
                "hawker": {"type": "hawker", "is_open": True},
                "park": {"type": "park", "area_ha": {"$gte": 1}},
                "clinic": {"type": "clinic"}, "preschool": {"type": "preschool"},          # migration 030
                "supermarket": {"type": "supermarket"}}


def _profile(block_id: int, projection: dict | None = None) -> dict:
    doc = mongo.db.block_profiles.find_one({"_id": block_id}, projection)
    if doc is None:
        raise HTTPException(404, detail=f"building {block_id} not found")
    return doc


def _profile_pg(block_id: int) -> dict:
    """The block_profiles document for ONE building, built from PostgreSQL the
    same way scripts/etl/sync_mongo.py builds it (three indexed lookups)."""
    with postgres.read() as conn:
        b = conn.execute("""
            SELECT v.block_id, v.block_no, v.street_name, v.town_name, v.lease_commence_year,
                   ST_X(v.location::geometry) AS lng, ST_Y(v.location::geometry) AS lat,
                   (SELECT extract(year FROM max(anchor_month))::int FROM gold.block_recent_stats) AS anchor_year
            FROM silver.v_block_location v WHERE v.block_id = %s""", (block_id,)).fetchone()
        if b is None:
            raise HTTPException(404, detail=f"building {block_id} not found")
        prices = conn.execute("""
            SELECT ft.name AS flat_type, bs.txn_count, bs.median_price, bs.median_psm,
                   to_char(bs.last_sale_month, 'YYYY-MM') AS last_sale_month,
                   cp.median_premium_pct AS premium_vs_comparables_pct
            FROM gold.block_recent_stats bs
            JOIN silver.flat_type ft USING (flat_type_id)
            LEFT JOIN gold.block_comparable_premium cp USING (block_id, flat_type_id)
            WHERE bs.block_id = %s ORDER BY ft.name""", (block_id,)).fetchall()
        nearest = conn.execute("SELECT amenity_type, distance_m FROM gold.block_amenity_nearest WHERE block_id = %s",
                               (block_id,)).fetchall()
    doc = {"_id": b["block_id"],
           "address": {"block_no": b["block_no"], "street_name": b["street_name"], "town": b["town_name"]},
           "lease_commence_year": b["lease_commence_year"],
           "price_summary": [{k: v for k, v in p.items() if v is not None} for p in prices],
           "amenities": {"nearest_m": {r["amenity_type"]: r["distance_m"] for r in nearest}},
           "reviews": None}                               # reviews live only in MongoDB
    if b["anchor_year"]:
        doc["remaining_lease_years"] = 99 - (b["anchor_year"] - b["lease_commence_year"])
    if b["lat"] is not None:
        doc["location"] = {"type": "Point", "coordinates": [round(float(b["lng"]), 6), round(float(b["lat"]), 6)]}
    return doc


@router.get("/blocks/{block_id}")
def block_detail(block_id: int, response: Response):
    """Everything about one building in ONE indexed read: the document was built
    for exactly this page (extended reference, computed and subset patterns).
    MongoDB down: the same document from PostgreSQL, with reviews = null."""
    doc = mongo.first_available(lambda: _profile(block_id, {"sync": 0}), lambda: _profile_pg(block_id), response)
    reviews = doc.get("reviews")
    if reviews is not None:
        count = reviews.get("count", 0)
        reviews["average"] = round(reviews.get("rating_sum", 0) / count, 2) if count else None
        for r in reviews.get("recent", []):
            r["review_id"] = str(r["review_id"])
    doc["reviews_available"] = reviews is not None
    doc["block_id"] = doc.pop("_id")
    try:                                   # for the building illustration's height
        with postgres.read() as conn:      # precomputed per building (gold.block_sale_facts, migration 025)
            row = conn.execute("SELECT max_storey FROM gold.block_sale_facts WHERE block_id = %s", (block_id,)).fetchone()
        doc["max_storey"] = row["max_storey"] if row else None
    except (psycopg.OperationalError, PoolTimeout):
        doc["max_storey"] = None           # Postgres down: the page still works, the drawing uses a default height
    return doc


@router.get("/blocks/{block_id}/sales")
def block_sales(block_id: int, months: int = Query(24, ge=1, le=120)):
    """Individual recent sales, computed live from the snowflake (a view over 7
    joined tables); the 017 indexes make this a few index lookups."""
    with postgres.read() as conn:
        return conn.execute("""
            SELECT sale_month, flat_type, flat_model, storey_low, storey_high,
                   floor_area_sqm, resale_price, price_per_sqm, remaining_lease_years
            FROM silver.v_resale_detail
            WHERE block_id = %(block_id)s
              AND sale_month > (SELECT max(sale_month) FROM silver.resale_transaction)
                               - make_interval(months => %(months)s)
            ORDER BY sale_month DESC, resale_price DESC
        """, {"block_id": block_id, "months": months}).fetchall()


@router.get("/blocks/{block_id}/details")
def block_details(block_id: int):
    """Key facts per flat type, aggregated from every recorded sale in the building:
    floors sold, floor area, flat models, first and last sale. One GROUP BY over
    the building's sales (found through the (block_id, sale_month) index), plus a
    second grouping for the most common flat models. Duplicate-suspect rows from
    the source files are left out, as in the ranking."""
    with postgres.read() as conn:
        rows = conn.execute("""
            WITH s AS (
                SELECT ft.name AS flat_type, fm.name AS flat_model, t.storey_low, t.storey_high,
                       t.floor_area_sqm, t.sale_month
                FROM silver.resale_transaction t
                JOIN silver.flat_type  ft USING (flat_type_id)
                JOIN silver.flat_model fm USING (flat_model_id)
                WHERE t.block_id = %(block_id)s AND NOT t.is_possible_duplicate
            ),
            models AS (                       -- flat models, most common first
                SELECT flat_type, array_agg(flat_model ORDER BY n DESC, flat_model) AS flat_models
                FROM (SELECT flat_type, flat_model, count(*) AS n FROM s GROUP BY 1, 2) m
                GROUP BY flat_type
            )
            SELECT s.flat_type, count(*) AS sales,
                   min(s.sale_month) AS first_sale, max(s.sale_month) AS last_sale,
                   min(s.storey_low) AS storey_min, max(s.storey_high) AS storey_max,
                   min(s.floor_area_sqm) AS area_min, max(s.floor_area_sqm) AS area_max,
                   percentile_disc(0.5) WITHIN GROUP (ORDER BY s.floor_area_sqm) AS area_typical,
                   m.flat_models
            FROM s JOIN models m USING (flat_type)
            GROUP BY s.flat_type, m.flat_models
            ORDER BY s.flat_type
        """, {"block_id": block_id}).fetchall()
        if not rows and conn.execute("SELECT 1 FROM silver.block WHERE block_id = %s", (block_id,)).fetchone() is None:
            raise HTTPException(404, detail=f"building {block_id} not found")
    return rows


@router.get("/blocks/{block_id}/nearby")
def block_nearby(block_id: int, response: Response, type: AmenityType = "mrt",
                 radius: int = Query(800, ge=50, le=2000), engine: Engine = "mongo"):
    """Amenities of one type within `radius` metres, nearest first.
    Note: for parks, MongoDB measures to a point inside the park and PostGIS to
    its edge, so park distances legitimately differ between engines."""
    def from_mongo():
        loc = _profile(block_id, {"location": 1}).get("location")
        if not loc:
            return []                                     # building without a verified location
        return list(mongo.db.amenities.aggregate([
            {"$geoNear": {"near": loc, "distanceField": "distance_m", "maxDistance": radius,
                          "spherical": True, "query": MONGO_FILTER[type]}},
            {"$project": {"_id": 0, "id": "$_id", "name": 1, "distance_m": {"$round": ["$distance_m", 0]},
                          "location": 1}},
        ]))
    if engine == "mongo":
        return mongo.first_available(from_mongo, lambda: _nearby_pg(block_id, type, radius), response)
    response.headers["X-Data-Source"] = "postgres"
    return _nearby_pg(block_id, type, radius)


def _nearby_pg(block_id: int, type: str, radius: int) -> list:
    with postgres.read() as conn:
        return conn.execute("""
            SELECT a.amenity_id AS id, a.name,
                   round(ST_Distance(a.geog, b.location)) AS distance_m,
                   -- same shape as MongoDB's 'location' (GeoJSON point), for the map
                   json_build_object('type', 'Point', 'coordinates', json_build_array(
                       ST_X(ST_PointOnSurface(a.geog::geometry)), ST_Y(ST_PointOnSurface(a.geog::geometry)))) AS location
            FROM silver.v_block_location b
            JOIN silver.v_ranked_amenity a
              ON a.rank_type = %(type)s AND ST_DWithin(a.geog, b.location, %(radius)s)
            WHERE b.block_id = %(block_id)s
            ORDER BY a.geog <-> b.location               -- KNN order using the GiST index
        """, {"block_id": block_id, "type": type, "radius": radius}).fetchall()


@router.get("/market/trend")
def market_trend(town: str, flat_type: str, response: Response, years: int = Query(10, ge=1, le=35),
                 engine: Engine = "mongo"):
    """Monthly median price for a town and flat type over the last `years` years."""
    town, flat_type = town.upper(), flat_type.upper()
    if engine == "mongo":
        return mongo.first_available(lambda: _trend_mongo(town, flat_type, years),
                                     lambda: _trend_pg(town, flat_type, years), response)
    response.headers["X-Data-Source"] = "postgres"
    return _trend_pg(town, flat_type, years)


def _trend_mongo(town: str, flat_type: str, years: int) -> list:
    latest = mongo.db.market_snapshots.find_one({"town": town, "flat_type": flat_type},
                                                {"year": 1}, sort=[("year", -1)])
    if latest is None:
        return []
    out = []
    # Bucket pattern: one document per year, so 10 years = 10 documents.
    for d in mongo.db.market_snapshots.find({"town": town, "flat_type": flat_type,
                                             "year": {"$gte": latest["year"] - years + 1}}).sort("year", 1):
        out += [{"month": f"{d['year']}-{m['month']:02d}", "txn_count": m["txn_count"],
                 "median_price": m["median_price"]} for m in sorted(d["months"], key=lambda m: m["month"])]
    return out


def _trend_pg(town: str, flat_type: str, years: int) -> list:
    with postgres.read() as conn:
        return conn.execute("""
            SELECT to_char(m.sale_month, 'YYYY-MM') AS month, m.txn_count, m.median_price
            FROM gold.market_monthly m
            JOIN silver.town tw USING (town_id)
            JOIN silver.flat_type ft USING (flat_type_id)
            WHERE tw.town_name = %(town)s AND ft.name = %(flat_type)s
              AND m.sale_month >= make_date(
                    (SELECT extract(year FROM max(sale_month))::int FROM gold.market_monthly) - %(years)s + 1, 1, 1)
            ORDER BY m.sale_month
        """, {"town": town, "flat_type": flat_type, "years": years}).fetchall()
