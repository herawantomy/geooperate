# Tutorial 1 - your open pit in GeoOperate

Time: about 30 minutes. You need: Python 3.11+, a ground surface of the pit area, and a rough idea of the fleet.

## 1. Install and look at the demo

```bash
pip install geooperate
geooperate demo open-pit
```

The app opens in your browser on **Demo Open Pit** (also in the app's site list, top bar): the open-pit stage of the
synthetic Demo Mine ([examples/demo_mine](../examples/demo_mine/README.md)), three pushbacks to the ultimate pit, a crusher, a waste dump, eight 60 t trucks and two excavators. Press **Fast** to run the
shift, click a truck or a digger to inspect it, open **Report** for the shift summary. Open **Sequence** to see the
mining plan (18 blocks, 1.1 Mt ore and 5.7 Mt waste over about six months), pick a week, or run the whole plan.

To see a complete set of inputs, `geooperate demo --inputs demo` writes a small example made from the template:
`demo/open_pit/` holds the surface, the filled `open_pit_template.xlsx` and the site built from them.

## 2. Your surface

Export the current topography (or survey pickup) as an ESRI ASCII grid (`.asc`) or GeoTIFF, in the mine's projected
coordinates (metres). 1-2 m over the pit and 5-10 m around it is plenty. DXF / OBJ / XYZ surfaces work with
`pip install geooperate[geotoolkit]`.

## 3. The template

```bash
geooperate template -o my_pit.xlsx
```

Open it in Excel. The **README** sheet explains every sheet; the example rows show the format. Fill in at least:

| Sheet | What |
|---|---|
| Project | Name, CRS, shift length and start |
| Materials | Your ore and waste types with density |
| TruckClasses | One row per truck model (payload, power, speeds; or speed curves on SpeedCurves) |
| Diggers | Each excavator / loader: material, E/N of the face (blank = placed automatically) |
| Dumps | Crusher, stockpiles, waste dumps: E/N, tipping spots, crusher t/h |
| Routes | Which digger goes to which dump |
| Fleet | Trucks per route (one row per group with a count) |
| Sources | Mark each input group actual / plan / assumed |

Everything you leave blank gets a default, and is listed as **assumed**.

## 4. Build and check

```bash
geooperate new-site --surface ground.asc --template my_pit.xlsx -o my_pit.json
geooperate check my_pit.json
```

`new-site` routes the haul roads on your surface at the maximum grade (Roads sheet), cuts them in and writes
`site_assumed.md` with every assumed value. `check` lists steep or tight roads.

## 5. Run

```bash
geooperate app --site my_pit.json          # or drag my_pit.json onto the open app
geooperate run my_pit.json --hours 12 --report shift.xlsx
```

## 6. Plan

To run a weekly plan, import the schedule from your planning package
([import_sequence.md](import_sequence.md)) and build again:

```bash
geooperate import-sequence weekly_plan.csv --template my_pit.xlsx --dest Ore=CR01 --dest Waste=WD01
geooperate new-site --surface ground.asc --template my_pit.xlsx -o my_pit.json
```

In the app, **Sequence** shows the plan against the simulation, and the week picker jumps to any week.

Next: [calibrate and validate with your actual data](tutorial_actual_data.md).
