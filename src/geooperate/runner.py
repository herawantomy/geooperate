"""Run the simulation engine (``viewer/assets/sim.js``) from Python - the same engine the app uses.

Two back ends, picked automatically:

- **mini-racer** (``pip install mini-racer``; V8 inside Python, no admin rights, works offline), the default;
- **Node.js** (``node`` on PATH), used when mini-racer is not installed or when asked for.

The engine always runs in a separate process with a time limit, so a slow or stuck run can never hang the caller.
Only the road network and the configuration go to the engine (the terrain and block model are for drawing).
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SIM_JS = Path(__file__).parent / "viewer" / "assets" / "sim.js"

# runs inside the engine: site + options in, results out (same shape as the app's "full results" JSON)
DRIVER = r"""
function __geooperate_run(input) {
  const site = input.site || {};
  const cfg = structuredClone(site.config || defaultConfig());
  if (input.hours) cfg.durationH = input.hours;
  if (input.seed != null) cfg.seed = input.seed;
  cfg.dt = input.dt || 1;
  const net = buildNetwork(site.network ? site : null);
  if (input.whatif) {                                         // base case + what-if scenarios, compared
    const w = runWhatIf(cfg, input.whatif, net, null);
    const slim = (k) => ({ hours: k.hours, tons: k.tons, trips: k.trips, tPerH: k.tPerH, byLoader: k.byLoader, byDump: k.byDump,
      byRoute: k.byRoute, stateTot: k.stateTot, costs: k.costs, sequence: k.sequence });
    return { config: cfg, whatif: { base: { summary: w.base.summary, kpis: slim(w.base.kpis) },
      runs: w.runs.map((r) => ({ ...r, kpis: slim(r.kpis) })) } };
  }
  if ((input.replications || 1) > 1) {
    const r = runReplications(cfg, input.replications, net, null);
    const brief = r.runs.map((k) => ({ tons: k.tons, tPerH: k.tPerH, bcmPerH: k.bcmPerH, litresPerT: k.litresPerT,
      costPerT: k.costs.perT, truckAvailability: k.truckAvailability, trips: k.trips }));
    delete r.runs;
    return { config: cfg, replications: { ...r, runs: brief } };
  }
  const sim = new Simulation(cfg, net);
  while (!sim.done) sim.step();
  return { config: cfg, kpis: sim.kpis(), cycles: sim.cycles, routes: sim.routes, blockLog: sim.blockLog,
    series: sim.series, log: sim.log.slice(-200), missing: sim.missing };
}
"""

# what mini-racer lacks compared with a browser / Node
POLYFILL = r"""
if (typeof structuredClone === 'undefined') globalThis.structuredClone = (v) => JSON.parse(JSON.stringify(v));
if (typeof atob === 'undefined') globalThis.atob = (s) => {
  const A = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'; let out = '', buf = 0, bits = 0;
  for (const ch of s.replace(/[^A-Za-z0-9+/]/g, '')) { buf = (buf << 6) | A.indexOf(ch); bits += 6;
    if (bits >= 8) { bits -= 8; out += String.fromCharCode((buf >> bits) & 255); } }
  return out;
};
"""


class EngineError(RuntimeError):
    """The engine could not run (no back end, a JavaScript error or the time limit)."""


def engine_script() -> str:
    """sim.js as a plain script (its ``export`` keywords removed) plus the polyfills and the driver."""
    src = SIM_JS.read_text(encoding="utf-8")
    lines = [ln[len("export "):] if ln.startswith(("export function", "export const", "export class", "export let"))
             else ln for ln in src.splitlines()]
    return POLYFILL + "\n".join(lines) + "\n" + DRIVER


def available_backends() -> list[str]:
    out = []
    try:
        import py_mini_racer  # noqa: F401
        out.append("mini-racer")
    except ImportError:
        pass
    if shutil.which("node"):
        out.append("node")
    return out


def engine_input(site: dict[str, Any] | None) -> dict[str, Any]:
    """Only what the engine reads: network, config and names (drops terrain, detail grids and blocks)."""
    if not site:
        return {}
    return {k: v for k, v in site.items() if k in ("network", "config", "origin", "name")}


def set_option(config: dict[str, Any], dotted: str, value: Any) -> None:
    """``set_option(cfg, "roads.singleLaneRamps", True)``; creates missing levels."""
    keys = dotted.split(".")
    o = config
    for k in keys[:-1]:
        o = o.setdefault(k, {})
    o[keys[-1]] = value


def run(site: dict[str, Any] | str | Path | None = None, *, hours: float | None = None, seed: int | None = None,
        options: dict[str, Any] | None = None, replications: int = 1, dt: float = 1.0, backend: str = "auto",
        timeout: float = 900, whatif: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Run a site (dict, path, or None for the built-in sample) and return the results.

    Args:
        options: dotted config keys to change for this run, e.g. ``{"dispatch": "dynamic", "roads.singleLaneRamps": True}``.
        replications: > 1 runs that many seeds and returns ``results["replications"]`` (P10/P50/P90 ...).
        whatif: scenarios (``{"kind": "digger-down", "id": "EX01", "hours": 4}`` ...) run against the base case;
            returns ``results["whatif"]`` with ``base`` and ``runs`` (summary and difference to the base case).
        backend: ``"auto"``, ``"mini-racer"`` or ``"node"``.
        timeout: seconds before the run is stopped.
    """
    data: dict[str, Any] | None = (json.loads(Path(site).read_text(encoding="utf-8")) if isinstance(site, (str, Path))
                                   else site)
    payload = copy.deepcopy(engine_input(data))
    if options:
        if "config" not in payload:
            raise EngineError("options need a site with a config (the built-in sample has its own defaults)")
        for k, v in options.items():
            set_option(payload["config"], k, v)
    have = available_backends()
    if backend == "auto":
        if not have:
            raise EngineError("no JavaScript engine: pip install mini-racer (or install Node.js)")
        backend = have[0]
    elif backend not in have:
        raise EngineError(f"back end {backend!r} is not available (have: {', '.join(have) or 'none'})")
    job = {"site": payload, "hours": hours, "seed": seed, "replications": replications, "dt": dt, "whatif": whatif}
    with tempfile.TemporaryDirectory(prefix="geooperate_") as tmp:
        tin, tout = Path(tmp) / "in.json", Path(tmp) / "out.json"
        tin.write_text(json.dumps(job), encoding="utf-8")
        if backend == "node":
            drv = Path(tmp) / "run.mjs"
            drv.write_text(_node_driver(), encoding="utf-8")
            cmd = ["node", str(drv), str(tin), str(tout)]
        else:
            cmd = [sys.executable, "-m", "geooperate.runner", str(tin), str(tout)]
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).parent.parent), env.get("PYTHONPATH", "")])
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired as e:
            raise EngineError(f"the run took longer than {timeout:.0f} s and was stopped") from e
        if not tout.exists():
            raise EngineError(f"engine ({backend}) failed: {(p.stderr or p.stdout).strip()[-1500:]}")
        res = json.loads(tout.read_text(encoding="utf-8"))
    if "error" in res:
        raise EngineError(f"engine ({backend}): {res['error']}")
    res["engine"] = backend
    return res


def _node_driver() -> str:
    url = SIM_JS.resolve().as_uri()
    return (f"import * as S from {json.dumps(url)};\nimport fs from 'node:fs';\n"
            "Object.assign(globalThis, S);\n" + DRIVER +
            "\nconst [inp, outp] = process.argv.slice(2);\n"
            "try { fs.writeFileSync(outp, JSON.stringify(__geooperate_run(JSON.parse(fs.readFileSync(inp, 'utf8'))))); }\n"
            "catch (e) { fs.writeFileSync(outp, JSON.stringify({ error: String(e && e.stack || e) })); }\n")


def _worker(inp: str, outp: str) -> None:
    """mini-racer worker (run as ``python -m geooperate.runner IN OUT``); exits hard so V8 shutdown cannot hang."""
    try:
        from py_mini_racer import MiniRacer
        ctx = MiniRacer()
        ctx.eval(engine_script())
        job = Path(inp).read_text(encoding="utf-8")
        text = ctx.eval(f"JSON.stringify(__geooperate_run({job}))")
        Path(outp).write_text(str(text), encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - report any engine error to the caller
        Path(outp).write_text(json.dumps({"error": f"{type(e).__name__}: {e}"}), encoding="utf-8")
    finally:
        sys.stdout.flush()
        os._exit(0)


if __name__ == "__main__":
    _worker(sys.argv[1], sys.argv[2])
