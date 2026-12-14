# New site from a surface and an Excel sheet

Two commands build a GeoOperate site when all you have is a ground surface and the fleet on paper.

```
geooperate template -o my_site.xlsx [--surface ground.asc] [--example-surface demo.asc]
geooperate new-site --surface ground.asc --template my_site.xlsx -o site.json [--detail fine.asc] [--crs EPSG:xxxx] [--name NAME]
geooperate app --site site.json
```

- `template` writes the Excel template, filled with a worked example (one 40 t articulated truck class, an ore digger
  and a waste digger, a crusher and a waste dump, six trucks, a short mining sequence). The README sheet explains every
  sheet and column. `--surface` moves the example's diggers, dumps and workshop onto your surface;
  `--example-surface` also writes the synthetic bowl pit the example was made for, so you can try the whole chain.
- `new-site` reads the surface and the filled template, places what has no position, routes the haul roads on the
  ground at the maximum grade, cuts them in and writes `site.json`. Every value it had to assume is printed and written
  to `site_assumed.md` beside the site file (also in `config.notes`). Problems stop the build with a list naming the
  sheet, row and column (unknown material, route to a missing digger, E/N outside the surface ...); exit code 2.
- Surfaces: ESRI ASCII grid (`.asc`) always works; GeoTIFF with rasterio; XYZ, DXF, OBJ and GOCAD TSurf when GeoToolkit
  is installed. `--detail` is an optional finer surface over the pit(s): roads are routed on it where it covers the
  ground, the coarse surface is shown around it, and the detail area counts as in-pit (narrow ramps, 20 km/h).
- Python: `geooperate.newsite.write_template(path, surface=None)` and
  `geooperate.newsite.site_from_template(surface, template, detail=None, crs=None, name=None)` (returns a `SiteResult`;
  `result.info["assumed"]` is the assumed list, `result.write("site.json")` writes it).

## Rules

- Header in row 1 of every sheet, one item per row from row 2. Settings sheets (Project, Workshop, Roads, Costs,
  Variability, Plan) take one row. Columns starting with `note`, `comment` or `remark` are ignored; any other unknown
  column is an error (catches typos).
- E / N are real eastings / northings in the surface CRS. The site file stores local coordinates (world minus the site
  `origin`); Sequence E / N are converted to `x` / `y` that way.
- Blank optional cells take the schema default (`docs/config_schema.md`) and are listed as assumed, e.g.
  `TruckClass ADT40: mtbf_h / mttr_h not given - no breakdowns`.
- A digger without E / N goes on the lowest ground reachable at the road grade (at least 80 m from other diggers); a
  dump without E / N goes on flat ground at least 200 m from the diggers, away from the other dumps. Both are listed.
- No workshop position = no workshop, refuelling off.
- Times are `HH:MM` text. `start_time` becomes `startClock` in seconds; break and blast times stay `"HH:MM"`.
- Ids of diggers, dumps and the workshop become road-network nodes: they must be unique and must not look like
  automatic node names (`J1`, `J2`, ..., `*_TOE`).

## Sheets and columns

| Sheet | Columns (units in the name) | Goes to |
|---|---|---|
| README | how to use, every column with its default | - |
| Project | name, crs, shift_length_h, start_time, warmup_h, seed, replications, dispatch (fixed/dynamic), time_step_s, speed_factor, park_node | `project`, `durationH`, `startClock`, `warmupH`, `seed`, `replications`, `dispatch`, `dt`, `calib.speedFactor`, `shift.parkNode` |
| Materials | name, density_t_bcm, swell, color, waste (Y/N), minegeo_class | `materials` |
| TruckClasses | class, payload_t, empty_t, power_kw, eff, vmax_empty_kmh, vmax_loaded_kmh, vdown_loaded_kmh, vdown_empty_kmh, accel_ms2, decel_ms2, tank_l, idle_lph, lph_per_kw, spot_load_s, spot_dump_s, dump_s, mtbf_h, mttr_h | `truckClasses` |
| SpeedCurves | truck_class, loaded (Y/N), grade_pct, speed_kmh (optional; both curves, 2+ points each) | `truckClasses.<class>.speedTable` |
| Diggers | id, name, face, material, E, N, bucket_m3, fill, pass_s, fuel_working_lph, fuel_idle_lph, mtbf_h, mttr_h | `loaders` + loading nodes |
| Dumps | id, name, kind (crusher/stockpile/waste), E, N, spots, max_tph (crusher) | `dumps` + dump nodes |
| Workshop | id, name, E, N, refuel_below_pct, refuel_minutes, start_min_pct (optional) | `workshop`, `refuel` |
| Routes | name, digger, dump | `routes` (roads routed for each) |
| Fleet | id (prefix when count > 1), fleet, route, class, count | `fleet` |
| Roster | type (break/blast/shift_change), at (HH:MM), minutes, pit | `shift.breaks`, `shift.blasts`, `shift.changeMinutes` |
| Roads | rolling_resist_pct, max_grade_pct, haul_road_width_m, ramp_width_m, in_pit_radius_m, follow_gap_m, junction_clear_m, single_lane_ramps, trolley_on_ramp, trolley_kw | `roads` + road building (grade, widths; in-pit = within `in_pit_radius_m` of a digger when there is no `--detail`) |
| Costs | diesel_per_l, electricity_per_kwh, truck_per_h, loader_per_h, currency | `costs` |
| Variability | load_cv, spot_cv, dump_cv, speed_cv | `variability` |
| Sequence | seq, digger, block, pit, bench_rl, material, tonnes, dest, ready_at_h, E, N, after (optional); grade columns such as Au_gpt, Cu_pct | `sequence` (with `grades`) |
| Plan | start_date, shifts_per_day, days (used with a Sequence) | `plan` |
