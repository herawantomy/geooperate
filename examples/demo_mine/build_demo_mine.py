"""Demo Mine: one synthetic gold-silver mine for MineGeo, GeoMinePlan and GeoOperate (nothing in it is real).

The story, from the first drillhole to the reconciled month, on one deposit and one timeline:

1. Deposit   - a hill with a gold-silver lens under it (strikes north, dips 60 degrees east), grade in patches.
2. Resource  - resource drilling (inclined holes, 30 x 40 m) with QAQC (CRMs, blanks, field duplicates),
               2 m composites by domain, ordinary-kriged 10 m resource block model (MineGeo).
3. Design    - three pit stages to the final pit, waste dump, crusher, workshop; stopes below the pit with a
               crown pillar and a decline from the pit floor (GeoMinePlan).
4. Haulage   - Demo Open Pit (2027-01-04, every 20 m band of every stage) then Demo Underground (stope by stope,
               the day after the pit plan ends), run to the end through the haulage engine (GeoOperate).
5. Production- grade-control drilling and model on the ore benches, weekly as-mined surveys, ore polygons,
               truck movements from the simulated plan (with day-to-day scatter), stockpile, mill feed,
               metallurgical balance and monthly F1 / F2 / F3 reconciliation (MineGeo).

The same ``demo_mine`` folder (this script, ``data/``, ``sites/``, ``results/``, README) sits in all three
repositories; each package installs only the files its own app opens. Coordinates are a local mine grid in metres
(LOCAL:MINE_GRID): the demo is not anywhere real. Fixed seeds: every run gives the same files.

Run (with MineGeo, GeoMinePlan and GeoOperate installed, or as sibling checkouts):

    python build_demo_mine.py [--out FOLDER] [--stage all|resource|design|haulage|production]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
for _repo in ("minegeo", "geomineplan", "geooperate"):          # sibling checkouts when not installed
    for _base in (HERE.parents[1], HERE.parents[2], HERE.parents[3]):
        _src = _base / _repo / "src"
        if _src.is_dir() and str(_src) not in sys.path:
            sys.path.append(str(_src))

from minegeo.blockmodel import composite, kriging, make_grid, parse_variogram  # noqa: E402
from minegeo.core.contract import validate  # noqa: E402
from minegeo.core.drillhole import add_xyz  # noqa: E402

CRS = "LOCAL:MINE_GRID"
NAME = "Demo Mine"
SEED = 2027


# =============================================================================================== 1 the deposit
def topography(cell: float = 5.0, size: float = 1200.0) -> tuple[float, float, float, np.ndarray]:
    """Ground before mining: a hill rising to the north-east (the GeoMinePlan demo hill). Returns x0, y0, cell, z."""
    rng = np.random.default_rng(7)
    n = int(size / cell) + 1
    xs = np.arange(n) * cell
    gx, gy = np.meshgrid(xs, xs)
    z = 400 + 0.04 * gx + 0.06 * gy + 25 * np.exp(-((gx - 800) ** 2 + (gy - 850) ** 2) / 2 / 180 ** 2)
    for _ in range(6):
        cx, cy, r, h = rng.uniform(0, size), rng.uniform(0, size), rng.uniform(80, 250), rng.uniform(-6, 8)
        z += h * np.exp(-((gx - cx) ** 2 + (gy - cy) ** 2) / 2 / r ** 2)
    return 0.0, 0.0, cell, z


_X0, _Y0, _CELL, _Z = topography()


def ground_at(x, y):
    """Ground RL before mining (bilinear on the 5 m grid)."""
    fx = np.clip((np.asarray(x, float) - _X0) / _CELL, 0, _Z.shape[1] - 1.001)
    fy = np.clip((np.asarray(y, float) - _Y0) / _CELL, 0, _Z.shape[0] - 1.001)
    i, j = np.floor(fx).astype(int), np.floor(fy).astype(int)
    tx, ty = fx - i, fy - j
    return (_Z[j, i] * (1 - tx) * (1 - ty) + _Z[j, i + 1] * tx * (1 - ty) + _Z[j + 1, i] * (1 - tx) * ty
            + _Z[j + 1, i + 1] * tx * ty)


DIP = np.radians(60.0)
LENS_X, LENS_Y, LENS_Z = 600.0, 600.0, 330.0      # lens centre: mid-plane dips 60 degrees east, strikes north


def lens_distance(x, y, z):
    """Signed distance to the lens mid-plane (m)."""
    return (np.asarray(x) - LENS_X) * np.sin(DIP) - (np.asarray(z) - LENS_Z) * np.cos(DIP)


_f = np.random.default_rng(3)
_K = _f.normal(size=(40, 3))
_K = _K / np.linalg.norm(_K, axis=1, keepdims=True) * (2 * np.pi / _f.uniform(12, 45, 40))[:, None]
_PH = _f.uniform(0, 2 * np.pi, 40)
PATCH_SD = 0.55


def patchiness(x, y, z):
    """Smooth random field (mean 0, sd about 1, ranges 12-45 m): grade patches between resource holes."""
    p = np.column_stack([np.ravel(x), np.ravel(y), np.ravel(z)])
    return (np.sqrt(2 / len(_PH)) * np.cos(p @ _K.T + _PH).sum(axis=1)).reshape(np.shape(x))


def true_au(x, y, z):
    """The 'true' gold grade (g/t): the lens (about 30 m thick, a shoot plunging down-dip) in low-grade host."""
    d = lens_distance(x, y, z)
    along = np.hypot(np.asarray(y) - LENS_Y, (np.asarray(z) - LENS_Z) / 1.3)
    lens = 3.5 * np.exp(-(d / 22.0) ** 2) * np.exp(-(along / 190.0) ** 2)
    return (lens + 0.03) * np.exp(PATCH_SD * patchiness(x, y, z) - PATCH_SD ** 2 / 2)


def ag_ratio(x, y, z):
    """Ag/Au ratio: 6 on average, higher to the south (a smooth trend)."""
    return 6.0 + 1.5 * np.tanh((LENS_Y - np.asarray(y)) / 150.0)


def domain_of(x, y, z):
    return np.where(np.abs(lens_distance(x, y, z)) < 25.0, "LENS", "HOST")


def density_of(x, y, z):
    """Oxide near surface (2.3 t/m3), fresh rock below (2.7)."""
    return np.where(np.asarray(z) > ground_at(x, y) - 20.0, 2.3, 2.7)


# =============================================================================================== 2 drilling + QAQC
CRM = pd.DataFrame([
    {"standard_id": "DM-STD-L", "grade": "Au_gpt", "certified": 0.52, "sd": 0.03},
    {"standard_id": "DM-STD-L", "grade": "Ag_gpt", "certified": 3.4, "sd": 0.25},
    {"standard_id": "DM-STD-M", "grade": "Au_gpt", "certified": 1.48, "sd": 0.06},
    {"standard_id": "DM-STD-M", "grade": "Ag_gpt", "certified": 9.6, "sd": 0.5},
    {"standard_id": "DM-STD-H", "grade": "Au_gpt", "certified": 4.95, "sd": 0.17},
    {"standard_id": "DM-STD-H", "grade": "Ag_gpt", "certified": 30.5, "sd": 1.3},
])


def drill(prefix: str, collars_xy: list[tuple[float, float]], depth: float, dip: float, azimuth: float, drift: float,
          hole_type: str, sample_m: float, rng: np.random.Generator, collar_z=None, start: str = "2025-03-01",
          per_day: int = 3) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Holes with collar, downhole survey and assays sampled from the true grade (plus sampling error)."""
    collars, surveys = [], []
    day0 = pd.Timestamp(start)
    for k, (x, y) in enumerate(collars_xy):
        h = f"{prefix}{k + 1:04d}"
        z = float(ground_at(x, y)) if collar_z is None else float(collar_z[k])
        collars.append({"hole_id": h, "x": round(float(x), 2), "y": round(float(y), 2), "z": round(z, 2), "depth": depth,
                        "crs": CRS, "azimuth": azimuth, "dip": dip, "hole_type": hole_type, "dataset": NAME,
                        "date_drilled": (day0 + pd.Timedelta(days=k // per_day)).date().isoformat()})
        step = 30.0 if depth > 30 else depth
        for d in np.arange(0, depth + 0.1, step):
            surveys.append({"hole_id": h, "depth": float(d), "azimuth": round(azimuth + drift * 0.4 * d / 100, 2),
                            "dip": round(max(-90.0, dip + drift * d / 100.0), 2)})
    collar, survey = pd.DataFrame(collars), pd.DataFrame(surveys)
    iv = pd.DataFrame([{"hole_id": c["hole_id"], "from_m": float(f), "to_m": float(min(f + sample_m, depth))}
                       for c in collars for f in np.arange(0, depth, sample_m)])
    iv, _ = add_xyz(iv, collar, survey)
    err = rng.lognormal(-0.4 ** 2 / 2, 0.4, len(iv))                     # unbiased sampling error
    au = true_au(iv.x, iv.y, iv.z) * err
    iv["sample_id"] = [f"{prefix}S{k + 1:06d}" for k in range(len(iv))]
    iv["domain"] = domain_of(iv.x, iv.y, iv.z)
    iv["Au_gpt"] = np.round(au, 3)
    iv["Ag_gpt"] = np.round(au * ag_ratio(iv.x, iv.y, iv.z) * rng.lognormal(0, 0.15, len(iv)), 2)
    above = iv.z > ground_at(iv.x, iv.y)                                 # (never: holes start at the ground)
    miss = (rng.random(len(iv)) < 0.012) | above
    iv.loc[miss, ["Au_gpt", "Ag_gpt"]] = np.nan
    return collar, survey, iv.drop(columns=["x", "y", "z"])


def qaqc_batches(assay: pd.DataFrame, prefix: str, rng: np.random.Generator, batch_size: int = 120,
                 fail: tuple[int, ...] = (), dirty: tuple[int, ...] = ()) -> pd.DataFrame:
    """Lab batches of the assays with inserted CRMs (1 in 25), blanks (1 in 40) and field duplicates (1 in 30).

    ``fail`` / ``dirty`` are batch numbers with one failed CRM / one contaminated blank (for the QAQC demo)."""
    rows = []
    ok = assay[assay.Au_gpt.notna()].reset_index(drop=True)
    crm_ids = CRM.standard_id.unique()
    cert = CRM.pivot(index="standard_id", columns="grade", values=["certified", "sd"])
    n = 0
    for b, start in enumerate(range(0, len(ok), batch_size), start=1):
        batch = f"{prefix}-WO{b:03d}"
        part = ok.iloc[start:start + batch_size]
        failed = dirtied = False
        for i, r in enumerate(part.itertuples(index=False), start=1):
            rows.append({"sample_id": r.sample_id, "batch": batch, "sample_type": "ORIG", "standard_id": "",
                         "parent_id": "", "Au_gpt": r.Au_gpt, "Ag_gpt": r.Ag_gpt})
            if i % 25 == 0:
                s = crm_ids[(i // 25 + b) % len(crm_ids)]
                c_au, s_au = cert.loc[s, ("certified", "Au_gpt")], cert.loc[s, ("sd", "Au_gpt")]
                c_ag, s_ag = cert.loc[s, ("certified", "Ag_gpt")], cert.loc[s, ("sd", "Ag_gpt")]
                au = c_au + rng.normal(0, s_au * 0.8)
                if b in fail and not failed:
                    au, failed = c_au + 3.4 * s_au, True
                n += 1
                rows.append({"sample_id": f"{prefix}Q{n:06d}", "batch": batch, "sample_type": "CRM", "standard_id": s,
                             "parent_id": "", "Au_gpt": round(au, 3), "Ag_gpt": round(c_ag + rng.normal(0, s_ag * 0.8), 2)})
            if i % 40 == 0:
                au = round(abs(rng.normal(0.004, 0.003)), 3)
                if b in dirty and not dirtied:
                    au, dirtied = 0.15, True
                n += 1
                rows.append({"sample_id": f"{prefix}Q{n:06d}", "batch": batch, "sample_type": "BLK", "standard_id": "",
                             "parent_id": "", "Au_gpt": au, "Ag_gpt": round(abs(rng.normal(0.1, 0.05)), 2)})
            if i % 30 == 0:
                n += 1
                rows.append({"sample_id": f"{prefix}Q{n:06d}", "batch": batch, "sample_type": "FDUP", "standard_id": "",
                             "parent_id": r.sample_id, "Au_gpt": round(r.Au_gpt * rng.lognormal(0, 0.18), 3),
                             "Ag_gpt": round(r.Ag_gpt * rng.lognormal(0, 0.14), 2)})
    return pd.DataFrame(rows)


# =============================================================================================== 3 resource model
BM_ORIGIN, BM_BLOCK, BM_COUNT = (300.0, 300.0, 150.0), (10.0, 10.0, 10.0), (60, 60, 33)   # = GeoMinePlan block box
VG_RES = "nugget=0.3; sph 0.45 60/45/12; sph 0.25 160/120/25"


def resource_stage(out: Path, log) -> dict:
    data, res = out / "data", out / "results"
    data.mkdir(parents=True, exist_ok=True); res.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    # resource holes: collared over and east of the lens, inclined -60 to the west across it
    xy = [(x, y) for y in np.arange(410.0, 791.0, 30.0) for x in np.arange(540.0, 801.0, 40.0)]
    c, s, a = drill("DMRD", xy, 260.0, -60.0, 270.0, 0.6, "DD", 2.0, rng)
    q = qaqc_batches(a, "DMRD", rng, fail=(4,), dirty=(9,))
    for name, df in {"resource_collar": c, "resource_survey": s, "resource_assay": a, "qaqc_assays": q,
                     "qaqc_certificates": CRM}.items():
        df.to_csv(data / f"{name}.csv", index=False)
    checks = []
    for t, df, col in (("collar", c, None), ("survey", s, c), ("interval", a, c)):
        iss = validate(df, t, col)
        checks.append((f"validate resource {t}", f"{len(df)} rows, {int((iss.level == 'error').sum()) if len(iss) else 0} errors"))
    comp, _ = composite(a, 2.0)
    comp, _ = add_xyz(comp, c, s)
    comp.to_csv(res / "resource_composites.csv", index=False)
    grid = make_grid(BM_ORIGIN, BM_BLOCK, BM_COUNT)
    grid["domain"] = domain_of(grid.x, grid.y, grid.z)
    grid["density"] = density_of(grid.x, grid.y, grid.z)
    near = (np.abs(lens_distance(grid.x, grid.y, grid.z)) < 70) & grid.y.between(330, 870)
    vg = parse_variogram(VG_RES, azimuth=0.0, dip=60.0, rake=90.0)
    est = kriging(grid[near], comp, vg, search_factor=1.0, max_samples=16, min_samples=4)
    bm = grid.copy()
    for g in ("Au_gpt", "Ag_gpt"):
        bm[g] = np.nan
        bm.loc[near, g] = est[g].values
    bm["Au_gpt"] = bm.Au_gpt.fillna(0.03).clip(lower=0).round(3)      # unestimated host: background grade
    bm["Ag_gpt"] = bm.Ag_gpt.fillna(0.2).clip(lower=0).round(2)
    bm["estimated"] = near & est.reindex(bm.index)["Au_gpt"].notna() if "Au_gpt" in est else False
    bm["true_Au_gpt"] = np.round(true_au(bm.x, bm.y, bm.z), 3)
    bm["below_ground"] = bm.z < ground_at(bm.x, bm.y)
    bm = bm[bm.below_ground].drop(columns=[k for k in ("ix", "iy", "iz", "below_ground") if k in bm]).reset_index(drop=True)
    bm.to_csv(data / "bm_resource.csv", index=False)
    lens = bm[bm.domain == "LENS"]
    t = lens.dx * lens.dy * lens.dz * lens.density
    for cut in (0.5, 1.0):
        m = lens.Au_gpt >= cut
        checks.append((f"resource model, LENS >= {cut} g/t", f"{t[m].sum() / 1e6:.2f} Mt at {np.average(lens.Au_gpt[m], weights=t[m]):.2f} g/t Au "
                       f"(true {np.average(lens.true_Au_gpt[m], weights=t[m]):.2f})"))
    log(f"resource: {len(c)} holes, {len(a)} samples, {len(q)} QAQC rows, {len(comp)} composites, "
        f"{int(near.sum())} blocks estimated")
    return {"collar": c, "survey": s, "assay": a, "blocks": bm, "checks": checks}


# =============================================================================================== 4 design + haulage
OP_START = "2027-01-04"


def _demo_builder():
    """GeoOperate's site builder for the pit / underground stages (tools/build_demos.py of the geooperate repo)."""
    import importlib.util
    for base in (HERE.parents[1], HERE.parents[2], HERE.parents[3]):
        f = base / "geooperate" / "tools" / "build_demos.py"
        if f.exists():
            spec = importlib.util.spec_from_file_location("go_build_demos", f)
            mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            return mod
    raise FileNotFoundError("geooperate/tools/build_demos.py not found (needs a geooperate checkout next to this one)")


def planning_project(blocks: pd.DataFrame):
    """The GeoMinePlan project of the Demo Mine: the demo hill, the kriged resource model, the pit design."""
    from geomineplan.project import demo_project
    p = demo_project()
    b = blocks[["x", "y", "z", "dx", "dy", "dz", "density"]].copy()
    b["au"] = blocks.Au_gpt.values
    b["ag"] = blocks.Ag_gpt.values
    b["domain"] = np.where(blocks.x < LENS_X, "west", "east")          # geotechnical domains of the design
    b["geology"] = blocks.domain.values
    p.blocks = b.reset_index(drop=True)
    p.name = NAME
    p.design.name = "Demo Mine pit"
    return p


def write_planning_project(out: Path, blocks: pd.DataFrame, log) -> Path:
    """The GeoMinePlan project folder of the Demo Mine (``geomineplan/``): block model, topography, YAML."""
    import yaml
    from geomineplan.project import design_to_dict
    d = out / "geomineplan"; d.mkdir(parents=True, exist_ok=True)
    p = planning_project(blocks)
    p.blocks.round(4).to_csv(d / "block_model.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    gx, gy = p.topo.mesh()
    pd.DataFrame({"x": gx.ravel(), "y": gy.ravel(), "z": p.topo.z.ravel()}).round(3).to_csv(d / "topography.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
    cfg = p.config
    plan = {"geotech": {k: dict(vars(v)) for k, v in cfg.geotech.items()},
            "commodities": [dict(vars(c)) for c in cfg.commodities],
            **{k: getattr(cfg, k) for k in ("mining_cost_ore", "mining_cost_waste", "mining_cost_per_bench", "processing_cost",
                                            "ga_cost", "dilution", "mining_recovery", "truck_width", "min_mining_width",
                                            "ramp_grade_max", "currency")}}
    doc = {"name": NAME, "inputs": {"topography": "topography.csv.gz", "blocks": "block_model.csv.gz"}, "plan": plan,
           "design": design_to_dict(p.design)}
    f = d / "project_demo_mine.yaml"
    f.write_text(f"# {NAME}: the shared synthetic demo of MineGeo, GeoMinePlan and GeoOperate (all numbers made up).\n"
                 "# Block model = the kriged resource model (au, ag g/t; domain = geotechnical west/east, geology = LENS/HOST).\n"
                 + yaml.safe_dump(doc, sort_keys=False, default_flow_style=None, width=120), encoding="utf-8")
    log(f"design: GeoMinePlan project {f.relative_to(out)} ({len(p.blocks)} blocks)")
    return f


def scan_words() -> list[str]:
    """Words a public-repo check flags (from a private file, never stored here): ``DEMO_MINE_SCAN_WORDS`` names a word
    file; otherwise a private ``_tools/scan_public_repo.py`` next to the repositories is used if there is one."""
    import os
    f = os.environ.get("DEMO_MINE_SCAN_WORDS")
    if f:
        return [w.strip().lower() for w in Path(f).read_text(encoding="utf-8").splitlines() if w.strip()]
    import ast
    import importlib.util
    for base in (HERE.parents[1], HERE.parents[2], HERE.parents[3]):
        s = base / "_tools" / "scan_public_repo.py"
        b = base / "_tools" / "build_geoscience_toolkit.py"
        if s.exists() and b.exists():                     # read the lists without running the scan
            spec = importlib.util.spec_from_file_location("_bgt", b)
            mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            node = next((n.value for n in ast.parse(s.read_text(encoding="utf-8")).body
                         if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "EXTRA"), None)
            extra = eval(compile(ast.Expression(node), str(s), "eval"), {"__builtins__": {}}) if node is not None else []
            return sorted({w.lower() for w in list(mod.BAN) + list(extra)})
    return []


def run_plan(site: dict, label: str, log, max_days: int = 300) -> dict:
    """Run the whole schedule to its end; set plan.days from the last finished block; return the full results."""
    from geooperate.runner import run
    cfg = site["config"]
    res = run(site, hours=max_days * 24, timeout=4 * 3600)       # stops when the plan is complete
    k = res["kpis"]
    done = [b for b in k["sequence"] if b["endH"] is not None]
    last = max(b["endH"] for b in done) if done else 0
    cfg["plan"]["days"] = int(np.ceil(last / 24)) + 2
    log(f"{label}: {len(done)}/{len(k['sequence'])} blocks in {last / 24:.1f} days, {k['tons'] / 1e3:,.0f} kt hauled "
        f"of {sum(r['tonnes'] for r in cfg['sequence']) / 1e3:,.0f} kt planned")
    return res


def haulage_stage(out: Path, blocks: pd.DataFrame, log) -> dict:
    import datetime as dt
    import json
    bd = _demo_builder()
    bd.START = OP_START
    sites = out / "sites"; sites.mkdir(parents=True, exist_ok=True)
    write_planning_project(out, blocks, log)
    p = planning_project(blocks)
    op = bd.open_pit(p)
    op["source"] = f"{NAME} (synthetic, no real data): open-pit stage"
    (sites / "demo_open_pit.json").write_text(json.dumps(op, separators=(",", ":")), encoding="utf-8")   # before the run
    op_res = run_plan(op, "open pit", log)
    start_ug = (dt.date.fromisoformat(OP_START) + dt.timedelta(days=op["config"]["plan"]["days"])).isoformat()
    ug = bd.underground(planning_project(blocks), op, bd._OP_CTX, start_ug)
    ug["source"] = f"{NAME} (synthetic, no real data): underground stage below the open pit"
    ug_res = run_plan(ug, "underground", log)
    words = scan_words()
    for site, res, f in ((op, op_res, "demo_open_pit"), (ug, ug_res, "demo_underground")):
        if words:                                         # re-encode terrain text that happens to spell a flagged word
            log(f"{f}: {bd.scrub(site, words)} terrain re-encoding(s)")
        (sites / f"{f}.json").write_text(json.dumps(site, separators=(",", ":")), encoding="utf-8")
        (out / "_work").mkdir(exist_ok=True)
        (out / "_work" / f"{f}_run.json").write_text(json.dumps({k: res[k] for k in ("kpis", "cycles", "blockLog")},
                                                                  separators=(",", ":")), encoding="utf-8")
    return {"op": op, "ug": ug, "op_res": op_res, "ug_res": ug_res, "ctx": bd._OP_CTX, "bd": bd, "project": p}


# =============================================================================================== 5 production
CUT_LG, CUT_HG = 0.5, 1.5                      # grade control: LG 0.5-1.5 g/t to the stockpile, HG >= 1.5 to the crusher
BAND = 20.0
OP_TRUCK, UG_TRUCK = 60.0, 30.0
LOSS, DIL, DIL_AU = 0.03, 0.06, 0.15           # ore loss and dilution at the face (dilution at 0.15 g/t)
VG_GC = "nugget=0.25; sph 0.5 30/22/8; sph 0.25 70/50/15"
ELEMENTS = [("Au", "g/t"), ("Ag", "g/t")]


def classify(au):
    return np.where(au >= CUT_HG, "HG", np.where(au >= CUT_LG, "LG", "Waste"))


def _t(bm, m=None):
    b = bm if m is None else bm[m]
    return (b.dx * b.dy * b.dz * b.density)


def _wavg(bm, m, col):
    t = _t(bm, m)
    g = bm.loc[m, col]
    return float((t * g).sum() / t.sum()) if t.sum() > 0 else np.nan


def stage_surfaces(h) -> tuple[list[np.ndarray], object]:
    """Ground and the three nested stage surfaces of the pit (the same designs as the haulage site)."""
    from geomineplan.design import build_pit_surface
    bd, p, topo = h["bd"], h["project"], h["ctx"]["topo"]
    designs = [bd.stage_design(p.design, 0.3, 425.0, "Stage 1"), bd.stage_design(p.design, 0.42, 410.0, "Stage 2"),
               bd.stage_design(p.design, 0.55, 395.0, "Ultimate pit")]
    surf = [np.asarray(topo.z, float)]
    for d in designs:
        s, _ = build_pit_surface(d, topo)
        surf.append(np.where(np.isfinite(s.z), np.minimum(s.z, surf[-1]), surf[-1]))
    return surf, topo


def block_progress(res: dict, t_end_h: np.ndarray) -> dict[str, np.ndarray]:
    """Tonnes mined of each schedule block by each time (h): from the simulated cycles and the block log."""
    seq = res["kpis"]["sequence"]
    spans: dict[str, list] = {}
    for b in seq:
        if b["startH"] is not None:
            spans.setdefault(b["digger"], []).append((b["startH"], b["endH"] if b["endH"] is not None else 1e9, b["block"]))
    for v in spans.values():
        v.sort()
    tons: dict[str, list] = {b["block"]: [] for b in seq}
    for c in res["cycles"]:
        th = c["t"] / 3600.0
        for s0, s1, blk in spans.get(c.get("loader"), ()):
            if s0 <= th <= s1 + 0.25:
                tons[blk].append((th, c["tons"])); break
    out = {}
    for blk, lst in tons.items():
        a = np.array(lst) if lst else np.zeros((0, 2))
        out[blk] = np.array([a[a[:, 0] <= t, 1].sum() for t in t_end_h]) if len(a) else np.zeros(len(t_end_h))
    return out


def production_stage(out: Path, r: dict, h: dict, log) -> list[tuple[str, str]]:
    import datetime as dt

    from openpyxl import load_workbook
    from shapely.geometry import box
    from shapely.ops import unary_union

    from minegeo.production import metallurgical_balance, mill_stage, read_template, template_columns, write_template
    from minegeo.reconciliation import reconcile
    from minegeo.stockpile import run_ledger
    from minegeo.survey import deplete_between_surfaces, deplete_fraction

    data, res_dir = out / "data", out / "results"
    rng = np.random.default_rng(SEED + 1)
    checks: list[tuple[str, str]] = []
    bm_res = r["blocks"]
    op, op_res = h["op"], h["op_res"]
    surf, topo = stage_surfaces(h)
    ny, nx = topo.z.shape
    gx = topo.x0 + np.arange(nx) * topo.cell; gy = topo.y0 + np.arange(ny) * topo.cell
    pit = surf[-1] < surf[0] - 0.3
    jj, ii = np.nonzero(pit)
    j0, j1, i0, i1 = max(jj.min() - 8, 0), min(jj.max() + 8, ny - 1), max(ii.min() - 8, 0), min(ii.max() + 8, nx - 1)
    sub = (slice(j0, j1 + 1, 2), slice(i0, i1 + 1, 2))                  # survey points every 5 m over the pit

    def surface_df(z):
        X, Y = np.meshgrid(gx[sub[1]], gy[sub[0]])
        return pd.DataFrame({"x": X.ravel(), "y": Y.ravel(), "z": np.round(z[sub].ravel(), 2)})

    # schedule bands of the pit: stage k, band floor RL r, blocks "S{k}-{r}-W/O"
    seq = op["config"]["sequence"]
    bands = sorted({(int(b["block"].split("-")[0][1:]), int(b["block"].split("-")[1])) for b in seq}, key=lambda t: (t[0], -t[1]))
    tot = {b["block"]: b["tonnes"] for b in seq}
    weeks = int(np.ceil(op["config"]["plan"]["days"] / 7))
    t_end = np.array([7 * 24 * (w + 1) for w in range(weeks)], float)
    prog = block_progress(op_res, t_end)
    footprint = [None] + [surf[k] < surf[k - 1] - 0.3 for k in range(1, 4)]

    def surface_at(w):                                                  # as mined at the end of week w (0 = before)
        z = surf[0].copy()
        if w == 0:
            return z
        for k, rl in bands:
            ids = [f"S{k}-{rl}-W", f"S{k}-{rl}-O"]
            T = sum(tot.get(i, 0) for i in ids)
            if not T:
                continue
            f = min(1.0, sum(prog[i][w - 1] for i in ids if i in prog) / T)
            if f <= 0:
                continue
            target = np.maximum(surf[k], rl + BAND - f * BAND)
            z = np.where(footprint[k], np.minimum(z, target), z)
        return z

    surfaces = [surface_df(surface_at(w)) for w in range(weeks + 1)]
    for w, s in enumerate(surfaces):
        s.to_csv(data / f"op_survey_week{w}.csv", index=False)
    log(f"production: {weeks + 1} weekly pit surveys ({len(surfaces[0])} points each)")

    # grade-control drilling on every band with ore: vertical holes on a 5 m grid over the ore envelope
    gc_holes = []
    for k, rl in bands:
        if f"S{k}-{rl}-O" not in tot:
            continue
        top = rl + BAND
        inb = (bm_res.z < top) & (bm_res.z >= rl) & (bm_res.Au_gpt >= CUT_LG)
        if not inb.any():
            continue
        X, Y = np.meshgrid(np.arange(bm_res.x[inb].min() - 15, bm_res.x[inb].max() + 15.1, 5.0),
                           np.arange(bm_res.y[inb].min() - 15, bm_res.y[inb].max() + 15.1, 5.0))
        pts = np.column_stack([X.ravel(), Y.ravel()])
        bxy = bm_res.loc[inb, ["x", "y"]].to_numpy()
        dmin = np.min(np.hypot(pts[:, None, 0] - bxy[None, :, 0], pts[:, None, 1] - bxy[None, :, 1]), axis=1)
        z_band = surf[k][np.clip(((pts[:, 1] - topo.y0) / topo.cell).astype(int), 0, ny - 1),
                         np.clip(((pts[:, 0] - topo.x0) / topo.cell).astype(int), 0, nx - 1)]
        keep = (dmin <= 12.0) & (z_band < top)                          # inside the stage, over the ore
        for (x, y) in pts[keep]:
            gc_holes.append((k, rl, float(x), float(y), float(top)))
    gc_xy = [(x, y) for _, _, x, y, _ in gc_holes]
    gc_z = [t for *_, t in gc_holes]
    gcc, gcs, gca = drill("DMGC", gc_xy, 22.0, -90.0, 0.0, 0.0, "RC", 2.0, rng, collar_z=gc_z, start="2026-12-01", per_day=40)
    gcc["bench"] = [f"S{k}-{rl}" for k, rl, *_ in gc_holes]
    qg = qaqc_batches(gca, "DMGC", rng, batch_size=200, fail=(7,), dirty=(15,))
    for name, df in {"gc_collar": gcc, "gc_survey": gcs, "gc_assay": gca}.items():
        df.to_csv(data / f"{name}.csv", index=False)
    pd.concat([pd.read_csv(data / "qaqc_assays.csv"), qg]).to_csv(data / "qaqc_assays.csv", index=False)
    gcomp, _ = composite(gca, 2.0)
    gcomp, _ = add_xyz(gcomp, gcc, gcs)
    gcomp.to_csv(res_dir / "gc_composites.csv", index=False)
    # GC model: 5 m blocks over each band's ore envelope
    parts = []
    vg = parse_variogram(VG_GC, azimuth=0.0, dip=60.0, rake=90.0)
    for (k, rl) in sorted({(k, rl) for k, rl, *_ in gc_holes}):
        hs = gcc[gcc.bench == f"S{k}-{rl}"]
        g = make_grid((hs.x.min() - 5, hs.y.min() - 5, float(rl)), (5.0, 5.0, 5.0),
                      (int((hs.x.max() - hs.x.min()) / 5) + 3, int((hs.y.max() - hs.y.min()) / 5) + 3, 4))
        g["domain"] = domain_of(g.x, g.y, g.z); g["density"] = density_of(g.x, g.y, g.z)
        g = g[g.z < ground_at(g.x, g.y)]
        loc = gcomp[gcomp.hole_id.isin(hs.hole_id)]
        e = kriging(g, loc, vg, search_factor=1.0, max_samples=12, min_samples=3)
        e["band"] = f"S{k}-{rl}"
        parts.append(e)
    bm_gc = pd.concat(parts, ignore_index=True).drop(columns=["ix", "iy", "iz"], errors="ignore")
    bm_gc = bm_gc.drop_duplicates(["x", "y", "z"]).reset_index(drop=True)
    bm_gc["Au_gpt"] = bm_gc.Au_gpt.round(3); bm_gc["Ag_gpt"] = bm_gc.Ag_gpt.round(2)
    bm_gc["class"] = classify(bm_gc.Au_gpt.fillna(0))
    bm_gc["true_Au_gpt"] = np.round(true_au(bm_gc.x, bm_gc.y, bm_gc.z), 3)
    bm_gc.to_csv(data / "bm_gc.csv", index=False)
    bm_res = bm_res.copy(); bm_res["class"] = classify(bm_res.Au_gpt)
    log(f"production: {len(gcc)} GC holes on {len(parts)} benches, {len(gca)} samples, {len(bm_gc)} GC blocks")
    checks.append(("grade-control drilling", f"{len(gcc)} holes (5 m grid, 22 m) on {len(parts)} ore benches, {len(gca)} samples"))

    # weekly depletion: ore polygons from the GC model, resource / GC / true ore per week
    true_bm = bm_res.assign(Au_gpt=bm_res.true_Au_gpt)
    polys, opw = [], []
    for w in range(1, weeks + 1):
        b4, af = surfaces[w - 1], surfaces[w]
        m_gc = deplete_between_surfaces(bm_gc, b4, af)
        mined = bm_gc[m_gc]
        for (rl, cls), cells in mined[mined["class"] != "Waste"].groupby([mined.z - 2.5, "class"]):
            shapes = unary_union([box(c.x - 2.5, c.y - 2.5, c.x + 2.5, c.y + 2.5) for c in cells.itertuples()])
            for n, g in enumerate(list(shapes.geoms) if hasattr(shapes, "geoms") else [shapes], 1):
                inside = cells[[g.contains(box(c.x - 2, c.y - 2, c.x + 2, c.y + 2)) for c in cells.itertuples()]]
                t = float(_t(inside).sum())
                if t <= 0:
                    continue
                polys.append({"polygon_id": f"OP-W{w:02d}-RL{rl:.0f}-{cls}-{n:02d}", "bench": f"RL{rl:.0f}",
                              "material_class": cls, "wkt": g.wkt, "crs": CRS, "status": "approved",
                              "approved_by": "Demo geologist", "week": w, "tonnes": round(t, 1),
                              "Au_gpt": round(float((inside.Au_gpt * _t(inside)).sum() / t), 3),
                              "Ag_gpt": round(float((inside.Ag_gpt * _t(inside)).sum() / t), 3)})
        # tonnes and grades from the part of each block mined this week (partial blocks), not centre tests
        f_res, f_gc = deplete_fraction(bm_res, b4, af), deplete_fraction(bm_gc, b4, af)
        row = {"week": w, "mined_t": float((_t(bm_res) * f_res).sum())}
        for lab, bm, f in (("res", bm_res, f_res), ("gc", bm_gc, f_gc), ("true", true_bm, f_res)):
            tt = _t(bm) * f
            for cls, mm in (("ore", bm.Au_gpt >= CUT_LG), ("hg", bm.Au_gpt >= CUT_HG),
                            ("lg", (bm.Au_gpt >= CUT_LG) & (bm.Au_gpt < CUT_HG))):
                T = float(tt[mm].sum())
                row[f"{lab}_{cls}_t"] = T
                row[f"{lab}_{cls}_Au"] = float((tt[mm] * bm.Au_gpt[mm]).sum() / T) if T > 0 else np.nan
                if lab != "true":
                    row[f"{lab}_{cls}_Ag"] = float((tt[mm] * bm.Ag_gpt[mm]).sum() / T) if T > 0 else np.nan
        opw.append(row)
    polygons = pd.DataFrame(polys)
    polygons.to_csv(data / "ore_polygons.csv", index=False)
    opw = pd.DataFrame(opw)
    opw.round(4).to_csv(res_dir / "op_weekly.csv", index=False)
    checks.append(("ore polygons", f"{len(polygons)} polygons over {weeks} weeks"))

    # underground: stopes with resource-model grade, mined per day from the simulation
    ug, ug_res = h["ug"], h["ug_res"]
    ox, oy = ug["origin"]
    st_rows = []
    for s in ug["design"]["stopes"]:
        cx, cy = s["x"] + ox, s["y"] + oy
        a = np.radians(90 - s["strike"])
        u = (bm_res.x - cx) * np.cos(a) + (bm_res.y - cy) * np.sin(a)
        v = -(bm_res.x - cx) * np.sin(a) + (bm_res.y - cy) * np.cos(a)
        inside = (np.abs(u) <= s["length"] / 2 + 5) & (np.abs(v) <= s["width"] / 2 + 5) & (np.abs(bm_res.z - s["z"]) <= s["height"] / 2)
        st_rows.append({"stope": s["name"], "x": round(cx, 1), "y": round(cy, 1), "z": s["z"], "length": s["length"],
                        "width": s["width"], "height": s["height"], "strike": s["strike"],
                        "Au_gpt": round(_wavg(bm_res, inside, "Au_gpt"), 3) if inside.any() else np.nan,
                        "Ag_gpt": round(_wavg(bm_res, inside, "Ag_gpt"), 2) if inside.any() else np.nan,
                        "true_Au_gpt": round(_wavg(true_bm, inside, "Au_gpt"), 3) if inside.any() else np.nan})
    stopes = pd.DataFrame(st_rows)
    ug_tons = {b["block"]: b["tonnes"] for b in ug["config"]["sequence"]}
    stopes["design_t"] = stopes.stope.map(ug_tons)
    stopes.to_csv(data / "ug_stopes.csv", index=False)

    # movements: haulage pattern from the simulation, quantities and classes from grade control
    op0, ug0 = pd.Timestamp(OP_START), pd.Timestamp(ug["config"]["plan"]["startDate"])
    clock0 = op["config"].get("startClock", 6 * 3600)

    def day_of(t0, tsec):
        c = clock0 + tsec
        return (t0 + pd.Timedelta(days=int(c // 86400) - (1 if (c / 3600) % 24 < 6 else 0))).normalize()

    cyc = pd.DataFrame(op_res["cycles"])
    cyc["date"] = [day_of(op0, t) for t in cyc.t]
    cyc["week"] = np.minimum((cyc.t // (7 * 86400)).astype(int) + 1, weeks)
    mv = []
    for w, g in cyc.groupby("week"):
        wk = opw[opw.week == w].iloc[0]
        ore_d = g[g.material == "Ore"].groupby("date").tons.sum()
        all_d = g.groupby("date").tons.sum()
        sh = ore_d / ore_d.sum() if ore_d.sum() > 0 else all_d / all_d.sum()
        for cls, dest_t, dest in (("HG", "Crusher", "CR01"), ("LG", "Stockpile", "SP-LG")):
            T, au, ag = wk[f"gc_{cls.lower()}_t"], wk[f"gc_{cls.lower()}_Au"], wk[f"gc_{cls.lower()}_Ag"]
            if not T or np.isnan(au):
                continue
            for d, f in sh.items():
                t_act = T * f * (1 - LOSS) * (1 + DIL) * rng.lognormal(0, 0.03)
                loads = max(1, round(t_act / OP_TRUCK))
                mv.append({"date": d.date(), "shift": "Day", "source_type": "Bench", "source_id": f"OP-W{w:02d}-{cls}",
                           "destination_type": dest_t, "destination_id": dest, "material_class": cls, "loads": loads,
                           "tonnes_basis": "Truck factor", "tonnes_dry": loads * OP_TRUCK, "truck_id": "OP fleet",
                           "comment": f"polygons OP-W{w:02d}-*-{cls}",
                           "_au": (au * (1 - LOSS) + DIL_AU * DIL) / ((1 - LOSS) * (1 + DIL)), "_ag": ag / (1 + DIL)})
        ore_act = sum(m_["tonnes_dry"] for m_ in mv if m_["source_id"].startswith(f"OP-W{w:02d}-"))
        waste_w = max(0.0, g.tons.sum() - ore_act)
        for d, t_ in all_d.items():
            loads = round(waste_w * t_ / all_d.sum() / OP_TRUCK)
            if loads:
                mv.append({"date": d.date(), "shift": "Day", "source_type": "Bench", "source_id": f"OP-W{w:02d}-Waste",
                           "destination_type": "Waste dump", "destination_id": "WD01", "material_class": "Waste",
                           "loads": loads, "tonnes_basis": "Truck factor", "tonnes_dry": loads * OP_TRUCK, "truck_id": "OP fleet"})
    ucyc = pd.DataFrame(ug_res["cycles"])
    ucyc["date"] = [day_of(ug0, t) for t in ucyc.t]
    spans = sorted((b["startH"], b["endH"] or 1e9, b["digger"], b["block"]) for b in ug_res["kpis"]["sequence"] if b["startH"] is not None)
    ucyc["stope"] = [next((blk for s0, s1, dg, blk in spans if dg == c.loader and s0 <= c.t / 3600 <= s1 + 0.25), None)
                     for c in ucyc.itertuples()]
    sg = stopes.set_index("stope")
    for (d, sname), g in ucyc.dropna(subset=["stope"]).groupby(["date", "stope"]):
        au, ag = sg.loc[sname, "Au_gpt"], sg.loc[sname, "Ag_gpt"]
        au_d = (au + 0.1 * DIL_AU) / 1.1                                 # 10 % stope dilution
        cls = "HG" if au_d >= CUT_HG else ("LG" if au_d >= CUT_LG else "Waste")
        loads = len(g)
        mv.append({"date": d.date(), "shift": "Day", "source_type": "Stope", "source_id": sname,
                   "destination_type": "Crusher" if cls == "HG" else ("Stockpile" if cls == "LG" else "Waste dump"),
                   "destination_id": "CR01" if cls == "HG" else ("SP-LG" if cls == "LG" else "WD01"), "material_class": cls,
                   "loads": loads, "tonnes_basis": "Truck factor", "tonnes_dry": loads * UG_TRUCK, "truck_id": "UG fleet",
                   "_au": au_d, "_ag": ag / 1.1})
    mvdf = pd.DataFrame(mv).sort_values(["date", "source_type", "source_id"]).reset_index(drop=True)

    # stockpile SP-LG: everything in is reclaimed to the mill the next day; a monthly survey of the pile
    sp, pending = [], {}
    for d, g in mvdf[mvdf.destination_id == "SP-LG"].groupby("date"):
        t = g.tonnes_dry.sum(); au = (g.tonnes_dry * g._au).sum() / t; ag = (g.tonnes_dry * g._ag).sum() / t
        sp.append({"date": d, "stockpile_id": "SP-LG", "movement": "IN", "counterpart_id": "Mine", "material_class": "LG",
                   "tonnes_dry": t, "Au_gpt": round(au, 3), "Ag_gpt": round(ag, 3)})
        pending[d + dt.timedelta(days=1)] = t * 0.85                     # the plant takes 85 %, the pile grows a little
    for d, t in sorted(pending.items()):
        sp.append({"date": d, "stockpile_id": "SP-LG", "movement": "OUT", "counterpart_id": "CR01", "material_class": "LG",
                   "tonnes_dry": round(t, 1)})
    spdf = pd.DataFrame(sp).sort_values(["date", "movement"]).reset_index(drop=True)
    spdf["volume_m3"] = np.nan; spdf["density_t_m3"] = np.nan
    tmp = spdf.assign(row=range(len(spdf)), date=pd.to_datetime(spdf.date))
    led_tmp, _ = run_ledger(tmp)
    month_ends = sorted({(pd.Timestamp(d) + pd.offsets.MonthEnd(0)).date() for d in spdf.date})
    for me in month_ends:
        bal = led_tmp[pd.to_datetime(led_tmp.date) <= pd.Timestamp(me)].balance_t
        if len(bal):
            spdf.loc[len(spdf)] = {"date": me, "stockpile_id": "SP-LG", "movement": "SURVEY",
                                   "volume_m3": round(float(bal.iloc[-1]) * rng.normal(1, 0.02) / 2.0, 1), "density_t_m3": 2.0}
    spdf = spdf.sort_values(["date"], kind="stable").reset_index(drop=True)

    # mill feed: direct HG (pit and stopes) + SP-LG reclaim at the ledger grade; head grade 3 % low, moisture 4 %
    mill = []
    outs = led_tmp[led_tmp.movement == "OUT"].assign(d=lambda x: pd.to_datetime(x.date).dt.date)
    for d, g in mvdf[mvdf.destination_id == "CR01"].groupby("date"):
        for src, part in (("OP", g[g.source_type == "Bench"]), ("UG", g[g.source_type == "Stope"])):
            if part.empty:
                continue
            t = part.tonnes_dry.sum(); au = (part.tonnes_dry * part._au).sum() / t; ag = (part.tonnes_dry * part._ag).sum() / t
            mill.append({"date": d, "shift": "Day", "feed_source": src, "tonnes_wet": round(t / 0.96, 1), "moisture_pct": 4.0,
                         "operating_hours": 20.0, "sample_id": f"HF-{d:%y%m%d}-{src}",
                         "Au_gpt": round(au * 0.97 * rng.lognormal(0, 0.03), 3), "Ag_gpt": round(ag * 0.98 * rng.lognormal(0, 0.03), 3)})
    for o in outs.itertuples():
        mill.append({"date": o.d, "shift": "Night", "feed_source": "SP-LG", "tonnes_dry": float(-o.change_t),
                     "operating_hours": 4.0, "sample_id": f"HF-{o.d:%y%m%d}-SP",
                     "Au_gpt": round(float(o.Au_gpt_applied) * 0.97, 3), "Ag_gpt": round(float(o.Ag_gpt_applied) * 0.98, 3)})
    mfdf = pd.DataFrame(mill).sort_values(["date", "shift"]).reset_index(drop=True)
    mfdf["_t"] = mfdf.tonnes_dry.fillna(mfdf.tonnes_wet * (1 - mfdf.moisture_pct / 100))
    mfdf["_m"] = [f"{pd.Timestamp(d):%Y-%m}" for d in mfdf.date]

    # metallurgical balance per month: 3 % mass pull to concentrate, Au 90 %, Ag 80 %
    mb = []
    for mo, g in mfdf.groupby("_m"):
        s = pd.Timestamp(mo + "-01").date(); e = (pd.Timestamp(mo + "-01") + pd.offsets.MonthEnd(0)).date()
        t = g._t.sum(); au = (g._t * g.Au_gpt).sum() / t; ag = (g._t * g.Ag_gpt).sum() / t; ct = 0.03 * t
        doc = f"Demo plant report {mo}"
        mb += [{"period_start": s, "period_end": e, "stream": "Feed", "tonnes_dry": round(t, 1), "Au_gpt": round(au, 3),
                "Ag_gpt": round(ag, 2), "source_document": doc},
               {"period_start": s, "period_end": e, "stream": "Concentrate", "product": "Au-Ag concentrate",
                "tonnes_dry": round(ct, 1), "Au_gpt": round(au * t * 0.90 / ct, 2), "Ag_gpt": round(ag * t * 0.80 / ct, 1),
                "source_document": doc},
               {"period_start": s, "period_end": e, "stream": "Tailings", "tonnes_dry": round(t - ct, 1),
                "Au_gpt": round(au * t * 0.10 / (t - ct) * rng.normal(1, 0.01), 3),
                "Ag_gpt": round(ag * t * 0.20 / (t - ct) * rng.normal(1, 0.01), 3), "source_document": doc}]

    def fill(table, rows, path):
        write_template(table, path, elements=ELEMENTS)
        wb = load_workbook(path); ws, heads = wb["Data"], template_columns(table, ELEMENTS)
        for i, row in enumerate(rows, 2):
            for j, hd in enumerate(heads, 1):
                v = row.get(hd)
                if v is not None and not (isinstance(v, float) and np.isnan(v)):
                    ws.cell(i, j, v)
        wb.save(path)

    fill("movements", mvdf.drop(columns=["_au", "_ag"]).to_dict("records"), data / "demo_movements.xlsx")
    fill("stockpile", spdf.to_dict("records"), data / "demo_stockpile.xlsx")
    fill("mill_feed", mfdf.drop(columns=["_t", "_m"]).to_dict("records"), data / "demo_mill_feed.xlsx")
    fill("met_balance", mb, data / "demo_met_balance.xlsx")
    chk = {t: read_template(data / f"demo_{t}.xlsx") for t in ("movements", "stockpile", "mill_feed", "met_balance")}
    for t, c in chk.items():
        lv = c.issues.level.value_counts().to_dict() if len(c.issues) else {}
        checks.append((f"template {t}", f"{len(c.data)} rows, {len(c.ready)} ready, {len(c.held)} held, issues {lv or 'none'}"))
    ledger, lissues = run_ledger(chk["stockpile"].ready)
    ledger.to_csv(res_dir / "stockpile_ledger.csv", index=False)
    bal, _ = metallurgical_balance(chk["met_balance"].ready)
    bal.to_csv(res_dir / "met_balance_recovery.csv", index=False)

    # monthly reconciliation of the pit: resource model, GC model, true grade, mined (movements), mill (OP + SP)
    opw["month"] = [f"{(op0 + pd.Timedelta(days=7 * w - 1)):%Y-%m}" for w in opw.week]
    stages = []
    mvop = mvdf[(mvdf.source_type == "Bench") & (mvdf.material_class != "Waste")].copy()
    mvop["month"] = [f"{pd.Timestamp(d):%Y-%m}" for d in mvop.date]
    for mo, g in opw.groupby("month"):
        for lab, stage in (("res", "resource_model"), ("gc", "gc_model"), ("true", "true_grade")):
            t = g[f"{lab}_ore_t"].sum()
            if t <= 0:
                continue
            stages.append({"period": mo, "stage": stage, "dry_t": t,
                           "Au_gpt": float((g[f"{lab}_ore_t"] * g[f"{lab}_ore_Au"].fillna(0)).sum() / t),
                           "Ag_gpt": float((g[f"{lab}_ore_t"] * g[f"{lab}_ore_Ag"].fillna(0)).sum() / t) if lab != "true" else np.nan})
        m_ = mvop[mvop.month == mo]
        if len(m_):
            stages.append({"period": mo, "stage": "mined", "dry_t": m_.tonnes_dry.sum(),
                           "Au_gpt": float((m_.tonnes_dry * m_._au).sum() / m_.tonnes_dry.sum()),
                           "Ag_gpt": float((m_.tonnes_dry * m_._ag).sum() / m_.tonnes_dry.sum())})
    ready = chk["mill_feed"].ready
    mrow = mill_stage(ready, freq="M")
    mrow = mrow[ready.feed_source.isin(["OP", "SP-LG"]).to_numpy()].copy()
    mrow["period"] = [str(p_) for p_ in mrow.period]
    st = pd.concat([pd.DataFrame(stages), mrow[mrow.period.isin({s_["period"] for s_ in stages})]], ignore_index=True)
    st.round(4).to_csv(res_dir / "recon_stages.csv", index=False)
    rc = reconcile(st, {"Au_gpt": "g/t", "Ag_gpt": "g/t"},
                   {"F1": ("gc_model", "resource_model"), "F2": ("mill", "gc_model"), "F3": ("mill", "resource_model"),
                    "MCF": ("mined", "gc_model"), "GC_vs_true": ("gc_model", "true_grade"),
                    "RES_vs_true": ("resource_model", "true_grade")})
    for c_ in ("reference_metal", "actual_metal"):                     # metal in kg (grams read like coordinates)
        rc[c_] = rc[c_] / 1000.0
    rc["metal_unit"] = "kg"
    rc.round(4).to_csv(res_dir / "recon_factors.csv", index=False)
    tot_f = rc[(rc.grade == "Au_gpt") & (rc.period.astype(str) == "ALL")]
    for _, x in tot_f.iterrows():
        checks.append((f"reconciliation {x.factor} (Au, all months)",
                       f"tonnes {x.tonnage_factor:.2f}, grade {x.grade_factor:.2f}, metal {x.metal_factor:.2f}"))
    checks.append(("movements", f"{len(mvdf)} rows, {mvdf.tonnes_dry.sum() / 1e6:.2f} Mt from {mvdf.date.min()} to {mvdf.date.max()}"))

    # block grades in the haulage plans (resource model): each pit band's ore / waste part, each stope
    import json
    from geomineplan.grid import Grid
    cut = float(op.get("design", {}).get("cutoff", 0.34))
    S = [Grid(topo.x0, topo.y0, topo.cell, s_) for s_ in surf]
    bx, by, bz = bm_res.x.to_numpy(), bm_res.y.to_numpy(), bm_res.z.to_numpy()
    tt = (bm_res.dx * bm_res.dy * bm_res.dz * bm_res.density).to_numpy()
    for row in op["config"]["sequence"]:
        k_, rl_, mat_ = row["block"].split("-")
        k_, rl_ = int(k_[1:]), float(rl_)
        above, below = h["bd"].lookup(S[k_ - 1], bx, by), h["bd"].lookup(S[k_], bx, by)
        sel = (bz >= below) & (bz < above) & (bz >= rl_) & (bz < rl_ + BAND)
        sel &= (bm_res.Au_gpt.to_numpy() >= cut) if mat_ == "O" else (bm_res.Au_gpt.to_numpy() < cut)
        if sel.any():
            row["grades"] = {g: round(float(np.average(bm_res[g].to_numpy()[sel], weights=tt[sel])), 3) for g in ("Au_gpt", "Ag_gpt")}
    sg_ = stopes.set_index("stope")
    for row in ug["config"]["sequence"]:
        if row["block"] in sg_.index and pd.notna(sg_.loc[row["block"], "Au_gpt"]):
            row["grades"] = {"Au_gpt": float(sg_.loc[row["block"], "Au_gpt"]), "Ag_gpt": float(sg_.loc[row["block"], "Ag_gpt"])}
    for site_, f_ in ((op, "demo_open_pit"), (ug, "demo_underground")):
        (out / "sites" / f"{f_}.json").write_text(json.dumps(site_, separators=(",", ":")), encoding="utf-8")
    ore_rows = [r_ for r_ in op["config"]["sequence"] if r_["material"] == "Ore" and r_.get("grades")]
    if ore_rows:
        T_ = sum(r_["tonnes"] for r_ in ore_rows)
        checks.append(("plan grades", f"open-pit ore {T_ / 1e6:.2f} Mt at {sum(r_['tonnes'] * r_['grades']['Au_gpt'] for r_ in ore_rows) / T_:.2f} g/t Au "
                       f"(resource model); {sum(1 for r_ in ug['config']['sequence'] if r_.get('grades'))} stopes with grades"))
    log(f"production: {len(mvdf)} movement rows, {len(spdf)} stockpile rows, {len(mfdf)} mill rows, {len(mb)} balance rows")
    return checks


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(HERE), help="demo_mine folder to write (default: next to this script)")
    ap.add_argument("--stage", default="all", choices=["all", "resource", "haulage", "production"],
                    help="production = reuse the sites and plan runs already in --out")
    a = ap.parse_args(argv)
    out = Path(a.out)
    r = resource_stage(out, print)
    checks = list(r["checks"])
    if a.stage == "resource":
        h = None
    elif a.stage == "production":
        import json
        bd = _demo_builder(); p = planning_project(r["blocks"])
        h = {"bd": bd, "project": p, "ctx": {"topo": bd.fine_topo(p)}}
        for k, f in (("op", "demo_open_pit"), ("ug", "demo_underground")):
            h[k] = json.loads((out / "sites" / f"{f}.json").read_text(encoding="utf-8"))
            h[k + "_res"] = json.loads((out / "_work" / f"{f}_run.json").read_text(encoding="utf-8"))
    else:
        h = haulage_stage(out, r["blocks"], print)
    if h is not None and a.stage != "haulage":
        checks += production_stage(out, r, h, print)
    report = [f"# {NAME} - build check", "", "Synthetic data only (fixed seeds). Made by build_demo_mine.py.", "",
              "| Step | Result |", "|---|---|"] + [f"| {k} | {v} |" for k, v in checks]
    (out / "results").mkdir(parents=True, exist_ok=True)
    (out / "results" / "demo_mine_check.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    if out.resolve() != HERE.resolve():                 # the folder carries its own README and builder
        import shutil
        for f in ("README.md", "build_demo_mine.py"):
            if (HERE / f).exists():
                shutil.copyfile(HERE / f, out / f)
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
