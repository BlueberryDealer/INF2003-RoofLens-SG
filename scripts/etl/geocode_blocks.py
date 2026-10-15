"""Geocode every HDB building address with OneMap and cache the results to CSV.

Usage (repo root, databases running, venv active):
    python scripts/etl/geocode_blocks.py --limit 2       # smoke test: 2 addresses
    python scripts/etl/geocode_blocks.py                 # everything (~10k, ~50 min)
    python scripts/etl/geocode_blocks.py --town TAMPINES # one town
    python scripts/etl/geocode_blocks.py --recheck       # re-verify / re-query flagged rows only

Needs in .env (never commit .env):
    ONEMAP_TOKEN=...                       # token from OneMap (valid 3 days)
  or, to fetch/refresh the token automatically:
    ONEMAP_EMAIL=...
    ONEMAP_PASSWORD=...

Output: data/processed/geocoded_blocks.csv, one row per address (block_no, street_name).
  * Resumable: addresses already in the CSV are skipped, so you can stop (Ctrl-C)
    and re-run at any time. Each row is written as soon as it is looked up.
  * The CSV is the cache. Share it with the team so nobody has to re-run this.

Each result is VERIFIED, not trusted:
  status = ok             block number matches and street matches (after expanding abbreviations)
           road_mismatch  block number matches but street differs -> coordinates kept, check later
           not_found      no result with this block number
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg
import requests
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_CSV = REPO_ROOT / "data" / "processed" / "geocoded_blocks.csv"

BASE_URL = os.getenv("ONEMAP_BASE_URL", "https://www.onemap.gov.sg")
SEARCH_PATH = "/api/common/elastic/search"
TOKEN_PATH = "/api/auth/post/getToken"

CALLS_PER_MINUTE = 200          # stay safely under OneMap's limit
MIN_INTERVAL = 60.0 / CALLS_PER_MINUTE
MAX_RETRIES = 5

FIELDS = ["block_no", "street_name", "status", "latitude", "longitude", "postal",
          "matched_blk", "matched_road", "onemap_address", "queried_at"]

# HDB's dataset abbreviates street names; OneMap usually spells them out.
# Both sides are expanded with this table before comparing.
ABBREVIATIONS = {
    "AVE": "AVENUE", "ST": "STREET", "RD": "ROAD", "DR": "DRIVE", "CRES": "CRESCENT",
    "CL": "CLOSE", "PL": "PLACE", "LN": "LANE", "TER": "TERRACE", "CTRL": "CENTRAL",
    "BT": "BUKIT", "JLN": "JALAN", "LOR": "LORONG", "KG": "KAMPONG", "TG": "TANJONG",
    "GDNS": "GARDENS", "HTS": "HEIGHTS", "PK": "PARK", "MKT": "MARKET", "UPP": "UPPER",
    "NTH": "NORTH", "STH": "SOUTH", "C'WEALTH": "COMMONWEALTH", "SQ": "SQUARE",
    "BLVD": "BOULEVARD", "VW": "VIEW", "WK": "WALK", "GRN": "GREEN", "HG": "HOUGANG",
}


def normalise_road(name: str) -> str:
    words = re.sub(r"[^A-Z0-9' ]", " ", name.upper()).split()
    # 'ST' as the FIRST word is "Saint" (ST. GEORGE'S RD), not "Street".
    if words and words[0] == "ST":
        words[0] = "SAINT"
    return " ".join(ABBREVIATIONS.get(w, w) for w in words)


class OneMap:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.email = os.getenv("ONEMAP_EMAIL")
        self.password = os.getenv("ONEMAP_PASSWORD")
        self.token = os.getenv("ONEMAP_TOKEN") or self._fetch_token()
        self._last_call = 0.0

    def _fetch_token(self) -> str:
        if not (self.email and self.password):
            sys.exit("Set ONEMAP_TOKEN, or ONEMAP_EMAIL and ONEMAP_PASSWORD, in .env")
        r = self.session.post(BASE_URL + TOKEN_PATH,
                              json={"email": self.email, "password": self.password}, timeout=30)
        r.raise_for_status()
        print("  (fetched a new OneMap token)")
        return r.json()["access_token"]

    def search(self, query: str) -> dict:
        for attempt in range(1, MAX_RETRIES + 1):
            # Rate limit: never start calls closer together than MIN_INTERVAL.
            wait = self._last_call + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            try:
                r = self.session.get(
                    BASE_URL + SEARCH_PATH,
                    params={"searchVal": query, "returnGeom": "Y",
                            "getAddrDetails": "Y", "pageNum": 1},
                    headers={"Authorization": self.token},
                    timeout=30,
                )
            except requests.RequestException as e:
                status, err = None, str(e)
            else:
                status, err = r.status_code, r.text[:200]
                if status == 200:
                    return r.json()
            if status == 401:
                if self.email and self.password:
                    self.token = self._fetch_token()
                    continue
                sys.exit("OneMap rejected the token (401). It may have expired (3-day validity): "
                         "get a new one, or put ONEMAP_EMAIL/ONEMAP_PASSWORD in .env.")
            if status is not None and status < 500 and status != 429:
                sys.exit(f"OneMap returned {status}: {err}")
            backoff = 2 ** attempt
            print(f"  retry {attempt}/{MAX_RETRIES} in {backoff}s ({status or err})")
            time.sleep(backoff)
        raise RuntimeError(f"OneMap failed {MAX_RETRIES} times for {query!r}")


def pick_match(block_no: str, street: str, payload: dict) -> dict:
    """Choose the result for this exact block, and say how confident we are."""
    results = payload.get("results") or []
    same_block = [r for r in results if (r.get("BLK_NO") or "").upper() == block_no.upper()]
    if not same_block:
        return {"status": "not_found"}
    want = normalise_road(street)
    exact = [r for r in same_block if normalise_road(r.get("ROAD_NAME") or "") == want]
    best = (exact or same_block)[0]
    return {
        "status": "ok" if exact else "road_mismatch",
        "latitude": best.get("LATITUDE"),
        "longitude": best.get("LONGITUDE") or best.get("LONGTITUDE"),  # old API misspelling
        "postal": best.get("POSTAL"),
        "matched_blk": best.get("BLK_NO"),
        "matched_road": best.get("ROAD_NAME"),
        "onemap_address": best.get("ADDRESS"),
    }


def load_addresses(town: str | None) -> list[tuple[str, str]]:
    with psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
    ) as conn:
        rows = conn.execute("""
            SELECT DISTINCT b.block_no, s.street_name
            FROM silver.block b
            JOIN silver.street s ON s.street_id = b.street_id
            JOIN silver.town   t ON t.town_id   = s.town_id
            WHERE %(town)s::text IS NULL OR t.town_name = upper(%(town)s::text)
            ORDER BY s.street_name, b.block_no
        """, {"town": town}).fetchall()
    return [(r[0], r[1]) for r in rows]


def already_done() -> set[tuple[str, str]]:
    if not OUT_CSV.exists():
        return set()
    with OUT_CSV.open(newline="", encoding="utf-8") as f:
        return {(r["block_no"], r["street_name"]) for r in csv.DictReader(f)}


def recheck() -> None:
    """Fix flagged rows in the CSV without redoing the ~10k good ones.

    1. Offline: re-verify every road_mismatch with the current matching rules,
       using the matched road already saved in the CSV (no API calls).
    2. Online: for rows still flagged, search again with the street name
       spelled out in full ('15 HOLLAND DRIVE' instead of '15 HOLLAND DR'),
       which stops OneMap's fuzzy search drifting to a similar street.
    The CSV is rewritten via a temporary file, so a crash can't corrupt it.
    """
    if not OUT_CSV.exists():
        sys.exit(f"{OUT_CSV.relative_to(REPO_ROOT)} not found; run a normal geocode first.")
    with OUT_CSV.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    offline = 0
    for r in rows:
        if r["status"] == "road_mismatch" and \
                normalise_road(r["matched_road"]) == normalise_road(r["street_name"]):
            r["status"] = "ok"
            offline += 1
    flagged = [r for r in rows if r["status"] != "ok"]
    print(f"Offline re-verification fixed {offline}. Re-querying {len(flagged)} flagged rows "
          f"with full street names (~{len(flagged) / CALLS_PER_MINUTE + 0.5:.0f} min).")

    api = OneMap() if flagged else None
    fixed = 0
    for r in flagged:
        before = r["status"]
        m = pick_match(r["block_no"], r["street_name"],
                       api.search(f"{r['block_no']} {normalise_road(r['street_name'])}"))
        # Only replace the old row if the new answer is better.
        if m["status"] == "ok" or (before == "not_found" and m["status"] == "road_mismatch"):
            r.update({k: "" for k in FIELDS if k not in ("block_no", "street_name")})
            r.update(m, queried_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            fixed += m["status"] == "ok"
            print(f"  {r['block_no']} {r['street_name']}: {before} -> {m['status']}")

    tmp = OUT_CSV.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(OUT_CSV)

    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"Re-query fixed {fixed}. Summary:", ", ".join(f"{k} {v:,}" for k, v in sorted(counts.items())))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--limit", type=int, help="only geocode this many new addresses")
    ap.add_argument("--town", help="only addresses in this town")
    ap.add_argument("--recheck", action="store_true",
                    help="re-verify and re-query only the flagged rows in the existing CSV")
    args = ap.parse_args()

    load_dotenv(REPO_ROOT / ".env")
    if args.recheck:
        recheck()
        return
    todo = [a for a in load_addresses(args.town) if a not in already_done()]
    if args.limit:
        todo = todo[: args.limit]
    if not todo:
        print(f"Nothing to do: every address is already in {OUT_CSV.relative_to(REPO_ROOT)}")
        return
    print(f"Geocoding {len(todo):,} addresses (~{len(todo) / CALLS_PER_MINUTE:.0f} min) "
          f"-> {OUT_CSV.relative_to(REPO_ROOT)}")

    api = OneMap()
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    new_file = not OUT_CSV.exists()
    counts: dict[str, int] = {}
    with OUT_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        try:
            for i, (blk, street) in enumerate(todo, 1):
                row = {"block_no": blk, "street_name": street,
                       "queried_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       **pick_match(blk, street, api.search(f"{blk} {street}"))}
                w.writerow(row)
                f.flush()  # written immediately, so an interruption loses nothing
                counts[row["status"]] = counts.get(row["status"], 0) + 1
                if i <= 3 or i % 250 == 0 or i == len(todo):
                    print(f"  {i:>6,}/{len(todo):,}  {blk} {street} -> {row['status']}"
                          + (f" ({row['latitude']}, {row['longitude']})" if row.get("latitude") else ""))
        except KeyboardInterrupt:
            print("\nStopped. Progress is saved; run again to continue.")
    print("Summary:", ", ".join(f"{k} {v:,}" for k, v in sorted(counts.items())))


if __name__ == "__main__":
    main()
