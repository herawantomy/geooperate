"""Demo sites built from scratch (synthetic data only, no real place): an open pit and an underground mine.

``geooperate demo --inputs folder`` writes, for each demo, the inputs a real user would have (surface, survey, filled
Excel template) and the site built from them, so the demo also shows the whole route from data to site.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl

from .newsite import example_ground, site_from_template, write_ascii_grid, write_template
from .underground import example_mine, write_dxf_3dface


def _fill(path: Path, sheet: str, rows: list[dict[str, Any]]) -> None:
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    head = [c.value for c in ws[1]]
    ws.delete_rows(2, ws.max_row)
    for r in rows:
        ws.append([r.get(h) for h in head])
    wb.save(path)


SYNTHETIC = "synthetic demo data, not a real mine"


def open_pit_demo(folder: str | Path) -> dict[str, Path]:
    """Open-pit demo: bowl-shaped pit, ore and waste diggers, crusher, waste dump, 2-week block sequence."""
    d = Path(folder) / "open_pit"; d.mkdir(parents=True, exist_ok=True)
    ground = write_ascii_grid(example_ground(), d / "ground.asc")
    tpl = write_template(d / "open_pit_template.xlsx")
    _fill(tpl, "Sources", [{"item": i, "status": "assumed", "source": SYNTHETIC} for i in
                           ("surface", "positions", "fleet", "times", "roster", "sequence", "costs")])
    res = site_from_template(ground, tpl, name="Template example open pit")
    site = res.write(d / "demo_open_pit.json")
    return {"surface": ground, "template": tpl, "site": site}


def underground_demo(folder: str | Path, log=None) -> dict[str, Path]:
    """Underground demo: portal in a hillside, 1:7 decline, three levels with two LHDs, ROM pad outside the portal."""
    d = Path(folder) / "underground"; d.mkdir(parents=True, exist_ok=True)
    tri, g, info = example_mine()
    survey = write_dxf_3dface(tri, d / "as_built_survey.dxf")
    ground = write_ascii_grid(g, d / "ground.asc")
    tpl = write_template(d / "underground_template.xlsx")
    cls = openpyxl.load_workbook(tpl)["TruckClasses"]["A2"].value
    lv = info["levels"]
    _fill(tpl, "Project", [{"name": "Template example underground", "shift_length_h": 12, "start_time": "06:00", "warmup_h": 0.5,
                            "seed": 7, "replications": 1, "dispatch": "fixed", "time_step_s": 0.5, "speed_factor": 1.0}])
    _fill(tpl, "Materials", [{"name": "Ore", "density_t_bcm": 3.2, "swell": 1.4, "waste": "N"}])
    _fill(tpl, "TruckClasses", [{"class": cls, "payload_t": 30, "empty_t": 27, "power_kw": 300, "eff": 0.8, "vmax_empty_kmh": 25,
                                 "vmax_loaded_kmh": 20, "vdown_loaded_kmh": 12, "vdown_empty_kmh": 15, "accel_ms2": 0.4,
                                 "decel_ms2": 0.8, "tank_l": 450, "idle_lph": 6, "lph_per_kw": 0.22, "spot_load_s": 45,
                                 "spot_dump_s": 30, "dump_s": 40, "availability_pct": 90, "mttr_h": 4}])
    _fill(tpl, "SpeedCurves", [])
    _fill(tpl, "Diggers", [{"id": "LHD1", "name": "LHD1", "face": f"Level {lv[0]}", "material": "Ore", "RL": lv[0], "bucket_m3": 4.6,
                            "fill": 0.85, "pass_s": 75, "fuel_working_lph": 35, "fuel_idle_lph": 8, "availability_pct": 88},
                           {"id": "LHD2", "name": "LHD2", "face": f"Level {lv[2]}", "material": "Ore", "RL": lv[2], "bucket_m3": 4.6,
                            "fill": 0.85, "pass_s": 75, "fuel_working_lph": 35, "fuel_idle_lph": 8, "availability_pct": 88}])
    _fill(tpl, "Dumps", [{"id": "ROM", "name": "ROM pad", "kind": "stockpile", "spots": 2}])
    _fill(tpl, "Workshop", [])
    _fill(tpl, "Routes", [{"name": f"Level {lv[0]}", "digger": "LHD1", "dump": "ROM"}, {"name": f"Level {lv[2]}", "digger": "LHD2", "dump": "ROM"}])
    _fill(tpl, "Fleet", [{"id": "UA", "fleet": "Upper", "route": f"Level {lv[0]}", "class": cls, "count": 2},
                         {"id": "UB", "fleet": "Lower", "route": f"Level {lv[2]}", "class": cls, "count": 2}])
    _fill(tpl, "Roster", [{"type": "shift_change", "minutes": 30}, {"type": "break", "at": "12:00", "minutes": 30},
                          {"type": "blast", "at": "17:30", "minutes": 30}])
    _fill(tpl, "Roads", [{"rolling_resist_pct": 3.5, "follow_gap_m": 30, "junction_clear_m": 15, "single_lane_ramps": "Y"}])
    _fill(tpl, "Underground", [{"voxel_m": 1.0, "tunnel_width_m": 5.5, "speed_limit_kmh": 15, "single_lane": "Y", "rom_distance_m": 60}])
    _fill(tpl, "Portals", [])
    _fill(tpl, "Sources", [{"item": i, "status": "assumed", "source": SYNTHETIC} for i in
                           ("survey", "surface", "fleet", "times", "availability", "roster", "costs")])
    _fill(tpl, "Sequence", [])
    _fill(tpl, "Plan", [])
    res = site_from_template(ground, tpl, underground=survey, name="Template example underground", log=log)
    site = res.write(d / "demo_underground.json")
    return {"surface": ground, "survey": survey, "template": tpl, "site": site}


def build_demos(folder: str | Path, log=None) -> dict[str, dict[str, Path]]:
    return {"open_pit": open_pit_demo(folder), "underground": underground_demo(folder, log=log)}
