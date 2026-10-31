"""Load HDB resale CSVs into bronze.resale_raw.

Usage (from the repo root, with the databases running):
    pip install -r scripts/etl/requirements.txt
    python scripts/etl/load_bronze_resale.py                 # loads data/raw/resale/*.csv
    python scripts/etl/load_bronze_resale.py path/to/a.csv   # load specific files

Behaviour:
  * Idempotent: re-loading a file first deletes that file's previous load,
    in the same transaction. Running the script twice never duplicates rows.
  * Header-driven: data.gov.sg's older files have no remaining_lease column.
    We read each file's header and COPY only the columns it actually has.
  * Fails loudly on unexpected columns rather than silently dropping data.
"""

from __future__ import annotations

import csv
import hashlib
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIR = REPO_ROOT / "data" / "raw" / "resale"

# Every column bronze.resale_raw knows about. A file may have a subset.
KNOWN_COLUMNS = {
    "month", "town", "flat_type", "block", "street_name", "storey_range",
    "floor_area_sqm", "flat_model", "lease_commence_date", "remaining_lease",
    "resale_price",
}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_header(path: Path) -> list[str]:
    # utf-8-sig strips the invisible BOM some Windows-exported CSVs start with,
    # which would otherwise turn "month" into "﻿month".
    with path.open(newline="", encoding="utf-8-sig") as f:
        return [c.strip().lower() for c in next(csv.reader(f))]


def connect() -> psycopg.Connection:
    load_dotenv(REPO_ROOT / ".env")
    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
    )


def load_file(conn: psycopg.Connection, path: Path) -> int:
    header = read_header(path)
    unknown = set(header) - KNOWN_COLUMNS
    if unknown:
        raise ValueError(f"{path.name}: unexpected columns {sorted(unknown)}")

    # Safe to put into the SQL as text: every name was checked against KNOWN_COLUMNS above.
    cols = ", ".join(header)

    # One transaction per file: either the whole file lands, or none of it.
    with conn.transaction(), conn.cursor() as cur:
        # 1. Remove any previous load of this same file (idempotency).
        cur.execute("DELETE FROM bronze.load_log WHERE source_file = %s", (path.name,))

        # 2. Stage into a temp table. The serial column numbers rows in file
        #    order as COPY streams them in, which gives us _row_num.
        cur.execute(f"""
            CREATE TEMP TABLE stage (
                _row_num SERIAL,
                {", ".join(f"{c} TEXT" for c in header)}
            ) ON COMMIT DROP
        """)

        # 3. COPY is Postgres's bulk-load path. It streams the file in one
        #    command instead of one INSERT per row, so ~200k rows take
        #    seconds rather than minutes.
        with path.open("rb") as f, cur.copy(
            f"COPY stage ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)"
        ) as copy:
            while chunk := f.read(1 << 20):
                copy.write(chunk)

        cur.execute("SELECT count(*) FROM stage")
        n = cur.fetchone()[0]

        cur.execute(
            "INSERT INTO bronze.load_log (source_file, file_sha256, row_count) "
            "VALUES (%s, %s, %s) RETURNING load_id",
            (path.name, sha256_of(path), n),
        )
        load_id = cur.fetchone()[0]

        # 4. Move staged rows into bronze with their lineage attached.
        cur.execute(f"""
            INSERT INTO bronze.resale_raw ({cols}, _load_id, _row_num)
            SELECT {cols}, %s, _row_num FROM stage
        """, (load_id,))
    return n


def main(argv: list[str]) -> None:
    files = [Path(a) for a in argv] or sorted(DEFAULT_DIR.glob("*.csv"))
    if not files:
        sys.exit(f"No CSV files found in {DEFAULT_DIR}. See data/README.md.")

    total = 0
    with connect() as conn:
        for path in files:
            n = load_file(conn, path)
            total += n
            print(f"  loaded {n:>8,} rows  {path.name}")
    print(f"Done: {total:,} rows from {len(files)} file(s).")


if __name__ == "__main__":
    main(sys.argv[1:])
