# Demo Mine

One synthetic gold-silver mine shared by **MineGeo**, **GeoMinePlan** and **GeoOperate**, from the first drillhole
to the reconciled month. Every number is made up (fixed random seeds); the mine is not anywhere real. Coordinates
are a local mine grid in metres (`LOCAL:MINE_GRID`).

This same `demo_mine` folder is in all three repositories. Each package installs only the files its own app opens.

## The story

| Stage | Tool | What is in this folder |
|---|---|---|
| 1. Deposit | - | A hill rising to the north-east with a gold-silver lens under it (strikes north, dips 60 degrees east, about 30 m thick), grade in patches. The "true" grade is known everywhere, so every estimate can be checked against it. |
| 2. Exploration and resource | MineGeo | 91 resource holes (diamond, -60 degrees to the west, 30 x 40 m), 11,830 two-metre samples with lab batches, CRMs, blanks and field duplicates (one failed CRM, one contaminated blank to find). 2 m composites and an ordinary-kriged 10 m resource block model (Au, Ag). |
| 3. Mine design | GeoMinePlan | The GeoMinePlan project on the resource model: three pit stages to the final pit, waste dump, crusher and workshop; stopes below the pit with a crown pillar, a decline from the pit floor. |
| 4. Haulage | GeoOperate | **Demo Open Pit**: every 20 m band of every stage from 4 Jan 2027 (two excavators, eight 60 t trucks). **Demo Underground**: the stage after the pit, portal on the pit floor, 24 stopes bottom-up (two LHDs, five 30 t trucks), starting the day after the pit plan ends. Both run to the end of their plans. |
| 5. Production and grade control | MineGeo | Grade-control drilling (5 m grid) and a 5 m GC model on every ore bench, weekly as-mined pit surveys, ore polygons, truck movements (from the simulated plan), the low-grade stockpile, mill feed, metallurgical balance and monthly F1 / F2 / F3 reconciliation. |

## Files

| Folder | Content |
|---|---|
| `data/` | Drilling (`resource_*`, `gc_*`), QAQC (`qaqc_assays`, `qaqc_certificates`), block models (`bm_resource`, `bm_gc`), stopes (`ug_stopes`), weekly pit surveys (`op_survey_weekNN`), ore polygons, filled production templates (`demo_movements`, `demo_stockpile`, `demo_mill_feed`, `demo_met_balance`). |
| `results/` | Composites, weekly pit summary, stockpile ledger, recoveries, reconciliation stages and factors, and `demo_mine_check.md` (the build check). |
| `geomineplan/` | The GeoMinePlan project (`project_demo_mine.yaml` with its block model and topography). |
| `sites/` | The GeoOperate sites `demo_open_pit.json` and `demo_underground.json`. |

## Open it

- **MineGeo:** `minegeo app`, then **Connect demo database** on the home page.
- **GeoMinePlan:** `geomineplan app geomineplan/project_demo_mine.yaml`, or the demo in the app.
- **GeoOperate:** `geooperate demo open-pit` or `geooperate demo underground`, or pick the demo in the site list.

## Rebuild

`python build_demo_mine.py` (about 3 minutes) rebuilds everything with MineGeo, GeoMinePlan and GeoOperate
installed or checked out next to each other. The same seeds give the same files.
