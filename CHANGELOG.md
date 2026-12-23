# Changelog

## Unreleased

- Clicking or tapping a truck - its name label or the truck itself - switches to that truck's camera. Taps are read
  from pointer events, so they work on touch screens where the orbit controls swallow the click; finger-sized labels.
- Clicking or tapping a loader, dump, crusher or workshop (label or model) flies the camera to it.
- Phones: the 3D view keeps the full width; Live Insights and the Inspector start closed and open over the view.

## 1.1.0 - 2026-12-14

Daily use.

- **What-if** (app and `geooperate whatif`): digger down, more or fewer trucks, road closed, crusher or dump down,
  wet roads, today's fleet - each run against the base case with the difference in tonnes, cycle and queueing.
  Engine: timed events (`events`), closed roads (`closedEdges`), equipment not available (`unavailable`),
  `runWhatIf` / `applyWhatIf`.
- **Today's fleet** (app; `--fleet-status` CSV on the command line): what is out today, used by every run.
- **Shift brief** (app and `geooperate brief`): one page for the morning meeting, print or save as PDF.
- **Run history** (`geooperate history add | report`): each simulated day next to the actual production, with the
  mean difference, bias, days within 10 % and a trend chart.
- **Grades per block**: grade columns on the Sequence sheet (or from an imported schedule) are carried truck load by
  truck load to the crusher and dumps (tonnes, grade and metal per destination); the Demo Mine plans have grades.
- The app's helpers and site storage moved out of `app.js` into `util.js`, `sites.js` and `ops.js`.
- docs/daily_use.md.

## 1.0.0 - 2026-12-14

First public release. Versions 0.1 to 0.3 were internal development versions and were not released;
everything below is new in 1.0.0 compared with the first internal version (0.1.0).

### Engine
- A mining plan stops when every digger has finished its blocks (`stopWhenPlanDone`, on by default).
- Trucks are no longer sent to a digger that is waiting for its next block (ready time or precedence); trucks on loan
  go back to their own digger once it is repaired, also while waiting in a queue.
- A digger that has to wait more than 30 minutes for its next block (ready time or another block first) lends its
  trucks to a digger that can load; their queue no longer spills onto a shared ramp and blocks other trucks.
- Statistics are kept as running totals: a whole-plan run no longer slows down as it goes (6 months: about 1 minute).
- Speed-on-grade tables per truck class (manufacturer curves) as an alternative to the rimpull model.
- Random variation (log-normal) of load, spot, dump and travel times; repeat runs with P10 / P50 / P90.
- Truck and digger breakdowns (MTBF / MTTR); trucks are repaired in the workshop when there is one.
- Shift calendar: crib breaks, blasting windows per pit, shift change at every shift start.
- Single-lane ramps with passing points at junctions, loaded-first priority and a fairness limit.
- Crusher throughput limit (trucks wait while the bin is full).
- Dynamic dispatch (send the truck to the digger that would wait longest).
- Mining sequence: blocks per digger with tonnes, destination, ready time and precedence; trucks move on when a
  digger finishes its blocks.
- Following distance looks ahead by the braking distance and across junctions; trucks queue physically.
- Cycle estimator uses the same acceleration and arrival rules as the simulation (within 0-5 % of it).

### Package
- Published to PyPI from GitHub releases (trusted publishing, no stored token).
- `geooperate --version`; CONTRIBUTING, SECURITY, issue and pull-request templates, Dependabot.
- scikit-image and matplotlib are now dependencies (the underground network builder and its check picture need
  them; a plain install failed on `ug-network` and `new-site --underground`).
- Type-checked with mypy (clean); CI runs it and installs the wheel to run the underground commands.
- `validate` against actual production no longer fails when the actual file has no `loads` or `tonnes_dry` column.

### App
- Works offline: three.js and the icons ship in `viewer/assets/vendor`.
- `geooperate app` / `demo` stop by themselves once the app's browser tab is closed (`--keep-running` to keep the
  server); they never stop before the first tab has opened.
- The top-bar badge shows what is open (Sample, Demo, Open pit or Underground).
- The packaged demos are the haulage stage of the Demo Mine (`examples/demo_mine`), the synthetic mine shared with
  MineGeo and GeoMinePlan.
- Two packaged demos with a whole mining plan, in the site list and via `geooperate demo open-pit|underground`; the
  underground demo is the stage after the open pit (portal on the pit floor, plan starting when the pit plan ends).
- Underground sites show the ground half see-through with its contours, so topography and workings show together.
- Settings saved in the browser for a site are set aside when the site file's own configuration changes.
- Sequence Gantt (planned vs simulated), week table, week picker; repeat runs in Scenarios.
- Standby and Down states in colours, legends, inspectors, timeline and reports.
- Configuration for shift calendar, dispatch, single-lane ramps, variability, breakdowns, crusher limit.
- Undo / redo of configuration changes; route profiles in km with real elevations.
- Diggers stand on the bench beside the truck and are sized by bucket.

### Python
- `geooperate template` / `new-site`: Excel template with a worked example -> site, listing assumed values.
- `geooperate calibrate` and `validate`: speed factor from observed cycles; simulated vs actual production.
- `geooperate report`: Excel report of a run.
- `geooperate run`: the app's engine run from Python (mini-racer or Node, separate process with a time limit); results identical to the app.
- `geooperate calibrate --site`: automatic calibration (run, compare, adjust, repeat until within 5 %).
- MineGeo export uses each load's actual digger and dump and spans multi-day plans.
- Underground mines: `geooperate ug-network` and `new-site --underground` build a site from any as-built survey solid (DXF/OBJ, mine-grid conversion or control-point fit); template sheets Underground and Portals, Diggers `RL`; synthetic example mine for tests.

### Actual / plan / assumed
- Template sheet Sources (actual / plan / assumed + source per input group); sites carry `config.dataStatus`; the app's
  Data status panel and project inspector show it, with a Markdown export.
- `availability_pct` on TruckClasses and Diggers (converted to MTBF with the repair time).
- `geooperate actual-templates`; `validate` reads a plain production CSV (no MineGeo needed); `calibrate` accepts
  source + destination with an empty route column.

### Plan import
- `geooperate import-sequence`: schedules exported from planning packages or spreadsheets into the Sequence sheet,
  with automatic column matching (shown, overridable), start / finish dates -> ready / due hours, order per digger,
  destination per material; block polygons (GeoJSON, DXF, shapefile with GDAL) for positions and RL; underground stope
  lists assigned to loading points by level. Sequence sheet gains `due_h` (planned finish).

### Demos, tutorials, help
- `geooperate demo`: open-pit and underground demo sites built from scratch (synthetic), with surface, survey and
  filled template.
- Tutorials: open pit, underground, actual data. App: Getting started (help icon, F1).
- Top bar fits narrow windows (actions stay visible; name, search and tabs give way).
- Engine: a digger broken down for more than 30 min sends its waiting trucks to another digger; they return after the
  repair (fixed dispatch no longer leaves trucks queued at a broken loader).

### App (underground)
- Underground sites: tunnels drawn as tubes, see-through ground, LHDs at the drive ends; Display sliders for tunnel and ground transparency.

## 0.1.0
- First version: engine, 3D replay, sample pit, connectors for GeoMinePlan, MineGeo and GeoToolkit.
