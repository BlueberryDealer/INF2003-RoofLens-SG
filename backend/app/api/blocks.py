"""Building pages and market data (api-spec section 3).

Several endpoints accept ?engine=mongo|pg and answer the same question from
either database, so the demo can show both side by side:
    /blocks/{id}            MongoDB read model (one document) - always MongoDB
    /blocks/{id}/sales      Postgres view over the normalised tables - always Postgres
    /blocks/{id}/nearby     $geoNear + 2dsphere   |  PostGIS ST_DWithin + GiST, KNN order
    /market/trend           yearly bucket docs     |  gold.market_monthly (materialized view)
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from app.db import mongo, postgres

router = APIRouter(prefix="/api", tags=["buildings"])

AmenityType = Literal["mrt", "school", "hawker", "park"]
Engine = Literal["mongo", "pg"]

# Which amenities count, identical to the ranking's definition
# (silver.v_ranked_amenity in migration 013): MRT not LRT, primary schools,
# open hawker centres, parks of at least 1 ha.
MONGO_FILTER = {"mrt": {"type": "mrt", "rail_type": "MRT"},
                "school": {"type": "school", "has_primary": True},
                "hawker": {"type": "hawker", "is_open": True},
                "park": {"type": "park", "area_ha": {"$gte": 1}}}


def _profile(block_id: int, projection: dict | None = None) -> dict:
    doc = mongo.db.block_profiles.find_one({"_id": block_id}, projection)
    if doc is None:
        raise HTTPException(404, detail=f"building {block_id} not found")
    return doc


@router.get("/blocks/{block_id}")
def block_detail(block_id: int):
    """Everything about one building in ONE indexed read: the document was built
    for exactly this page (extended reference, computed and subset patterns)."""
    doc = _profile(block_id, {"sync": 0})
    reviews = doc.get("reviews") or {}
    count = reviews.get("count", 0)
    reviews["average"] = round(reviews.get("rating_sum", 0) / count, 2) if count else None
    for r in reviews.get("recent", []):
        r["review_id"] = str(r["review_id"])
    doc["block_id"] = doc.pop("_id")
    with postgres.read() as conn:          # for the building illustration's height
        # precomputed per building (gold.block_sale_facts, migration 025)
        row = conn.execute("SELECT max_storey FROM gold.block_sale_facts WHERE block_id = %s", (block_id,)).fetchone()
        doc["max_storey"] = row["max_storey"] if row else None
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
    if not rows:
        _profile(block_id, {"_id": 1})      # 404 if the building doesn't exist
    return rows


@router.get("/blocks/{block_id}/nearby")
def block_nearby(block_id: int, type: AmenityType = "mrt",
                 radius: int = Query(800, ge=50, le=2000), engine: Engine = "mongo"):
    """Amenities of one type within `radius` metres, nearest first.
    Note: for parks, MongoDB measures to a point inside the park and PostGIS to
    its edge, so park distances legitimately differ between engines."""
    if engine == "mongo":
        loc = _profile(block_id, {"location": 1}).get("location")
        if not loc:
            return []                                     # building without a verified location
        return list(mongo.db.amenities.aggregate([
            {"$geoNear": {"near": loc, "distanceField": "distance_m", "maxDistance": radius,
                          "spherical": True, "query": MONGO_FILTER[type]}},
            {"$project": {"_id": 0, "id": "$_id", "name": 1, "distance_m": {"$round": ["$distance_m", 0]},
                          "location": 1}},
        ]))
    with postgres.read() as conn:
        return conn.execute("""
            SELECT a.amenity_id AS id, a.name,
                   round(ST_Distance(a.geog, b.location)) AS distance_m
            FROM silver.v_block_location b
            JOIN silver.v_ranked_amenity a
              ON a.rank_type = %(type)s AND ST_DWithin(a.geog, b.location, %(radius)s)
            WHERE b.block_id = %(block_id)s
            ORDER BY a.geog <-> b.location               -- KNN order using the GiST index
        """, {"block_id": block_id, "type": type, "radius": radius}).fetchall()


@router.get("/market/trend")
def market_trend(town: str, flat_type: str, years: int = Query(10, ge=1, le=35), engine: Engine = "mongo"):
    """Monthly median price for a town and flat type over the last `years` years."""
    town, flat_type = town.upper(), flat_type.upper()
    if engine == "mongo":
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
