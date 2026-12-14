# Daily use: today's fleet, what-if, the shift brief and the run history

These four tools turn GeoOperate from a study tool into something a supervisor or short-term planner opens every
morning. Each works in the app (Simulate tab, *Analysis and Reports*) and from the command line.

## 1. Today's fleet

Which trucks and loaders are not available today (breakdown, service, no operator).

- **App:** *Today's fleet* - untick what is out. The live run, Scenarios, What-if and the shift brief use it until you
  change it (it is kept with the site in the browser).
- **Command line:** a CSV or Excel file with columns `id` and `available` (Y/N):

  ```text
  id,available
  HT03,N
  EX02,Y
  ```

  and `--fleet-status today.csv` on `geooperate whatif` or `geooperate brief`.

## 2. What-if

Each change is run against today's base case: same shift, same seed, so the difference is the change alone.

| Scenario | Command line | Effect |
|---|---|---|
| Digger down | `digger-down:EX01:4[:2]` | EX01 down for 4 h (from hour 2); its trucks go to another digger after 30 min |
| Trucks | `trucks:ROUTE:-2` | two trucks fewer (or more with a positive number) on a route |
| Road closed | `road-closed:E1,E2` | roads closed; trucks drive round, or the route has no road |
| Crusher / dump down | `crusher-down:CR01:3[:1]` | the crusher or a dump takes no loads for 3 h (from hour 1); trucks wait |
| Wet roads | `wet-roads[:20]` | 20 % slower, rolling resistance +1.5 % |
| Fleet status | `fleet-status:HT01,HT02[:EX02]` | trucks (then loaders) not available |

```bash
geooperate whatif site.json --hours 12 --scenario digger-down:EX01:4 --scenario "trucks:EX01 haul:-2" --markdown whatif.md
```

The table gives tonnes, the difference to the base case, t/h, trips, average cycle, the share of truck time spent
queueing, the busiest loader, and routes that lost their road.

## 3. Shift brief

One page for the morning meeting: tonnes (and bcm against the Planner targets), t/h, trips, average cycle, how much
the trucks queue, a one-line bottleneck, what is not available, diggers, routes, dumps with grades, and the last
what-if table.

- **App:** *Shift brief* opens the page; print it or save it as PDF.
- **Command line:** `geooperate brief site.json --fleet-status today.csv [--scenario ...] -o brief.html`

## 4. Run history

Keep each simulated day next to what was actually moved, and see whether the model gets better or worse.

```bash
geooperate run site.json --hours 24 -o run.json
geooperate history add run.json --date 2027-03-01 --actual actual.csv --file history.csv --note "after calibration"
geooperate history report --file history.csv --plot trend.png -o history.md
```

`actual.csv` has `date` and `tonnes` (or MineGeo movements with `tonnes_dry`); `loads` is optional. Adding a run for a
date that is already there replaces it. The report gives the mean absolute difference, the bias (too high / too low),
the share of days within 10 %, the trend, and a chart.

## Grades per block

Give the blocks of the mining sequence their grades and GeoOperate carries them, truck load by truck load, to the
crusher, stockpiles and dumps: tonnes, tonnes-weighted grade and metal per destination (app *Report*, shift brief,
Excel report).

- **Template:** add columns named element + unit to the *Sequence* sheet: `Au_gpt`, `Ag_gpt`, `Cu_pct`, `Zn_pct`,
  `Au_ppm` ...
- **Schedule import:** grade columns such as `Au`, `Au g/t`, `AU_PPM`, `Cu %` are recognised and written to the
  template (Au and Ag default to g/t, other elements to %).
