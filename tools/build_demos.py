"""Build the two public demo sites from GeoMinePlan's synthetic project (no real data anywhere).

    python tools/build_demos.py            # writes src/geooperate/examples/demo_open_pit.json and demo_underground.json

Open pit: GeoMinePlan demo hill and block model, three nested pushbacks to the designed ultimate pit (10 m benches,
20 m ramp at 10 %), a waste dump with lifts and an access ramp, ROM pad + crusher, workshop, routed haul roads, and
a schedule of every 20 m band of every stage (waste to the dump, ore to the crusher) to the ultimate pit.

Underground: the next stage of the open pit. Same ground and origin as mined (ultimate pit + waste dump), the portal
on the deepest pit face, a 1:7 spiral decline (single lane, passing bays) to the lens below the pit's crown pillar, a
footwall drive and crosscut per level, GeoMinePlan's stopes, the open pit's haul road to the same crusher and
workshop, and a stope-by-stope schedule (two LHDs, bottom-up per level, each stope after the one below it) that
starts the day after the open-pit plan ends and runs until the stopes are exhausted.

Each schedule is run to its end through the engine (geooperate.runner) and the plan length set from that run.
Needs GeoMinePlan (pip install geomineplan, or a sibling checkout) and a JavaScript engine for the check run.
"""
from __future__ import annotations

import copy
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "src"))
try:                                                   # sibling checkout when GeoMinePlan is not installed
    import geomineplan  # noqa: F401
except ImportError:
    sys.path.insert(0, str(REPO.parent / "geomineplan" / "src"))

from geomineplan import development as D  # noqa: E402
from geomineplan import stope as ST  # noqa: E402
from geomineplan.design import PitDesign, build_pit_surface  # noqa: E402
from geomineplan.grid import Grid  # noqa: E402
from geomineplan.landform import Landform  # noqa: E402
from geomineplan.landform import build as build_landform  # noqa: E402
from geomineplan.project import demo_project  # noqa: E402

from geooperate.connectors.geomineplan import _dump_ramp  # noqa: E402
from geooperate.runner import available_backends, run  # noqa: E402
from geooperate.site import Ground, Place, SiteOptions, blocks_payload, build_site, default_config, reachable  # noqa: E402

OUT = REPO / "src" / "geooperate" / "examples"
CELL = 2.5                    # work grid (roads are routed and cut in on it)
BAND = 20.0                   # schedule band = two 10 m benches
START = "2027-01-04"
_OP_CTX: dict = {}             # open-pit ground handed to the underground stage


# ------------------------------------------------------------------------------------------ shared
def fine_topo(p) -> Grid:
    t = p.topo
    f = t.cell / CELL
    z = ndimage.zoom(np.asarray(t.z, float), f, order=1)
    return Grid(float(t.x0), float(t.y0), CELL, z)


def lookup(gr: Grid, x, y):
    i = np.clip(np.round((np.asarray(x) - gr.x0) / gr.cell).astype(int), 0, gr.z.shape[1] - 1)
    j = np.clip(np.round((np.asarray(y) - gr.y0) / gr.cell).astype(int), 0, gr.z.shape[0] - 1)
    return gr.z[j, i]


def cutoff_grade(cfg) -> float:
    c = cfg.commodities[0]
    per_g = c.price / 31.1035 * c.recovery * (1 - c.selling_cost)
    return float((cfg.processing_cost + cfg.ga_cost) / per_g)


def shift_rules(cfg: dict) -> dict:
    cfg.update({"durationH": 12, "warmupH": 0.5, "startClock": 6 * 3600, "dt": 1.0,
                "shift": {"changeMinutes": 20, "breaks": [{"at": "12:00", "minutes": 30}, {"at": "00:00", "minutes": 30}]},
                "variability": {"loadCV": 0.1, "spotCV": 0.15, "dumpCV": 0.15, "speedCV": 0.05}})
    return cfg


def check_plan(site: dict, label: str, max_days: int) -> dict:
    """Run the whole schedule through the engine; set plan.days from the last finished block."""
    cfg = site["config"]
    seq_t = sum(r["tonnes"] for r in cfg["sequence"])
    if not available_backends():
        print(f"{label}: no JavaScript engine - plan length estimated, not run"); return {}
    res = run(site, hours=max_days * 24, timeout=3600)
    k = res["kpis"]
    done = [b for b in k["sequence"] if b["endH"] is not None]
    last = max(b["endH"] for b in done) if done else 0
    cfg["plan"]["days"] = int(math.ceil(last / 24)) + 2
    print(f"{label}: {len(done)}/{len(k['sequence'])} blocks finished in {last / 24:.1f} days; "
          f"{k['tons'] / 1e3:,.0f} kt hauled of {seq_t / 1e3:,.0f} kt planned; {k['tPerH']:,.0f} t/h")
    return {"finished": len(done), "blocks": len(k["sequence"]), "days": last / 24, "kt": k["tons"] / 1e3}


# ------------------------------------------------------------------------------------------ open pit
def stage_design(ult: PitDesign, scale: float, floor_rl: float, name: str) -> PitDesign:
    """A pushback: the ultimate floor shrunk towards its west edge (stages grow eastwards) and raised."""
    fl = np.asarray(ult.floor, float)
    anchor = fl[np.argmin(fl[:, 0])]
    floor = [tuple(map(float, anchor + (v - anchor) * scale)) for v in fl]
    d = copy.deepcopy(ult)
    d.floor, d.floor_rl, d.name = floor, floor_rl, name
    return d


def open_pit(p) -> dict:
    topo = fine_topo(p)
    g = Ground(topo.x0, topo.y0, CELL, topo.z.copy())
    # demo-sized pit (a few months of production): three pushbacks, the last one is the ultimate pit
    designs = [stage_design(p.design, 0.3, 425.0, "Stage 1"), stage_design(p.design, 0.42, 410.0, "Stage 2"),
               stage_design(p.design, 0.55, 395.0, "Ultimate pit")]
    surf = [np.asarray(topo.z, float)]
    for d in designs:
        s, _ = build_pit_surface(d, topo)
        s = np.where(np.isfinite(s.z), np.minimum(s.z, surf[-1]), surf[-1])
        surf.append(s)                                         # nested: each stage at or below the previous one
    final = surf[-1]
    pit = final < topo.z - 0.3
    # waste dump (lifts + berms) on the low ground to the south-west, with a ramp towards the pit
    lf = Landform(footprint=[[170, 150], [430, 150], [470, 330], [330, 420], [150, 360]], kind="dump", name="Waste Dump",
                  lift_height=10.0, slope=37.0, berm=8.0, top_rl=None)
    z = final.copy()
    toe_rl = float(np.median(lookup(topo, [r[0] for r in lf.footprint], [r[1] for r in lf.footprint])))
    lf.top_rl = toe_rl + 30.0
    bt = build_landform(lf, Grid(g.x0, g.y0, g.cell, z.copy()))
    zz = np.full(g.shape, np.nan)
    zz[bt.j0:bt.j0 + bt.z.shape[0] * bt.step:bt.step, bt.i0:bt.i0 + bt.z.shape[1] * bt.step:bt.step] = bt.z
    zz = np.where(np.isfinite(zz), zz, z)
    zz = ndimage.grey_dilation(zz, size=(bt.step, bt.step)) if bt.step > 1 else zz
    dump_mask = zz > z + 0.5
    z = np.where(dump_mask, zz, z)
    pcx, pcy = g.xy(*ndimage.center_of_mass(pit))
    ramp = _dump_ramp(z, g, dump_mask, lf.top_rl, np.array([pcx, pcy]), final)
    dj, di = ndimage.center_of_mass(dump_mask)
    tip = g.xy(dj, di)
    g.z = z
    # ROM pad + crusher west of the pit, workshop north-west (gentle ground)
    places = [Place("CR01", 330.0, 620.0, "crusher", "ROM Crusher", spots=1),
              Place("WD01", tip[0], tip[1], "dump", "Waste Dump", spots=2, ramp=ramp),
              Place("WS", 300.0, 820.0, "workshop", "Workshop & Fuel")]
    # schedule bands: per stage, 20 m bands from the crest down; tonnes from the block model between stage surfaces
    b = p.blocks
    cut = cutoff_grade(p.config)
    S = [Grid(topo.x0, topo.y0, CELL, s) for s in surf]
    reach = reachable(g, g.ij(330.0, 620.0), SiteOptions().gmax)
    rows, faces = [], []
    sy, sx = np.gradient(final, CELL)
    berm = np.hypot(sx, sy) < 0.25
    for k in range(1, 4):
        above, below = lookup(S[k - 1], b.x, b.y), lookup(S[k], b.x, b.y)
        inst = (b.z.values >= below) & (b.z.values < above)
        top = float(np.floor(b.z[inst].max() / 10) * 10 + 10) if inst.any() else None
        if top is None:
            continue
        stage_cells = (surf[k] < surf[k - 1] - 0.3)
        for band_top in np.arange(top, float(designs[k - 1].floor_rl), -BAND):
            r = band_top - BAND
            sel = inst & (b.z.values < band_top) & (b.z.values >= r)
            if not sel.any():
                continue
            t = b.density[sel].values * 1000.0
            ore = b.au[sel].values >= cut
            # face: a reachable berm of the final pit at this band's floor RL, inside this stage's footprint if possible
            near = (np.abs(final - (r + 2)) < 4) & berm & reach & pit
            cand = near & stage_cells
            cand = cand if cand.any() else near
            if not cand.any():
                continue
            cj, ci = ndimage.center_of_mass(stage_cells & (np.abs(surf[k] - r) < 12) if (stage_cells & (np.abs(surf[k] - r) < 12)).any() else stage_cells)
            jj, ii = np.nonzero(cand)
            q = int(np.argmin(np.hypot(jj - cj, ii - ci)))
            fx, fy = g.xy(jj[q], ii[q])
            fid = f"F{k}_{int(r)}"
            faces.append(Place(fid, fx, fy, "loader", f"Stage {k} RL {int(r)}"))
            for mat, m in (("Waste", ~ore), ("Ore", ore)):
                if t[m].sum() > 500:
                    rows.append({"stage": k, "rl": int(r), "block": f"S{k}-{int(r)}-{mat[0]}", "pit": "Demo Pit",
                                 "benchRL": float(r), "material": mat, "tonnes": round(float(t[m].sum()), 0),
                                 "dest": "CR01" if mat == "Ore" else "WD01", "node": fid})
    # diggers: EX01 takes Stage 1 then the ultimate pushback, EX02 takes Stage 2. An outer stage works one band
    # behind the stage inside it: its band starts only when the inner stage has finished the band above (so the
    # outer stage never gets deeper than the inner one, and the second digger can start pre-stripping at once)
    seq, n = [], {"EX01": 0, "EX02": 0}
    last_band = {}
    for r_ in rows:
        dig = "EX02" if r_["stage"] == 2 else "EX01"
        n[dig] += 1
        row = {"seq": n[dig], "digger": dig, **{k_: r_[k_] for k_ in ("block", "pit", "benchRL", "material", "tonnes", "dest", "node")}}
        inner = last_band.get((r_["stage"] - 1, r_["rl"] + int(BAND)))
        if inner:
            row["after"] = inner
        last_band[(r_["stage"], r_["rl"])] = r_["block"]
        seq.append(row)
    first = {d: next(r_["node"] for r_ in seq if r_["digger"] == d) for d in ("EX01", "EX02")}
    faces_used = {r_["node"] for r_ in seq}
    places += [f for f in faces if f.id in faces_used]
    routes = {}
    for f in faces:
        if f.id in faces_used:
            routes[f"{f.id} ore"] = (f.id, "CR01"); routes[f"{f.id} waste"] = (f.id, "WD01")
    loaders = {"EX01": {"name": "EX01", "face": "Stage 1 / 3", "material": "Waste", "bucketM3": 12, "fill": 0.9, "passS": 30,
                        "lphWorking": 110, "lphIdle": 30, "node": first["EX01"], "pit": "Demo Pit", "mtbfH": 120, "mttrH": 4},
               "EX02": {"name": "EX02", "face": "Stage 2", "material": "Waste", "bucketM3": 8, "fill": 0.9, "passS": 28,
                        "lphWorking": 80, "lphIdle": 25, "node": first["EX02"], "pit": "Demo Pit", "mtbfH": 120, "mttrH": 4}}
    truck = {"name": "60 t class", "payloadT": 60, "emptyT": 45, "powerKW": 560, "vmaxEmpty": 55, "vmaxLoaded": 45,
             "vDownLoaded": 25, "vDownEmpty": 35, "tankL": 900, "idleLph": 12, "mtbfH": 90, "mttrH": 3}
    dens_o = float(np.average(b.density[b.au >= cut])); dens_w = float(np.average(b.density[b.au < cut]))
    fleet = [{"id": f"HT{i + 1:02d}", "fleet": "A" if i < 4 else "B", "route": "EX01 haul" if i < 4 else "EX02 haul",
              "cls": "60 t class"} for i in range(8)]
    cfg = default_config("Demo Open Pit", loaders,
                         {"CR01": {"name": "ROM Crusher", "spots": 2, "kind": "crusher", "maxTph": 1200},
                          "WD01": {"name": "Waste Dump", "spots": 2}}, fleet, truck,
                         {"Ore": {"density": round(dens_o, 2), "swell": 1.35, "color": "#c2410c", "minegeoClass": "HG"},
                          "Waste": {"density": round(dens_w, 2), "swell": 1.3, "color": "#78716c", "waste": True}})
    cfg["routes"] = {"EX01 haul": {"loader": "EX01", "dump": "WD01"}, "EX02 haul": {"loader": "EX02", "dump": "WD01"}}
    cfg["costs"].update({"truckPerH": 85, "loaderPerH": 160})
    cfg["roads"]["singleLaneRamps"] = False
    cfg["sequence"] = seq
    cfg["plan"] = {"startDate": START, "shiftsPerDay": 2, "days": 365}
    shift_rules(cfg)
    cfg["shift"]["blasts"] = [{"at": "17:30", "minutes": 20, "pit": "Demo Pit"}]
    bl = b.rename(columns={"au": "au"}).assign(tonnage=b.density * 1000.0)
    blocks = blocks_payload(bl, (0.0, 0.0), 10.0, cut, grade="au", tonnes="tonnage", element="Au", unit="g/t")
    res = build_site(g, places, routes, cfg, name="Demo Open Pit", source="GeoMinePlan synthetic demo (no real data)",
                     crs="local", pit_mask=pit | dump_mask, opts=SiteOptions(out_cell=5.0, detail_margin_m=60.0))
    site = res.site
    # every schedule row's face must be on the routed network and connected to its destination; otherwise the row
    # uses the nearest connected face (a face whose road could not be routed is dropped by the site builder)
    net = site["network"]
    adj: dict[str, set] = {}
    for e in net["edges"].values():
        adj.setdefault(e["from"], set()).add(e["to"]); adj.setdefault(e["to"], set()).add(e["from"])

    def comp(a):
        seen, todo = {a}, [a]
        while todo:
            for v in adj.get(todo.pop(), ()):
                if v not in seen:
                    seen.add(v); todo.append(v)
        return seen
    ok_nodes = comp("CR01") & comp("WD01") if "CR01" in adj and "WD01" in adj else set()
    faces_ok = sorted(k for k in ok_nodes if k.startswith("F"))        # sorted: the same face every run (set order varies)
    moved = 0
    for r_ in seq:
        if r_["node"] not in ok_nodes:
            fz = r_["benchRL"]
            best = min(faces_ok, key=lambda k: abs(net["nodes"][k]["p"][2] - fz)) if faces_ok else None
            if best is None:
                raise ValueError("no face is connected to both the crusher and the dump")
            r_["node"] = best; moved += 1
    for d in ("EX01", "EX02"):
        cfg["loaders"][d]["node"] = next(r_["node"] for r_ in seq if r_["digger"] == d)
    if moved:
        print(f"open pit: {moved} schedule rows moved to the nearest connected face")
    # the block payload is in the site's local frame
    blocks = blocks_payload(bl, tuple(site["origin"]), 10.0, cut, grade="au", tonnes="tonnage", element="Au", unit="g/t")
    site["blocks"] = blocks
    _OP_CTX.update(topo=topo, final=final)
    site["design"] = {"stages": [{"name": d.name, "floorRL": d.floor_rl} for d in designs], "benchHeight": p.design.bench_height,
                      "rampGrade": p.design.ramp_grade, "rampWidth": p.design.ramp_width, "cutoff": round(cut, 3)}
    print(f"open pit: {res.info['roads_km']:.2f} km roads, {len(site['network']['nodes'])} nodes, {len(seq)} schedule rows, "
          f"{sum(r_['tonnes'] for r_ in seq if r_['material'] == 'Ore') / 1e6:.2f} Mt ore, "
          f"{sum(r_['tonnes'] for r_ in seq if r_['material'] == 'Waste') / 1e6:.2f} Mt waste, cut-off {cut:.2f} g/t")
    return site


# ------------------------------------------------------------------------------------------ underground
def _snap_network(lines: list[dict], tol: float = 4.0) -> tuple[dict, dict]:
    """Polylines (with class/width/limit) -> nodes and edges, split where one line's end touches another line."""
    pts = [np.asarray(L["pts"], float) for L in lines]
    cuts: list[set] = [set() for _ in lines]
    ends = []
    for a, P in enumerate(pts):
        for e in (0, len(P) - 1):
            ends.append((a, e, P[e]))
            cuts[a].add(e)
    for a, e, q in ends:                                  # an end lying on another line splits that line there
        for b_, P in enumerate(pts):
            if b_ == a:
                continue
            d = np.linalg.norm(P - q, axis=1)
            k = int(np.argmin(d))
            if d[k] < tol:
                cuts[b_].add(k)
                pts[a][e] = P[k]
    nodes, edges, key = {}, {}, {}

    def nid(q, name=None):
        kq = tuple(np.round(q, 1))
        for kk, v in key.items():
            if np.linalg.norm(np.asarray(kk) - q) < 0.5:
                return v
        v = name or f"N{len(key) + 1}"
        key[kq] = v; nodes[v] = {"id": v, "p": [round(float(c), 2) for c in q], "kind": "node", "name": v}
        return v
    for a, L in enumerate(lines):
        P, cs = pts[a], sorted(cuts[a])
        for s0, s1 in zip(cs[:-1], cs[1:], strict=False):
            seg = P[s0:s1 + 1]
            if len(seg) < 2 or np.linalg.norm(seg[-1] - seg[0]) < 0.5:
                continue
            u, v = nid(seg[0]), nid(seg[-1], L.get("endName") if s1 == len(P) - 1 else None)
            eid = f"u{len(edges) + 1}"
            edges[eid] = {"id": eid, "from": u, "to": v, "pts": np.round(seg, 2).tolist(), "class": L["class"],
                          "width": L["width"], "limit": L["limit"], "ramp": L["class"] == "decline",
                          "oneLane": L["class"] == "decline", "name": L["name"]}
    return nodes, edges


def underground(p, op: dict, ctx: dict, start_date: str) -> dict:
    """The next stage of the open-pit demo: mine the lens below the ultimate pit from a portal on the pit floor.

    Ground, origin and surface roads are the open-pit site's as mined (ultimate pit + waste dump); the deepest pit face
    becomes the portal, the crusher and workshop are reused, and the plan starts the day after the open-pit plan."""
    topo, final = ctx["topo"], ctx["final"]
    pitg = Grid(topo.x0, topo.y0, CELL, final)            # mined surface (pit only; the dump is not over the lens)
    site = copy.deepcopy(op)
    ox, oy = site["origin"]
    net = site["network"]
    adj: dict[str, set] = {}
    for e in net["edges"].values():
        adj.setdefault(e["from"], set()).add(e["to"]); adj.setdefault(e["to"], set()).add(e["from"])
    seen, todo = {"CR01"}, ["CR01"]
    while todo:
        for v in adj.get(todo.pop(), ()):
            if v not in seen:
                seen.add(v); todo.append(v)
    faces = [k for k, v in net["nodes"].items() if v["kind"] == "loader" and k in seen]
    pk = min(faces, key=lambda k: net["nodes"][k]["p"][2])            # deepest pit face reached by the haul road
    ppx, ppy, _ = net["nodes"][pk]["p"]
    wx, wy = ppx + ox, ppy + oy
    # surface network: open-pit faces become plain bench points, the deepest one the portal; all of it is drawn as
    # surface road and stays two-way (only the decline is single lane)
    for k, v in list(net["nodes"].items()):
        if v["kind"] == "loader":
            v["kind"] = "node"; v["name"] = f"Pit bench RL {round(v['p'][2])}"
    net["nodes"]["PORTAL"] = {**net["nodes"].pop(pk), "id": "PORTAL", "name": "Portal"}
    for e in net["edges"].values():
        e["from"] = "PORTAL" if e["from"] == pk else e["from"]
        e["to"] = "PORTAL" if e["to"] == pk else e["to"]
        e["class"], e["oneLane"] = "surface", False
    # stopes on the lens below the pit (20 m crown pillar under the pit floor), development from the portal
    ug = p.underground or ST.StopeConfig(factor_b=0.3)
    stopes = ST.seed_stopes(p.blocks, p.config, ug, pitg, max_stopes=24, focus_xy=(wx, wy))
    if not stopes:
        raise ValueError("no stopes below the pit")
    dev = p.dev_config or D.DevConfig(profiles=D.default_profiles())
    items = D.seed_development(stopes, pitg, dev, portal_xy=(wx, wy))
    ramp = next(it for it in items if it.kind == "ramp")
    decl = np.asarray(D.ramp_path(ramp, step=5.0), float)
    lines = [{"pts": decl, "class": "decline", "width": 5.5, "limit": 15, "name": "Decline"}]
    # passing bays every ~150 m of decline (a 15 m stub to the outside of the spiral); a bay is a junction, which
    # the engine treats as a passing point on a single-lane decline
    s_along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(decl, axis=0), axis=1))])
    for sb in np.arange(150.0, s_along[-1] - 60, 150.0):
        k = int(np.searchsorted(s_along, sb))
        a, nxt = decl[k], decl[min(k + 1, len(decl) - 1)]
        t_ = (nxt - a)[:2]; t_ /= np.linalg.norm(t_) or 1
        out = np.array([t_[1], -t_[0]]) if ramp.clockwise else np.array([-t_[1], t_[0]])
        c = np.asarray(ramp.centre, float)
        if np.dot(a[:2] + out - c, a[:2] + out - c) < np.dot(a[:2] - c, a[:2] - c):
            out = -out                                    # point away from the spiral centre
        lines.append({"pts": np.array([a, [a[0] + out[0] * 15, a[1] + out[1] * 15, a[2]]]), "class": "access", "width": 5.5,
                      "limit": 8, "name": f"Passing bay {int(sb)} m"})
    for it in items:
        if it.kind == "drive":
            cls = "access" if "crosscut" in it.name.lower() else "drive"
            lines.append({"pts": np.asarray(it.points, float), "class": cls, "width": 4.5, "limit": 12, "name": it.name})
    # each stope: a draw-point stub from the footwall drive into the stope brow (the LHD works at its end)
    drives = [L for L in lines if L["class"] == "drive"]
    for s in stopes:
        floor = s.z - s.height / 2
        best = None
        for L in drives:
            P = L["pts"]
            if abs(P[0][2] - floor) > 3:
                continue
            seg = np.concatenate([np.linspace(P[i], P[i + 1], max(2, int(np.linalg.norm(P[i + 1] - P[i]) / 2)))
                                  for i in range(len(P) - 1)])
            d = np.hypot(seg[:, 0] - s.x, seg[:, 1] - s.y); k = int(np.argmin(d))
            if best is None or d[k] < best[0]:
                best = (d[k], L, seg, k)
        if best is None:
            continue
        _, L, seg, k = best
        L["pts"] = seg                                    # densified drive, so the stub's start lies on it
        a = seg[k]; v = np.array([s.x, s.y]) - a[:2]; v /= np.linalg.norm(v) or 1
        tip = np.array([a[0] + v[0] * 12, a[1] + v[1] * 12, a[2]])
        lines.append({"pts": np.array([a, a + (tip - a) * 0.5, tip]), "class": "drive", "width": 4.5, "limit": 8,
                      "name": f"{s.name} draw point", "endName": s.name})
    nodes, edges = _snap_network(lines)
    portal = decl[0]
    pid = next(k for k, n in nodes.items() if np.linalg.norm(np.asarray(n["p"]) - portal) < 1)
    # underground network in the site frame, joined at the portal (the portal node takes the decline's collar RL)
    clash = (set(nodes) - {pid}) & set(net["nodes"]) or set(edges) & set(net["edges"])
    if clash:
        raise ValueError(f"underground ids clash with surface ids: {sorted(clash)[:5]}")
    pz_old = net["nodes"]["PORTAL"]["p"][2]
    net["nodes"]["PORTAL"]["p"][2] = round(float(portal[2]), 2)
    for e in net["edges"].values():
        for end_, q in (("from", 0), ("to", -1)):
            if e[end_] == "PORTAL" and abs(e["pts"][q][2] - pz_old) < 2:
                e["pts"][q][2] = round(float(portal[2]), 2)
    ren = {pid: "PORTAL"}
    for k, n in nodes.items():
        if k not in ren:
            net["nodes"][k] = {**n, "p": [n["p"][0] - ox, n["p"][1] - oy, n["p"][2]]}
    for e in edges.values():
        e["from"], e["to"] = ren.get(e["from"], e["from"]), ren.get(e["to"], e["to"])
        e["pts"] = [[q[0] - ox, q[1] - oy, q[2]] for q in e["pts"]]
        net["edges"][e["id"]] = e
    # schedule: two LHDs, stopes bottom-up per level; each stope after the stope below it in the same panel
    ev = ST.evaluate_stopes(stopes, p.blocks, p.config, ug, pitg)
    tab = ev.stopes if hasattr(ev.stopes, "columns") else None
    tonnes = {}
    for s in stopes:
        t = None
        if tab is not None:
            row = tab[tab.iloc[:, 0] == s.name] if s.name in set(tab.iloc[:, 0]) else None
            for col in ("tonnes", "ore_t", "t", "tonnage"):
                if row is not None and len(row) and col in row:
                    t = float(row[col].iloc[0]); break
        tonnes[s.name] = t or s.length * s.height * s.width * 2.7 * 0.95
    usable = [s for s in stopes if s.name in net["nodes"]]
    levels = sorted({round(s.z) for s in usable})
    ymid = np.median([s.y for s in usable])
    seq, n = [], {"LHD1": 0, "LHD2": 0}
    for lv in levels:                                     # bottom level first, north panel LHD1, south panel LHD2
        for s in sorted([s for s in usable if round(s.z) == lv], key=lambda s: -s.y):
            dig = "LHD1" if s.y >= ymid else "LHD2"
            n[dig] += 1
            row = {"seq": n[dig], "digger": dig, "block": s.name, "pit": "Demo Mine", "benchRL": float(s.z - s.height / 2),
                   "material": "Ore", "tonnes": round(tonnes[s.name], 0), "dest": "CR01", "node": s.name,
                   "readyAt": round((n[dig] - 1) * 30.0, 1)}       # one stope fired every 30 h per LHD
            under = [o for o in usable if abs(o.x - s.x) < 8 and abs(o.y - s.y) < 8 and o.z < s.z]
            if under:
                row["after"] = max(under, key=lambda o: o.z).name
            seq.append(row)
    first = {d: next(r["node"] for r in seq if r["digger"] == d) for d in ("LHD1", "LHD2") if any(r["digger"] == d for r in seq)}
    loaders = {d: {"name": d, "face": f"{'North' if d == 'LHD1' else 'South'} panel", "material": "Ore", "bucketM3": 4.6, "fill": 0.9,
                   "passS": 95, "lphWorking": 35, "lphIdle": 10, "node": first[d], "pit": "Demo Mine", "mtbfH": 80, "mttrH": 3,
                   "tramKmh": 6} for d in first}
    truck = {"name": "30 t UG truck", "payloadT": 30, "emptyT": 25, "powerKW": 300, "eff": 0.8, "vmaxEmpty": 25, "vmaxLoaded": 18,
             "vDownLoaded": 12, "vDownEmpty": 18, "accel": 0.4, "decel": 1.0, "tankL": 400, "idleLph": 6, "spotLoadS": 40,
             "spotDumpS": 30, "dumpS": 35, "mtbfH": 70, "mttrH": 3}
    fleet = [{"id": f"UT{i + 1:02d}", "fleet": "UG", "route": f"{'LHD1' if i % 2 == 0 else 'LHD2'} ore", "cls": "30 t UG truck"} for i in range(5)]
    cfg = default_config("Demo Underground", loaders,
                         {"CR01": {"name": "ROM Pad & Crusher", "spots": 2, "kind": "crusher", "maxTph": 1200},
                          "WD01": {"name": "Waste Dump", "spots": 2}}, fleet, truck,
                         {"Ore": {"density": 2.7, "swell": 1.4, "color": "#c2410c", "minegeoClass": "HG"},
                          "Waste": {"density": 2.7, "swell": 1.4, "color": "#78716c", "waste": True}})
    cfg["routes"] = {f"{d} ore": {"loader": d, "dump": "CR01"} for d in first}
    cfg["workshop"] = "WS"
    cfg["roads"].update({"singleLaneRamps": True, "laneMaxWaitS": 180, "followGapM": 25, "junctionClearM": 12})
    cfg["costs"].update({"truckPerH": 70, "loaderPerH": 90})
    cfg["sequence"] = seq
    cfg["plan"] = {"startDate": start_date, "shiftsPerDay": 2, "days": 365}
    shift_rules(cfg)
    cfg["shift"]["blasts"] = [{"at": "17:45", "minutes": 45, "pit": "Demo Mine"}]   # firing time: mine cleared
    site["name"] = "Demo Underground"
    site["source"] = "GeoMinePlan synthetic demo (no real data): underground stage below the Demo Open Pit"
    site.pop("blocks", None)
    site["config"] = cfg
    site["underground"] = True
    site["design"] = {"stopes": [{"name": s.name, "x": s.x - ox, "y": s.y - oy, "z": s.z, "strike": s.strike, "dip": s.dip,
                                  "length": s.length, "height": s.height, "width": s.width} for s in stopes],
                      "levelInterval": ug.level_interval, "declineGrade": ramp.grade,
                      "portal": [float(portal[0] - ox), float(portal[1] - oy), float(portal[2])],
                      "pit": op.get("design", {}), "follows": "Demo Open Pit"}
    km = sum(np.sum(np.linalg.norm(np.diff(np.asarray(e["pts"]), axis=0), axis=1)) for e in edges.values()) / 1000
    print(f"underground: portal at the {pk} face RL {portal[2]:.0f}; {len(stopes)} stopes ({len(usable)} with a draw point), "
          f"{len(levels)} levels RL {min(s.z for s in usable) - 10:.0f}-{max(s.z for s in usable) + 10:.0f}, {km:.2f} km of development, "
          f"{sum(r['tonnes'] for r in seq) / 1e3:,.0f} kt ore in {len(seq)} stopes")
    return site


def scrub(site: dict, words: list[str]) -> int:
    """Re-encode terrain grids whose base64 text happens to contain a listed word (a word list for a public-repo
    check, read from a private file; nothing in it is stored here). Lowering ``zmin`` by 0.1 m changes every encoded
    value by one step and so the whole text, without changing the heights. Returns the number of re-encodings."""
    import base64
    import re
    pats = [re.compile((r"(?<![a-z])" + re.escape(w) + r"(?![a-z])") if len(w) <= 4 else re.escape(w)) for w in words if w]
    n = 0
    for key in ("terrain", "detail"):
        t = site.get(key)
        if not t:
            continue
        raw = np.frombuffer(base64.b64decode(t["data"]), "<u2").astype(np.uint32)
        road, val, z0 = raw >> 15, raw & 0x7FFF, float(t["zmin"])
        for k in range(1, 200):
            if not any(p.search(t["data"].lower()) for p in pats):
                break
            v = val + k
            if v.max() >= 32768:
                raise ValueError("cannot shift the grid encoding further")
            t["data"] = base64.b64encode((v | (road << 15)).astype("<u2").tobytes()).decode()
            t["zmin"] = round(z0 - 0.1 * k, 4)           # same heights: (v + k) * 0.1 + zmin - 0.1 k
            n += 1
    return n


def main() -> None:
    if "--scrub" in sys.argv:                 # python tools/build_demos.py --scrub WORDFILE: fix the written demos
        words = [w.strip().lower() for w in Path(sys.argv[sys.argv.index("--scrub") + 1]).read_text(encoding="utf-8").splitlines()]
        for f in sorted(OUT.glob("demo_*.json")):
            site = json.loads(f.read_text(encoding="utf-8"))
            k = scrub(site, words)
            if k:
                f.write_text(json.dumps(site, separators=(",", ":")), encoding="utf-8")
            print(f"{f.name}: {k} re-encoding(s)")
        return
    OUT.mkdir(parents=True, exist_ok=True)
    want = set(sys.argv[1:]) or {"open-pit", "underground"}          # e.g. python tools/build_demos.py underground
    wf = os.environ.get("GEOOPERATE_SCAN_WORDS")                      # optional private word list for the public-repo check
    words = [w.strip().lower() for w in Path(wf).read_text(encoding="utf-8").splitlines()] if wf else []

    def write(site: dict, fname: str) -> None:
        if words:
            print(f"  {scrub(site, words)} re-encoding(s)")
        path = OUT / fname
        path.write_text(json.dumps(site, separators=(",", ":")), encoding="utf-8")
        print(f"  -> {path.relative_to(REPO)} ({path.stat().st_size / 1e6:.1f} MB, plan from {site['config']['plan']['startDate']}, {site['config']['plan']['days']} days)")
    op = open_pit(demo_project())          # the underground stage starts from the open pit as mined
    if "open-pit" in want:
        check_plan(op, "open pit", 400)
        write(op, "demo_open_pit.json")
        op_days = op["config"]["plan"]["days"]
    else:
        op_days = json.loads((OUT / "demo_open_pit.json").read_text(encoding="utf-8"))["config"]["plan"]["days"]
    if "underground" in want:
        import datetime as dt
        start = (dt.date.fromisoformat(START) + dt.timedelta(days=op_days)).isoformat()
        site = underground(demo_project(), op, _OP_CTX, start)
        check_plan(site, "underground", 400)
        write(site, "demo_underground.json")


if __name__ == "__main__":
    main()
