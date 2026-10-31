"""Load data/processed/geocoded_blocks.csv into bronze.block_geocode_raw.

Usage (repo root, databases running, venv active):
    python scripts/etl/load_bronze_geocodes.py
    then in psql:  CALL silver.load_address_locations();

Idempotent: re-loading replaces the previous load of the same file.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_bronze_resale import connect, read_header, sha256_of  # noqa: E402  (same helpers)

REPO_ROOT = Path(__file__).resolve().parents[2]
CSV_PATH = REPO_ROOT / "data" / "processed" / "geocoded_blocks.csv"
COLUMNS = ["block_no", "street_name", "status", "latitude", "longitude", "postal",
           "matched_blk", "matched_road", "onemap_address", "queried_at"]


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else CSV_PATH
    if not path.exists():
        sys.exit(f"{path} not found. Run scripts/etl/geocode_blocks.py first, "
                 "or get the file from a teammate.")
    header = read_header(path)
    if header != COLUMNS:
        sys.exit(f"Unexpected columns in {path.name}: {header}")

    cols = ", ".join(COLUMNS)              # the fixed column list above, checked against the file
    with connect() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM bronze.load_log WHERE source_file = %s", (path.name,))
        cur.execute(f"CREATE TEMP TABLE stage (_row_num SERIAL, "
                    f"{', '.join(c + ' TEXT' for c in COLUMNS)}) ON COMMIT DROP")
        with path.open("rb") as f, cur.copy(
            f"COPY stage ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)"
        ) as copy:
            while chunk := f.read(1 << 20):
                copy.write(chunk)
        n = cur.execute("SELECT count(*) FROM stage").fetchone()[0]
        load_id = cur.execute(
            "INSERT INTO bronze.load_log (source_file, file_sha256, row_count) "
            "VALUES (%s, %s, %s) RETURNING load_id", (path.name, sha256_of(path), n)
        ).fetchone()[0]
        cur.execute(f"INSERT INTO bronze.block_geocode_raw ({cols}, _load_id, _row_num) "
                    f"SELECT {cols}, %s, _row_num FROM stage", (load_id,))
    print(f"Loaded {n:,} rows from {path.name} into bronze.block_geocode_raw")


if __name__ == "__main__":
    main()
