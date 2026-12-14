# Tutorial 3 - calibrate and validate with actual data

A simulation is only as good as the data it rests on. This tutorial turns assumed inputs into actual ones and checks
the result against what was really moved.

## 1. See what is assumed

In the app, **Data status** lists every input group as actual, plan or assumed, plus every value filled by a
default. Download it as Markdown to keep with the results. Mark your own inputs on the template's **Sources** sheet.

## 2. Templates for actual data

```bash
geooperate actual-templates -o actual
```

- `actual_production.csv` - date, shift, source, destination, material, loads, tonnes (from dispatch, the shift report
  or the truck counts);
- `observed_cycles.csv` - cycle times per truck or per route, optionally split into travel, queue, spot, load, dump.

## 3. Replace assumptions

- **Fleet**: the real trucks and loaders on TruckClasses / Diggers / Fleet; `availability_pct` from the maintenance
  report (with the average repair time `mttr_h`).
- **Times**: spot, tip and pass times from the dispatch system or a time study.
- Set those groups to `actual` on the Sources sheet and build the site again.

## 4. Calibrate the speeds

```bash
geooperate calibrate --site my_pit.json --observed actual/observed_cycles.csv -o my_pit_calibrated.json
```

GeoOperate runs the shift, compares each route's cycle with the observed one and adjusts the speed factor until every
route is within 5 %. Big gaps in queue, spot or load times are reported separately - those are not speed.

## 5. Validate a real period

Run the same shifts as in `actual_production.csv` and compare:

```bash
geooperate run my_pit_calibrated.json --hours 12 -o results.json
geooperate validate --results results.json --actual actual/actual_production.csv --markdown validation.md
```

Each destination and material gets simulated vs actual tonnes and a verdict (default tolerance 10 %). A result outside
tolerance is a question, not a failure: check availability, delays and the fleet actually working on those shifts.
