"""GeoMinePlan project -> GeoOperate site.

Reads a GeoMinePlan project YAML (topography, pit designs, waste dumps / stockpiles, block model, economics) and
builds a GeoOperate site: the pits are cut into the topography, the dumps built on it, loading faces placed on the
ore and on upper waste benches of each pit, haul roads routed and cut in, and the block model attached.

Places GeoMinePlan does not hold (crusher, workshop) come from an optional ``geooperate:`` section in the project
YAML or from arguments; otherwise they are placed automatically beside the pits (reported in ``info["assumed"]``)::

    geooperate:
      crusher: [x, y]          # ROM pad / crusher; a landform of kind "stockpile" named ROM* is used when present
      workshop: [x, y]
      trucks_per_route: {ore: 1, waste: 4}
      truck: {name: 90 t class, payloadT: 91, emptyT: 72, powerKW: 900, tankL: 1300, idleLph: 18}
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import ndimage

from ..site import (
    Ground,
    Place,
    SiteOptions,
    SiteResult,
    blocks_payload,
    build_site,
    default_config,
    reachable,
)
from . import need


def _project_grid_to_ground(gr) -> Ground:
    return Ground(float(gr.x0), float(gr.y0), float(gr.cell), np.asarray(gr.z, float))


def _dump_ramp(z: np.ndarray, g: Ground, mask: np.ndarray, top: float, towards: np.ndarray, ground: np.ndarray,
               grade: float = 0.10) -> list[list[float]]:
    """Straight access ramp at ``grade`` from the toe cell nearest ``towards`` (and well below the top) to the top."""
    ej, ei = np.nonzero(mask & ~ndimage.binary_erosion(mask))
    low = ground[ej, ei] < top - 8
    if low.any():
        ej, ei = ej[low], ei[low]
    ex, ey = g.x0 + ei * g.cell, g.y0 + ej * g.cell
    k = int(np.argmin(np.hypot(ex - towards[0], ey - towards[1])))
    toe = np.array([ex[k], ey[k]])
    cj, ci = ndimage.center_of_mass(mask)
    inward = np.array(g.xy(cj, ci)) - toe
    inward /= np.linalg.norm(inward) or 1
    toe_rl = float(ground[ej[k], ei[k]])
    length = max(10.0, (top - toe_rl) / grade)
    return [[*(toe + inward * s), min(top, toe_rl + grade * s)] for s in np.arange(0, length + 30, 2.0)]


def site_from_geomineplan(project_yaml: str | Path, *, crusher: tuple[float, float] | None = None,
                          workshop: tuple[float, float] | None = None, trucks_per_route: dict[str, int] | None = None,
                          truck: dict[str, Any] | None = None, opts: SiteOptions | None = None,
                          name: str | None = None) -> SiteResult:
    """Build a GeoOperate site from a GeoMinePlan project. See the module docstring for the ``geooperate:`` section."""
    import yaml

    need("geomineplan", "geomineplan")
    from geomineplan.design import build_pit_surface
    from geomineplan.evaluate import revenue_per_tonne
    from geomineplan.grid import Grid as GmpGrid
    from geomineplan.landform import build as build_landform
    from geomineplan.project import load_project

    project_yaml = Path(project_yaml)
    pr = load_project(project_yaml)
    extra = (yaml.safe_load(project_yaml.read_text(encoding="utf-8")) or {}).get("geooperate", {}) or {}
    crusher = crusher or extra.get("crusher")
    workshop = workshop or extra.get("workshop")
    tpr = {"ore": 1, "waste": 3, **(extra.get("trucks_per_route") or {}), **(trucks_per_route or {})}
    truck = truck or extra.get("truck")
    assumed: list[str] = []

    g = _project_grid_to_ground(pr.topo)
    topo = g.z.copy()
    z = topo.copy()
    pit_mask = np.zeros(g.shape, bool)
    pit_masks: list[Any] = []
    for d in pr.pits:
        pit, _ = build_pit_surface(d, pr.topo)
        pz = np.asarray(pit.z, float)
        cut = np.isfinite(pz) & (pz < z - 0.3)
        z = np.where(cut, pz, z)
        pit_masks.append((d.name if hasattr(d, "name") else f"pit {len(pit_masks) + 1}", cut))
        pit_mask |= cut
    if not pit_mask.any():
        raise ValueError("the project's pit designs do not cut the topography")
    pcx, pcy = g.xy(*ndimage.center_of_mass(pit_mask))
    rim = float(np.sqrt(pit_mask.sum() * g.cell ** 2 / np.pi))
    xmax, ymax = g.xy(g.shape[0] - 1, g.shape[1] - 1)

    def inside(x, y, m=40.0):                     # auto-placed sites stay on the project's topography
        return float(np.clip(x, g.x0 + m, xmax - m)), float(np.clip(y, g.y0 + m, ymax - m))

    def flat_spot(x, y):                          # nearest cell outside the pits with a gentle slope
        sy, sx = np.gradient(topo, g.cell)
        ok = (np.hypot(sx, sy) < 0.08) & ~ndimage.binary_dilation(pit_mask, iterations=int(30 / g.cell))
        if not ok.any():
            return inside(x, y)
        jj, ii = np.nonzero(ok)
        k = int(np.argmin(np.hypot(g.x0 + ii * g.cell - x, g.y0 + jj * g.cell - y)))
        return g.xy(jj[k], ii[k])

    # dumps and stockpiles from the project
    places: list[Place] = []
    dumps_cfg: dict[str, dict] = {}
    for k, lf in enumerate(pr.landforms):
        bt = build_landform(lf, GmpGrid(g.x0, g.y0, g.cell, z.copy()))
        zz = np.full(g.shape, np.nan)
        zz[bt.j0:bt.j0 + bt.z.shape[0] * bt.step:bt.step, bt.i0:bt.i0 + bt.z.shape[1] * bt.step:bt.step] = bt.z
        if bt.step > 1:
            f = ndimage.grey_dilation(np.nan_to_num(zz, nan=-1e9), size=(bt.step, bt.step))
            zz = np.where(f > -1e8, f, np.nan)
        m = np.isfinite(zz) & (zz > z + 0.2)
        before = z.copy()
        z = np.where(m, zz, z)
        is_rom = lf.kind == "stockpile" and str(lf.name).upper().startswith("ROM")
        pid = "ROM" if is_rom and "ROM" not in dumps_cfg else f"DUMP{k + 1}"
        top = float(bt.info.get("crest_rl") or np.nanmax(zz))
        ramp = None if is_rom else _dump_ramp(z, g, m, top, np.array([pcx, pcy]), before)
        cx, cy = g.xy(*ndimage.center_of_mass(m)) if m.any() else (lf.footprint[0][0], lf.footprint[0][1])
        tip = ramp[-1] if ramp else [cx, cy]
        places.append(Place(pid, tip[0], tip[1], "crusher" if is_rom else "dump", name=str(lf.name), spots=1 if is_rom else 2,
                            ramp=ramp))
        dumps_cfg[pid] = {"name": str(lf.name), "spots": 1 if is_rom else 2, **({"kind": "crusher"} if is_rom else {})}
    g = Ground(g.x0, g.y0, g.cell, z)
    if "ROM" not in dumps_cfg:
        if crusher is None:
            crusher = flat_spot(*inside(pcx + rim + 200, pcy)); assumed.append("crusher position (no ROM stockpile or crusher in the project)")
        places.append(Place("ROM", crusher[0], crusher[1], "crusher", name="ROM Crusher"))
        dumps_cfg["ROM"] = {"name": "ROM Crusher", "spots": 1, "kind": "crusher"}
    if not any(p.kind == "dump" for p in places):
        dx_, dy_ = flat_spot(*inside(pcx - rim - 250, pcy))
        places.append(Place("DUMP1", dx_, dy_, "dump", name="Waste Dump", spots=2))
        dumps_cfg["DUMP1"] = {"name": "Waste Dump", "spots": 2}; assumed.append("waste dump position (no dump in the project)")
    if workshop is None:
        cr = next(p for p in places if p.id == "ROM")
        workshop = flat_spot(*inside(cr.x, cr.y - 150)); assumed.append("workshop position")
    places.append(Place("WS", workshop[0], workshop[1], "workshop", name="Workshop & Fuel"))

    # loading faces: ore on the ore blocks inside each pit (by the project's economics), waste two benches below the crest
    blocks = pr.blocks
    try:
        ore = revenue_per_tonne(blocks, pr.config) > pr.config.ore_cost()
    except Exception:                                                   # noqa: BLE001
        col = pr.config.commodities[0].column if pr.config.commodities else "au"
        ore = blocks[col] > blocks[col].quantile(0.6)
    bj = np.clip(np.round((blocks.y.values - g.y0) / g.cell).astype(int), 0, g.shape[0] - 1)
    bi = np.clip(np.round((blocks.x.values - g.x0) / g.cell).astype(int), 0, g.shape[1] - 1)
    inpit = pit_mask[bj, bi] & (blocks.z.values < topo[bj, bi]) & (blocks.z.values > z[bj, bi] - 1)
    cr = next(p for p in places if p.id == "ROM")
    reach = reachable(g, g.ij(cr.x, cr.y), (opts or SiteOptions()).gmax)
    loaders, routes, fleet = {}, {}, []
    waste_dumps = [p for p in places if p.kind == "dump"]
    n = 0
    for k, (pname, pm) in enumerate(pit_masks, start=1):
        sel = blocks[np.asarray(ore) & inpit & pm[bj, bi]]
        cand_all = pm & reach
        if not cand_all.any():
            assumed.append(f"{pname}: no road reaches the pit at the grade limit - skipped"); continue
        if len(sel):
            oxy = np.array([sel.x.mean(), sel.y.mean()]); oz = float(sel.z.median())
        else:
            oxy = np.array(g.xy(*ndimage.center_of_mass(pm))); oz = float(np.nanmin(z[pm])) + 5

        def nearest(cand, target, fallback=cand_all):
            if not cand.any():
                cand = fallback
            jj, ii = np.nonzero(cand)
            q = int(np.argmin(np.hypot(g.x0 + ii * g.cell - target[0], g.y0 + jj * g.cell - target[1])))
            return g.xy(jj[q], ii[q])

        ox, oy = nearest(cand_all & (np.abs(z - oz) < 4), oxy)
        crest = float(np.nanpercentile(topo[pm], 50))
        wx, wy = nearest(cand_all & (np.abs(z - (crest - 30)) < 4), oxy)
        dump = min(waste_dumps, key=lambda p: np.hypot(p.x - wx, p.y - wy))
        for role, (x, y), mat, dp in (("ore", (ox, oy), "Ore", "ROM"), ("waste", (wx, wy), "Waste", dump.id)):
            lid = f"{'LD' if role == 'ore' else 'EX'}{k:02d}"
            places.append(Place(lid, x, y, "loader", name=f"{pname} {role}", material=mat))
            loaders[lid] = {"name": lid, "face": f"{pname} {role}", "material": mat, "bucketM3": 3.5 if role == "ore" else 6.0,
                            "fill": 0.9, "passS": 30, "lphWorking": 30, "lphIdle": 8}
            rn = f"{pname} {role} to {dumps_cfg[dp]['name']}"
            routes[rn] = (lid, dp)
            for _ in range(int(tpr[role])):
                n += 1; fleet.append({"id": f"HT{n:02d}", "fleet": pname, "route": rn, "cls": (truck or {}).get("name", "40 t class")})
    cfg = default_config(name or pr.name, loaders, dumps_cfg, fleet, truck=truck)
    gcol = pr.config.commodities[0].column if pr.config.commodities else "au"
    unit = pr.config.commodities[0].unit if pr.config.commodities else "g/t"
    bdf = blocks.copy()
    if "tonnage" not in bdf:
        dens = bdf[pr.config.density_column] if getattr(pr.config, "density_column", None) in bdf else pr.config.ore_density
        bdf["tonnage"] = bdf.get("dx", 1) * bdf.get("dy", 1) * bdf.get("dz", 1) * dens
    cut_g = float(bdf.loc[np.asarray(ore), gcol].min()) if np.asarray(ore).any() else 0.0
    bl = blocks_payload(bdf, (0, 0), 2.5 if g.cell <= 2.5 else g.cell, cut_g, grade=gcol, element=gcol.capitalize(), unit=unit,
                        cats={"pit": pd.Series(np.where(inpit, "inside the pit design", "outside"), index=bdf.index)})
    res = build_site(g, places, routes, cfg, name=name or pr.name, source=f"GeoMinePlan project {project_yaml.name}",
                     pit_mask=pit_mask, blocks=None, opts=opts, workshop="WS")
    # block coordinates relative to the site origin
    o = res.site["origin"]
    bl["x"] = [round(v - o[0], 2) for v in bl["x"]]; bl["y"] = [round(v - o[1], 2) for v in bl["y"]]
    res.site["blocks"] = bl
    res.info["assumed"] = assumed
    res.site["config"]["notes"] = "Built from GeoMinePlan project " + project_yaml.name + (
        "; ASSUMED: " + "; ".join(assumed) if assumed else "")
    return res
