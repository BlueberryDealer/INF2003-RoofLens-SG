# Evidence

Output of the queries in `database/postgres/analysis/`, saved so the design
decisions can be checked without reloading the data. Each file was produced on
the full data set (988,657 resale transactions).

| File | Query | What it settled |
|---|---|---|
| `profile_output.txt` | `01_profile_bronze_resale.sql` | what the raw files contain: row counts, formats, nulls, candidate keys |
| `profile_followups.txt` | `02_profile_followups.sql` | the three addresses with two lease years (rebuilt blocks), so a building's key includes the lease year |
| `validate_silver.txt` | `03_validate_silver.sql` | the bronze-to-silver decomposition is lossless: joining the tables back gives every raw row |
| `geocode_check.txt` | `04_check_geocodes.sql` | how many building addresses OneMap located, and which were rejected |
| `profile_reference.txt` | `05_profile_reference.sql` | the amenity files: fields, geometry types, counts |
| `amenity_check.txt` | `06_check_amenities.sql` | amenities loaded vs counted in the ranking (MRT not LRT, primary schools, open hawker centres, parks of at least 1 ha) |
| `comparables_coverage.txt` | migration 008's comparables rule | 99.3% of recent sales have at least 5 comparable sales, so the affordability score covers almost every building |

`amenity_check.txt` and `profile_reference.txt` were saved when the first four
amenity types were loaded; clinics, pre-schools and supermarkets (migration 030)
are counted by the query in `data/README.md`.
