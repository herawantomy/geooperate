# Underground mines

GeoOperate builds an underground site from the mine survey's **as-built solid** (the shell of the drives, declines,
raises and stopes) - no road drawing needed.

## What you need

| Data | Format | Notes |
|---|---|---|
| As-built solid | DXF of 3D faces (3DFACE) or OBJ; other formats with the GeoToolkit extra | The whole mine in one file is fine |
| Ground surface | ASC or GeoTIFF (DXF/OBJ/XYZ with GeoToolkit) | Finds the portals; drawn see-through over the workings |
| Mine grid conversion | Rotation, scale, shift E/N, RL shift - or control points | Only if the survey is in a mine grid |
| Loading levels | RL of each active stoping level (and roughly where on it) | One row per LHD on the Diggers sheet |
| Fleet | Trucks and LHDs | Template sheets TruckClasses, Diggers, Fleet |

## Steps

```bash
geooperate template -o mine.xlsx                          # fill Diggers (with RL), Dumps, Routes, Fleet,
                                                          # Underground, Portals (optional)
geooperate ug-network as_built.dxf -o network.json        # optional: look at network.png first
geooperate new-site --surface ground.tif --template mine.xlsx -o mine.json --underground as_built.dxf
geooperate app --site mine.json
```

`--underground` takes the survey solid (the network is built on the way, about a minute for a large mine) or the
`network.json` from `ug-network` (fast, after you have checked its picture).

### Mine grid

Put the conversion on the **Underground** sheet (`grid_rot_deg`, `grid_scale`, `grid_tx`, `grid_ty`, `grid_dz`), or
fit it from control points - the same points in both systems, e.g. drill collars:

```bash
geooperate ug-network as_built.dxf -o network.json --fit-control collars.csv   # columns x, y, z, E, N, RL
```

The fit prints the rotation, scale, shifts and the misfit; copy them into the Underground sheet.

## How the roads are found

1. The shell is marked on a voxel grid (`voxel_m`, default 2 m) and grown by half the tunnel width, so every tunnel
   becomes a solid tube.
2. The solid is thinned to its 3D centre lines; only tunnel axes are kept.
3. Pieces steeper than `max_grade_pct` (default 45 %) are raises or shafts and are left out; short dead-end spurs too.
4. Pieces closer than 12 m are joined where the join is drivable (20 % or flatter).
5. A piece cut off only by a short height gap (a ramp lost next to a stope) is rejoined with a reconstructed 1:7
   spiral ramp. This is always listed in the **assumed** values with its position - check it against the mine plan.

Declines (grade over 6 %) and drives are kept apart: declines are drawn orange, drives grey.

## Portals, ROM pads and loading points

- **Portals**: give E/N near each portal on the Portals sheet, or leave the sheet empty and GeoOperate uses the tunnel
  ends nearest the ground (one per dump). `rom_dump` says which dump each portal serves.
- **ROM pads / dumps**: give the dump's E/N, or leave it blank for a pad `rom_distance_m` (70 m) outside its portal.
- **Loading points**: each Diggers row needs `RL`; the drive end on that level nearest its E/N (or nearest the level's
  centre) becomes the loading point. A level with no drive end is reported with the nearest levels that have one.

## How it is simulated

Every tunnel is single-lane (`single_lane`): a truck waits at the last junction while a truck comes the other way,
loaded trucks go first, and an empty truck that has waited `laneMaxWaitS` (3 min) gets its turn. The speed limit is
`speed_limit_kmh` (15 km/h). Everything else - breaks, blasting clearance, breakdowns, sequence - works as for open
pits.

## Limits

- The as-built shows every working, old ones too; the loading points come from the levels you give.
- Trucks only: shafts, hoisting, conveyors and ore passes are not modelled.
- Ventilation limits (number of diesel units per level) are not modelled.
