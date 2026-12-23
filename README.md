# GeoOperate

Open-source haulage simulation for open-pit and underground mines: trucks, diggers, LHDs, dumps and crushers on a
3D road or tunnel network, run shift by shift or through a whole mining plan, with a 3D replay in the browser.

![The packaged open-pit demo: eight trucks hauling from three pushbacks to the crusher and the waste dump](https://raw.githubusercontent.com/herawantomy/geooperate/main/docs/images/demo_open_pit.png)

<sub>The packaged demos (synthetic data): open pit above, underground below - `geooperate demo open-pit` / `geooperate demo underground`.</sub>

![The packaged underground demo, the stage after the open pit: decline from the pit floor to six levels below it](https://raw.githubusercontent.com/herawantomy/geooperate/main/docs/images/demo_underground.png)

GeoOperate answers questions such as:

- How many tonnes can this fleet move per shift on these roads, and where does it queue?
- How many trucks does each digger need, and what does each extra truck add?
- Can the fleet deliver this week's mining sequence, and which blocks finish late?
- What is the spread (P10 / P50 / P90) once breakdowns, breaks and normal variation are included?
- Does the simulation match what the dispatch system recorded? (calibration and validation)

It runs on any computer with Python and a browser, **without an internet connection** (the 3D and icon libraries
ship with the package).

## Install

```bash
pip install geooperate            # or, from a copy of this repository: pip install -e .
geooperate app                    # opens the app with the built-in sample pit
```

## Interactive site

**<https://herawantomy.github.io/geooperate/>** - a phone-friendly tour in the browser, nothing to install: the demo
pit and its roads in 3D, one haul cycle step by step, queues and match factor as you add trucks, a full shift replay,
the underground stage, and P10 / P50 / P90 from repeat runs. Every number on it comes from real GeoOperate runs on
the synthetic Demo Mine; rebuild it with `python tools/build_site.py` (writes `site/`).

## Demos and tutorials

```bash
geooperate demo open-pit       # open the packaged open-pit demo (synthetic): 3 pushbacks, 6-month plan
geooperate demo underground    # the next stage: decline from the pit floor, 5 levels, 24 stopes below the pit
geooperate demo --inputs demo  # small examples with the files a site is made from (surface, survey, filled template)
```

Both demos are also in the app's site list. They are the haulage stage of the **Demo Mine**
([examples/demo_mine](examples/demo_mine/README.md)), one synthetic mine shared with MineGeo (drilling, resource and
grade-control models, production, reconciliation) and GeoMinePlan (pit and stope design).

Step by step: [your open pit](docs/tutorial_open_pit.md) - [your underground mine](docs/tutorial_underground.md) -
[calibrate and validate with actual data](docs/tutorial_actual_data.md). In the app, **F1** opens Getting started.

## Every day

*Today's fleet*, *What-if*, the *Shift brief* and the run history are described in
[docs/daily_use.md](docs/daily_use.md); block grades in the sequence are carried to the crusher and dumps.

## Five-minute start with your own mine

```bash
geooperate template -o my_site.xlsx --example-surface demo.asc   # Excel template with a worked example
# fill in my_site.xlsx (fleet, diggers, dumps, routes, roster, sequence ...)
geooperate new-site --surface ground.asc --template my_site.xlsx -o my_site.json
geooperate check my_site.json                                    # road grades, bends, connections
geooperate app --site my_site.json
```

`new-site` routes the haul roads on your surface at the road grade limit, cuts them in, and lists every value it
had to **assume** (written to `my_site_assumed.md`). See [docs/new_site.md](docs/new_site.md) and
[docs/config_schema.md](docs/config_schema.md) for every field.

### Underground mines

```bash
geooperate new-site --surface ground.tif --template mine.xlsx -o mine.json --underground as_built.dxf
```

The roads come straight from the mine survey's as-built solid (DXF 3D faces or OBJ, mine grid allowed): GeoOperate
finds the tunnel centre lines, the portals and the loading points on the levels you give. See
[docs/underground.md](docs/underground.md).

### What data you need

| Needed | Minimum | Better |
|---|---|---|
| Ground | Topography or survey surface (ASC; XYZ, DXF, OBJ, TSurf, GeoTIFF with the GeoToolkit extra) | Pit + dump design surfaces, 1-2 m grid over the pits |
| Loading and dumping | Digger and dump positions | Mining sequence (blocks, tonnes, destination, ready dates) |
| Fleet | Truck count and payload, digger bucket size | Manufacturer speed-on-grade curves, MTBF / MTTR |
| Operation | Material density | Roster (breaks, blasting, shift change), crusher throughput, costs |
| Trust | - | Observed cycle times (dispatch / GPS) for calibration, actual production for validation |

Anything left blank gets a stated default, so a first run needs only a surface, positions, fleet sizes and density.

### Actual, plan or assumed

Every site says what its results rest on. The template's **Sources** sheet marks each group of inputs (fleet, times,
availability, roster, sequence, ...) as **actual** (measured, surveyed, recorded), **plan** (from a plan or design) or
**assumed** (typical or guessed), with its source; every value filled by a default is listed as assumed. The app shows
this under **Data status** (and in the project inspector), with a Markdown export.

Availability can be given as a percentage (`availability_pct`, with the repair time) instead of MTBF.

For calibration and validation with real data, `geooperate actual-templates -o folder` writes two plain CSV templates:
`actual_production.csv` (date, shift, source, destination, material, loads, tonnes) for `geooperate validate`, and
`observed_cycles.csv` for `geooperate calibrate` - no MineGeo needed.

## The app

- **Simulate**: live 3D replay (trucks coloured by status, diggers swinging, beds tipping), KPIs, timeline,
  cycle breakdown, monitor and alerts, report (CSV / JSON / MineGeo movements), planner, scenarios and repeat runs
  (P10 / P50 / P90), fleet sizer, calibration, live reassignment, configuration with undo / redo.
- **Sequence**: Gantt of the mining plan per digger (planned vs simulated), week-by-week tonnes, a week picker
  that jumps to the start of any week of the plan.
- **Design**: roads, speed zones, intersections, diggers, dumps, fuel bay, fleet.
- **Route Analyzer**: elevation, grade and speed profile of each haul, exportable.

## What the engine models

Fixed-step simulation of every truck on the road network: speed on grade (rimpull or a manufacturer table),
acceleration and braking, following distance, stop signs, single-lane ramps with passing points and loaded-first
priority (with a fairness limit), queues at diggers and dumps, crusher throughput limit, fuel burn and refuelling,
truck and digger breakdowns, crib breaks, blasting windows and shift change, fixed or dynamic dispatch, and a
mining sequence with block precedence and ready dates. Random variation (log-normal) can be switched on per time
element; the same seed always gives the same result.

## Command line

| Command | What it does |
|---|---|
| `geooperate app [--site S]` | open the app; the small local server stops by itself about a minute after the app's tab is closed (`--keep-running` to keep it, Ctrl+C to stop it at once) |
| `geooperate template -o T.xlsx` | write the Excel site template with a worked example |
| `geooperate new-site --surface G --template T.xlsx -o S.json` | build a site |
| `geooperate ug-network SURVEY.dxf -o N.json [--grid ROT SCALE TX TY DZ] [--fit-control C.csv]` | underground: tunnel network from the as-built solid, with a check picture |
| `geooperate from-geomineplan PROJECT.yaml -o S.json` | build a site from a GeoMinePlan project |
| `geooperate check S.json [--markdown R.md]` | road-network checks |
| `geooperate run [S.json] [--hours H] [--set key=value] [--replications N] [-o R.json] [--report R.xlsx]` | run the engine (same as the app) without a browser |
| `geooperate import-sequence PLAN.csv --template T.xlsx [--dest Ore=CR01] [--polygons B.geojson] [--levels]` | mining schedule export (or stope list) into the Sequence sheet; see [docs/import_sequence.md](docs/import_sequence.md) |
| `geooperate demo [open-pit\|underground] [--copy DIR]` | open a packaged demo (or copy its site file); `--inputs DIR` writes template examples with their inputs |
| `geooperate actual-templates -o DIR` | CSV templates for actual production and observed cycles |
| `geooperate whatif S.json --scenario digger-down:EX01:4 [--scenario ...] [--fleet-status F.csv]` | what-if scenarios against the base case (digger down, trucks, road closed, crusher down, wet roads, today's fleet) |
| `geooperate brief S.json [--fleet-status F.csv] [--scenario ...] -o B.html` | one-page shift brief for the morning meeting (print or save as PDF) |
| `geooperate history add R.json --actual A.csv --file H.csv` / `history report --file H.csv` | run history: each simulated day next to the actual, accuracy trend |
| `geooperate report RESULTS.json -o R.xlsx` | Excel report of a run (summary, trucks, diggers, routes, hourly, sequence) |
| `geooperate calibrate --site S.json --observed C.csv -o S2.json` | runs, compares and adjusts the speed factor until every route's cycle is within 5 % (or `--results R.json` for one step from an exported run) |
| `geooperate validate --results R.json --actual M.csv --date YYYY-MM-DD` | simulated vs actual production |
| `geooperate to-minegeo RESULTS.json --date D -o M.csv` | simulated shift as MineGeo production movements |

`RESULTS.json` is the app's Report -> *Download full results*.

## Connections

GeoOperate reads and writes the formats of its sister tools (all optional extras):

- **GeoMinePlan** (`pip install geooperate[geomineplan]`): pit and dump designs and the block model become a site.
- **MineGeo** (`[minegeo]`): survey surfaces and dig polygons in; simulated shifts out as production movements for
  reconciliation against actual production.
- **GeoToolkit** (`[geotoolkit]`): surface formats and checks; road-network checks reported as GeoToolkit issues.

## Limitations

- Results are a model of the operation, not a measurement. Calibrate against observed cycle times before using
  numbers for decisions, and validate against actual production.
- Roads are centre lines: trucks pass each other on two-way roads without modelling lane geometry; single-lane
  sections are modelled as described above.
- The ground surface does not change during a run; a mining sequence moves the work between faces but does not cut
  the surface down block by block.
- `geooperate run` and automatic calibration need a JavaScript engine for Python: `pip install geooperate[run]`
  (mini-racer, no admin rights) or Node.js on the PATH. The app itself needs neither.

## Development

```bash
pip install -e ".[dev]"
pytest                      # Python tests
node --test tests/js/engine.test.mjs       # engine tests (or open tests/js/run.html in a browser via any local web server)
```

MIT licence. Maintainer: Tomy Hidayat Herawan.
