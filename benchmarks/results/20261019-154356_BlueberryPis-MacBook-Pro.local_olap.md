# OLAP experiment (BlueberryPis-MacBook-Pro.local, PostgreSQL 16.4 (Debian 16.4-1.pgdg110+2))

gold.market_cube: 6,909 cells, 1.5 MB, built in 7.1 s (REFRESH: one pass of GROUP BY ROLLUP(region, town), CUBE(flat_type), ROLLUP(year) over all sales). Median of 30 calls through the API code, round trip included.

| question | rows | cube (ms) | live (ms) | cube faster by | identical answers? |
|---|---|---|---|---|---|
| all of Singapore, by region | 5 | 0.53 | 1879.6 | 3528x | yes |
| West, by town | 7 | 0.53 | 683.8 | 1283x | yes |
| Jurong West, by flat type | 5 | 0.55 | 198.9 | 364x | yes |
| Jurong West 4 room, by year | 37 | 1.06 | 144.6 | 136x | yes |
| 2026, by town (slice) | 26 | 0.71 | 222.5 | 313x | yes |
| 4 room in 2026, by region (dice) | 5 | 0.68 | 213.6 | 312x | yes |

A whole drill-down session (all six questions): cube 4.1 ms, live 3343 ms. The cube's build cost (7.1 s) is paid once per data load (gold.refresh()), so it is repaid after about 2 sessions.
