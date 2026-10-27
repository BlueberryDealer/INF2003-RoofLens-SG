"""Geocode supermarkets by postal code with OneMap (migration 030).

NEA's "List of Supermarket Licences" (data.gov.sg) has addresses and postal codes
but no coordinates. As for schools (geocode_schools.py), a Singapore postal code
identifies one building, so we search OneMap by postal code and accept a result
only if its POSTAL matches exactly. About 5% of postcodes are not in OneMap (new
or small premises); for those we search the street address and accept a result
only if both the block number and the street name match (matched_by = address).

Usage (after load_bronze_reference.py has loaded the 'supermarket' dataset):
    python scripts/etl/geocode_supermarkets.py
    python scripts/etl/load_bronze_reference.py supermarket_geocode data/processed/geocoded_supermarkets.csv

Output: data/processed/geocoded_supermarkets.csv, one row per licence ('key' is the
licence number). Resumable: rows already found are skipped; not_found rows are
retried on the next run.
"""

from __future__ import annotations

import csv
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geocode_blocks import OneMap, normalise_road  # noqa: E402  (same token handling, rate limit, retries)

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_CSV = REPO_ROOT / "data" / "processed" / "geocoded_supermarkets.csv"
FIELDS = ["key", "name", "postal_code", "status", "latitude", "longitude",
          "matched_building", "onemap_address", "matched_by", "queried_at"]


def load_supermarkets() -> list[tuple[str, str, str, str, str]]:
    with psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
    ) as conn:
        # data.gov.sg's file has licence_num, licensee_name, postal_code; its web page
        # shows them as "Licence Number" etc., so both spellings are accepted.
        rows = conn.execute("""
            SELECT DISTINCT * FROM (
                SELECT trim(coalesce(properties->>'licence_num', properties->>'Licence Number')) AS k,
                       trim(coalesce(properties->>'licensee_name', properties->>'Licensee Name')) AS n,
                       lpad(trim(coalesce(properties->>'postal_code', properties->>'Postal Code')), 6, '0') AS p,
                       upper(trim(coalesce(properties->>'block_house_num', properties->>'Block House Number'))) AS b,
                       upper(trim(coalesce(properties->>'street_name', properties->>'Street Name'))) AS st
                FROM bronze.reference_feature WHERE dataset = 'supermarket') x
            WHERE k IS NOT NULL AND p ~ '^[0-9]{6}$'
            ORDER BY 1
        """).fetchall()
    return [tuple(r) for r in rows]


def pick(postal: str, payload: dict) -> dict:
    hits = [r for r in payload.get("results") or [] if r.get("POSTAL") == postal]
    if not hits:
        return {"status": "not_found"}
    return _found(hits[0], "postal")


def pick_address(block: str, street: str, payload: dict) -> dict:
    """Fallback: same block number AND same street (abbreviations expanded, as for HDB blocks)."""
    road = normalise_road(street)
    hits = [r for r in payload.get("results") or []
            if (r.get("BLK_NO") or "").upper() == block and normalise_road(r.get("ROAD_NAME") or "") == road]
    return _found(hits[0], "address") if hits else {"status": "not_found"}


def _found(best: dict, how: str) -> dict:
    return {"status": "ok", "matched_by": how, "latitude": best.get("LATITUDE"),
            "longitude": best.get("LONGITUDE") or best.get("LONGTITUDE"),
            "matched_building": best.get("BUILDING"), "onemap_address": best.get("ADDRESS")}


def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    kept: list[dict] = []
    if OUT_CSV.exists():
        with OUT_CSV.open(newline="", encoding="utf-8") as f:
            kept = [r for r in csv.DictReader(f) if r["status"] == "ok"]
    done = {r["key"] for r in kept}
    found = load_supermarkets()
    if not found:
        sys.exit("No supermarkets found in bronze. Load the list first:\n  python scripts/etl/load_bronze_reference.py "
                 "supermarket data/raw/amenities/ListofSupermarketLicences.csv")
    todo = [s for s in found if s[0] not in done]
    if not todo:
        print(f"Nothing to do: every supermarket is already in {OUT_CSV.relative_to(REPO_ROOT)}")
        return
    print(f"Geocoding {len(todo)} supermarkets -> {OUT_CSV.relative_to(REPO_ROOT)}")

    api = OneMap()
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(kept)                 # found earlier; not_found rows are retried below
        for key, name, postal, block, street in todo:
            found = pick(postal, api.search(postal))
            if found["status"] != "ok" and block and street and block not in ("NA", "-") :
                found = pick_address(block, street, api.search(f"{block} {street}"))
            row = {"key": key, "name": name, "postal_code": postal,
                   "queried_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **found}
            w.writerow(row)
            f.flush()
            counts[row["status"]] = counts.get(row["status"], 0) + 1
            if row["status"] != "ok":
                print(f"  not found: {name} ({postal})")
    print("Summary:", ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))


if __name__ == "__main__":
    main()
