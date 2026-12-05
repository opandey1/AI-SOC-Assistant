# Triage backtest: development part

Record ID: `61760ca4ca731dd186369022fc5f49043ceb586565fdde38bb7e253d5348c5d7`

Figures describe the reference detector's own alerts on these rows only, not the production detector's tickets. Every bound is nominal: it assumes independent observations.

## Data

- D: 100,778 KDDTrain+ rows; 25,195 hold-out lines skipped while parsing.
- Fit rows 80,622; development rows 20,156, of which 3 equal a fit row and were dropped.
- Calibration half: 10,076 rows in 10,076 identities; evaluation half: 10,077 rows in 10,077 identities. No identity is in both.
- Reference detector `4796e4e1cd607bb781f50992e8092c19f1ec6fef06e414542b833695249d185d`; policy `1966c09104933918463c2d851eea371661208425cc0a396b0bcd2f722d5a11dc`.

## Policy cells (calibration half)

| Cell | Rows | Attacks | Verdict |
|---|---:|---:|---|
| `both/rf_0.5_to_0.9/if_0.7_to_0.9` | 3 | 2 | inconclusive (small_cell) |
| `both/rf_ge_0.9/if_0.7_to_0.9` | 2,595 | 2,595 | likely_attack (cell_rate) |
| `both/rf_ge_0.9/if_ge_0.9` | 4 | 4 | inconclusive (small_cell) |
| `isolation_forest/rf_lt_0.5/if_0.7_to_0.9` | 15 | 0 | inconclusive (small_cell) |
| `none/rf_0.5_to_0.9/if_lt_0.7` | 3 | 2 | inconclusive (reference_no_alert) |
| `none/rf_lt_0.5/if_lt_0.7` | 5,370 | 5 | inconclusive (reference_no_alert) |
| `random_forest/rf_0.5_to_0.9/if_lt_0.7` | 27 | 23 | inconclusive (small_cell) |
| `random_forest/rf_ge_0.9/if_lt_0.7` | 2,059 | 2,058 | likely_attack (cell_rate) |

## Figures

| Figure | Rows | Identities |
|---|---|---|
| coverage | 4,644/4,697 = 98.87% (upper 95%: 99.11%) | 4,644/4,697 = 98.87% (upper 95%: 99.11%) |
| escape share | 0/0, insufficient evidence | 0/0, insufficient evidence |
| attack clearance | 0/4,687 = 0.00% (upper 95%: 0.06%) | 0/4,687 = 0.00% (upper 95%: 0.06%) |
| false alarm share | 0/4,644 = 0.00% (upper 95%: 0.06%) | 0/4,644 = 0.00% (upper 95%: 0.06%) |
| detector misses | 3/4,690 = 0.06% (upper 95%: 0.17%) | 3/4,690 = 0.06% (upper 95%: 0.17%) |

## Ship rule on this arm

- `rows.escape_share`: no_evidence (upper 95% n/a, limit 2%, denominator 0)
- `rows.attack_clearance`: pass (upper 95% 0.06%, limit 1%, denominator 4,687)
- `identities.escape_share`: no_evidence (upper 95% n/a, limit 2%, denominator 0)
- `identities.attack_clearance`: pass (upper 95% 0.06%, limit 1%, denominator 4,687)

This arm does not pass every bound.
Unsupported rows: none.
