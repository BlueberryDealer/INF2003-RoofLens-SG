"""Load a reference dataset (GeoJSON or CSV) into bronze.reference_feature.

Usage (repo root, databases running, venv active):
    python scripts/etl/load_bronze_reference.py hawker   data/raw/amenities/HawkerCentres.geojson
    python scripts/etl/load_bronze_reference.py mrt_exit data/raw/amenities/LTAMRTStationExit.geojson
    python scripts/etl/load_bronze_reference.py park     data/raw/amenities/NParksParks.geojson
    python scripts/etl/load_bronze_reference.py school   data/raw/amenities/GeneralInformationOfSchools.csv

Each feature (or CSV row) is stored as-is: properties and geometry as JSON.
Idempotent: re-loading the same file replaces its previous load.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_bronze_resale import connect, sha256_of  # noqa: E402  (same helpers)


def read_features(path: Path) -> list[tuple[dict, dict | None]]:
    if path.suffix.lower() in (".geojson", ".json"):
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        if doc.get("type") != "FeatureCollection":
            sys.exit(f"{path.name}: expected a GeoJSON FeatureCollection, got {doc.get('type')!r}")
        return [(f.get("properties") or {}, f.get("geometry")) for f in doc["features"]]
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            return [({k.strip(): v for k, v in row.items()}, None) for row in csv.DictReader(f)]
    sys.exit(f"{path.name}: unsupported file type (use .geojson, .json or .csv)")


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    dataset, path = sys.argv[1], Path(sys.argv[2])
    if not re.fullmatch(r"[a-z][a-z0-9_]*", dataset):
        sys.exit("dataset name must be lowercase letters, digits and underscores, e.g. mrt_exit")
    if not path.exists():
        sys.exit(f"{path} not found")

    features = read_features(path)
    with connect() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM bronze.load_log WHERE source_file = %s", (path.name,))
        load_id = cur.execute(
            "INSERT INTO bronze.load_log (source_file, file_sha256, row_count) "
            "VALUES (%s, %s, %s) RETURNING load_id",
            (path.name, sha256_of(path), len(features)),
        ).fetchone()[0]
        with cur.copy("COPY bronze.reference_feature "
                      "(dataset, properties, geometry, _load_id, _row_num) FROM STDIN") as copy:
            for i, (props, geom) in enumerate(features, 1):
                copy.write_row((dataset, Jsonb(props), Jsonb(geom) if geom else None, load_id, i))
    print(f"Loaded {len(features):,} {dataset} features from {path.name}")


if __name__ == "__main__":
    main()
