# Write cost of indexes 2026-10-15 19:02 (DESKTOP-KKFDTCG, 3 rounds, full reload of silver.resale_transaction)

Indexes: `(sale_month)` + `(block_id, sale_month) INCLUDE (flat_type_id, resale_price)`

| Strategy | Median load s | Median index build s | Median total s | vs no indexes | Index MB after |
|---|---|---|---|---|---|
| A no_indexes | 20.9 | 0.0 | 20.9 | +0% | 0.0 |
| B maintained | 24.2 | 0.0 | 24.2 | +15% | 52.5 |
| C rebuild | 20.8 | 0.6 | 21.6 | +3% | 42.4 |
