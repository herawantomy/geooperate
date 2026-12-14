"""Surface + Excel sheet -> GeoOperate site (``geooperate template`` and ``geooperate new-site``).

A mine engineer with only a ground surface and an Excel sheet can build a site:

* :func:`write_template` writes the Excel template, pre-filled with a worked example (a generic fleet of 40 t
  articulated trucks, two diggers, a crusher and a waste dump) and a README sheet that explains every sheet and column.
* :func:`site_from_template` reads the filled template and a surface (ESRI ASCII grid always; XYZ, DXF, OBJ, TSurf and
  GeoTIFF through GeoToolkit / MineGeo / rasterio when installed), places what has no position, routes and cuts the
  haul roads with :func:`geooperate.site.build_site` and returns the site. Every value it had to assume is listed in
  ``result.info["assumed"]``; problems in the sheet raise :class:`TemplateError` naming the sheet, row and column.

The configuration written follows ``docs/config_schema.md``. Coordinates in the sheet are real eastings / northings in
the surface CRS; sequence block positions are converted to the site's local x / y (world minus the site origin).
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .site import Ground, Place, SiteOptions, SiteResult, build_site, reachable, resample

REQ = "<required>"           # Col.default for a column that must be filled
MAX_WORK_CELLS = 1_500_000   # routing grid cap; larger surfaces are coarsened (listed as assumed)
MAX_OUT_CELLS = 2_000_000    # coarse terrain grid in the site file
PALETTE = ["#c2410c", "#78716c", "#ca8a04", "#2563eb", "#16a34a", "#9333ea", "#db2777", "#0891b2"]


class TemplateError(ValueError):
    """Problems found in the template; ``errors`` holds one message per problem (sheet, row, column, what)."""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("template problems:\n  " + "\n  ".join(self.errors))


@dataclass(frozen=True)
class Col:
    name: str
    kind: str = "num"            # text, num, int, yn, time, date, choice
    default: Any = None          # REQ, a value, or None (optional, nothing written when blank)
    help: str = ""
    choices: tuple[str, ...] = ()
    absent: str = ""             # what a blank optional cell means, for the assumed list
    positive: bool = False       # number must be > 0


@dataclass(frozen=True)
class Sheet:
    name: str
    cols: tuple[Col, ...]
    help: str
    single: bool = False         # one data row (settings) rather than one row per item


YN = ("Y", "N")
# grade columns allowed on the Sequence sheet: element + unit, e.g. Au_gpt, Ag_gpt, Cu_pct, Zn_pct, Au_ppm
GRADE_RE = re.compile(r"(?i)^[A-Z][a-z]?_(gpt|ppm|ppb|pct)$")
SOURCE_ITEMS = ("surface", "survey", "roads", "positions", "fleet", "truck_speeds", "times", "availability", "diggers",
                "dumps", "materials", "roster", "sequence", "costs")
SHEETS: tuple[Sheet, ...] = (
    Sheet("Project", (
        Col("name", "text", "New site", "Site name shown in the app"),
        Col("crs", "text", "", "Coordinate system of the surface and of all E/N in this workbook, e.g. EPSG:32638 "
                                 "(--crs on the command line wins)"),
        Col("shift_length_h", "num", 12, "Shift length, hours", positive=True),
        Col("start_time", "time", "06:00", "Shift start, HH:MM"),
        Col("warmup_h", "num", 0.5, "Time before results count (trucks spread out), hours"),
        Col("seed", "int", 7, "Random seed (same seed = same result)"),
        Col("replications", "int", 1, "Number of runs for P10/P50/P90", positive=True),
        Col("dispatch", "choice", "fixed", "fixed = each truck stays on its route; dynamic = after each dump a truck "
                                            "goes to the digger expected to wait longest", ("fixed", "dynamic")),
        Col("time_step_s", "num", 0.5, "Simulation time step, seconds", positive=True),
        Col("speed_factor", "num", 1.0, "Calibration: multiplies all truck speeds", positive=True),
        Col("park_node", "text", None, "Node where trucks park during breaks (a digger, dump or workshop id)",
            absent="trucks park where they are during breaks"),
    ), "Shift and run settings (one row).", single=True),
    Sheet("Materials", (
        Col("name", "text", REQ, "Material name, used in Diggers and Sequence"),
        Col("density_t_bcm", "num", 2.6, "In-situ density, t/bcm", positive=True),
        Col("swell", "num", 1.3, "Swell factor, loose/bank", positive=True),
        Col("color", "text", None, "Colour in the app, e.g. #c2410c", absent="colour from the default palette"),
        Col("waste", "yn", None, "Y = waste, N = ore", YN, absent="waste if the name contains 'waste' or 'overburden'"),
        Col("minegeo_class", "text", None, "SHG/HG/MG/LG/Mineralised waste/Waste for MineGeo export"),
    ), "One row per material."),
    Sheet("TruckClasses", (
        Col("class", "text", REQ, "Truck class name, used in Fleet and SpeedCurves"),
        Col("payload_t", "num", 39, "Rated payload, t", positive=True),
        Col("empty_t", "num", 31, "Empty mass, t", positive=True),
        Col("power_kw", "num", 350, "Flywheel power, kW", positive=True),
        Col("eff", "num", 0.8, "Drive efficiency (0-1)", positive=True),
        Col("vmax_empty_kmh", "num", 55, "Top speed empty on the flat, km/h", positive=True),
        Col("vmax_loaded_kmh", "num", 50, "Top speed loaded on the flat, km/h", positive=True),
        Col("vdown_loaded_kmh", "num", 25, "Retarder-limited speed downhill loaded, km/h", positive=True),
        Col("vdown_empty_kmh", "num", 35, "Retarder-limited speed downhill empty, km/h", positive=True),
        Col("accel_ms2", "num", 0.5, "Acceleration, m/s2", positive=True),
        Col("decel_ms2", "num", 1.2, "Braking, m/s2", positive=True),
        Col("tank_l", "num", 480, "Fuel tank, litres", positive=True),
        Col("idle_lph", "num", 8, "Idle fuel burn, L/h"),
        Col("lph_per_kw", "num", 0.22, "Fuel burn per kW of drive power, L/h/kW"),
        Col("spot_load_s", "num", 30, "Spotting time at the digger, s"),
        Col("spot_dump_s", "num", 25, "Spotting time at the dump, s"),
        Col("dump_s", "num", 30, "Tipping time, s"),
        Col("mtbf_h", "num", None, "Mean time between failures, h", absent="no breakdowns", positive=True),
        Col("mttr_h", "num", None, "Mean time to repair, h", absent="no breakdowns", positive=True),
        Col("availability_pct", "num", None, "Mechanical availability, % (instead of mtbf_h; with mttr_h, or 4 h repairs)",
            positive=True),
    ), "One row per truck class. Blank cells take the default shown in the README (a generic 40 t class)."),
    Sheet("SpeedCurves", (
        Col("truck_class", "text", REQ, "Truck class (TruckClasses sheet)"),
        Col("loaded", "yn", REQ, "Y = loaded curve, N = empty curve", YN),
        Col("grade_pct", "num", REQ, "Effective grade including rolling resistance, %"),
        Col("speed_kmh", "num", REQ, "Speed at that grade, km/h", positive=True),
    ), "Optional manufacturer speed-on-grade curves (rimpull charts). A class with curves needs both a loaded and an "
       "empty curve of at least 2 points; it then replaces the rimpull model for that class."),
    Sheet("Diggers", (
        Col("id", "text", REQ, "Digger id (becomes the loading node on the road network)"),
        Col("name", "text", None, "Label", absent="name = id"),
        Col("face", "text", None, "Face / bench label", absent="face = name"),
        Col("material", "text", REQ, "Material dug (Materials sheet)"),
        Col("E", "num", None, "Easting of the loading face", absent="placed automatically"),
        Col("N", "num", None, "Northing of the loading face", absent="placed automatically"),
        Col("RL", "num", None, "Underground only: level RL of the loading point (the drive end on that level nearest E/N, "
                               "or nearest the level centre without E/N)"),
        Col("bucket_m3", "num", 3.5, "Bucket size, m3", positive=True),
        Col("fill", "num", 0.9, "Bucket fill factor", positive=True),
        Col("pass_s", "num", 30, "Seconds per pass", positive=True),
        Col("fuel_working_lph", "num", 30, "Fuel burn working, L/h"),
        Col("fuel_idle_lph", "num", 8, "Fuel burn idle, L/h"),
        Col("mtbf_h", "num", None, "Mean time between failures, h", absent="no breakdowns", positive=True),
        Col("mttr_h", "num", None, "Mean time to repair, h", absent="no breakdowns", positive=True),
        Col("availability_pct", "num", None, "Mechanical availability, % (instead of mtbf_h; with mttr_h, or 4 h repairs)",
            positive=True),
    ), "One row per digger (excavator / loader)."),
    Sheet("Dumps", (
        Col("id", "text", REQ, "Dump id (becomes the dump node on the road network)"),
        Col("name", "text", None, "Label", absent="name = id"),
        Col("kind", "choice", "waste", "crusher, stockpile or waste", ("crusher", "stockpile", "waste")),
        Col("E", "num", None, "Easting of the tip point", absent="placed automatically"),
        Col("N", "num", None, "Northing of the tip point", absent="placed automatically"),
        Col("spots", "int", None, "Trucks tipping at once", absent="1 for a crusher, 2 otherwise", positive=True),
        Col("max_tph", "num", None, "Crusher throughput, t/h (trucks wait when the bin is full)", positive=True),
    ), "One row per dump, stockpile or crusher."),
    Sheet("Workshop", (
        Col("id", "text", "WS", "Workshop node id"),
        Col("name", "text", "Workshop & Fuel", "Label"),
        Col("E", "num", None, "Easting"),
        Col("N", "num", None, "Northing"),
        Col("refuel_below_pct", "num", 25, "Trucks go to refuel when the tank is below this, %"),
        Col("refuel_minutes", "num", 12, "Refuelling time, minutes"),
        Col("start_min_pct", "num", 20, "Lowest tank level at the start of the shift, %"),
    ), "Optional workshop / fuel bay (one row). Leave E and N blank for no workshop (no refuelling).", single=True),
    Sheet("Routes", (
        Col("name", "text", REQ, "Route name, used in Fleet"),
        Col("digger", "text", REQ, "Digger id (Diggers sheet)"),
        Col("dump", "text", REQ, "Dump id (Dumps sheet)"),
    ), "One row per haul route (digger -> dump). Roads are routed on the surface automatically."),
    Sheet("Fleet", (
        Col("id", "text", None, "Truck id; with count > 1 it is a prefix (HT -> HT01, HT02...)",
            absent="numbered HT01, HT02..."),
        Col("fleet", "text", None, "Fleet / contractor label", absent="fleet = route name"),
        Col("route", "text", REQ, "Route name (Routes sheet)"),
        Col("class", "text", None, "Truck class (TruckClasses sheet)", absent="the only truck class"),
        Col("count", "int", 1, "Number of trucks on this row", positive=True),
    ), "One row per truck, or one row per group of trucks with a count."),
    Sheet("Roster", (
        Col("type", "choice", REQ, "break, blast or shift_change", ("break", "blast", "shift_change")),
        Col("at", "time", None, "Start, HH:MM (break and blast)"),
        Col("minutes", "num", REQ, "Duration, minutes", positive=True),
        Col("pit", "text", None, "Pit closed for the blast (blast only)"),
    ), "Optional crib breaks, blasts and the shift-change time lost at the start of the shift."),
    Sheet("Roads", (
        Col("rolling_resist_pct", "num", 3.0, "Rolling resistance, %"),
        Col("max_grade_pct", "num", 10.0, "Steepest road the router may build, %", positive=True),
        Col("haul_road_width_m", "num", 25.0, "Haul road width (outside the pit), m", positive=True),
        Col("ramp_width_m", "num", 10.0, "In-pit ramp width, m", positive=True),
        Col("in_pit_radius_m", "num", 150.0, "Without --detail: ground within this distance of a digger counts as "
                                              "in-pit (narrow ramps, 20 km/h limit), m", positive=True),
        Col("follow_gap_m", "num", 30, "Minimum gap between trucks, m"),
        Col("junction_clear_m", "num", 20, "Clearance kept at junctions, m"),
        Col("single_lane_ramps", "yn", False, "Y = one truck at a time on single-lane ramps", YN),
        Col("trolley_on_ramp", "yn", False, "Y = trolley assist on ramps", YN),
        Col("trolley_kw", "num", 600, "Trolley power, kW"),
    ), "Road settings (one row).", single=True),
    Sheet("Costs", (
        Col("diesel_per_l", "num", 1.0, "Diesel price per litre"),
        Col("electricity_per_kwh", "num", 0.1, "Electricity price per kWh"),
        Col("truck_per_h", "num", 60, "Truck cost per hour (excluding fuel)"),
        Col("loader_per_h", "num", 75, "Digger cost per hour (excluding fuel)"),
        Col("currency", "text", "USD", "Currency label"),
    ), "Unit costs (one row).", single=True),
    Sheet("Variability", (
        Col("load_cv", "num", 0.1, "Coefficient of variation of loading time (0 = fixed)"),
        Col("spot_cv", "num", 0.15, "CV of spotting time"),
        Col("dump_cv", "num", 0.15, "CV of tipping time"),
        Col("speed_cv", "num", 0.05, "CV of speed, per trip"),
    ), "Random variation of times, log-normal (one row; all 0 = deterministic).", single=True),
    Sheet("Underground", (
        Col("voxel_m", "num", 2.0, "Grid cell used to find the tunnel centre lines in the survey solid, m", positive=True),
        Col("tunnel_width_m", "num", 5.5, "Typical decline / drive width, m", positive=True),
        Col("max_grade_pct", "num", 45.0, "Steeper pieces are raises or shafts and are left out, %", positive=True),
        Col("speed_limit_kmh", "num", 15.0, "Speed limit underground, km/h", positive=True),
        Col("single_lane", "yn", True, "Y = tunnels are single-lane, trucks pass at junctions", YN),
        Col("rom_distance_m", "num", 70.0, "ROM pad distance outside its portal when the dump has no E/N, m", positive=True),
        Col("grid_rot_deg", "num", 0.0, "Mine grid -> project coordinates: rotation, degrees anticlockwise"),
        Col("grid_scale", "num", 1.0, "Mine grid -> project coordinates: scale", positive=True),
        Col("grid_tx", "num", 0.0, "Mine grid -> project coordinates: shift east, m"),
        Col("grid_ty", "num", 0.0, "Mine grid -> project coordinates: shift north, m"),
        Col("grid_dz", "num", 0.0, "Mine grid -> project coordinates: RL shift, m"),
    ), "Underground only (geooperate new-site --underground): how the survey solid becomes roads (one row). Leave the "
       "grid_ columns at 0 / 1 when the survey is already in the surface's coordinates.", single=True),
    Sheet("Portals", (
        Col("id", "text", REQ, "Portal name"),
        Col("E", "num", None, "Easting near the portal", absent="found where a decline reaches the ground"),
        Col("N", "num", None, "Northing near the portal"),
        Col("rom_dump", "text", None, "Dump id (Dumps sheet) reached through this portal",
            absent="each dump goes to a portal in turn"),
    ), "Underground only: one row per portal (adit / decline mouth). Leave the sheet empty to find the portals "
       "automatically (one per dump)."),
    Sheet("Sources", (
        Col("item", "choice", REQ, "What the row is about", SOURCE_ITEMS),
        Col("status", "choice", REQ, "actual = measured / surveyed / recorded; plan = from a plan or design; "
                                     "assumed = typical or guessed", ("actual", "plan", "assumed")),
        Col("source", "text", None, "Where it comes from, e.g. 'Dispatch Nov 2026', 'Survey 12/10/2026', 'LOM 2027'"),
    ), "Optional: say for each group of inputs whether it is actual, plan or assumed. The app shows it, so everyone "
       "sees what a result rests on. Blank cells filled by defaults are always listed as assumed."),
    Sheet("Sequence", (
        Col("seq", "int", REQ, "Order within the digger"),
        Col("digger", "text", REQ, "Digger id"),
        Col("block", "text", REQ, "Block / dig-polygon id (unique)"),
        Col("pit", "text", None, "Pit label"),
        Col("bench_rl", "num", None, "Bench RL, m (also sets the face height)"),
        Col("material", "text", REQ, "Material (Materials sheet)"),
        Col("tonnes", "num", REQ, "Planned tonnes in the block", positive=True),
        Col("dest", "text", REQ, "Dump id the block goes to"),
        Col("ready_at_h", "num", None, "Earliest start, hours from the start of the plan (blasting)"),
        Col("due_h", "num", None, "Planned finish, hours from the start of the plan (for plan vs simulated)"),
        Col("E", "num", None, "Block centre easting (the face moves here and a spur road is added)"),
        Col("N", "num", None, "Block centre northing"),
        Col("after", "text", None, "Block id that must be finished first"),
    ), "Optional mining sequence: diggers work through their blocks in order. Delete the rows to dig one face forever."),
    Sheet("Plan", (
        Col("start_date", "date", None, "First day of the plan, YYYY-MM-DD", absent="today"),
        Col("shifts_per_day", "int", 2, "Shifts per day", positive=True),
        Col("days", "int", 7, "Days in the plan", positive=True),
    ), "Calendar of a sequence run (one row; used only with a Sequence).", single=True),
)
SPEC = {s.name: s for s in SHEETS}

# ------------------------------------------------------------------------------------------ worked example
EX_X0, EX_Y0, EX_SIZE = 10000.0, 20000.0, 1600.0          # local grid, not a real place
EX_C = (EX_X0 + EX_SIZE / 2, EX_Y0 + EX_SIZE / 2)


def _ex(dx: float, dy: float) -> tuple[float, float]:
    return EX_C[0] + dx, EX_C[1] + dy


def example_rows() -> dict[str, list[dict[str, Any]]]:
    """The worked example (fits :func:`example_ground`)."""
    e1, e2 = _ex(30, -20), _ex(-260, 150)
    cr, wd, ws = _ex(700, 0), _ex(-700, 150), _ex(650, -300)
    return {
        "Project": [{"name": "Example Pit", "crs": None, "shift_length_h": 12, "start_time": "06:00", "warmup_h": 0.5,
                     "seed": 7, "replications": 1, "dispatch": "fixed", "time_step_s": 0.5, "speed_factor": 1.0}],
        "Materials": [{"name": "Ore", "density_t_bcm": 2.7, "swell": 1.3, "color": "#c2410c", "waste": "N"},
                      {"name": "Waste", "density_t_bcm": 2.5, "swell": 1.3, "color": "#78716c", "waste": "Y"}],
        "TruckClasses": [{"class": "ADT40", "payload_t": 39, "empty_t": 31, "power_kw": 350, "eff": 0.8,
                          "vmax_empty_kmh": 55, "vmax_loaded_kmh": 50, "vdown_loaded_kmh": 25, "vdown_empty_kmh": 35,
                          "accel_ms2": 0.5, "decel_ms2": 1.2, "tank_l": 400, "idle_lph": 8, "lph_per_kw": 0.22,
                          "spot_load_s": 30, "spot_dump_s": 25, "dump_s": 30, "mtbf_h": 120, "mttr_h": 3}],
        "SpeedCurves": [],
        "Diggers": [{"id": "EX01", "name": "Ore digger", "face": "Pit floor", "material": "Ore", "E": e1[0], "N": e1[1],
                     "bucket_m3": 3.5, "fill": 0.9, "pass_s": 28, "fuel_working_lph": 30, "fuel_idle_lph": 8,
                     "mtbf_h": 200, "mttr_h": 4},
                    {"id": "EX02", "name": "Waste digger", "face": "Upper bench", "material": "Waste", "E": e2[0],
                     "N": e2[1], "bucket_m3": 6.0, "fill": 0.9, "pass_s": 30, "fuel_working_lph": 45,
                     "fuel_idle_lph": 10, "mtbf_h": 200, "mttr_h": 4}],
        "Dumps": [{"id": "CR01", "name": "Crusher", "kind": "crusher", "E": cr[0], "N": cr[1], "spots": 1, "max_tph": 600},
                  {"id": "WD01", "name": "Waste Dump", "kind": "waste", "E": wd[0], "N": wd[1], "spots": 2}],
        "Workshop": [{"id": "WS", "name": "Workshop & Fuel", "E": ws[0], "N": ws[1], "refuel_below_pct": 25,
                      "refuel_minutes": 12, "start_min_pct": 20}],
        "Routes": [{"name": "Ore to crusher", "digger": "EX01", "dump": "CR01"},
                   {"name": "Waste to dump", "digger": "EX02", "dump": "WD01"}],
        "Fleet": [{"id": "HT01", "fleet": "Ore fleet", "route": "Ore to crusher", "class": "ADT40", "count": 1},
                  {"id": "HT02", "fleet": "Ore fleet", "route": "Ore to crusher", "class": "ADT40", "count": 1},
                  {"id": None, "fleet": "Waste fleet", "route": "Waste to dump", "class": "ADT40", "count": 4}],
        "Roster": [{"type": "shift_change", "minutes": 20},
                   {"type": "break", "at": "12:00", "minutes": 30},
                   {"type": "blast", "at": "13:00", "minutes": 15, "pit": "Example Pit"}],
        "Roads": [{"rolling_resist_pct": 3.0, "max_grade_pct": 10, "haul_road_width_m": 25, "ramp_width_m": 12,
                   "in_pit_radius_m": 150, "follow_gap_m": 30, "junction_clear_m": 20, "single_lane_ramps": "N",
                   "trolley_on_ramp": "N", "trolley_kw": 600}],
        "Costs": [{"diesel_per_l": 1.0, "electricity_per_kwh": 0.1, "truck_per_h": 60, "loader_per_h": 75,
                   "currency": "USD"}],
        "Variability": [{"load_cv": 0.1, "spot_cv": 0.15, "dump_cv": 0.15, "speed_cv": 0.05}],
        "Sequence": [
            {"seq": 1, "digger": "EX01", "block": "B01", "pit": "Example Pit", "bench_rl": 160, "material": "Ore",
             "tonnes": 20000, "dest": "CR01", "E": e1[0], "N": e1[1]},
            {"seq": 2, "digger": "EX01", "block": "B02", "pit": "Example Pit", "bench_rl": 160, "material": "Ore",
             "tonnes": 25000, "dest": "CR01", "ready_at_h": 24, "E": e1[0] + 40, "N": e1[1] + 50},
            {"seq": 1, "digger": "EX02", "block": "W01", "pit": "Example Pit", "bench_rl": 178, "material": "Waste",
             "tonnes": 60000, "dest": "WD01", "E": e2[0], "N": e2[1]},
            {"seq": 2, "digger": "EX02", "block": "W02", "pit": "Example Pit", "bench_rl": 178, "material": "Waste",
             "tonnes": 60000, "dest": "WD01", "E": e2[0] + 50, "N": e2[1] - 40, "after": "W01"}],
        "Plan": [{"start_date": "2027-01-04", "shifts_per_day": 2, "days": 14}],
    }


def example_ground(cell: float = 5.0, x0: float = EX_X0, y0: float = EX_Y0, size: float = EX_SIZE) -> Ground:
    """Synthetic bowl pit (floor RL 160, 9 % walls) in a gently sloping plain, matching the worked example."""
    n = int(size / cell) + 1
    x, y = np.meshgrid(x0 + np.arange(n) * cell, y0 + np.arange(n) * cell)
    cx, cy = x0 + size / 2, y0 + size / 2
    r = np.hypot(x - cx, y - cy)
    z = np.minimum(200 + 0.005 * (x - x0), 160 + np.clip(r - 100, 0, None) * 0.09)
    return Ground(x0, y0, cell, z)


# ------------------------------------------------------------------------------------------ surfaces
def write_ascii_grid(g: Ground, path: str | Path, nodata: float = -9999.0) -> Path:
    """Write a :class:`Ground` as an ESRI ASCII grid (centre registration)."""
    path = Path(path)
    z = np.where(np.isfinite(g.z), g.z, nodata)[::-1]
    head = (f"ncols {g.shape[1]}\nnrows {g.shape[0]}\nxllcenter {g.x0}\nyllcenter {g.y0}\ncellsize {g.cell}\n"
            f"NODATA_value {nodata}\n")
    body = "\n".join(" ".join(f"{v:.3f}" for v in row) for row in z)
    path.write_text(head + body + "\n", encoding="ascii")
    return path


def read_ascii_grid(path: str | Path) -> Ground:
    """Plain ESRI ASCII grid reader (no extra packages); row 0 of the result is the south row."""
    path = Path(path)
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    head: dict[str, float] = {}
    k = 0
    while k < len(lines) and lines[k].strip() and re.match(r"^[A-Za-z_]+\s", lines[k].strip()):
        key, val = lines[k].split()[:2]
        head[key.lower()] = float(val)
        k += 1
    for key in ("ncols", "nrows", "cellsize"):
        if key not in head:
            raise ValueError(f"{path.name}: ESRI ASCII grid header has no {key}")
    nx, ny, cell = int(head["ncols"]), int(head["nrows"]), head["cellsize"]
    vals = np.array(" ".join(lines[k:]).split(), float)
    if vals.size != nx * ny:
        raise ValueError(f"{path.name}: {vals.size} values, header says {nx} x {ny}")
    z = vals.reshape(ny, nx)[::-1].copy()
    if "nodata_value" in head:
        z[z == head["nodata_value"]] = np.nan
    if "xllcenter" in head:
        x0, y0 = head["xllcenter"], head["yllcenter"]
    elif "xllcorner" in head:
        x0, y0 = head["xllcorner"] + cell / 2, head["yllcorner"] + cell / 2
    else:
        raise ValueError(f"{path.name}: ESRI ASCII grid header has no xllcorner / xllcenter")
    return Ground(float(x0), float(y0), float(cell), z)


def read_surface(path: str | Path) -> Ground:
    """A surface file as a :class:`Ground`: GeoToolkit when installed, else ASC (built in), GeoTIFF (rasterio) or MineGeo."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"surface file not found: {path}")
    ext = path.suffix.lower()
    try:
        from .connectors.geotoolkit import ground_from_file

        return ground_from_file(path)
    except ImportError:
        pass
    if ext == ".asc":
        return read_ascii_grid(path)
    if ext in (".tif", ".tiff"):
        try:
            import rasterio
        except ImportError:
            rasterio = None
        if rasterio is not None:
            with rasterio.open(path) as src:
                z = src.read(1, masked=True).astype(float).filled(np.nan)
                t = src.transform
                if abs(abs(t.a) - abs(t.e)) > 1e-9 or t.b or t.d:
                    raise ValueError(f"{path.name}: only north-up GeoTIFFs with square cells are supported")
                cell = abs(t.a)
                x0 = t.c + cell / 2
                if t.e < 0:
                    z = z[::-1]
                    y0 = t.f + t.e * src.height + cell / 2
                else:
                    y0 = t.f + cell / 2
                return Ground(float(x0), float(y0), float(cell), z)
    try:
        from .connectors.minegeo import ground_from_survey

        return ground_from_survey(path)
    except ImportError:
        pass
    raise ValueError(f"{path.name}: without GeoToolkit installed only ESRI ASCII grids (.asc) and GeoTIFF are read; "
                     "export the surface as .asc or pip install \"geooperate[geotoolkit]\"")


def _extent(g: Ground) -> tuple[float, float, float, float]:
    return g.x0, g.y0, g.x0 + (g.shape[1] - 1) * g.cell, g.y0 + (g.shape[0] - 1) * g.cell


def _z_at(g: Ground, x: float, y: float) -> float:
    x0, y0, x1, y1 = _extent(g)
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return float("nan")
    return g.at(x, y)


# ------------------------------------------------------------------------------------------ reading the workbook
def _hhmm(v: Any) -> str | None:
    if isinstance(v, _dt.datetime):
        v = v.time()
    if isinstance(v, _dt.time):
        return f"{v.hour:02d}:{v.minute:02d}"
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1:
        m = int(round(v * 1440)) % 1440
        return f"{m // 60:02d}:{m % 60:02d}"
    m_ = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})(?::\d{2})?\s*", str(v))
    if m_ and int(m_.group(1)) < 24 and int(m_.group(2)) < 60:
        return f"{int(m_.group(1)):02d}:{m_.group(2)}"
    return None


def _convert(col: Col, v: Any) -> Any:
    """Cell value -> python value; raises ValueError with a short reason."""
    if col.kind == "text":
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        return str(v).strip()
    if col.kind in ("num", "int"):
        if isinstance(v, bool):
            raise ValueError("expected a number")
        try:
            x = float(str(v).strip()) if isinstance(v, str) else float(v)
        except (TypeError, ValueError):
            raise ValueError(f"expected a number, got {v!r}") from None
        if not math.isfinite(x):
            raise ValueError("expected a finite number")
        if col.positive and x <= 0:
            raise ValueError(f"must be more than 0, got {x:g}")
        if col.kind == "int":
            if abs(x - round(x)) > 1e-9:
                raise ValueError(f"expected a whole number, got {x:g}")
            return int(round(x))
        return x
    if col.kind == "yn":
        if isinstance(v, bool):
            return v
        s = str(v).strip().lower()
        if s in ("y", "yes", "true", "1"):
            return True
        if s in ("n", "no", "false", "0"):
            return False
        raise ValueError(f"expected Y or N, got {v!r}")
    if col.kind == "time":
        t = _hhmm(v)
        if t is None:
            raise ValueError(f"expected a time HH:MM, got {v!r}")
        return t
    if col.kind == "date":
        if isinstance(v, (_dt.datetime, _dt.date)):
            return (v.date() if isinstance(v, _dt.datetime) else v).isoformat()
        s = str(v).strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
            try:
                return _dt.datetime.strptime(s, fmt).date().isoformat()
            except ValueError:
                pass
        raise ValueError(f"expected a date YYYY-MM-DD, got {v!r}")
    if col.kind == "choice":
        s = str(v).strip().lower().replace(" ", "_").replace("-", "_")
        if s not in col.choices:
            raise ValueError(f"expected one of {', '.join(col.choices)}, got {v!r}")
        return s
    raise AssertionError(col.kind)


def _header_key(h: Any) -> str:
    return re.sub(r"\s+", "_", str(h).strip()) if h is not None else ""


def read_template(path: str | Path) -> dict[str, list[dict[str, Any]]]:
    """Read the workbook: sheet -> list of rows (column -> value, ``_row`` = Excel row number). Blank cells are left out."""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - message only
        raise ImportError("reading the Excel template needs openpyxl: pip install \"geooperate[excel]\"") from exc
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"template not found: {path}")
    wb = openpyxl.load_workbook(path, data_only=True)
    errors: list[str] = []
    out: dict[str, list[dict[str, Any]]] = {}
    names = {n.lower(): n for n in wb.sheetnames}
    for sh in SHEETS:
        rows: list[dict[str, Any]] = []
        out[sh.name] = rows
        if sh.name.lower() not in names:
            continue
        ws = wb[names[sh.name.lower()]]
        it = ws.iter_rows(values_only=True)
        header = next(it, None)
        if not header:
            continue
        known = {c.name.lower(): c for c in sh.cols}
        cols: dict[int, Col] = {}
        for k, h in enumerate(header):
            key = _header_key(h)
            if not key:
                continue
            c = known.get(key.lower())
            if c is None and sh.name == "Sequence" and GRADE_RE.match(key):
                c = Col(key, "num", None, "block grade (tonnes-weighted at the dumps)")
            if c is None:
                if not re.match(r"(?i)^(note|comment|remark)", key):
                    errors.append(f"sheet '{sh.name}' column '{key}' (row 1): not a template column "
                                  f"(expected: {', '.join(c.name for c in sh.cols)})")
                continue
            cols[k] = c
        for r, vals in enumerate(it, start=2):
            row: dict[str, Any] = {"_row": r}
            for k, c in cols.items():
                v = vals[k] if k < len(vals) else None
                if v is None or (isinstance(v, str) and not v.strip()):
                    continue
                try:
                    row[c.name] = _convert(c, v)
                except ValueError as exc:
                    errors.append(f"sheet '{sh.name}' row {r}, column '{c.name}': {exc}")
            if len(row) > 1:
                rows.append(row)
            if sh.single and len(rows) > 1:
                errors.append(f"sheet '{sh.name}' row {r}: this sheet takes one data row (row 2) only")
                break
    if errors:
        raise TemplateError(errors)
    return out


# ------------------------------------------------------------------------------------------ writing the workbook
def write_template(path: str | Path, surface: str | Path | Ground | None = None) -> Path:
    """Write the Excel template with the worked example; with ``surface`` the example positions are fitted to it."""
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.datavalidation import DataValidation
    except ImportError as exc:  # pragma: no cover - message only
        raise ImportError("writing the Excel template needs openpyxl: pip install \"geooperate[excel]\"") from exc
    rows = example_rows()
    if surface is not None:
        _fit_example(rows, surface if isinstance(surface, Ground) else read_surface(surface))
    wb = openpyxl.Workbook()
    readme = wb.active
    readme.title = "README"
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDE7F0")
    lines = [
        ("GeoOperate site template", ""),
        ("", ""),
        ("How to use", "Replace the worked example with your own data (keep the header row 1 of every sheet), then run:"),
        ("", "geooperate new-site --surface ground.asc --template this_file.xlsx -o site.json [--detail fine.asc] [--crs EPSG:xxxx]"),
        ("", "Then open it: geooperate app --site site.json"),
        ("Coordinates", "E / N are real eastings / northings in the CRS of the surface file."),
        ("Blank cells", "Blank optional cells take the default below; every value assumed is printed and written to "
                        "site_assumed.md beside the site file. Diggers and dumps without E / N are placed "
                        "automatically (lowest reachable ground for diggers, flat ground away from the pit for dumps)."),
        ("Optional sheets", "SpeedCurves, Roster, Sequence, Plan and Workshop may be left empty (header only)."),
        ("Times", "Times are HH:MM text, e.g. 06:00."),
        ("Extra columns", "Columns whose header starts with note, comment or remark are ignored."),
        ("", ""),
    ]
    for a, b in lines:
        readme.append([a, b])
    readme["A1"].font = Font(bold=True, size=14)
    readme.append(["Sheet", "Column", "Required / default", "Meaning"])
    for c in readme[readme.max_row]:
        c.font = bold
        c.fill = head_fill
    for sh in SHEETS:
        readme.append([sh.name, "", "", sh.help])
        readme.cell(readme.max_row, 1).font = bold
        for c in sh.cols:
            if c.default == REQ:
                d = "required"
            elif c.default is None:
                d = f"optional: blank = {c.absent}" if c.absent else "optional"
            elif isinstance(c.default, bool):
                d = f"default {'Y' if c.default else 'N'}"
            else:
                d = f"default {c.default}" if c.default != "" else "optional"
            meaning = c.help + (f" ({' / '.join(c.choices)})" if c.choices else "")
            readme.append(["", c.name, d, meaning])
    for col, w in zip("ABCD", (18, 22, 44, 100), strict=True):
        readme.column_dimensions[col].width = w
    for row in readme.iter_rows():
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=c.column == 4 or (c.column == 2 and c.row <= len(lines)))

    for sh in SHEETS:
        ws = wb.create_sheet(sh.name)
        ws.append([c.name for c in sh.cols])
        for c in ws[1]:
            c.font = bold
            c.fill = head_fill
        ws.freeze_panes = "A2"
        for r in rows.get(sh.name, []):
            ws.append([_cell_value(c, r.get(c.name)) for c in sh.cols])
        last = max(200, ws.max_row + 50)
        for k, c in enumerate(sh.cols, start=1):
            letter = get_column_letter(k)
            ws.column_dimensions[letter].width = max(12, len(c.name) + 3)
            if c.kind in ("time", "date", "text"):
                for rr in range(2, last + 1):
                    ws.cell(rr, k).number_format = "@"
            opts = c.choices if c.kind in ("choice", "yn") else ()
            if opts:
                dv = DataValidation(type="list", formula1='"' + ",".join(opts) + '"', allow_blank=True,
                                    showErrorMessage=True, error=f"{c.name}: one of {', '.join(opts)}")
                dv.add(f"{letter}2:{letter}{last}")
                ws.add_data_validation(dv)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def _cell_value(c: Col, v: Any) -> Any:
    if v is None:
        return None
    if c.kind == "yn" and isinstance(v, bool):
        return "Y" if v else "N"
    if c.kind == "num" and isinstance(v, float):
        return round(v, 2)
    return v


def _fit_example(rows: dict[str, list[dict[str, Any]]], g: Ground) -> None:
    """Move the example's diggers, dumps, workshop and blocks onto ``g`` with the automatic placement."""
    roads = rows["Roads"][0]
    gmax = roads["max_grade_pct"] / 100
    assumed: list[str] = []
    want = [("EX01", "loader"), ("EX02", "loader"), ("CR01", "dump"), ("WD01", "dump"), ("WS", "dump")]
    pos = _auto_place(g, {}, [w for w in want if w[1] == "loader"], [w[0] for w in want if w[1] == "dump"], gmax, assumed)
    for sheet in ("Diggers", "Dumps", "Workshop"):
        for r in rows[sheet]:
            r["E"], r["N"] = (round(v, 1) for v in pos[r["id"]])
    for r in rows["Sequence"]:
        x, y = pos[r["digger"]]
        r["E"], r["N"] = round(x, 1), round(y, 1)
        r["bench_rl"] = round(_z_at(g, x, y), 1)


# ------------------------------------------------------------------------------------------ automatic placement
def _auto_place(g: Ground, given: dict[str, tuple[float, float]], diggers: list[tuple[str, str]], dumps: list[str],
                gmax: float, assumed: list[str], loader_ids: set[str] | None = None) -> dict[str, tuple[float, float]]:
    """Positions for places without E/N: diggers on the lowest ground reachable at ``gmax`` (>= 80 m apart),
    dumps on flat ground at least 200 m from the diggers, spread around the pit."""
    pos = dict(given)
    finite = np.isfinite(g.z)
    zf = np.where(finite, g.z, np.nanmax(g.z) if finite.any() else 0)
    H, W = g.shape
    m = max(1, int(round(40 / g.cell)))
    interior = np.zeros(g.shape, bool)
    interior[m:H - m, m:W - m] = True
    interior &= finite
    if not interior.any():
        raise ValueError("the surface is too small to place sites automatically")
    jj, ii = np.nonzero(interior)
    X, Y = g.x0 + ii * g.cell, g.y0 + jj * g.cell
    loaders = set(loader_ids or ()) | {d for d, _ in diggers}
    ref_id = next((k for k in given if k not in loaders), None) or next(iter(given), None)
    if ref_id:
        ref = g.ij(*given[ref_id])
    else:
        k = int(np.argmin(zf[jj, ii]))
        ref = (int(jj[k]), int(ii[k]))
    reach = reachable(g, ref, gmax)[jj, ii]
    if reach.sum() < 10:
        reach = np.ones_like(reach)

    def mindist(ids: list[str]) -> np.ndarray:
        if not ids:
            return np.full(X.shape, np.inf)
        p = np.array([pos[i] for i in ids])
        return np.min(np.hypot(X[:, None] - p[None, :, 0], Y[:, None] - p[None, :, 1]), axis=1)

    for did, _mat in diggers:
        placed = [k for k in pos if k in loaders]
        cand = reach & (mindist(placed) >= 80)
        if not cand.any():
            cand = reach
        k = int(np.flatnonzero(cand)[np.argmin(zf[jj, ii][cand])])
        pos[did] = (float(X[k]), float(Y[k]))
        assumed.append(f"Digger {did}: E/N not given - placed on the lowest ground reachable at the road grade "
                       f"(E {X[k]:.1f}, N {Y[k]:.1f}, RL {zf[jj[k], ii[k]]:.1f})")
    lpos = [pos[k] for k in pos if k in loaders]
    centre = np.mean(lpos, axis=0) if lpos else np.array([X.mean(), Y.mean()])
    sy, sx = np.gradient(zf, g.cell)
    flat = (np.hypot(sx, sy) < 0.08)[jj, ii]
    for did in dumps:
        others = [np.asarray(pos[k]) for k in pos if k not in loaders]
        dirs = [centre + 400 * np.array([math.cos(a), math.sin(a)]) for a in np.arange(8) * math.pi / 4]
        # the direction farthest from the dumps already placed (east first when there are none)
        target = max(dirs, key=lambda t: min((float(np.hypot(*(t - o))) for o in others), default=0.0))
        away = mindist([k for k in pos if k in loaders]) >= 200
        spread = mindist([k for k in pos if k not in loaders]) >= 100
        for cand in (reach & flat & away & spread, reach & away & spread, reach & spread, reach):
            if cand.any():
                break
        sel = np.flatnonzero(cand)
        k = int(sel[np.argmin(np.hypot(X[sel] - target[0], Y[sel] - target[1]))])
        pos[did] = (float(X[k]), float(Y[k]))
        assumed.append(f"Dump {did}: E/N not given - placed on flat ground beside the pit "
                       f"(E {X[k]:.1f}, N {Y[k]:.1f}, RL {zf[jj[k], ii[k]]:.1f})")
    return pos


# ------------------------------------------------------------------------------------------ work grid
def _coarsen(g: Ground, max_cells: int) -> Ground:
    f = math.ceil(math.sqrt(g.z.size / max_cells))
    cell = g.cell * f
    x0, y0, x1, y1 = _extent(g)
    nx, ny = int((x1 - x0) / cell) + 1, int((y1 - y0) / cell) + 1
    return Ground(x0, y0, cell, resample(g.z, g.x0, g.y0, g.cell, x0, y0, nx, ny, cell))


def _work_grid(surface: Ground, detail: Ground | None, keep: list[tuple[float, float]], assumed: list[str],
               margin: float = 300.0) -> tuple[Ground, Ground | None, np.ndarray | None]:
    """Routing grid, outer (shown-around) grid and detail mask. Without detail: the surface (coarsened if huge)."""
    if detail is None:
        if surface.z.size > MAX_WORK_CELLS:
            g = _coarsen(surface, MAX_WORK_CELLS)
            assumed.append(f"surface has {surface.z.size:,} cells - roads routed on a {g.cell:g} m grid "
                           f"(surface cell {surface.cell:g} m)")
            return g, None, None
        return surface, None, None
    sx0, sy0, sx1, sy1 = _extent(surface)
    dx0, dy0, dx1, dy1 = _extent(detail)
    xs = [dx0, dx1] + [p[0] for p in keep]
    ys = [dy0, dy1] + [p[1] for p in keep]
    x0, x1 = max(sx0, min(xs) - margin), min(sx1, max(xs) + margin)
    y0, y1 = max(sy0, min(ys) - margin), min(sy1, max(ys) + margin)
    cell = detail.cell
    if (x1 - x0) / cell * (y1 - y0) / cell > MAX_WORK_CELLS:
        cell = math.sqrt((x1 - x0) * (y1 - y0) / MAX_WORK_CELLS)
        cell = math.ceil(cell * 2) / 2
        assumed.append(f"detail area plus sites is large - roads routed on a {cell:g} m grid (detail cell {detail.cell:g} m)")
    nx, ny = int((x1 - x0) / cell) + 1, int((y1 - y0) / cell) + 1
    z = resample(surface.z, surface.x0, surface.y0, surface.cell, x0, y0, nx, ny, cell)
    base_ok = resample(np.isfinite(surface.z).astype(float), surface.x0, surface.y0, surface.cell, x0, y0, nx, ny, cell, order=0) > 0.5
    z = np.where(base_ok, z, np.nan)
    jj, ii = np.mgrid[0:ny, 0:nx]
    X, Y = x0 + ii * cell, y0 + jj * cell
    inside = (X >= dx0) & (X <= dx1) & (Y >= dy0) & (Y <= dy1)
    dz = resample(detail.z, detail.x0, detail.y0, detail.cell, x0, y0, nx, ny, cell)
    d_ok = resample(np.isfinite(detail.z).astype(float), detail.x0, detail.y0, detail.cell, x0, y0, nx, ny, cell, order=0) > 0.5
    mask = inside & d_ok
    z = np.where(mask, dz, z)
    outer = surface if (sx0 < x0 or sy0 < y0 or sx1 > x1 or sy1 > y1) else None
    return Ground(x0, y0, cell, z), outer, mask


# ------------------------------------------------------------------------------------------ the whole thing
class _Ctx:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.assumed: list[str] = []

    def err(self, sheet: str, row: dict | None, col: str | None, msg: str) -> None:
        where = f"sheet '{sheet}'"
        if row is not None:
            where += f" row {row['_row']}"
        if col:
            where += f", column '{col}'"
        self.errors.append(f"{where}: {msg}")

    def get(self, sheet: str, row: dict, name: str, what: str) -> Any:
        """Value of a column, or its default (listed as assumed), or None; errors for missing required cells."""
        col = next(c for c in SPEC[sheet].cols if c.name == name)
        if name in row:
            return row[name]
        if col.default == REQ:
            self.err(sheet, row, name, "required value is blank")
            return None
        if col.default is None:
            if col.absent:
                self.assumed.append(f"{what}: {name} not given - {col.absent}")
            return None
        if col.default != "":
            shown = ("Y" if col.default else "N") if isinstance(col.default, bool) else col.default
            self.assumed.append(f"{what}: {name} not given - {shown}")
        return col.default

    def single(self, book: dict, sheet: str) -> dict:
        rows = book.get(sheet) or []
        if rows:
            return rows[0]
        self.assumed.append(f"{sheet} sheet empty - defaults used")
        return {"_row": 2, **{c.name: c.default for c in SPEC[sheet].cols if c.default not in (None, REQ)}}


def _availability(ctx, sheet: str, r: dict, d: dict, what: str) -> None:
    """availability_pct (with mttr_h, or 4 h repairs) -> mtbfH / mttrH: A = MTBF / (MTBF + MTTR)."""
    if "availability_pct" not in r:
        return
    av = r["availability_pct"] / 100
    if "mtbf_h" in r:
        ctx.err(sheet, r, "availability_pct", "give availability_pct or mtbf_h, not both")
        return
    if not 0 < av < 1:
        if av >= 1:
            d.pop("mttrH", None)
            ctx.assumed.append(f"{what}: availability 100 % - no breakdowns")
        else:
            ctx.err(sheet, r, "availability_pct", "must be between 0 and 100")
        return
    mttr = r.get("mttr_h")
    if mttr is None:
        mttr = 4.0
        ctx.assumed.append(f"{what}: mttr_h not given with availability_pct - 4 h repairs")
    d["mttrH"] = mttr
    d["mtbfH"] = round(av * mttr / (1 - av), 2)


def _data_status(book: dict, assumed: list[str], auto: list[dict]) -> dict:
    """What each group of inputs rests on: the Sources sheet, then automatic entries for groups it does not name,
    and every value filled by a default (always assumed)."""
    items = {}
    for a in auto:
        items[a["item"]] = a
    for r in book.get("Sources") or []:
        if "item" in r and "status" in r:
            items[r["item"]] = {"item": r["item"], "status": r["status"], "source": r.get("source", ""), "by": "Sources sheet"}
    return {"items": list(items.values()), "assumed": list(assumed)}


def _clock_s(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 3600 + int(m) * 60


def site_from_template(surface: str | Path | Ground, template: str | Path, *, detail: str | Path | Ground | None = None,
                       crs: str | None = None, name: str | None = None, opts: SiteOptions | None = None,
                       underground: str | Path | dict | None = None, log=None) -> SiteResult:
    """Build a GeoOperate site from a surface and a filled Excel template.

    Args:
        surface: ground surface file (or a :class:`Ground`); coordinates are the template's E / N.
        template: Excel workbook written by :func:`write_template` and filled in.
        detail: optional finer surface over the pit(s); roads are routed on it where it covers the ground.
        crs: CRS label (overrides the Project sheet).
        name: site name (overrides the Project sheet).
        opts: road-building options; the Roads sheet sets grade and widths on top of them.
        underground: an underground mine instead of surface roads: the as-built survey solid (DXF 3DFACE / OBJ) or a
            network JSON from ``geooperate ug-network``. Diggers need ``RL`` (their level); the Underground and
            Portals sheets apply (see :mod:`geooperate.underground`).
        log: optional ``print``-like function for progress messages (underground builds take a minute).

    Returns:
        :class:`~geooperate.site.SiteResult`; ``info["assumed"]`` lists every value assumed.

    Raises:
        TemplateError: problems in the template (all of them, each naming the sheet, row and column).
    """
    book = read_template(template)
    ctx = _Ctx()
    A = ctx.assumed
    g_surf = surface if isinstance(surface, Ground) else read_surface(surface)
    g_det = None if detail is None else (detail if isinstance(detail, Ground) else read_surface(detail))

    # ---- project
    pr = ctx.single(book, "Project")
    site_name = name or pr.get("name") or ctx.get("Project", pr, "name", "Project")
    crs_txt = crs or pr.get("crs") or ""
    if not crs_txt:
        A.append("Project: crs not given - coordinates used as they are in the surface file (no CRS label)")
    start = ctx.get("Project", pr, "start_time", "Project")
    cfg: dict[str, Any] = {
        "project": site_name,
        "durationH": ctx.get("Project", pr, "shift_length_h", "Project"),
        "warmupH": ctx.get("Project", pr, "warmup_h", "Project"),
        "startClock": _clock_s(start),
        "dt": ctx.get("Project", pr, "time_step_s", "Project"),
        "seed": ctx.get("Project", pr, "seed", "Project"),
        "replications": ctx.get("Project", pr, "replications", "Project"),
        "dispatch": ctx.get("Project", pr, "dispatch", "Project"),
    }
    speed_factor = ctx.get("Project", pr, "speed_factor", "Project")
    park = pr.get("park_node")

    # ---- materials
    mats: dict[str, dict] = {}
    if not book["Materials"]:
        mats = {"Ore": {"density": 2.7, "swell": 1.3, "color": PALETTE[0], "waste": False},
                "Waste": {"density": 2.6, "swell": 1.3, "color": PALETTE[1], "waste": True}}
        A.append("Materials sheet empty - Ore (2.7 t/bcm) and Waste (2.6 t/bcm), swell 1.3")
    for r in book["Materials"]:
        nm = ctx.get("Materials", r, "name", "Material")
        if nm is None:
            continue
        if nm in mats:
            ctx.err("Materials", r, "name", f"material '{nm}' listed twice")
            continue
        what = f"Material {nm}"
        m: dict[str, Any] = {"density": ctx.get("Materials", r, "density_t_bcm", what),
                             "swell": ctx.get("Materials", r, "swell", what)}
        m["color"] = r.get("color") or PALETTE[len(mats) % len(PALETTE)]
        if "color" not in r:
            A.append(f"{what}: color not given - {m['color']}")
        if "waste" in r:
            m["waste"] = r["waste"]
        else:
            m["waste"] = bool(re.search("waste|overburden", nm, re.I))
            A.append(f"{what}: waste not given - {'waste' if m['waste'] else 'ore'} (from the name)")
        if r.get("minegeo_class"):
            m["minegeoClass"] = r["minegeo_class"]
        mats[nm] = m
    cfg["materials"] = mats

    def known_material(sheet: str, r: dict, v: Any) -> bool:
        if v is not None and v not in mats:
            ctx.err(sheet, r, "material", f"unknown material '{v}' (Materials sheet has: {', '.join(mats)})")
            return False
        return v is not None

    # ---- truck classes and speed curves
    tc_map = [("payload_t", "payloadT"), ("empty_t", "emptyT"), ("power_kw", "powerKW"), ("eff", "eff"),
              ("vmax_empty_kmh", "vmaxEmpty"), ("vmax_loaded_kmh", "vmaxLoaded"), ("vdown_loaded_kmh", "vDownLoaded"),
              ("vdown_empty_kmh", "vDownEmpty"), ("accel_ms2", "accel"), ("decel_ms2", "decel"), ("tank_l", "tankL"),
              ("idle_lph", "idleLph"), ("lph_per_kw", "lphPerKW"), ("spot_load_s", "spotLoadS"),
              ("spot_dump_s", "spotDumpS"), ("dump_s", "dumpS")]
    classes: dict[str, dict] = {}
    tc_rows = book["TruckClasses"]
    if not tc_rows:
        tc_rows = [{"_row": 2, "class": "40 t class"}]
        A.append("TruckClasses sheet empty - one generic 40 t class '40 t class'")
    for r in tc_rows:
        cn = ctx.get("TruckClasses", r, "class", "Truck class")
        if cn is None:
            continue
        if cn in classes:
            ctx.err("TruckClasses", r, "class", f"truck class '{cn}' listed twice")
            continue
        what = f"TruckClass {cn}"
        c = {key: ctx.get("TruckClasses", r, col, what) for col, key in tc_map}
        for col, key in (("mtbf_h", "mtbfH"), ("mttr_h", "mttrH")):
            if col in r:
                c[key] = r[col]
        _availability(ctx, "TruckClasses", r, c, what)
        if ("mtbfH" in c) != ("mttrH" in c):
            ctx.err("TruckClasses", r, "mttr_h" if "mtbfH" in c else "mtbf_h", "give both mtbf_h and mttr_h (or availability_pct), or neither")
        elif "mtbfH" not in c:
            A.append(f"{what}: mtbf_h / mttr_h / availability_pct not given - no breakdowns")
        if c["payloadT"] and c["emptyT"] is not None and c["payloadT"] > 3 * c["emptyT"]:
            ctx.err("TruckClasses", r, "payload_t", "payload more than 3 x the empty mass - check the units (t)")
        classes[cn] = c
    curves: dict[tuple[str, bool], list[tuple[float, float, dict]]] = {}
    for r in book["SpeedCurves"]:
        vals = [ctx.get("SpeedCurves", r, c.name, "SpeedCurves") for c in SPEC["SpeedCurves"].cols]
        if any(v is None for v in vals):
            continue
        cn, loaded, gp, v = vals
        if cn not in classes:
            ctx.err("SpeedCurves", r, "truck_class", f"unknown truck class '{cn}' (TruckClasses sheet has: {', '.join(classes)})")
            continue
        curves.setdefault((cn, loaded), []).append((gp, v, r))
    for cn in sorted({k[0] for k in curves}):
        table = {}
        for loaded in (True, False):
            pts = sorted(curves.get((cn, loaded), []), key=lambda p: p[0])
            label = "loaded" if loaded else "empty"
            if len(pts) < 2:
                ctx.err("SpeedCurves", None, "loaded", f"truck class '{cn}' needs at least 2 points on the {label} curve")
                continue
            for a, b in zip(pts[:-1], pts[1:], strict=True):
                if a[0] == b[0]:
                    ctx.err("SpeedCurves", b[2], "grade_pct", f"grade {b[0]:g} % given twice on the {label} curve of '{cn}'")
            table[label] = [[p[0], p[1]] for p in pts]
        classes[cn]["speedTable"] = table
    cfg["truckClasses"] = classes

    # ---- diggers, dumps, workshop
    places: dict[str, dict] = {}     # id -> {kind, row, sheet, x, y, ...}
    id_rx = re.compile(r"^J\d+$|_TOE$")

    def add_place(sheet: str, r: dict, pid: str, kind: str) -> bool:
        if pid in places:
            ctx.err(sheet, r, "id", f"id '{pid}' already used on sheet '{places[pid]['sheet']}' row {places[pid]['row']['_row']}")
            return False
        if id_rx.search(pid):
            ctx.err(sheet, r, "id", f"id '{pid}' clashes with automatic road-node names (J1, J2..., *_TOE) - rename it")
            return False
        has = ("E" in r, "N" in r)
        if has[0] != has[1]:
            ctx.err(sheet, r, "N" if has[0] else "E", "give both E and N, or neither")
        xy = (r["E"], r["N"]) if all(has) else None
        if xy is not None and not np.isfinite(_z_at(g_surf, *xy)):
            x0, y0, x1, y1 = _extent(g_surf)
            ctx.err(sheet, r, "E", f"E {xy[0]:.1f}, N {xy[1]:.1f} is outside the surface or on a no-data cell "
                                   f"(surface E {x0:.1f}-{x1:.1f}, N {y0:.1f}-{y1:.1f}) - check the CRS")
            xy = None
        places[pid] = {"sheet": sheet, "row": r, "kind": kind, "xy": xy}
        return True

    loaders: dict[str, dict] = {}
    if not book["Diggers"]:
        ctx.err("Diggers", None, None, "no diggers - add at least one row")
    for r in book["Diggers"]:
        did = ctx.get("Diggers", r, "id", "Digger")
        mat = ctx.get("Diggers", r, "material", f"Digger {did}")
        if did is None or not add_place("Diggers", r, did, "loader"):
            continue
        known_material("Diggers", r, mat)
        what = f"Digger {did}"
        nm = r.get("name") or did
        ld = {"name": nm, "face": r.get("face") or nm, "material": mat,
              "bucketM3": ctx.get("Diggers", r, "bucket_m3", what), "fill": ctx.get("Diggers", r, "fill", what),
              "passS": ctx.get("Diggers", r, "pass_s", what), "lphWorking": ctx.get("Diggers", r, "fuel_working_lph", what),
              "lphIdle": ctx.get("Diggers", r, "fuel_idle_lph", what)}
        for col, key in (("mtbf_h", "mtbfH"), ("mttr_h", "mttrH")):
            if col in r:
                ld[key] = r[col]
        _availability(ctx, "Diggers", r, ld, what)
        if ("mtbfH" in ld) != ("mttrH" in ld):
            ctx.err("Diggers", r, "mttr_h" if "mtbfH" in ld else "mtbf_h", "give both mtbf_h and mttr_h (or availability_pct), or neither")
        elif "mtbfH" not in ld:
            A.append(f"{what}: mtbf_h / mttr_h not given - no breakdowns")
        loaders[did] = ld
    dumps: dict[str, dict] = {}
    if not book["Dumps"]:
        ctx.err("Dumps", None, None, "no dumps - add at least one row")
    for r in book["Dumps"]:
        pid = ctx.get("Dumps", r, "id", "Dump")
        if pid is None:
            continue
        what = f"Dump {pid}"
        kind = ctx.get("Dumps", r, "kind", what)
        if not add_place("Dumps", r, pid, "crusher" if kind == "crusher" else "dump"):
            continue
        spots = r.get("spots")
        if spots is None:
            spots = 1 if kind == "crusher" else 2
            A.append(f"{what}: spots not given - {spots}")
        d: dict[str, Any] = {"name": r.get("name") or pid, "spots": spots}
        if kind in ("crusher", "stockpile"):
            d["kind"] = kind
        if "max_tph" in r:
            if kind != "crusher":
                ctx.err("Dumps", r, "max_tph", "max_tph applies to a crusher only")
            d["maxTph"] = r["max_tph"]
        elif kind == "crusher":
            A.append(f"{what}: max_tph not given - no crusher throughput limit")
        dumps[pid] = d
    wsr = book["Workshop"][0] if book["Workshop"] else None
    ws_id = None
    refuel = None
    if wsr is not None and ("E" in wsr or "N" in wsr):
        ws_id = wsr.get("id", "WS")
        if add_place("Workshop", wsr, ws_id, "workshop") and places[ws_id]["xy"] is not None:
            refuel = {"belowPct": ctx.get("Workshop", wsr, "refuel_below_pct", "Workshop"),
                      "minutes": ctx.get("Workshop", wsr, "refuel_minutes", "Workshop"),
                      "startMinPct": ctx.get("Workshop", wsr, "start_min_pct", "Workshop")}
        else:
            ws_id = None
    else:
        A.append("Workshop: E/N not given - no workshop, refuelling off")
    cfg["loaders"], cfg["dumps"] = loaders, dumps

    # ---- routes and fleet
    routes: dict[str, tuple[str, str]] = {}
    if not book["Routes"]:
        ctx.err("Routes", None, None, "no routes - add at least one row (digger -> dump)")
    for r in book["Routes"]:
        rn, ld, dp = (ctx.get("Routes", r, c, "Route") for c in ("name", "digger", "dump"))
        if None in (rn, ld, dp):
            continue
        ok = True
        if rn in routes:
            ctx.err("Routes", r, "name", f"route '{rn}' listed twice"); ok = False
        if ld not in loaders:
            ctx.err("Routes", r, "digger", f"digger '{ld}' is not on the Diggers sheet (has: {', '.join(loaders) or 'none'})"); ok = False
        if dp not in dumps:
            ctx.err("Routes", r, "dump", f"dump '{dp}' is not on the Dumps sheet (has: {', '.join(dumps) or 'none'})"); ok = False
        if ok:
            routes[rn] = (ld, dp)
            mat = loaders[ld]["material"]
            if mat in mats and dumps[dp].get("kind") == "crusher" and mats[mat].get("waste"):
                A.append(f"Route {rn}: waste material '{mat}' goes to crusher {dp} - kept as given")
    for did in loaders:
        if not any(ld == did for ld, _ in routes.values()):
            A.append(f"Digger {did}: on no route - no road built to it")
    fleet: list[dict] = []
    used_ids: set[str] = set()
    auto_n = 0
    if not book["Fleet"]:
        ctx.err("Fleet", None, None, "no trucks - add at least one row")
    for r in book["Fleet"]:
        rn = ctx.get("Fleet", r, "route", "Fleet")
        if rn is None:
            continue
        if rn not in routes:
            ctx.err("Fleet", r, "route", f"route '{rn}' is not on the Routes sheet (has: {', '.join(routes) or 'none'})")
            continue
        cls = r.get("class")
        if cls is None:
            if len(classes) == 1:
                cls = next(iter(classes))
                A.append(f"Fleet row {r['_row']}: class not given - {cls} (the only truck class)")
            else:
                ctx.err("Fleet", r, "class", f"class is blank and there are {len(classes)} truck classes - choose one")
                continue
        elif cls not in classes:
            ctx.err("Fleet", r, "class", f"unknown truck class '{cls}' (TruckClasses sheet has: {', '.join(classes)})")
            continue
        count = r.get("count", 1)
        fl = r.get("fleet") or rn
        if "fleet" not in r:
            A.append(f"Fleet row {r['_row']}: fleet not given - '{rn}'")
        ids: list[str] = []
        if r.get("id") and count == 1:
            ids = [r["id"]]
        else:
            prefix = r.get("id") or "HT"
            k = 0
            while len(ids) < count:
                if r.get("id"):
                    k += 1; tid = f"{prefix}{k:02d}"
                else:
                    auto_n += 1; tid = f"HT{auto_n:02d}"
                if tid not in used_ids and not any(tid == f.get("id") for f in fleet):
                    ids.append(tid)
            if not r.get("id"):
                A.append(f"Fleet row {r['_row']}: id not given - trucks {ids[0]}..{ids[-1]}")
        for tid in ids:
            if tid in used_ids:
                ctx.err("Fleet", r, "id", f"truck id '{tid}' used twice")
                continue
            used_ids.add(tid)
            fleet.append({"id": tid, "fleet": fl, "route": rn, "cls": cls})
    cfg["fleet"] = fleet

    # ---- roster
    shift: dict[str, Any] = {"breaks": [], "blasts": [], "changeMinutes": 0}
    n_change = 0
    for r in book["Roster"]:
        t = ctx.get("Roster", r, "type", "Roster"); mins = ctx.get("Roster", r, "minutes", "Roster")
        if t is None or mins is None:
            continue
        if t == "shift_change":
            n_change += 1
            if n_change > 1:
                ctx.err("Roster", r, "type", "shift_change given more than once")
            shift["changeMinutes"] = mins
            continue
        if "at" not in r:
            ctx.err("Roster", r, "at", f"a {t} needs a start time HH:MM")
            continue
        if t == "break":
            shift["breaks"].append({"at": r["at"], "minutes": mins})
        else:
            shift["blasts"].append({"at": r["at"], "minutes": mins, "pit": r.get("pit", "")})
    if not book["Roster"]:
        A.append("Roster sheet empty - no breaks, no blasts, no shift-change time")
    if park:
        if park not in places:
            ctx.err("Project", pr, "park_node", f"park_node '{park}' is not a digger, dump or workshop id")
        else:
            shift["parkNode"] = park
    else:
        A.append("Project: park_node not given - trucks park where they are during breaks")
    cfg["shift"] = shift

    # ---- roads, costs, variability, calibration
    rd = ctx.single(book, "Roads")
    roads = {"rollingResistPct": ctx.get("Roads", rd, "rolling_resist_pct", "Roads"),
             "followGapM": ctx.get("Roads", rd, "follow_gap_m", "Roads"),
             "junctionClearM": ctx.get("Roads", rd, "junction_clear_m", "Roads"),
             "trolleyOnRamp": ctx.get("Roads", rd, "trolley_on_ramp", "Roads"),
             "trolleyKW": ctx.get("Roads", rd, "trolley_kw", "Roads"),
             "singleLaneRamps": ctx.get("Roads", rd, "single_lane_ramps", "Roads")}
    gmax = ctx.get("Roads", rd, "max_grade_pct", "Roads") / 100
    haul_w = ctx.get("Roads", rd, "haul_road_width_m", "Roads")
    ramp_w = ctx.get("Roads", rd, "ramp_width_m", "Roads")
    pit_r = ctx.get("Roads", rd, "in_pit_radius_m", "Roads") if g_det is None else None
    if gmax > 0.25:
        ctx.err("Roads", rd, "max_grade_pct", f"{gmax * 100:g} % is steeper than any haul road - give a percentage, e.g. 10")
    cfg["roads"] = roads
    co = ctx.single(book, "Costs")
    cfg["costs"] = {"dieselPerL": ctx.get("Costs", co, "diesel_per_l", "Costs"),
                    "electricityPerKWh": ctx.get("Costs", co, "electricity_per_kwh", "Costs"),
                    "truckPerH": ctx.get("Costs", co, "truck_per_h", "Costs"),
                    "loaderPerH": ctx.get("Costs", co, "loader_per_h", "Costs"),
                    "currency": ctx.get("Costs", co, "currency", "Costs")}
    va = ctx.single(book, "Variability")
    cfg["variability"] = {"loadCV": ctx.get("Variability", va, "load_cv", "Variability"),
                          "spotCV": ctx.get("Variability", va, "spot_cv", "Variability"),
                          "dumpCV": ctx.get("Variability", va, "dump_cv", "Variability"),
                          "speedCV": ctx.get("Variability", va, "speed_cv", "Variability")}
    cfg["calib"] = {"speedFactor": speed_factor}
    if refuel:
        cfg["refuel"] = refuel

    # ---- sequence and plan
    seq_rows: list[tuple[dict, dict]] = []
    blocks: dict[str, dict] = {}
    for r in book["Sequence"]:
        sv = {c: ctx.get("Sequence", r, c, "Sequence") for c in ("seq", "digger", "block", "material", "tonnes", "dest")}
        if any(v is None for v in sv.values()):
            continue
        ok = True
        if sv["digger"] not in loaders:
            ctx.err("Sequence", r, "digger", f"digger '{sv['digger']}' is not on the Diggers sheet"); ok = False
        if sv["dest"] not in dumps:
            ctx.err("Sequence", r, "dest", f"dump '{sv['dest']}' is not on the Dumps sheet"); ok = False
        ok &= known_material("Sequence", r, sv["material"])
        if sv["block"] in blocks:
            ctx.err("Sequence", r, "block", f"block '{sv['block']}' listed twice"); ok = False
        if ("E" in r) != ("N" in r):
            ctx.err("Sequence", r, "N" if "E" in r else "E", "give both E and N, or neither"); ok = False
        elif "E" in r and not np.isfinite(_z_at(g_surf, r["E"], r["N"])):
            ctx.err("Sequence", r, "E", f"E {r['E']:.1f}, N {r['N']:.1f} is outside the surface or on a no-data cell"); ok = False
        if ok and sv["digger"] in loaders and (sv["digger"], sv["dest"]) not in set(routes.values()):
            ctx.err("Sequence", r, "dest", f"no route from digger {sv['digger']} to dump {sv['dest']} on the Routes sheet")
            ok = False
        sq = {"seq": sv["seq"], "digger": sv["digger"], "block": sv["block"], "pit": r.get("pit", ""),
             "material": sv["material"], "tonnes": sv["tonnes"], "dest": sv["dest"]}
        if "bench_rl" in r:
            sq["benchRL"] = r["bench_rl"]
        if "ready_at_h" in r:
            sq["readyAt"] = r["ready_at_h"]
        if "due_h" in r:
            sq["due"] = r["due_h"]
        if "after" in r:
            sq["after"] = r["after"]
        grades = {k: float(v) for k, v in r.items() if isinstance(k, str) and GRADE_RE.match(k) and v is not None}
        if grades:
            sq["grades"] = grades
        blocks[sv["block"]] = sq
        if ok:
            seq_rows.append((sq, r))
    for s, r in seq_rows:
        if s.get("after") and s["after"] not in blocks:
            ctx.err("Sequence", r, "after", f"block '{s['after']}' is not in the sequence")
    seen_seq: dict[tuple[str, int], int] = {}
    for s, r in seq_rows:
        dk = (s["digger"], s["seq"])
        if dk in seen_seq:
            ctx.err("Sequence", r, "seq", f"seq {s['seq']} used twice for digger {s['digger']} (also row {seen_seq[dk]})")
        seen_seq[dk] = r["_row"]
    if seq_rows:
        pl = ctx.single(book, "Plan")
        start_date = pl.get("start_date")
        if not start_date:
            start_date = _dt.date.today().isoformat()
            A.append(f"Plan: start_date not given - {start_date} (today)")
        cfg["plan"] = {"startDate": start_date, "shiftsPerDay": ctx.get("Plan", pl, "shifts_per_day", "Plan"),
                       "days": ctx.get("Plan", pl, "days", "Plan")}
    elif book["Plan"]:
        A.append("Plan given but the Sequence sheet is empty - plan not used")

    if ctx.errors:
        raise TemplateError(ctx.errors)

    if underground is not None:                    # roads from the as-built survey instead of the surface router
        from .underground import ug_site_from_rows
        res = ug_site_from_rows(underground, g_surf, book=book, places=places, loaders=loaders, dumps=dumps, routes=routes,
                                cfg=cfg, ws_id=ws_id, assumed=A, name=site_name, crs=crs_txt,
                                source=f"GeoOperate template {Path(str(template)).name}", log=log)
        if seq_rows:
            org = res.site["origin"]
            res.site["config"]["sequence"] = [{**s, **({"x": round(r["E"] - org[0], 2), "y": round(r["N"] - org[1], 2)} if "E" in r else {})}
                                              for s, r in sorted(seq_rows, key=lambda t: (t[0]["digger"], t[0]["seq"]))]
        else:
            A.append("Sequence sheet empty - each loading point is worked for the whole run")
        res.info["assumed"] = A
        res.site["config"]["notes"] = A
        src = Path(str(underground)).name if not isinstance(underground, dict) else "network"
        res.site["config"]["dataStatus"] = _data_status(book, A, [
            {"item": "survey", "status": "actual", "source": f"as-built survey {src}", "by": "automatic"},
            {"item": "roads", "status": "actual", "source": f"tunnel centre lines from {src} (rebuilt ramps listed as assumed)", "by": "automatic"}])
        return res

    # ---- grids and positions
    keep = [p["xy"] for p in places.values() if p["xy"] is not None]
    g, outer, det_mask = _work_grid(g_surf, g_det, keep, A)
    for pid, p in places.items():
        if p["xy"] is not None and not np.isfinite(_z_at(g, *p["xy"])):
            ctx.err(p["sheet"], p["row"], "E", f"{pid} is outside the routing grid built from the surface / detail")
    if ctx.errors:
        raise TemplateError(ctx.errors)
    routed = {ld for ld, _ in routes.values()} | {dp for _, dp in routes.values()}
    miss_l = [(pid, loaders[pid]["material"]) for pid, p in places.items() if p["kind"] == "loader" and p["xy"] is None]
    miss_d = [pid for pid, p in places.items() if p["kind"] in ("dump", "crusher") and p["xy"] is None]
    pos = {pid: p["xy"] for pid, p in places.items() if p["xy"] is not None}
    if miss_l or miss_d:
        pos = _auto_place(g, pos, miss_l, miss_d, gmax, A, loader_ids=set(loaders))
    cells: dict[tuple[int, int], str] = {}
    for pid in places:
        if pid not in routed and places[pid]["kind"] != "workshop":
            continue
        cell = g.ij(*pos[pid])
        if cell in cells:
            pl_ = places[pid]
            ctx.err(pl_["sheet"], pl_["row"], "E", f"{pid} is at the same position as {cells[cell]} (within one grid cell)")
        cells[cell] = pid
    if ctx.errors:
        raise TemplateError(ctx.errors)

    place_objs = []
    for pid, p in places.items():
        if pid not in routed and p["kind"] != "workshop":
            continue
        x, y = pos[pid]
        if p["kind"] == "loader":
            place_objs.append(Place(pid, x, y, "loader", name=loaders[pid]["name"], material=loaders[pid]["material"]))
        elif p["kind"] == "workshop":
            place_objs.append(Place(pid, x, y, "workshop", name=(wsr or {}).get("name", "Workshop & Fuel")))
        else:
            place_objs.append(Place(pid, x, y, p["kind"], name=dumps[pid]["name"], spots=dumps[pid]["spots"]))
    if det_mask is not None:
        pit_mask = det_mask
    else:
        jj, ii = np.mgrid[0:g.shape[0], 0:g.shape[1]]
        X, Y = g.x0 + ii * g.cell, g.y0 + jj * g.cell
        pit_mask = np.zeros(g.shape, bool)
        for po in place_objs:
            if po.kind == "loader":
                pit_mask |= np.hypot(X - po.x, Y - po.y) <= pit_r
    base = outer or g
    bx0, by0, bx1, by1 = _extent(base)
    out_cell = max(2.5, base.cell, g.cell, math.sqrt((bx1 - bx0) * (by1 - by0) / MAX_OUT_CELLS))
    out_cell = math.ceil(out_cell * 2) / 2
    o = opts or SiteOptions()
    o = SiteOptions(**{**o.__dict__, "gmax": gmax, "haul_width": haul_w, "ramp_width": ramp_w, "out_cell": out_cell})
    try:
        res = build_site(g, place_objs, routes, cfg, name=site_name, crs=crs_txt, pit_mask=pit_mask, outer=outer, opts=o,
                         workshop=ws_id, source=f"GeoOperate template {Path(str(template)).name}")
    except ValueError as exc:
        if "no road" not in str(exc):
            raise
        raise TemplateError(_diagnose_roads(g, routes, pos, ws_id, gmax, book)) from exc

    # ---- sequence positions in local coordinates
    org = res.site["origin"]
    if seq_rows:
        out = []
        for s, r in sorted(seq_rows, key=lambda t: (t[0]["digger"], t[0]["seq"])):
            s = dict(s)
            if "E" in r:
                s["x"], s["y"] = round(r["E"] - org[0], 2), round(r["N"] - org[1], 2)
            out.append(s)
        res.site["config"]["sequence"] = out
    if not seq_rows:
        A.append("Sequence sheet empty - each digger digs its face for the whole run")
    res.info["assumed"] = A
    res.info["positions"] = {k: [round(v[0], 2), round(v[1], 2)] for k, v in pos.items()}
    res.site["config"]["notes"] = f"Built from template {Path(str(template)).name}" + (
        "; ASSUMED: " + "; ".join(A) if A else "")
    res.site["config"]["dataStatus"] = _data_status(book, A, [
        {"item": "roads", "status": "assumed", "source": f"routed by GeoOperate on the surface at {gmax:.0%} maximum grade", "by": "automatic"}])
    return res


def _diagnose_roads(g: Ground, routes: dict[str, tuple[str, str]], pos: dict, ws_id: str | None, gmax: float,
                    book: dict) -> list[str]:
    """Name the routes that cannot be driven at the grade limit."""
    msgs = []
    cache: dict[str, np.ndarray] = {}
    rows = {r.get("name"): r["_row"] for r in book["Routes"]}
    for rn, (ld, dp) in routes.items():
        if dp not in cache:
            cache[dp] = reachable(g, g.ij(*pos[dp]), gmax)
        j, i = g.ij(*pos[ld])
        if not cache[dp][j, i]:
            msgs.append(f"sheet 'Routes' row {rows.get(rn, '?')}: no road at {gmax:.0%} from digger {ld} to dump {dp} "
                        "- move the digger or dump, or raise max_grade_pct on the Roads sheet")
    if ws_id and not msgs:
        for dp in {d for _, d in routes.values()}:
            if dp not in cache:
                cache[dp] = reachable(g, g.ij(*pos[dp]), gmax)
            j, i = g.ij(*pos[ws_id])
            if not cache[dp][j, i]:
                msgs.append(f"sheet 'Workshop' row 2: no road at {gmax:.0%} from dump {dp} to the workshop - move the workshop")
    return msgs or [f"no road at {gmax:.0%} between two sites - raise max_grade_pct on the Roads sheet"]


def assumed_markdown(res: SiteResult, *, surface: str = "", template: str = "", output: str = "") -> str:
    """The assumed-value list as Markdown (``site_assumed.md``)."""
    s = res.site
    lines = [f"# Assumed values - {s.get('name', '')}", "",
             f"Site file: {output}  ", f"Surface: {surface}  ", f"Template: {template}  ",
             f"Built: {_dt.datetime.now():%Y-%m-%d %H:%M}", "",
             f"{res.info['roads_km']:.2f} km of road, {res.info['nodes']} nodes, {res.info['junctions']} junctions, "
             f"{len(s['config']['fleet'])} trucks, {len(s['config']['routes'])} routes.", "",
             "## Values not given in the template", ""]
    A = res.info.get("assumed", [])
    lines += [f"- {a}" for a in A] if A else ["- none"]
    pos = res.info.get("positions", {})
    if pos:
        lines += ["", "## Site positions (E, N)", "", "| Id | E | N |", "|---|---|---|"]
        lines += [f"| {k} | {v[0]:.1f} | {v[1]:.1f} |" for k, v in pos.items()]
    return "\n".join(lines) + "\n"
