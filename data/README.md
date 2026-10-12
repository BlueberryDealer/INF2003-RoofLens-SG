# Data

Raw and processed data are git-ignored (they're large and re-downloadable).
Everyone downloads the same files into the same place, so the loaders work
unchanged on every machine.

| Folder | Contents | In git? |
|---|---|---|
| `raw/` | Files exactly as downloaded. Never edit these by hand. | No |
| `processed/` | Derived files we generate, e.g. geocoded block coordinates | No |
| `sample/` | Small fixtures for tests | Yes |

## 1. HDB resale flat prices (the fact table)

Source: data.gov.sg, search **"Resale flat prices"** (publisher: HDB).
The collection is split into several CSVs by period (1990–1999, 2000–Feb 2012,
Mar 2012–Dec 2014, Jan 2015–Dec 2016, Jan 2017 onwards).

1. Download **every** file in the collection as CSV.
2. Put them in `data/raw/resale/` (create the folder). Filenames don't matter.
3. Load: `python scripts/etl/load_bronze_resale.py`
4. Profile: run `database/postgres/analysis/01_profile_bronze_resale.sql`

Note: only the newer files have a `remaining_lease` column. That's expected;
the loader reads each file's header and handles it.

## Download log

Record each download here so the report can cite exact versions.

| Dataset | Downloaded on | By | Rows loaded |
|---|---|---|---|
| Resale flat prices (all files) | | | |
