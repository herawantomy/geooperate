# Tutorial 2 - your underground mine in GeoOperate

Time: about 30 minutes. You need: the mine survey's as-built solid, the ground surface, the levels being stoped,
and the fleet.

## 1. The demo

```bash
geooperate demo underground
```

The app opens on **Demo Underground**, the next stage of the open-pit demo: the ground is the open pit as mined out
(with its waste dump), the portal is on the pit floor, and a single-lane 1:7 spiral decline with passing bays goes down
to the ore below the pit (crown pillar of at least 20 m). Five levels, 24 stopes mined bottom-up (423 kt), two LHDs and
five 30 t trucks hauling up the decline and along the pit road to the same crusher. The plan starts on 2 July 2027,
the day after the open-pit plan ends, and runs 11 weeks. In **Display**, move the *Tunnels* and *Ground* sliders to
see the workings through the ground; **Sequence** shows the stope plan.

`geooperate demo --inputs demo` writes a small example made from the template: `demo/underground/` holds the survey
(`as_built_survey.dxf`), the surface, the filled template and the site built from them - the same steps as below.

## 2. Your survey

Export the as-built solid (drives, declines, raises, stopes - one file for the whole mine is fine) as a **DXF of
3D faces** or an **OBJ**. If the survey is in a mine grid, find the conversion to the surface's coordinates: either
you know it (rotation, scale, shift), or fit it from points known in both systems, e.g. drill collars:

```bash
geooperate ug-network as_built.dxf -o network.json --fit-control collars.csv    # columns x, y, z, E, N, RL
```

Open `network.png`: declines orange, drives blue, rebuilt ramps green. Raises and shafts are left out.

## 3. The template

```bash
geooperate template -o my_mine.xlsx
```

Besides the sheets in [Tutorial 1](tutorial_open_pit.md):

| Sheet | What |
|---|---|
| Diggers | One row per LHD loading point: **RL of its level** (and roughly E/N on the level) |
| Dumps | ROM pads (leave E/N blank: a pad outside the portal) |
| Underground | Tunnel width, speed limit, single-lane, mine-grid conversion |
| Portals | E/N near each portal and the dump it serves (or leave empty: found automatically) |

## 4. Build and run

```bash
geooperate new-site --surface ground.tif --template my_mine.xlsx -o my_mine.json --underground as_built.dxf
geooperate app --site my_mine.json
```

`new-site` reports what it found and assumed: portals, rebuilt ramps (check these against the mine plan), pads.
A level without a drive end is reported with the nearest levels that have one.

## 5. Stope schedule

```bash
geooperate import-sequence stope_schedule.xlsx --template my_mine.xlsx --levels --material Ore --dest Ore=ROM
```

Each stope goes to the LHD on its level. More: [underground.md](underground.md).
