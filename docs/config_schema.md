# GeoOperate configuration (site `config`)

A site file (`site.json`) holds the ground, the road network and a `config` object. The engine (`sim.js`) reads only
`config`; the Python side (`geooperate new-site`, `from-geomineplan`, the Excel template) writes it. Fields marked
*optional* have the default shown and are listed as **assumed** by `geooperate new-site` when not given.

Units: metres, tonnes, seconds unless the name says otherwise (`H` hours, `Min` minutes, `Kmh`, `Pct`, `L`, `KW`).
Clock times are seconds after midnight (`startClock: 21600` = 06:00) or `"HH:MM"` text in the Excel template.

## Site

`underground: true` marks an underground site (tunnels drawn as tubes, ground see-through). Road edges may carry
`class` (`decline`, `drive`, `surface`), `width` (m) and `oneLane` (single-lane tunnel).

`dataStatus` = `{items: [{item, status (actual|plan|assumed), source, by}], assumed: [text]}`: what the inputs rest on.

## Shift

| Field | Meaning | Default |
|---|---|---|
| `project` | Name shown in the app | site name |
| `durationH` | Shift length | 12 |
| `warmupH` | Time before results count (trucks spread out) | 0.5 |
| `startClock` | Shift start, s after midnight | 21600 |
| `dt` | Time step, s | 0.5 |
| `seed` | Random seed (same seed = same result) | 7 |
| `replications` | *optional* number of runs for P10/P50/P90 | 1 |
| `shift.breaks` | *optional* `[{at: "HH:MM", minutes}]` crib breaks: trucks park, diggers stop | `[]` |
| `shift.changeMinutes` | *optional* shift-change time lost at the start of the shift | 0 |
| `shift.blasts` | *optional* `[{at: "HH:MM", minutes, pit}]` pit closed for blasting | `[]` |
| `shift.parkNode` | *optional* node where trucks park during breaks (default: where they are) | none |

## Truck classes `truckClasses.<name>`

| Field | Meaning |
|---|---|
| `payloadT`, `emptyT` | Rated payload and empty mass |
| `powerKW`, `eff` | Flywheel power and drive efficiency (rimpull model) |
| `vmaxEmpty`, `vmaxLoaded` | Top speed on the flat, km/h |
| `vDownLoaded`, `vDownEmpty` | Retarder-limited speed downhill (grade below -3 %), km/h |
| `accel`, `decel` | m/s² |
| `tankL`, `idleLph`, `lphPerKW` | Fuel tank, idle burn, burn per kW of drive power |
| `spotLoadS`, `spotDumpS`, `dumpS` | Spot at digger, spot at dump, tip time |
| `speedTable` | *optional* manufacturer speed-on-grade curve, replaces the rimpull model: `{loaded: [[gradePct, kmh], ...], empty: [...]}` (grade = effective grade incl. rolling resistance; values between points are interpolated) |
| `mtbfH`, `mttrH` | *optional* mean time between failures and mean repair time, h; no breakdowns when missing |

## Diggers `loaders.<id>` (the id is the loading node on the road network)

| Field | Meaning |
|---|---|
| `name`, `face`, `material` | Labels; `material` is a key of `materials` |
| `bucketM3`, `fill`, `passS` | Bucket, fill factor, seconds per pass |
| `lphWorking`, `lphIdle` | Fuel burn |
| `mtbfH`, `mttrH` | *optional* breakdowns as for trucks |

## Dumps `dumps.<id>`

`name`, `spots` (trucks tipping at once), `kind` (`crusher`, `stockpile` or none = waste dump), *optional* `maxTph`
(crusher throughput; trucks wait when the bin is full).

## Materials `materials.<name>`

`density` (t/bcm), `swell` (loose/bank), `color`, *optional* `waste: true|false` (otherwise names containing
"waste"/"overburden" are waste), *optional* `minegeoClass` (SHG/HG/MG/LG/Mineralised waste/Waste for MineGeo export).

## Routes and fleet

- `routes.<name> = {loader, dump}`; `fleet = [{id, fleet, route, cls}]`.
- `dispatch` *optional*: `"fixed"` (default: each truck stays on its route) or `"dynamic"` (after each dump a truck
  goes to the digger expected to wait longest for a truck, among the routes allowed for that material).

## Roads `roads`

`rollingResistPct`, `followGapM`, `junctionClearM`, `trolleyOnRamp`, `trolleyKW`; *optional* `singleLaneRamps`
(true: one truck at a time on edges marked `ramp` with `oneLane: true`; loaded trucks have priority).

## Variability `variability` *optional*

Coefficient of variation (standard deviation / mean) of each time, drawn from a log-normal distribution:
`loadCV` (0.1), `spotCV` (0.15), `dumpCV` (0.15), `speedCV` (0.05, per trip). All 0 = deterministic.

## Refuel, costs, calibration

`refuel = {belowPct, minutes, startMinPct}`, `costs = {dieselPerL, electricityPerKWh, truckPerH, loaderPerH,
currency}`, `calib = {speedFactor}`.

## Mining sequence `sequence` *optional*

When present, diggers work through their blocks in order instead of digging one face forever. One row per dig block:

| Field | Meaning |
|---|---|
| `seq` | Order within the digger |
| `digger` | Loader id |
| `block` | Block / dig-polygon id |
| `pit`, `benchRL` | Labels; `benchRL` also sets the face height |
| `material` | Key of `materials` |
| `tonnes` | Planned tonnes in the block |
| `dest` | Dump id |
| `readyAt` | *optional* earliest start, hours from the start of the plan (blasting) |
| `x`, `y` | *optional* block centre (local m); the face moves here and a spur road is added |
| `after` | *optional* block id that must be finished first (precedence across diggers) |

`plan = {startDate: "YYYY-MM-DD", shiftsPerDay: 2, days}` sets the calendar of a sequence run; the app's week picker
jumps to the state at the start of each week.
