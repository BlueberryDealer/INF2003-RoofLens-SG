# RoofLens SG

A decision-support platform for HDB resale buyers in Singapore. It ranks buildings
by budget, priorities and commute to a chosen workplace, and explains each score.
Buyers can also type what they want in one sentence (JevAI): the AI fills in the
filters, and the database does the ranking. It shows price trends, nearby
amenities, flats for sale and resident reviews, and lets buyers book viewings and
make offers.

INF2003 Database Systems group project, Team 03 (Daryl, Mowli, Derrick, Russell,
Jordan).

| Part | Technology |
|---|---|
| Relational database | PostgreSQL 16 + PostGIS: normalised (BCNF) schema, partitioned sales, row-level security, materialised views, OLAP cube |
| Non-relational database | MongoDB 7 (replica set): building profile documents, reviews with transactions, geospatial amenities, time-series search events |
| API | FastAPI (Python) |
| Website | React + Vite |
| Data | data.gov.sg: about 1 million HDB resale transactions (1990 to today), hawker centres, MRT exits, parks, schools. OneMap: geocoding |

## Run it

**Full instructions: [docs/user-manual.md](docs/user-manual.md)** (setup, data
loading, running, admin tasks, tests and troubleshooting).

Short version, with Docker Desktop, Python 3.11+ and Node 18+ installed and the
data in `data/`:

```bash
cp .env.example .env                  # then set every password in it
docker compose up -d                  # both databases; migrations run on first start
python3 -m venv .venv && source .venv/bin/activate
pip install -r scripts/etl/requirements.txt -r backend/requirements.txt
# load the data: user manual, section 5
# create the app accounts and demo data: user manual, section 6
uvicorn app.main:app --reload --app-dir backend         # API on :8000
cd frontend && npm install && npm run dev               # website on :5173
```

## Data architecture

| Layer | Where | Contents |
|---|---|---|
| Bronze | PostgreSQL `bronze` | Raw files, all text, with lineage (file, row, load time) |
| Silver | PostgreSQL `silver` | Cleaned, typed, normalised (BCNF), fully constrained; sales partitioned by year |
| Gold | PostgreSQL `gold` + MongoDB | Precomputed read models: materialised views, OLAP cube, building profile documents |

Operational data (users, watchlists, listings, viewings, offers, reviews) is
written directly to the database that owns it and does not pass through these
layers.

## Repository

| Path | Contents |
|---|---|
| `database/postgres/migrations/` | the PostgreSQL schema, 001 to 028 (run automatically on first start) |
| `database/postgres/tests/`, `database/mongodb/tests/` | constraint, privilege and row-level security tests |
| `database/postgres/analysis/` | data profiling queries (evidence in `docs/database-design/evidence/`) |
| `database/mongodb/setup/` | MongoDB collections, validators and indexes |
| `scripts/etl/` | loaders (bronze), geocoding, sync to MongoDB |
| `scripts/setup/` | database accounts for the API, demo data |
| `scripts/admin/` | backup, restore check, point-in-time recovery drill, yearly bulk load |
| `backend/` | FastAPI server and API tests |
| `frontend/` | React website |
| `benchmarks/` | performance experiments; results in `benchmarks/FINDINGS.md` |
| `docs/` | user manual, design notes, diagrams and charts |
| `data/` | datasets (see `data/README.md`; not in git) |
