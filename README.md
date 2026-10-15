# INF2003-RoofLens-SG
HDB resale decision-support platform using PostgreSQL and MongoDB for INF2003 Database Systems.

## Quick start

Prerequisites: Docker Desktop, Python 3.11+.

```bash
cp .env.example .env                         # then edit passwords if you like
docker compose up -d                         # Postgres (PostGIS) + MongoDB
docker compose ps                            # wait until both show "healthy"

pip install -r scripts/etl/requirements.txt
# download the resale CSVs into data/raw/resale/ (see data/README.md)
python scripts/etl/load_bronze_resale.py     # load raw data into bronze
```

## Data architecture (medallion)

| Layer | Postgres schema | Contents |
|---|---|---|
| Bronze | `bronze` | Raw files, all TEXT, with lineage (file, row, load time) |
| Silver | `silver` | Cleaned, typed, normalised (BCNF snowflake), fully constrained |
| Gold | `gold` + MongoDB | Denormalised read models: star-schema views, block profile documents |

Operational data (users, watchlists, reviews) is written directly to its
owning database and does not flow through these layers.
