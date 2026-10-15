"""Geocode schools by postal code with OneMap.

The MOE school dataset has addresses and postal codes but no coordinates.
In Singapore a postal code identifies one building, so we search OneMap by postal
code and accept a result only if its POSTAL matches exactly.

Usage (after load_bronze_reference.py has loaded the 'school' dataset):
    python scripts/etl/geocode_schools.py
    python scripts/etl/load_bronze_reference.py school_geocode data/processed/geocoded_schools.csv

Output: data/processed/geocoded_schools.csv  (resumable; not_found rows are retried each run)

Postal codes are zero-padded to 6 digits: the source CSV stores some as numbers,
so central-area codes like 088256 arrive as '88256'.
  status = ok         a result with exactly this postal code
           not_found  no result with this postal code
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
from geocode_blocks import OneMap  # noqa: E402  (same token handling, rate limit, retries)

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_CSV = REPO_ROOT / "data" / "processed" / "geocoded_schools.csv"
FIELDS = ["school_name", "postal_code", "status", "latitude", "longitude",
          "matched_building", "onemap_address", "queried_at"]


def load_schools() -> list[tuple[str, str]]:
    with psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
    ) as conn:
        rows = conn.execute("""
            SELECT DISTINCT trim(properties->>'school_name'),
                   lpad(trim(properties->>'postal_code'), 6, '0')   -- '88256' -> '088256'
            FROM bronze.reference_feature WHERE dataset = 'school'
            ORDER BY 1
        """).fetchall()
    return [(r[0], r[1]) for r in rows]


def pick(postal: str, payload: dict) -> dict:
    hits = [r for r in payload.get("results") or [] if r.get("POSTAL") == postal]
    if not hits:
        return {"status": "not_found"}
    # Several buildings can share a postal code's search results; prefer a school.
    best = next((r for r in hits if "SCHOOL" in (r.get("BUILDING") or "").upper()), hits[0])
    return {"status": "ok", "latitude": best.get("LATITUDE"),
            "longitude": best.get("LONGITUDE") or best.get("LONGTITUDE"),
            "matched_building": best.get("BUILDING"), "onemap_address": best.get("ADDRESS")}


def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    done = set()
    if OUT_CSV.exists():
        # Keep only successful rows; anything else is retried (e.g. after an input fix).
        with OUT_CSV.open(newline="", encoding="utf-8") as f:
            kept = [r for r in csv.DictReader(f) if r["status"] == "ok"]
        with OUT_CSV.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(kept)
        done = {(r["school_name"], r["postal_code"].zfill(6)) for r in kept}
    todo = [s for s in load_schools() if s not in done]
    if not todo:
        print(f"Nothing to do: every school is already in {OUT_CSV.relative_to(REPO_ROOT)}")
        return
    print(f"Geocoding {len(todo)} schools -> {OUT_CSV.relative_to(REPO_ROOT)}")

    api = OneMap()
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    new_file = not OUT_CSV.exists() or OUT_CSV.stat().st_size == 0
    counts: dict[str, int] = {}
    with OUT_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        for name, postal in todo:
            row = {"school_name": name, "postal_code": postal,
                   "queried_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   **pick(postal, api.search(postal))}
            w.writerow(row)
            f.flush()
            counts[row["status"]] = counts.get(row["status"], 0) + 1
            if row["status"] != "ok":
                print(f"  not found: {name} ({postal})")
    print("Summary:", ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))


if __name__ == "__main__":
    main()
