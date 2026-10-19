"""Market explorer: drill-down over the market cube (migration 026).

One endpoint answers every OLAP question the page asks:

    /api/insights/market?by=town&region=EAST&flat_type=4 ROOM&year=2024

  by         the dimension to break down by: region | town | flat_type | year
  filters    any of region, town, flat_type, year (slice / dice)

Each dimension is either BROKEN DOWN (by=...), FIXED (a filter) or ROLLED UP
("all"). In gold.market_cube that is just a choice of the all_* flags plus
equality filters, so every answer is one indexed lookup of a few dozen rows.

?source=live computes the same answer from the 1M sales instead (GROUP BY on
silver, joining block -> street -> town -> region), for comparison: same
numbers, very different cost (benchmarks/olap_experiment.py).
"""

from __future__ import annotations

import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from psycopg import sql

from app.db import postgres

router = APIRouter(prefix="/api/insights", tags=["market insights"])

Dim = Literal["region", "town", "flat_type", "year"]
DIMS: tuple[str, ...] = ("region", "town", "flat_type", "year")
FLAG = {"region": "all_regions", "town": "all_towns", "flat_type": "all_types", "year": "all_years"}
MEASURES = "sales, median_price, median_psm, avg_area, min_price, max_price"

# The same dimensions as columns of the facts, for ?source=live.
LIVE_COL = {"region": "coalesce(r.region_name, 'UNASSIGNED')", "town": "tw.town_name",
            "flat_type": "ft.name", "year": "extract(year FROM t.sale_month)::int"}
LIVE_FROM = """
    FROM silver.resale_transaction t
    JOIN silver.block b       ON b.block_id = t.block_id
    JOIN silver.street s      ON s.street_id = b.street_id
    JOIN silver.town tw       ON tw.town_id = s.town_id
    LEFT JOIN silver.region r ON r.region_id = tw.region_id
    JOIN silver.flat_type ft  ON ft.flat_type_id = t.flat_type_id
    WHERE NOT t.is_possible_duplicate"""
LIVE_MEASURES = """count(*) AS sales,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY t.resale_price)::numeric)  AS median_price,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY t.price_per_sqm)::numeric) AS median_psm,
       round(avg(t.floor_area_sqm), 1) AS avg_area, min(t.resale_price) AS min_price, max(t.resale_price) AS max_price"""


def _cube(filters: dict, by: str | None) -> tuple[sql.Composed, dict]:
    """WHERE clause selecting one level of the cube."""
    detail = set(filters) | ({by} if by else set())
    if "town" in detail:
        detail.add("region")      # ROLLUP(region, town): a town row always carries its region
    parts = [sql.SQL("{} = {}").format(sql.Identifier(FLAG[d]), sql.Literal(d not in detail)) for d in DIMS]
    parts += [sql.SQL("{} = {}").format(sql.Identifier(d), sql.Placeholder(d)) for d in filters]
    return sql.SQL(" AND ").join(parts), filters


@router.get("/market")
def market(by: Dim | None = None,
           region: str | None = None, town: str | None = None,
           flat_type: str | None = None, year: int | None = Query(None, ge=1990, le=2100),
           source: Literal["cube", "live"] = "cube"):
    filters = {k: v for k, v in {"region": region and region.upper(), "town": town and town.upper(),
                                 "flat_type": flat_type and flat_type.upper(), "year": year}.items() if v is not None}
    if by in filters:
        raise HTTPException(400, detail=f"can't break down by {by} and also fix it")
    order = sql.SQL("ORDER BY {}").format(sql.Identifier(by)) if by else sql.SQL("")
    t0 = time.perf_counter()
    with postgres.read() as conn:
        if source == "cube":
            where, params = _cube(filters, by)
            total = conn.execute(sql.SQL("SELECT {} FROM gold.market_cube WHERE {}").format(
                sql.SQL(MEASURES), _cube(filters, None)[0]), params).fetchone()
            rows = conn.execute(sql.SQL("SELECT {} AS key, {} FROM gold.market_cube WHERE {} {}").format(
                sql.Identifier(by), sql.SQL(MEASURES), where, order), params).fetchall() if by else []
        else:
            cond = sql.SQL("").join(sql.SQL(" AND {} = {}").format(sql.SQL(LIVE_COL[d]), sql.Placeholder(d))
                                    for d in filters)
            total = conn.execute(sql.SQL("SELECT {} {} {}").format(sql.SQL(LIVE_MEASURES), sql.SQL(LIVE_FROM), cond),
                                 filters).fetchone()
            rows = conn.execute(sql.SQL("SELECT {} AS key, {} {} {} GROUP BY 1 ORDER BY 1").format(
                sql.SQL(LIVE_COL[by]), sql.SQL(LIVE_MEASURES), sql.SQL(LIVE_FROM), cond), filters).fetchall() if by else []
    if total is None or not total["sales"]:
        raise HTTPException(404, detail="no sales match these filters")
    return {"by": by, "filters": filters, "source": source, "total": total, "rows": rows,
            "ms": round((time.perf_counter() - t0) * 1000, 2)}


@router.get("/dimensions")
def dimensions():
    """Values for the filters: regions with their towns, flat types, years."""
    with postgres.read() as conn:
        regions = conn.execute("""
            SELECT coalesce(r.region_name, 'UNASSIGNED') AS region, array_agg(t.town_name ORDER BY t.town_name) AS towns
            FROM silver.town t LEFT JOIN silver.region r USING (region_id) GROUP BY 1 ORDER BY 1""").fetchall()
        years = conn.execute("SELECT DISTINCT year FROM gold.market_cube WHERE year IS NOT NULL ORDER BY 1").fetchall()
        types = conn.execute("SELECT name FROM silver.flat_type ORDER BY name").fetchall()
    return {"regions": regions, "years": [y["year"] for y in years], "flat_types": [t["name"] for t in types]}
