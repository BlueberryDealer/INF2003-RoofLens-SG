# RoofLens SG frontend (React + Vite)

Needs the API running (see `backend/README.md`). From the repo root:

```bash
cd frontend
npm install          # first time only
npm run dev
```

Open http://localhost:5173. In development, Vite forwards every `/api/...`
request to the API on http://localhost:8000 (`vite.config.js`), so the
browser sees one origin.

| Page | What users do there | Database work behind it |
|---|---|---|
| `/` Search | set budget, flat type, towns, workplace, what matters and More filters (floor, area, near a school, for sale), or type one sentence (JevAI); get ranked buildings with reasons | PostgreSQL `gold.rank_blocks()`; JevAI fills the same filters |
| `/blocks/:id` Building | prices, map of nearby amenities, 10-year trend, recent sales, reviews | MongoDB `block_profiles` + `$geoNear` + yearly buckets; Postgres sales view; review transactions |
| `/watchlist` | watch buildings with a target price, rerun saved searches | Postgres CRUD under row-level security; alerts view; JSONB |
| `/deals` Viewings & offers | book viewings, make, accept and decline offers, as buyer or seller | Postgres functions with row locks; EXCLUDE constraint on slots; triggers |
| `/insights` | explore the market by region, town, flat type and year; what buyers search for; how residents rate their blocks | Postgres OLAP cube (`gold.market_cube`); MongoDB `$facet` over a time series; `$objectToArray` |
| `/account` | log in, register, rename, delete account | Postgres auth functions; deletion across both databases |

The interface is written for home buyers and never mentions the databases. To
show the same question answered by both databases in a demo, use the API
directly: most read endpoints take `?engine=mongo|pg`
(http://localhost:8000/docs).

Map tiles: OneMap (Singapore Land Authority). Fonts: Archivo and Atkinson Hyperlegible (Google Fonts).
