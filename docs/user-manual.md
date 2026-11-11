# RoofLens SG: user manual

RoofLens SG helps HDB resale buyers find and compare buildings. It runs on two
databases, PostgreSQL 16 (with PostGIS) and MongoDB 7, behind a FastAPI server and
a React website.

This manual takes you from a fresh computer to the running website. It then
covers the admin tasks and the tests. Every command runs from the **repository
root** (the folder that holds `docker-compose.yml`) unless a step says otherwise.

| Part | What it covers | Time |
|---|---|---|
| 1. Requirements | software to install | 15 min |
| 2. Get the code and data | the submission zip or GitHub | 5 min |
| 3. Configure | the `.env` file | 5 min |
| 4. Start the databases | Docker | 2 min |
| 5. Load the data | bronze, silver, gold, MongoDB | 10 min |
| 6. Accounts and demo data | database users, demo buyers and sellers | 2 min |
| 7. Run the application | API and website | 2 min |
| 8. Using the website | pages and a short demo route | |
| 9. Admin tasks | backup, restore, point-in-time recovery, yearly load, removing a year | |
| 10. Tests | automated checks | |
| 11. Troubleshooting, stopping and resetting | | |

---

## 1. Requirements

| Software | Version | Notes |
|---|---|---|
| Docker Desktop | 4.x or newer | Runs both databases. Give it at least 4 GB of memory (Settings → Resources). |
| Python | 3.11 or newer | Runs the data loaders, admin scripts and API. |
| Node.js | 18 or newer (includes npm) | Runs the website. |
| Disk space | about 3 GB free | Docker images, data and backups. |

Nothing else needs to be installed: PostgreSQL, PostGIS and MongoDB run inside
Docker, so no local database server is needed.

**Apple Silicon Macs.** The PostGIS image has no ARM build. Docker runs it under
emulation. It works, but loading is slower than on an Intel or AMD computer.

**Windows.** Use PowerShell. Where a command differs, the Windows version is
shown next to it.

---

## 2. Get the code and data

**From the submission zip (recommended).** Unzip the source-code zip. It already
contains the data:

| Folder | Contents |
|---|---|
| `data/raw/resale/` | HDB resale flat prices, 1990 to today (data.gov.sg CSVs) |
| `data/raw/amenities/` | `HawkerCentres.geojson`, `LTAMRTStationExit.geojson`, `NParksParks.geojson`, `CHASClinics.geojson`, `PreSchoolsLocation.geojson`, `GeneralInformationOfSchools.csv`, `ListofSupermarketLicences.csv` |
| `data/processed/` | `geocoded_blocks.csv`, `geocoded_schools.csv` and `geocoded_supermarkets.csv` (coordinates from OneMap) |

Section 5 loads every one of these files. If one is missing, the step that loads
it stops with "not found".

**From GitHub.** Clone the repository. The data folders are not in git, so
download the files yourself (`data/README.md` lists each dataset and where it goes), or copy the
`data/` folder from the submission zip.

You only need to geocode (sections 5.3 and 5.4) if a file in `data/processed/` is missing.

---

## 3. Configure

Create your settings file from the template:

```bash
cp .env.example .env
```

Windows: `Copy-Item .env.example .env`

Open `.env` and replace **every** `change_me...` value with a password of your
own:

| Setting | Used by |
|---|---|
| `POSTGRES_PASSWORD`, `MONGO_ROOT_PASSWORD` | the admin accounts of the two databases (loaders and admin scripts) |
| `APP_PG_PASSWORD`, `APP_MONGO_PASSWORD` | the API's own, least-privilege database accounts |
| `JWT_SECRET` | signs login tokens. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `DEMO_PASSWORD` | the password of the demo accounts (section 6) |
| `TYPESAFE_API_KEY` | optional: lets JevAI (section 8) use Jev (TypeSafe AI) to read typed requests. Get a key from the TypeSafe console. Leave it empty to use the built-in keyword rules. |

Leave the other settings as they are. Two of them can be changed if needed:

- `POSTGRES_PORT`: change to `5433` if another PostgreSQL already uses port 5432.
- `BACKUP_DIR`: where backups go (default `~/rooflens-backups`). It must be outside
  the repository, so backups can never be committed.

`.env` is ignored by git. Never commit it or share it.

---

## 4. Start the databases

```bash
docker compose up -d
docker compose ps
```

Wait until both containers show **healthy** (about 30 seconds). Run
`docker compose ps` again to check.

On the first start, Docker does the following automatically:

- creates PostgreSQL and runs every file in `database/postgres/migrations/` in
  order (001 to 035): schemas, tables, constraints, indexes, views, procedures,
  roles and row-level security;
- creates MongoDB as a one-node replica set (needed for transactions) and runs
  `database/mongodb/setup/01_collections.js`: collections, validators and indexes.

These run **only when the database volumes are new**. Section 11 shows how to
start from scratch.

### Python environment

Create a virtual environment once and install the packages:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r scripts/etl/requirements.txt -r backend/requirements.txt
```

Windows:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r scripts/etl/requirements.txt -r backend/requirements.txt
```

Activate the environment (`source .venv/bin/activate`, or
`.venv\Scripts\Activate.ps1` on Windows) in every new terminal before running a
Python command from this manual.

---

## 5. Load the data

The data moves through three layers:

| Layer | Contents |
|---|---|
| **Bronze** | the files exactly as downloaded |
| **Silver** | the cleaned, normalised (BCNF) tables |
| **Gold** | precomputed answers |

Gold is then copied into MongoDB. Run the steps in this order. Every step can
safely be run again.

**SQL commands.** Some steps run SQL inside the PostgreSQL container with
`docker exec ... psql`, using the admin user named in `POSTGRES_USER`. If you
changed that value, replace `rooflens` after `-U` with it.

### 5.1 Resale transactions

```bash
python scripts/etl/load_bronze_resale.py
docker exec rooflens-postgres psql -U rooflens -d rooflens -c "CALL silver.load_resale();"
```

- The first command copies every CSV in `data/raw/resale/` into bronze.
- The second validates and types the rows, then fills the normalised silver
  tables: towns, streets, blocks, flat types and about 1 million sales split by
  year.

### 5.2 Building locations

```bash
python scripts/etl/load_bronze_geocodes.py
docker exec rooflens-postgres psql -U rooflens -d rooflens -c "CALL silver.load_address_locations();"
```

This turns each building's coordinates into a PostGIS point.

### 5.3 Geocoding (only if `data/processed/` is empty)

Skip this step if you have the submission data. Otherwise:

1. Create a free account at onemap.gov.sg.
2. Put `ONEMAP_EMAIL` and `ONEMAP_PASSWORD` in `.env`.
3. Run:

   ```bash
   python scripts/etl/geocode_blocks.py      # about 10,000 addresses, about 50 min, can be stopped and resumed
   ```

4. Repeat step 5.2.

Geocode the schools after step 5.4 loads the school list (see 5.4).

### 5.4 Amenities

```bash
python scripts/etl/load_bronze_reference.py hawker   data/raw/amenities/HawkerCentres.geojson
python scripts/etl/load_bronze_reference.py mrt_exit data/raw/amenities/LTAMRTStationExit.geojson
python scripts/etl/load_bronze_reference.py park     data/raw/amenities/NParksParks.geojson
python scripts/etl/load_bronze_reference.py school   data/raw/amenities/GeneralInformationOfSchools.csv
python scripts/etl/load_bronze_reference.py school_geocode data/processed/geocoded_schools.csv
python scripts/etl/load_bronze_reference.py clinic      data/raw/amenities/CHASClinics.geojson
python scripts/etl/load_bronze_reference.py preschool   data/raw/amenities/PreSchoolsLocation.geojson
python scripts/etl/load_bronze_reference.py supermarket data/raw/amenities/ListofSupermarketLicences.csv
python scripts/etl/load_bronze_reference.py supermarket_geocode data/processed/geocoded_supermarkets.csv
docker exec rooflens-postgres psql -U rooflens -d rooflens -c "CALL silver.load_amenities();" -c "CALL gold.refresh_amenity_nearest();" -c "CALL silver.load_hub_commute();"
```

The last call estimates each building's commute by MRT to six workplace hubs
(Raffles Place, one-north, Jurong East, Changi Business Park, Paya Lebar,
Woodlands), for the "Commute to" filter.

If your files have other names, use those names.

If `geocoded_schools.csv` or `geocoded_supermarkets.csv` does not exist, create it
(OneMap account needed, as in 5.3) after loading the school list or the supermarket
list, and before the matching `..._geocode` line:

```bash
python scripts/etl/geocode_schools.py
python scripts/etl/geocode_supermarkets.py
```

### 5.5 Gold (precomputed results)

```bash
docker exec rooflens-postgres psql -U rooflens -d rooflens -c "CALL gold.refresh();"
```

This rebuilds the materialised views: recent statistics, comparable-sale
premiums, the monthly market and the OLAP market cube. It takes about a minute,
longer on an Apple Silicon Mac.

### 5.6 Copy to MongoDB

```bash
python scripts/etl/sync_mongo.py
```

This builds one profile document per building, plus the amenity and
market-snapshot collections. At the end it compares its counts with PostgreSQL
and prints the result.

---

## 6. Accounts and demo data

Run once on each computer:

```bash
python scripts/setup/set_app_password.py        # PostgreSQL role rooflens_app gets APP_PG_PASSWORD
python scripts/setup/create_mongo_app_user.py   # MongoDB user with only the rights the API needs
python scripts/setup/seed_marketplace.py        # demo sellers, buyers, listings, viewings and offers
```

The API never uses the admin accounts. It logs in as these limited accounts, so
PostgreSQL's row-level security decides which rows each user may see or change.

The seed script creates two demo accounts. Their password is `DEMO_PASSWORD`
from `.env`:

| Email | Role in the demo |
|---|---|
| `demo-buyer@demo.rooflens` | has booked viewings and made offers |
| `demo-seller@demo.rooflens` | owns 3 listings that have viewings and offers |

The listings, buyers and sellers are **synthetic**, because who is selling now is
not public data. They are built from real buildings and real recent prices. The
resale transactions themselves are real.

---

## 7. Run the application

Use two terminals.

**Terminal 1: the API** (with the virtual environment active)

```bash
uvicorn app.main:app --reload --app-dir backend
```

To check it:

- Open http://localhost:8000/api/health. Both databases should show `"ok": true`.
- http://localhost:8000/docs lists every endpoint and lets you try them.

**Terminal 2: the website**

```bash
cd frontend
npm install        # first time only
npm run dev
```

Open **http://localhost:5173**.

---

## 8. Using the website

| Page | What you can do |
|---|---|
| **Ask JevAI** (top of Search) | Type what you want in one sentence, e.g. "4-room under $600k in Tampines or Bedok, near MRT, I work at one-north". JevAI fills in the filters below and shows what it understood; change any filter to adjust. |
| **Search** (`/`) | Set a budget, flat type, towns, a workplace to commute to, and what matters to you (price, lease, MRT, schools, hawker centres, parks, supermarkets, clinics, pre-schools). **More filters** adds floor range (HDB's bands), floor area, "within 1 km / 2 km of a primary school" and "only flats for sale now". You get a ranked list of buildings, each with the reasons for its score, on a list and a map. |
| **Building** (click a result) | Prices by flat type, 10-year price trend, recent sales, nearby amenities on a map, flats for sale, resident reviews. Logged in, you can watch the building, book a viewing, make an offer or write a review. |
| **Watchlist** | Buildings you watch, each with a target price and an alert when the building's recent median price reaches it. Saved searches can be run again. |
| **Viewings & offers** | As a buyer: your viewings and offers. As a seller: viewings and offers on your listings. Accept or reject them. |
| **Insights** | The market explorer: prices by region, town, flat type and year. Also what other buyers search for, and how residents rate their blocks. |
| **Account** | Register, log in, rename, or delete your account. Deleting removes your data from both databases. |

**A short demo route** (about 5 minutes):

1. On Search, choose 4 ROOM and a budget of $650,000, then pick a few towns and run
   the search. Then set "Commute to" to Raffles Place and search again: buildings
   with shorter trips move up.
2. Open the top building. Look at the trend, the amenities map and the flats for
   sale.
3. Log in as `demo-buyer@demo.rooflens`. Book a viewing, then make an offer.
   - The website stops two buyers from taking the same viewing slot.
   - It stops a seller from booking a viewing of, or making an offer on, their own
     flat.
4. Log out, then log in as `demo-seller@demo.rooflens`. Open Viewings & offers
   and accept an offer. The other offers on that flat are turned down, and its
   upcoming viewings are cancelled, automatically.
5. Open Insights and explore the market by region, then by town.
6. Back on Search, type a request into **Ask JevAI**, for example "cheap 5-room in
   Woodlands, I work in Jurong East". Check the filters it set, then change one.

**How JevAI works.** The AI only fills in the search form; the database still does
the ranking. With `TYPESAFE_API_KEY` set, Jev (TypeSafe AI) reads the sentence. Jev
does not write text: it answers fixed questions about it ("which flat type?",
"does the buyer want to live in Bedok?"), choosing only from the towns, flat types
and workplaces in the database, so it answers quickly. Only the sentence is sent,
never your account or your data. Without a key, or if Jev can't be reached, keyword
rules read it instead. The message under the box says which one was used.
Common short forms work too (AMK, SBW, CCK, TPY, SK, PGL, YS, WDL, JE, JW, Bt Batok ...).
Neighbourhood and MRT station names (for example Khatib or Tanah Merah) are
matched to their town by the database, from the HDB blocks around each station.

**When a database is down,** the website keeps working where it can and shows a
banner explaining what is unavailable. For example:

- if MongoDB stops, building pages are served from PostgreSQL and only reviews
  are paused;
- if PostgreSQL stops, the API answers "temporarily unavailable" instead of
  failing.

---

## 9. Admin tasks

There is no admin page. Admin tasks are scripts run by the database owner from
the command line. This is deliberate: the website's database account has no
right to back up, restore or bulk-load, so a stolen website login cannot do any
of these.

### Backup (run nightly, and before every bulk load)

```bash
python scripts/admin/backup.py            # keeps the newest 7 (change with --keep 14)
```

Each backup is a folder in `BACKUP_DIR` containing:

| File | Contents |
|---|---|
| `postgres.dump` | a consistent snapshot, taken while the app keeps running |
| `mongodb.archive` | the MongoDB data |
| `manifest.json` | row counts and checksums, used to check a restore |

It also takes a physical base backup inside the container, for point-in-time
recovery.

### Prove a backup restores (safe: the live data is not touched)

```bash
python scripts/admin/restore_check.py     # newest backup; or give a folder name, e.g. 20261026-210000
```

This restores into separate copies of the databases, checks every count against
the manifest, prints the time taken, then drops the copies.

### Real disaster recovery

```bash
python scripts/admin/restore_check.py --into-live
```

The script asks for confirmation first. It then:

1. restores PostgreSQL into a new database and verifies it;
2. only if every count matches, swaps it in as the live database. The old
   database is kept, so you can roll back by renaming it back;
3. restores MongoDB.

Afterwards, run `python scripts/etl/sync_mongo.py`.

### Point-in-time recovery drill

```bash
python scripts/admin/pitr_drill.py
```

This simulates an accidental `DELETE` (the demo seller's listings), then:

1. recovers the database as it was one second before the mistake;
2. copies only the lost rows back in one transaction;
3. checks that nothing else changed.

It needs the demo data from section 6.

### Yearly bulk load (add a new year of sales)

```bash
python scripts/admin/load_year.py 2027 --file data/raw/resale/<new file>.csv
```

The script runs these steps in order. If one fails, it stops there and nothing
after it runs.

1. Back up both databases.
2. Load the CSV into bronze.
3. Validate the rows, move bad rows to `silver.resale_reject` with the reason,
   and swap the new year in as its own partition. This is one transaction, so on
   any error nothing changes.
4. Update the statistics.
5. Refresh gold without blocking readers.
6. Sync MongoDB.

The website keeps running throughout. The load stops if more than 1% of rows are
rejected (change this with `--max-reject-pct`).

Options:

| Option | Effect |
|---|---|
| `--no-backup` | skip step 1 |
| `--no-sync` | leave MongoDB alone |

### Remove a year of sales

```bash
python scripts/admin/load_year.py 1990 --remove          # keep it as an archive table
python scripts/admin/load_year.py 1990 --remove --drop   # or drop it
```

After a backup, `silver.remove_resale_year` detaches the year's partition in
milliseconds (no row-by-row DELETE), then gold and MongoDB are refreshed as for a
load. Kept years are renamed `silver.resale_archive_y<year>_<time>`; the
application no longer reads them. To bring a year back, load it again from
bronze: `python scripts/admin/load_year.py 1990`.

---

## 10. Tests

The databases must be loaded and `.env` complete.

| Command | What it checks |
|---|---|
| `python backend/tests/01_read_endpoints.py` | search, building pages, market data |
| `python backend/tests/02_write_endpoints.py` | accounts, watchlist, saved searches, reviews |
| `python backend/tests/03_marketplace.py` | listings, viewings, offers, race conditions |
| `python backend/tests/04_insights.py` | market explorer and analytics |
| `python backend/tests/05_resilience.py` | stops each database in turn while the API runs |
| `python database/mongodb/tests/02_reviews_and_privileges.py` | review transactions and the MongoDB app user's limits |

Run them all in one go: `for t in backend/tests/0*.py; do python "$t" || break; done`.

Database-level tests check constraints, validators, privileges and row-level
security. Each prints PASS or FAIL per check.

```bash
docker exec -i rooflens-postgres psql -U rooflens -d rooflens -q < database/postgres/tests/01_app_security_checks.sql
docker exec -i rooflens-postgres psql -U rooflens -d rooflens -q < database/postgres/tests/02_marketplace_checks.sql
docker cp database/mongodb/tests/01_schema_checks.js rooflens-mongodb:/tmp/
docker exec rooflens-mongodb sh -c 'mongosh -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin "$MONGO_INITDB_DATABASE" --quiet --file /tmp/01_schema_checks.js'
```

Windows (PowerShell has no `<`):

```powershell
Get-Content database/postgres/tests/01_app_security_checks.sql | docker exec -i rooflens-postgres psql -U rooflens -d rooflens -q
```

The performance experiments in the report have their own instructions in
`benchmarks/README.md`. Their results are in `benchmarks/FINDINGS.md`.

---

## 11. Troubleshooting, stopping and resetting

| Problem | Fix |
|---|---|
| `port is already allocated` on 5432 | Another PostgreSQL is running. Set `POSTGRES_PORT=5433` in `.env`, then run `docker compose up -d` again. |
| MongoDB stays `starting` or `unhealthy` | Wait a minute: the first start sets up the replica set. If it is still unhealthy, run `docker compose logs mongodb`. |
| `/api/health` shows a database as down | Run `docker compose ps`. Start a stopped container with `docker compose start postgres` (or `mongodb`). The API reconnects by itself. |
| `password authentication failed for user "rooflens_app"` | Run `python scripts/setup/set_app_password.py` again (after changing `APP_PG_PASSWORD`). |
| MongoDB `Authentication failed` for the app user | Run `python scripts/setup/create_mongo_app_user.py` again. |
| `... is not set in .env` | A setting is missing. Compare `.env` with `.env.example`. |
| Search returns nothing, or a building page is empty | A loading step was skipped. Run section 5 again in order (every step is safe to repeat). |
| The website shows "can't reach the server" | The API is not running. Start it (section 7, terminal 1). |
| `load_hub_commute: no MRT exits found` | The amenities are not loaded yet. Run section 5.4 from the start. |
| JevAI says "Read by keyword rules" although a key is set | The key is wrong, or the API can't be reached. The API window logs the reason (`JevAI: Jev unavailable ...`). Search still works. |
| `backup.py` refuses `BACKUP_DIR` | It points inside the repository. Choose a folder outside it. |

**Stop** (data is kept):

```bash
docker compose stop
```

Press Ctrl-C in the API and website terminals.

**Start again later:**

```bash
docker compose start
```

Then run section 7 again.

**Reset everything** (deletes all data in both databases):

```bash
docker compose down -v
docker compose up -d
```

Then repeat sections 5 and 6. The migrations run again automatically on the new
volumes.
