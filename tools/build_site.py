"""Build the static GeoOperate atlas (``site/``) from real runs of the package on the synthetic Demo Mine.

    python tools/build_site.py            # runs the engine (about 3-5 minutes) and writes site/
    python tools/build_site.py --quick    # fewer repeat runs, for a fast check of the page

Every number on the page comes from the JSON files written here: the packaged demo sites
(``src/geooperate/examples/demo_open_pit.json`` and ``demo_underground.json``) and runs of the GeoOperate engine on
them (``geooperate.runner.run`` for the KPIs, fleet-size and repeat runs; the same engine stepped second by second for
the truck positions of the replays). Static files (page, styles, script) are copied from ``tools/site_src``.

``app/`` is the full GeoOperate app (``src/geooperate/viewer/assets``, copied as-is with its bundled three.js and
lucide, which the atlas page shares) with the two packaged demo sites in ``app/examples/`` and ``app/static-shim.js``,
which answers the few requests the app normally sends to the ``geooperate app`` server (see that file).

The output folder is plain static files with relative paths, published as-is (GitHub Pages, gh-pages branch).
"""
from __future__ import annotations

import argparse
import base64
import copy
import datetime as dt
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SITE_SRC = Path(__file__).resolve().parent / "site_src"
EXAMPLES = SRC / "geooperate" / "examples"
ASSETS = SRC / "geooperate" / "viewer" / "assets"

try:                                     # the installed package, else this checkout's source
    import geooperate  # noqa: F401
except ImportError:
    sys.path.insert(0, str(SRC))
from geooperate import runner  # noqa: E402

# ------------------------------------------------------------------ engine driver for the replays
# steps the package's own Simulation (sim.js) and records where every truck is, its state and each digger's state
TRACK_DRIVER = r"""
function __site_track(input) {
  const site = input.site, cfg = structuredClone(site.config);
  if (input.hours) cfg.durationH = input.hours;
  cfg.dt = 1;
  const net = buildNetwork(site);
  const sim = new Simulation(cfg, net);
  const events = [], note = sim.note.bind(sim);      // the engine keeps only its last 600 notes: keep the events here
  sim.note = (msg) => { if (!/ (loaded|dumped) |blocked on/.test(msg)) events.push({ t: sim.t, msg }); note(msg); };
  const every = input.every || 2, r1 = (v) => Math.round(v * 10) / 10;
  const tracks = {}, states = {}, loaders = {};
  for (const tr of sim.trucks) { tracks[tr.id] = []; states[tr.id] = []; }
  for (const id of Object.keys(sim.loaders)) loaders[id] = [];
  const lstate = (L) => sim.t < L.downUntil ? 'Down' : sim.t < L.tramUntil ? 'Tramming' : L.finished ? 'Finished'
    : L.serving ? 'Loading' : (L.queue.length ? 'Ready' : 'Waiting for trucks');
  while (!sim.done) {
    for (const tr of sim.trucks) {
      if (sim.t % every === 0 && tr.pos) tracks[tr.id].push([sim.t, r1(tr.pos.x), r1(tr.pos.y), r1(tr.pos.z)]);
      const a = states[tr.id], st = tr.state, ld = tr.loaded ? 1 : 0;
      if (!a.length || a[a.length - 1][1] !== st || a[a.length - 1][2] !== ld) a.push([sim.t, st, ld]);
    }
    for (const L of Object.values(sim.loaders)) {
      const a = loaders[L.id], st = lstate(L), node = L.node, blk = L.block ? L.block.block : null;
      if (!a.length || a[a.length - 1][1] !== st || a[a.length - 1][2] !== node || a[a.length - 1][3] !== blk) a.push([sim.t, st, node, blk]);
    }
    sim.step();
  }
  const k = sim.kpis();
  return { config: cfg, kpis: k, cycles: sim.cycles, series: sim.series, log: events, windows: sim.windows, tracks, states, loaders,
    est: estimateCycles(cfg, net, sim), warm: sim.warm };
}
"""


def _track_worker(inp: str, outp: str) -> None:
    """Run TRACK_DRIVER in mini-racer (child process; exits hard so V8 shutdown cannot hang, as in geooperate.runner)."""
    try:
        from py_mini_racer import MiniRacer
        ctx = MiniRacer()
        ctx.eval(runner.engine_script() + "\n" + TRACK_DRIVER)
        job = Path(inp).read_text(encoding="utf-8")
        Path(outp).write_text(str(ctx.eval(f"JSON.stringify(__site_track({job}))")), encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - report to the parent
        Path(outp).write_text(json.dumps({"error": f"{type(e).__name__}: {e}"}), encoding="utf-8")
    finally:
        sys.stdout.flush()
        os._exit(0)


def track(site: dict, every: int = 2, hours: float | None = None) -> dict:
    job = {"site": runner.engine_input(site), "every": every, "hours": hours}
    with tempfile.TemporaryDirectory(prefix="geooperate_site_") as tmp:
        tin, tout = Path(tmp) / "in.json", Path(tmp) / "out.json"
        tin.write_text(json.dumps(job), encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(SRC), env.get("PYTHONPATH", "")])
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "--_track", str(tin), str(tout)],
                       env=env, timeout=1800, check=False)
        res = json.loads(tout.read_text(encoding="utf-8"))
    if "error" in res:
        raise RuntimeError(res["error"])
    return res


# ------------------------------------------------------------------ helpers
def r(v, d=1):
    return None if v is None else round(float(v), d)


def decode_grid(t: dict) -> tuple[np.ndarray, np.ndarray]:
    raw = np.frombuffer(base64.b64decode(t["data"]), dtype="<u2").reshape(t["ny"], t["nx"])
    return t["zmin"] + (raw & 0x7FFF) * t["scale"], (raw >> 15).astype(np.uint8)


def merged_terrain(site: dict) -> dict:
    """The coarse site grid with the fine pit grid (``detail``) sampled into it at the coarse nodes."""
    t, d = site["terrain"], site.get("detail")
    z, road = decode_grid(t)
    if d:
        zd, rd = decode_grid(d)
        for j in range(t["ny"]):
            y = t["y0"] + j * t["cell"]
            jd = (y - d["y0"]) / d["cell"]
            if not (0 <= jd <= d["ny"] - 1) or abs(jd - round(jd)) > 1e-6:
                continue
            for i in range(t["nx"]):
                x = t["x0"] + i * t["cell"]
                idd = (x - d["x0"]) / d["cell"]
                if 0 <= idd <= d["nx"] - 1 and abs(idd - round(idd)) < 1e-6:
                    z[j, i] = zd[int(round(jd)), int(round(idd))]
                    road[j, i] = rd[int(round(jd)), int(round(idd))]
    zmin = float(np.floor(z.min()))
    # plain numbers (no base64 text): heights in 0.1 m steps as row-by-row differences, road cells as run lengths
    q = np.clip(np.round((z - zmin) / 0.1), 0, 0x7FFF).astype(np.int64).ravel()
    flat = road.ravel().astype(np.int8)
    edges = np.flatnonzero(np.diff(np.r_[0, flat, 0]))
    return {"x0": t["x0"], "y0": t["y0"], "cell": t["cell"], "nx": t["nx"], "ny": t["ny"], "zmin": zmin, "scale": 0.1,
            "dz": np.diff(np.r_[0, q]).tolist(), "roadRuns": np.diff(np.r_[0, edges]).tolist()}


def thin(pts: list, tol: float = 0.6) -> list:
    """Drop polyline points that lie within ``tol`` m of the straight line through their neighbours (3D)."""
    if len(pts) <= 2:
        return pts
    a = np.asarray(pts, float)
    keep = [0]
    k = 0
    for j in range(2, len(a)):
        seg = a[j] - a[k]
        L = np.linalg.norm(seg) or 1.0
        mid = a[k + 1:j]
        dev = np.linalg.norm(np.cross(mid - a[k], seg / L), axis=1).max()
        if dev > tol:
            keep.append(j - 1)
            k = j - 1
    keep.append(len(a) - 1)
    return [[r(p[0]), r(p[1]), r(p[2])] for p in a[keep]]


def simplify_track(tr: list, tol: float = 1.0) -> list:
    """Truck keyframes [t, x, y, z]: keep a point only where straight-line interpolation in time would be off by
    more than ``tol`` m (stops collapse to two points, steady driving on a straight to its ends)."""
    if len(tr) <= 2:
        return tr
    a = np.asarray(tr, float)
    keep = [0]
    k = 0
    for j in range(2, len(a)):
        t0, t1 = a[k, 0], a[j, 0]
        mid = a[k + 1:j]
        f = ((mid[:, 0] - t0) / (t1 - t0))[:, None]
        pred = a[k, 1:] + (a[j, 1:] - a[k, 1:]) * f
        if np.abs(pred - mid[:, 1:]).max() > tol or (t1 - t0) > 600:
            keep.append(j - 1)
            k = j - 1
    keep.append(len(a) - 1)
    out = []
    for p in a[keep]:
        out += [int(p[0]), r(p[1]), r(p[2]), r(p[3])]
    return out


def roads(site: dict, tol: float = 0.6) -> list:
    out = []
    for e in site["network"]["edges"].values():
        nm, cl = e.get("name", ""), e.get("class")
        kind = ("decline" if cl == "decline" or nm.startswith(("Decline", "Passing bay")) else
                "drawpoint" if "draw point" in nm else
                "level" if cl in ("drive", "access") else
                "pit" if e.get("inpit") else "haul")
        out.append({"id": e["id"], "name": e.get("name", e["id"]), "kind": kind, "cls": e.get("class"),
                    "limit": e.get("limit"), "width": e.get("width"), "oneLane": bool(e.get("oneLane")),
                    "pts": [c for p in thin(e["pts"], tol) for c in p]})
    return out


def edge_len(e: dict) -> float:
    a = np.asarray(e["pts"], float)
    return float(np.linalg.norm(np.diff(a, axis=0), axis=1).sum()) if len(a) > 1 else 0.0


def nodes(site: dict) -> dict:
    return {k: {"p": [r(v["p"][0]), r(v["p"][1]), r(v["p"][2])], "kind": v["kind"], "name": v.get("name", k)}
            for k, v in site["network"]["nodes"].items()}


def clock(t: float, start: float) -> str:
    s = int(start + t) % 86400
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}"


PART_ORDER = ["Travel Empty", "Queue Load", "Spotting", "Loading", "Travel Loaded", "Queue Dump", "Spotting Dump",
              "Dumping", "Blocked", "Standby", "Refuelling", "Down"]


def replay_pack(site: dict, res: dict) -> dict:
    """Compact replay: simplified truck keyframes, state changes, digger states, 5-minute KPI series, events."""
    cfg = res["config"]
    codes = {s: i for i, s in enumerate(PART_ORDER)}
    trucks = []
    for f in cfg["fleet"]:
        tid = f["id"]
        if tid not in res["tracks"]:
            continue
        trucks.append({"id": tid, "route": f["route"], "cls": f["cls"],
                       "payloadT": cfg["truckClasses"][f["cls"]]["payloadT"],
                       "k": simplify_track(res["tracks"][tid]),
                       "s": [c for t, st, ld in res["states"][tid] for c in (t, codes.get(st, 0), ld)]})
    lstates = sorted({s for v in res["loaders"].values() for _, s, _, _ in v})
    loaders = {lid: {"name": cfg["loaders"][lid].get("name", lid), "material": cfg["loaders"][lid].get("material"),
                     "bucketM3": cfg["loaders"][lid].get("bucketM3"),
                     "s": [[t, lstates.index(s), n, b] for t, s, n, b in v]} for lid, v in res["loaders"].items()}
    ser = [{"t": s["t"], "tons": round(s["tons"]), "ore": round(s["tOre"]), "waste": round(s["tWaste"]),
            "qLoad": s["queueLoad"], "blocked": s["blocked"]} for s in res["series"] if s["t"] % 300 == 0]
    k = res["kpis"]
    start = cfg.get("startClock", 0)
    keep = ("broke down", "repaired", "blast", "Blast", "crib", "break", "Break", "shift", "Shift", "tramming", "refuel",
            "sent from", "back to", "workshop", "started", "complete", "finished", "next block", "starts block")
    log = [{"t": e["t"], "clock": clock(e["t"], start), "msg": e["msg"]} for e in res["log"]
           if any(w in e["msg"] for w in keep) and "dumped" not in e["msg"] and "blocked" not in e["msg"]]
    names = {"change": "Shift change: trucks stop for {m} min", "break": "Crib break: trucks stop for {m} min",
             "blast": "Blast in the pit: trucks keep clear for {m} min"}
    log += [{"t": w["a"], "clock": clock(w["a"], start), "msg": names[w["kind"]].format(m=round((w["b"] - w["a"]) / 60))}
            for w in res["windows"] if w["kind"] in names]
    log += [{"t": w["b"], "clock": clock(w["b"], start), "msg": "Work resumes"} for w in res["windows"] if w["b"] < cfg["durationH"] * 3600]
    log.sort(key=lambda e: e["t"])
    return {"durationS": cfg["durationH"] * 3600, "warmS": res["warm"], "startClock": start, "states": PART_ORDER,
            "loaderStates": lstates, "trucks": trucks, "loaders": loaders, "series": ser, "log": log[:400],
            "kpis": kpi_summary(k), "windows": [{"a": w["a"], "b": w["b"], "kind": w["kind"]} for w in res["windows"]],
            "nodes": {n: v["p"] for n, v in nodes(site).items()}}


def kpi_summary(k: dict) -> dict:
    return {"hours": r(k["hours"], 2), "tons": round(k["tons"]), "trips": k["trips"], "tPerH": round(k["tPerH"]),
            "litresPerT": r(k["litresPerT"], 3), "costPerT": r(k["costs"]["perT"], 2),
            "truckAvailability": r(k["truckAvailability"] * 100, 1), "repairs": k.get("repairs"), "refuels": k.get("refuels"),
            "byRoute": {n: {"loads": v["loads"], "tons": round(v["tons"]), "cycleMin": r(v["avgCycleMin"], 2)}
                        for n, v in k["byRoute"].items() if v["loads"]},
            "byLoader": {n: {"loads": v["loads"], "tons": round(v["tons"]), "utilPct": r(v["utilisation"] * 100, 1),
                             "availPct": r(v["availability"] * 100, 1)} for n, v in k["byLoader"].items()},
            "byDump": {n: {"name": v["name"], "loads": v["loads"], "tons": round(v["tons"])} for n, v in k["byDump"].items()},
            "byMaterial": {n: round(v["tons"]) for n, v in k["byMaterial"].items()},
            "stateHours": {n: r(v / 3600, 2) for n, v in k["stateTot"].items() if v}}


def cycle_pack(res: dict) -> dict:
    """Mean cycle breakdown per route and one real example cycle per route (its truck's track and states)."""
    out = {}
    for route in sorted({c["route"] for c in res["cycles"]}):
        cyc = [c for c in res["cycles"] if c["route"] == route]
        mean = {p: sum(c["parts"].get(p, 0) for c in cyc) / len(cyc) for p in PART_ORDER}
        tot = [c["total"] for c in cyc]
        # example: the cycle closest to the median length, after the first hour, with no stop for a break or a repair
        clean = [c for c in cyc if c["t"] - c["total"] > 3600 and not any(c["parts"].get(p) for p in ("Standby", "Down", "Refuelling"))]
        med = statistics.median(tot)
        ex = min(clean or cyc, key=lambda c: abs(c["total"] - med))
        t0, t1 = ex["t"] - ex["total"], ex["t"]
        raw = [p for p in res["tracks"][ex["truck"]] if t0 - 2 <= p[0] <= t1 + 2]
        sts = res["states"][ex["truck"]]
        seq = []
        for i, (t, st, _ld) in enumerate(sts):
            te = sts[i + 1][0] if i + 1 < len(sts) else t1
            if te <= t0 or t >= t1:
                continue
            if min(te, t1) - max(t, t0) >= 1 and not (st == "Dumping" and t <= t0):
                seq.append([max(t, t0) - t0, min(te, t1) - t0, st])
        out[route] = {"loader": cyc[0]["loader"], "dests": sorted({c["dest"] for c in cyc}), "n": len(cyc),
                      "meanS": {p: r(v, 1) for p, v in mean.items() if v > 0.05},
                      "meanTotalS": r(statistics.mean(tot), 1), "p10S": r(np.percentile(tot, 10), 1), "p90S": r(np.percentile(tot, 90), 1),
                      "example": {"truck": ex["truck"], "dest": ex["dest"], "material": ex["material"], "tons": r(ex["tons"], 1),
                                  "startClock": clock(t0, res["config"].get("startClock", 0)), "totalS": ex["total"],
                                  "parts": ex["parts"], "states": seq,
                                  "k": [c for p in raw for c in (p[0] - t0, p[1], p[2], p[3])]},
                      "est": {k2: (r(v, 1) if isinstance(v, (int, float)) else v) for k2, v in res["est"].get(route, {}).items()
                              if k2 in ("distLoadedM", "distEmptyM", "passes", "payload", "cycleMin", "needed", "match", "tph")},
                      "estParts": {k2: r(v, 1) for k2, v in res["est"].get(route, {}).get("parts", {}).items()}}
    return out


def fleet_with(site: dict, per_route: int) -> dict:
    s = copy.deepcopy(runner.engine_input(site))
    cfg = s["config"]
    proto = {f["route"]: f for f in cfg["fleet"]}
    fleet, n = [], 1
    for route in cfg["routes"]:
        if route not in proto:
            continue
        for _ in range(per_route):
            fleet.append({**proto[route], "id": f"HT{n:02d}"})
            n += 1
    cfg["fleet"] = fleet
    return s


def match_pack(site: dict, est: dict, max_n: int, seeds: list[int]) -> dict:
    rows = []
    for n in range(1, max_n + 1):
        runs = []
        for sd in seeds:
            res = runner.run(fleet_with(site, n), seed=sd)
            k = res["kpis"]
            trips = max(1, k["trips"])
            runs.append({"tons": k["tons"], "tPerH": k["tPerH"], "trips": k["trips"],
                         "queueLoadMin": k["stateTot"].get("Queue Load", 0) / trips / 60,
                         "queueDumpMin": k["stateTot"].get("Queue Dump", 0) / trips / 60,
                         "blockedMin": k["stateTot"].get("Blocked", 0) / trips / 60,
                         "diggerUtil": statistics.mean(v["utilisation"] for v in k["byLoader"].values()) * 100,
                         "costPerT": k["costs"]["perT"], "litresPerT": k["litresPerT"],
                         "cycleMin": sum(v["avgCycleMin"] * v["loads"] for v in k["byRoute"].values()) / trips})
        m = {key: statistics.mean(x[key] for x in runs) for key in runs[0]}
        rows.append({"perDigger": n, "trucks": n * len(est), "tons": round(m["tons"]), "tPerH": round(m["tPerH"]),
                     "trips": round(m["trips"], 1), "queueLoadMin": r(m["queueLoadMin"], 2), "queueDumpMin": r(m["queueDumpMin"], 2),
                     "blockedMin": r(m["blockedMin"], 2), "diggerUtilPct": r(m["diggerUtil"], 1), "cycleMin": r(m["cycleMin"], 2),
                     "costPerT": r(m["costPerT"], 3), "litresPerT": r(m["litresPerT"], 3),
                     "match": {rt: r(n / v["needed"], 2) for rt, v in est.items() if v.get("needed")}})
        print(f"  {n} trucks per digger: {rows[-1]['tons']:,} t, queue at digger {rows[-1]['queueLoadMin']} min/load")
    return {"seeds": seeds, "rows": rows, "needed": {rt: r(v["needed"], 2) for rt, v in est.items() if v.get("needed")},
            "hours": None}


def uncertainty_pack(site: dict, n: int) -> dict:
    res = runner.run(site, replications=n)
    rep = res["replications"]
    keys = {"tons": "Tonnes per shift", "tPerH": "Tonnes per hour", "litresPerT": "Fuel, litres per tonne",
            "costPerT": "Cost per tonne (USD)", "truckAvailability": "Truck availability"}
    runs = rep["runs"]
    return {"n": rep["n"], "labels": keys,
            "runs": {k: [r(x[k] * (100 if k == "truckAvailability" else 1), 3) for x in runs] for k in keys},
            "q": {k: {p: r(rep[k][p] * (100 if k == "truckAvailability" else 1), 3) for p in ("p10", "p50", "p90", "mean")}
                  for k in keys},
            "cycleMin": {p: r(rep["cycleMin"][p], 2) for p in ("p10", "p50", "p90", "mean")},
            "variability": site["config"].get("variability"), "seed0": site["config"].get("seed"),
            "breakdowns": {**{k: {"mtbfH": v.get("mtbfH"), "mttrH": v.get("mttrH")} for k, v in site["config"]["truckClasses"].items()},
                           **{k: {"mtbfH": v.get("mtbfH"), "mttrH": v.get("mttrH")} for k, v in site["config"]["loaders"].items()}},
            "shift": site["config"].get("shift"), "hours": site["config"].get("durationH")}


def mine_pack(site: dict, terrain: dict, est: dict, with_blocks: bool) -> dict:
    cfg = site["config"]
    edges = site["network"]["edges"].values()
    out = {"name": site["name"], "source": site.get("source"), "terrain": terrain, "roads": roads(site), "nodes": nodes(site),
           "junctions": site["network"].get("junctions", []), "design": site.get("design"),
           "stats": {"roadKm": r(sum(edge_len(e) for e in edges) / 1000, 2), "edges": len(site["network"]["edges"]),
                     "junctions": len(site["network"].get("junctions", [])),
                     "loadingPoints": sum(v["kind"] == "loader" for v in site["network"]["nodes"].values()),
                     "trucks": len(cfg["fleet"]), "truckClass": sorted({f["cls"] for f in cfg["fleet"]}),
                     "payloadT": sorted({cfg["truckClasses"][f["cls"]]["payloadT"] for f in cfg["fleet"]}),
                     "diggers": {k: {"bucketM3": v.get("bucketM3"), "material": v.get("material"), "face": v.get("face")}
                                 for k, v in cfg["loaders"].items()},
                     "dumps": {k: v.get("name", k) for k, v in cfg["dumps"].items()},
                     "planDays": cfg.get("plan", {}).get("days"), "blocks": len(cfg.get("sequence", [])),
                     "planOreT": round(sum(b["tonnes"] for b in cfg.get("sequence", []) if b["material"] == "Ore")),
                     "planWasteT": round(sum(b["tonnes"] for b in cfg.get("sequence", []) if b["material"] != "Ore")),
                     "shiftH": cfg.get("durationH"), "maxGradePct": r(max_grade(site), 1)},
           "routes": {rt: {k: (r(v, 1) if isinstance(v, (int, float)) else v) for k, v in e.items()
                           if k in ("loader", "dump", "distLoadedM", "distEmptyM", "cycleMin", "needed")} for rt, e in est.items()}}
    if with_blocks and site.get("blocks"):
        b = site["blocks"]
        g = np.asarray(b["g"], float)
        sel = np.nonzero(g >= b["cutoff"])[0]
        out["blocks"] = {"size": b["size"], "element": b["element"], "unit": b["unit"], "cutoff": r(b["cutoff"], 3),
                         "xyz": [int(round(v)) for i in sel for v in (b["x"][i], b["y"][i], b["z"][i])],
                         "g": [r(g[i], 2) for i in sel]}
    return out


def max_grade(site: dict) -> float:
    gmax = 0.0
    for e in site["network"]["edges"].values():
        a = np.asarray(e["pts"], float)
        if len(a) < 2:
            continue
        d = np.linalg.norm(np.diff(a[:, :2], axis=0), axis=1)
        dz = np.abs(np.diff(a[:, 2]))
        # grade over ~20 m windows (point spacing is 1-2 m)
        cs, cz = np.r_[0, np.cumsum(d)], np.r_[0, np.cumsum(dz * np.sign(np.diff(a[:, 2])))]
        for i in range(len(cs)):
            j = np.searchsorted(cs, cs[i] + 20)
            if j < len(cs):
                gmax = max(gmax, abs(cz[j] - cz[i]) / (cs[j] - cs[i]) * 100)
    return gmax


def ug_pack(site: dict, terrain: dict, res: dict) -> dict:
    cfg = site["config"]
    edges = site["network"]["edges"].values()
    d = site.get("design", {})
    kinds = {}
    for e in edges:
        nm = e.get("name", "")
        key = "Decline" if nm.startswith("Decline") or "Passing bay" in nm else "Level drives" if ("drive" in nm or "crosscut" in nm) \
            else "Draw points" if "draw point" in nm else "Open pit roads"
        kinds[key] = kinds.get(key, 0) + edge_len(e)
    levels = sorted({round(s["z"]) for s in d.get("stopes", [])})
    return {"name": site["name"], "source": site.get("source"), "terrain": terrain, "roads": roads(site, 0.8),
            "nodes": nodes(site), "stopes": [{k: r(s[k], 1) for k in ("x", "y", "z", "strike", "dip", "length", "height", "width")}
                                             | {"name": s["name"]} for s in d.get("stopes", [])],
            "portal": d.get("portal"), "levels": levels, "levelInterval": d.get("levelInterval"),
            "declineGradePct": d.get("declineGrade"),
            "stats": {"km": {k: r(v / 1000, 2) for k, v in kinds.items()}, "trucks": len(cfg["fleet"]),
                      "truckClass": sorted({f["cls"] for f in cfg["fleet"]}),
                      "payloadT": sorted({cfg["truckClasses"][f["cls"]]["payloadT"] for f in cfg["fleet"]}),
                      "loaders": {k: {"bucketM3": v.get("bucketM3"), "face": v.get("face"), "tramKmh": v.get("tramKmh")}
                                  for k, v in cfg["loaders"].items()},
                      "stopes": len(d.get("stopes", [])), "planDays": cfg.get("plan", {}).get("days"),
                      "planOreT": round(sum(b["tonnes"] for b in cfg.get("sequence", []))),
                      "oneLane": bool(cfg.get("roads", {}).get("singleLaneRamps"))},
            "replay": replay_pack(site, res), "cycles": cycle_pack(res)}


# ------------------------------------------------------------------ the full app
SHIM_TAG = '<script src="static-shim.js"></script>\n'
ATLAS_LINK = ('<a class="icon" href="../" title="Back to the GeoOperate atlas" aria-label="Back to the GeoOperate atlas">'
              '<i data-lucide="book-open"></i></a>\n    ')


def copy_app(app: Path) -> None:
    """The real app (viewer assets, unchanged) + the packaged demo sites + the static-server shim.

    Only ``index.html`` of the copy is edited: the shim is loaded before every other script, and a link back to the
    atlas is added to the top bar. Demo sites keep the app's own reference ``../../examples/<file>``; the shim maps it
    to ``examples/<file>`` next to the app.
    """
    for f in ASSETS.rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts:
            dest = app / f.relative_to(ASSETS)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
    (app / "examples").mkdir(exist_ok=True)
    for name in ("demo_open_pit.json", "demo_underground.json"):
        shutil.copy2(EXAMPLES / name, app / "examples" / name)
    (app / "sites.json").write_text("[]\n", encoding="utf-8")    # the server's own site list: none on a static host
    html = app / "index.html"
    t = html.read_text(encoding="utf-8")
    head = '<link rel="stylesheet" href="styles.css'
    help_btn = '<button class="icon" title="Getting started (F1)"'
    if head not in t or help_btn not in t:
        raise SystemExit("app index.html changed: update copy_app() in tools/build_site.py")
    t = t.replace(head, SHIM_TAG + head, 1).replace(help_btn, ATLAS_LINK + help_btn, 1)
    # a fresh version tag per build, so phones and browsers fetch the new app files instead of a cached copy
    import re as _re
    import time as _time
    stamp = _time.strftime('%Y%m%d%H%M%S')
    t = _re.sub(r'\?v=[0-9A-Za-z._-]+', f"?v={stamp}", t)
    for js in app.glob("*.js"):                       # the app's own modules import each other with ?v= too
        src = js.read_text(encoding="utf-8")
        new_src = _re.sub(r"(\./[A-Za-z0-9_-]+\.js)\?v=[0-9A-Za-z._-]+", rf"\1?v={stamp}", src)
        if new_src != src:
            js.write_text(new_src, encoding="utf-8", newline="\n")
    html.write_text(t, encoding="utf-8", newline="\n")


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-o", "--out", default=str(ROOT / "site"))
    ap.add_argument("--quick", action="store_true", help="fewer runs (page check only)")
    a = ap.parse_args()
    out = Path(a.out)
    data = out / "data"
    if out.exists():                     # a build output: emptied and written again (the folder itself is kept)
        for f in out.iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
    data.mkdir(parents=True)
    proj = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = proj["version"]
    words = proj["maintainers"][0]["name"].split()            # first and family name of the maintainer
    maintainer = f"{words[0]} {words[-1]}"
    if not runner.available_backends():
        raise SystemExit("no JavaScript engine for GeoOperate: pip install mini-racer")

    op = json.loads((EXAMPLES / "demo_open_pit.json").read_text(encoding="utf-8"))
    ug = json.loads((EXAMPLES / "demo_underground.json").read_text(encoding="utf-8"))
    write = lambda name, obj: (data / name).write_text(json.dumps(obj, separators=(",", ":")), encoding="utf-8")  # noqa: E731

    print("open pit: one shift, truck positions every 2 s ...")
    res = track(op)
    terrain = merged_terrain(op)
    mine = mine_pack(op, terrain, res["est"], with_blocks=True)
    write("openpit.json", mine)
    rp = replay_pack(op, res)
    write("replay_openpit.json", rp)
    write("cycle.json", cycle_pack(res))
    print(f"  {res['kpis']['tons']:,.0f} t, {res['kpis']['trips']} loads")

    print("fleet size: trucks per digger ...")
    seeds = [op["config"]["seed"]] if a.quick else [op["config"]["seed"] + i * 101 for i in range(3)]
    write("match.json", match_pack(op, res["est"], 4 if a.quick else 8, seeds))

    n = 6 if a.quick else 40
    print(f"repeat runs (P10 / P50 / P90): {n} ...")
    write("uncertainty.json", uncertainty_pack(op, n))

    print("underground: one shift ...")
    ures = track(ug)
    write("underground.json", ug_pack(ug, merged_terrain(ug), ures))
    print(f"  {ures['kpis']['tons']:,.0f} t, {ures['kpis']['trips']} loads")

    write("meta.json", {"version": version, "built": dt.date.today().isoformat(), "engine": runner.available_backends()[0],
                        "data": "Demo Mine (synthetic, no real data): packaged demo sites demo_open_pit.json and demo_underground.json"})

    # static files
    for f in SITE_SRC.rglob("*"):
        if f.is_file():
            dest = out / f.relative_to(SITE_SRC)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
    copy_app(out / "app")
    html = out / "index.html"
    html.write_text(html.read_text(encoding="utf-8").replace("{{VERSION}}", version).replace("{{MAINTAINER}}", maintainer), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"{out}: {size / 1e6:.2f} MB in {sum(1 for f in out.rglob('*') if f.is_file())} files")
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--_track":
        _track_worker(sys.argv[2], sys.argv[3])
    sys.exit(main())
