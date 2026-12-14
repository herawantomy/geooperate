"""MineGeo <-> GeoOperate.

In:
* :func:`ground_from_survey` - a survey pickup (XYZ / CSV, ESRI ASCII, DXF points, GeoTIFF) read with MineGeo's
  survey reader, as the current ground for a site.
* :func:`faces_from_dig_polygons` - approved dig polygons (MineGeo digmap) as loading faces: one face per polygon at
  its centroid, ore or waste from the polygon's material class.

Out:
* :func:`movements_from_results` - simulated haulage (the viewer's "Download full results" JSON) as rows of MineGeo's
  production ``movements`` table (date, shift, source, destination, material class, loads, tonnes, truck/fleet),
  checked with MineGeo's own table checker in :func:`check_movements`, so a simulated shift can be compared with the
  real one in MineGeo's reconciliation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..site import Ground, Place
from . import need

MOVEMENT_COLUMNS = ["date", "shift", "source_type", "source_id", "destination_type", "destination_id", "material_class",
                    "loads", "tonnes_basis", "tonnes_wet", "moisture_pct", "tonnes_dry", "truck_id", "comment"]


def ground_from_survey(path: str | Path, cell: float | None = None) -> Ground:
    """A survey surface as a :class:`~geooperate.site.Ground` (MineGeo grids XYZ / ASC / DXF / TIF)."""
    need("minegeo", "minegeo")
    from minegeo.survey.surfaces import read_surface

    pts = read_surface(path, cell)
    xs, ys = np.sort(pts.x.unique()), np.sort(pts.y.unique())
    c = float(np.median(np.diff(xs))) if len(xs) > 1 else float(cell or 1.0)
    z = np.full((len(ys), len(xs)), np.nan)
    z[np.searchsorted(ys, pts.y.values), np.searchsorted(xs, pts.x.values)] = pts.z.values
    return Ground(float(xs[0]), float(ys[0]), c, z)


def faces_from_dig_polygons(polygons: pd.DataFrame, ground: Ground, *, ore_classes: tuple[str, ...] = ("SHG", "HG", "MG", "LG"),
                            id_col: str = "polygon_id", wkt_col: str = "wkt", class_col: str = "material_class") -> list[Place]:
    """Loading faces from dig polygons: centroid of each polygon, material Ore for ore classes, else Waste."""
    need("minegeo", "minegeo")
    from minegeo.digmap.polygons import parse_wkt

    faces: list[Any] = []
    for _, r in polygons.iterrows():
        rings = parse_wkt(r[wkt_col])
        pts = np.vstack(rings)
        x, y = float(pts[:, 0].mean()), float(pts[:, 1].mean())
        cls = str(r.get(class_col, "Waste"))
        faces.append(Place(str(r.get(id_col, f"P{len(faces) + 1}")), x, y, "loader", name=str(r.get(id_col, "")),
                           material="Ore" if cls in ore_classes else "Waste"))
    return faces


def is_waste(cfg: dict[str, Any], material: str | None) -> bool:
    """Same rule as the engine: ``materials.<m>.waste`` when given, otherwise a name that reads like waste."""
    flag = cfg.get("materials", {}).get(material or "", {}).get("waste")
    if flag is not None:
        return bool(flag)
    import re
    return bool(re.search(r"waste|^ob$|overburden", material or "", re.I))


def _destination_type(dump: dict[str, Any], material: str, cfg: dict[str, Any] | None = None) -> str:
    kind = dump.get("kind", "")
    if kind == "crusher":
        return "Crusher"
    if kind == "stockpile":
        return "Stockpile"
    return "Waste dump" if is_waste(cfg or {}, material) else "ROM pad"


def movements_from_results(results: dict[str, Any], date: str, *, ore_class: str = "HG",
                           waste_class: str = "Waste") -> pd.DataFrame:
    """Simulated cycles -> MineGeo ``movements`` rows, one per shift x source x destination x material x fleet.

    Args:
        results: the viewer's full results JSON (``config`` and ``cycles``; cycle ``t`` in seconds from the start).
        date: date of the first shift (YYYY-MM-DD); a multi-day run (mining plan) moves on one day per 24 h.
        ore_class / waste_class: MineGeo material classes for simulated ore (unless the material sets
            ``minegeoClass``) and waste.
    """
    cfg, cycles = results["config"], results.get("cycles", [])
    if not cycles:
        raise ValueError("the results hold no completed cycles (download 'full results' after the shift has run)")
    start = cfg.get("startClock", 6 * 3600)
    day0 = pd.Timestamp(date)
    fleet_of = {f["id"]: f.get("fleet", "") for f in cfg.get("fleet", [])}
    routes = {**cfg.get("routes", {}), **results.get("routes", {})}
    rows = []
    for c in cycles:
        route = routes.get(c["route"], {})
        lid, did = c.get("loader") or route["loader"], c.get("dest") or route["dump"]
        loader, dump = cfg["loaders"][lid], cfg["dumps"][did]
        clock = start + c["t"]
        hour = (clock / 3600) % 24
        day = day0 + pd.Timedelta(days=int(clock // 86400) - (1 if hour < 6 else 0))   # night shift belongs to its start day
        mat = c["material"]
        mclass = waste_class if is_waste(cfg, mat) else cfg.get("materials", {}).get(mat, {}).get("minegeoClass", ore_class)
        rows.append({"date": day.strftime("%Y-%m-%d"), "shift": "Day" if 6 <= hour < 18 else "Night", "source_id": loader.get("face") or lid,
                     "destination_type": _destination_type(dump, mat, cfg), "destination_id": dump.get("name", did),
                     "material_class": mclass, "truck_id": fleet_of.get(c["truck"], c["truck"]), "tonnes_dry": c["tons"]})
    df = pd.DataFrame(rows)
    out = (df.groupby(["date", "shift", "source_id", "destination_type", "destination_id", "material_class", "truck_id"])
           .agg(loads=("tonnes_dry", "size"), tonnes_dry=("tonnes_dry", "sum")).reset_index())
    out["source_type"] = "Bench"
    out["tonnes_basis"] = "Truck factor"
    out["tonnes_wet"] = np.nan
    out["moisture_pct"] = np.nan
    out["tonnes_dry"] = out.tonnes_dry.round(1)
    out["comment"] = "GeoOperate simulation"
    return out[MOVEMENT_COLUMNS]


def check_movements(df: pd.DataFrame):
    """Run MineGeo's production-table checker on the rows (returns MineGeo's ``TableCheck``)."""
    need("minegeo", "minegeo")
    from minegeo.production.tables import check_table

    return check_table(df.astype(object), "movements", first_row=2)
