# Ranking and scoring rules

Implementation: `gold.rank_blocks(...)`, created in `007_gold_ranking.sql` and
updated in `008_gold_comparables.sql` (affordability now uses comparable sales).
The ranking runs **inside PostgreSQL** as one SQL function (CTEs, window
functions, percentile aggregates, materialized views), so the ranking itself is
a database mechanism rather than application code.

```sql
CALL silver.load_resale();   -- after new data
CALL gold.refresh();         -- rebuild the gold materialized views (~20 s at 1M rows)

SELECT * FROM gold.rank_blocks('4 ROOM', 650000,
         p_min_lease => 60, p_towns => ARRAY['TAMPINES', 'BEDOK'], p_hub_id => 1,
         w_affordability => 3, w_commute => 2, w_lease => 1);
```

## The rules

**Rule 1: what gets ranked.** Buildings with at least 3 sales (`p_min_txns`) of
the requested flat type in the **24 months up to the latest month in the
data**. Anchoring to the data, not today's date, makes results reproducible:
the same data always gives the same ranking. With no flat type chosen, each
(building, flat type) pair is ranked, and each result says which flat type it is.

**Rule 2: hard filters exclude.** Budget (the building's median price for that
flat type), minimum remaining lease, and towns. A building that fails a filter
is removed; it is never just scored lower.

**Rule 3: each factor becomes a score from 0 to 100** by its percent rank among
the remaining candidates.

| Factor | Measured as | Better when | Source |
|---|---|---|---|
| Affordability | Building's median premium vs **comparable sales** (see below) | lower | `gold.block_comparable_premium` |
| Commute | Estimated minutes by MRT to the chosen employment hub (migration 028) | lower | `silver.block_hub_commute` |
| MRT, schools, food, green | Walking distance to the nearest MRT / school / hawker centre / park | lower | `gold.block_amenity_nearest` |
| Supermarket, clinic, pre-schools | Distance to the nearest supermarket / CHAS clinic / pre-school (migration 030) | lower | `gold.block_amenity_nearest` |
| Remaining lease | 99 − years since lease start | higher | `silver.block` |

- **Missing value → 50** (neutral), and the factor is listed under `missing`.
  A building is neither rewarded nor punished for data we don't have.
- If only one candidate has a value, it scores 100.

**Rule 4: total = weighted mean of the scores.** The user's weights are
normalised (they don't need to add to 100). Negative weights count as 0; if
every weight is 0, all factors are weighted equally.

**Rule 5: deterministic tie-breaks.** Total score, then affordability score,
then number of recent sales (more evidence), then `block_id`.

**Rule 6: every result explains itself.** Each factor's contribution is
`weight × (score − 50) / total weight`: how far it pulled the total above or
below neutral. The two largest positive contributions are returned as
`strengths`, the largest negative one as `weakness`.

## Design decisions

**Why percent rank instead of fixed thresholds?** The factors are in different
units (dollars, minutes, metres, years). Percent rank puts them on one scale
without inventing cut-offs like "under 500 m is good". The trade-off: scores
are **relative to the shortlist**. A building's commute score can change when
the user changes their filters, and with only two results every score is 0 or
100. So the website shows each score next to the value it was scored on (for
example "Pre-schools 0 · 380 m") and says what 0 and 100 mean.

**Affordability = premium vs comparable sales.** For each recent sale, its
comparables are sales in the same 24-month window, same town, same flat type,
floor area within ±10%, lease start within ±5 years, **from a different
building**. The sale's premium is its price per sqm vs the median price per sqm
of its comparables (at least 5 required, otherwise no premium). A building's
premium is the median over its sales.

*Why not the town median (version 1)?* Tested on the real top-10 results, the
town median compared unlike flats: price per sqm falls as flats get bigger, and
varies with flat age and location within a town. One top result had flats
8.8 sqm larger than its town average; another had flats 13.4 sqm smaller yet
looked 20% cheaper, so size alone could not explain it. On a fixture with known
answers, the town median marked the genuine bargain as 20% *overpriced* and
rated the oldest and largest flats as bargains; the comparables method gave the
correct −7.69%.

*Why exclude the building's own sales?* Otherwise a building with many sales is
mostly compared with itself, and its premium is pulled towards 0.

*Why require 5 comparables?* A median of 1–2 prices is noise. A building whose
flats have no real peers (unusual size or age) gets no premium and is listed
as missing rather than given a guess.

*Not matched on:* storey level. Adding it would shrink many comparable sets
below 5; it is a candidate refinement if the comparable counts allow.

**Why exclude instead of penalise?** A buyer with a $650k budget is not helped by
a $710k flat ranked 40th. Filters reflect constraints; scores reflect preferences.

## Verification

Tested on a fixture with hand-calculated expected results:

| Scenario | Expected | Result |
|---|---|---|
| Equal weights | A (cheapest/sqm) 57.1, B 50.0, C 42.9 | match |
| Lease ×3, price ×1 | B overtakes A: 75.0, 62.5, 12.5 | match |
| Over-budget building / only 2 sales / sale outside 24 months | excluded / excluded / ignored | match |
| Min lease 80 | only B | match |
| Commute-only weights | 30 min → 100, 40 → 50, 60 → 0 | match |
| Amenity data not loaded yet | scores 50, listed as missing | match |

Comparables fixture (008):

| Scenario | Expected | Result |
|---|---|---|
| Genuine bargain G (80 sqm at $6,000 vs peers at $6,500) | −7.69% | match |
| Large-flat blocks priced like other large flats | 0% (town median said "bargain") | match |
| Much older block with same size | not used as a comparable (9 comparables, not 12) | match |
| Building with no peers (150 sqm) | no premium, listed as missing | match |

## Performance when the function was first written (990k synthetic rows, before the indexes of migration 017)

The current timing on the real data (91 ms, with the commute, three more amenity
factors and four filters added by migrations 028-030) is in `benchmarks/FINDINGS.md`, B14.

| Step | Time |
|---|---|
| `silver.load_resale()` | 94 s |
| `gold.refresh()` (all four views) | ~17 s, of which comparables 16 s |
| `gold.rank_blocks(...)` | **88 ms** |

The expensive comparable matching runs once per data load; the query a user
waits for reads precomputed results.

The comparables plan is the baseline for the benchmark phase: Postgres scans
all 990k sales to find the 55k recent ones (no index on `sale_month`) and
sorts ~7M comparable pairs with a 171 MB **disk spill** (sort exceeds
`work_mem`). Both are measured "before" states for index and memory experiments.

## Filters (migration 029)

Filters remove buildings before scoring; they never change a score.

| Filter | Keeps a (building, flat type) when | Source |
|---|---|---|
| Floor range | flats on any ticked HDB floor band (1-5, 6-10, ... above 30) sold there in the last 24 months | `gold.block_type_floor_facts.floor_bands` (array, `&&`) |
| Floor area | the median floor area of those sales is inside the range | `gold.block_type_floor_facts.median_area` |
| Near a primary school | the building is within 1 km or 2 km (straight line) of the chosen school | PostGIS `ST_Distance` |
| For sale now | a listing of that flat type is open or under offer | `app.listing` |

