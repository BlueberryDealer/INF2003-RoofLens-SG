# Documentation

| Path | Contents |
|---|---|
| `user-manual.md` | setup, data loading, running, admin tasks, tests, troubleshooting |
| `database-design/ranking-rules.md` | how `gold.rank_blocks()` scores and explains each building |
| `database-design/mongodb-design.md` | MongoDB collections, patterns, validators and the rules that keep both databases consistent |
| `database-design/evidence/` | saved output of the profiling and checking queries the design is based on |
| `diagrams/` | figures of the report (below) |
| `charts/` | benchmark charts (below) |

## Figures

| File | Shows | Built from |
|---|---|---|
| `diagrams/architecture.png` | three-tier architecture | the code |
| `diagrams/pipeline.png` | bronze, silver, gold and the MongoDB read model | migrations, `scripts/etl/` |
| `diagrams/er_housing.png` | ER diagram 1: housing, sales and amenities (lecture notation) | migrations 004-033 |
| `diagrams/er_users.png` | ER diagram 2: users, watchlist and marketplace | migrations 018-023 |
| `diagrams/mongo_model.png` | MongoDB collections: embedded, referenced and bucketed data | `database/mongodb/setup/01_collections.js` |
| `diagrams/erd_full.png`, `.pdf` | every table and collection with columns, types and keys (zoom in on the PDF) | read from the database catalogue |
| `charts/concurrency_report.png` | five booking strategies, 32 clients | `benchmarks/results/20261019-093232_Mac_concurrency.md` |
| `charts/fig_indexing.png` | hash index vs B+-tree; the three join methods | `benchmarks/results/20261026-211300_Mac_report_evidence.md`, `20261026-211732_...` |
| `charts/fig_bulk_load.png` | insert methods for one year of sales; longest wait for a user during a load | `benchmarks/results/20261026-210614_Mac_bulk_load.md` |
| `charts/sql_vs_nosql_report.png` | the same four questions in PostgreSQL and MongoDB | `benchmarks/results/20261015-185807_DESKTOP-KKFDTCG_summary.md` |
| `charts/scale.png` | one building's page from 100k to 1M sales | `benchmarks/results/20261015-190631_DESKTOP-KKFDTCG_scale.md` |
| `charts/olap_cube.png` | the market cube vs a live GROUP BY | `benchmarks/results/20261019-154356_BlueberryPis-MacBook-Pro.local_olap.md` |
