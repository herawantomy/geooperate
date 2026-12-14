# Demo Mine - build check

Synthetic data only (fixed seeds). Made by build_demo_mine.py.

| Step | Result |
|---|---|
| validate resource collar | 91 rows, 0 errors |
| validate resource survey | 819 rows, 0 errors |
| validate resource interval | 11830 rows, 0 errors |
| resource model, LENS >= 0.5 g/t | 22.28 Mt at 1.53 g/t Au (true 1.41) |
| resource model, LENS >= 1.0 g/t | 17.71 Mt at 1.71 g/t Au (true 1.49) |
| grade-control drilling | 3839 holes (5 m grid, 22 m) on 7 ore benches, 42229 samples |
| ore polygons | 185 polygons over 26 weeks |
| template movements | 623 rows, 623 ready, 0 held, issues none |
| template stockpile | 300 rows, 300 ready, 0 held, issues {'info': 6} |
| template mill_feed | 361 rows, 361 ready, 0 held, issues {'info': 214} |
| template met_balance | 27 rows, 27 ready, 0 held, issues none |
| reconciliation F1 (Au, all months) | tonnes 1.14, grade 1.13, metal 1.29 |
| reconciliation F2 (Au, all months) | tonnes 0.94, grade 0.96, metal 0.90 |
| reconciliation F3 (Au, all months) | tonnes 1.07, grade 1.08, metal 1.17 |
| reconciliation MCF (Au, all months) | tonnes 1.03, grade 0.95, metal 0.98 |
| reconciliation GC_vs_true (Au, all months) | tonnes 1.02, grade 0.98, metal 1.01 |
| reconciliation RES_vs_true (Au, all months) | tonnes 0.90, grade 0.87, metal 0.78 |
| movements | 623 rows, 7.23 Mt from 2027-01-04 to 2027-09-15 |
| plan grades | open-pit ore 1.12 Mt at 1.42 g/t Au (resource model); 24 stopes with grades |
