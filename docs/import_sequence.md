# Importing a mining plan

`geooperate import-sequence` turns a schedule exported from a planning package (or any spreadsheet) into the
template's **Sequence** sheet, so the plan is not typed in again.

```bash
geooperate import-sequence weekly_plan.csv --template site.xlsx --dry-run        # check the column match first
geooperate import-sequence weekly_plan.csv --template site.xlsx --dest Ore=CR01 --dest Waste=WD01
geooperate new-site --surface ground.asc --template site.xlsx -o site.json
```

## What the file needs

| Field | Needed | Recognised column names (case, spaces and units ignored) |
|---|---|---|
| block | yes | Block, Block ID, Name, Dig block, Polygon, Stope, Solid, Task, Activity, Cut, Flitch |
| tonnes | yes | Tonnes, Tons, Mass, Dry tonnes, Quantity |
| digger | yes, or `--digger`, or `--levels` | Digger, Loader, Excavator, Shovel, Equipment, Unit, Fleet, Resource, LHD |
| material | yes, or `--material` | Material, Rock type, Ore/Waste, Type, Class |
| destination | yes, or `--dest MATERIAL=DUMP` | Destination, Dest, Dump, Stockpile, Processor |
| start / finish | optional | Start, Start date, Begin, Period start / Finish, End, Due, Planned finish |
| order | optional | Seq, Sequence, Order, Rank, Priority |
| level / RL | optional | Bench RL, Bench, RL, Level, Elevation |
| pit, after, E, N | optional | Pit, Stage, Pushback / Predecessor / Easting, X / Northing, Y |

A column the match misses is named with `--map field=column` (e.g. `--map digger=Fleet`). Columns not used are
listed, so nothing is dropped silently.

- **Dates** become hours from the plan start: `start` -> `ready_at_h` (the block can't start earlier), `finish` ->
  `due_h` (planned finish, compared with the simulated finish in the Sequence Gantt). ISO dates (2027-01-04) are read
  as written, other dates day first (04/01/2027). The plan start is the earliest date unless `--start-date` is given.
- **Order** per digger: the order column if there is one, otherwise the start dates, otherwise the file order.
- **Plan sheet**: start date and length (days, from the last finish) are filled in when blank.

## Block positions from polygons

`--polygons blocks.geojson` (or a DXF of closed polylines, or a shapefile when GDAL is installed) places each block
at its polygon centroid and takes the RL from the polygon height. The polygon's block id comes from an attribute
(`--id-field`, default the first of block / id / name / stope) or, in a DXF, from a text inside the polygon or its
layer. MineGeo dig polygons exported as GeoJSON work the same way.

## Underground stope lists

A list of stopes with their level works with `--levels`: each stope goes to the loading point (Diggers row) whose
`RL` is the nearest level within 10 m.

```bash
geooperate import-sequence stope_schedule.xlsx --template mine.xlsx --levels --material Ore --dest Ore=ROM_A
```
