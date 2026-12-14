"""GeoOperate command line.

    geooperate app [--site SITE.json] [--port 8590]           open the viewer (optionally on a site file)
    geooperate from-geomineplan PROJECT.yaml -o SITE.json      GeoMinePlan project -> GeoOperate site
    geooperate check SITE.json [--markdown REPORT.md]          road-network checks (GeoToolkit issue table if installed)
    geooperate to-minegeo RESULTS.json --date YYYY-MM-DD -o MOVEMENTS.csv   simulated shift -> MineGeo movements
    geooperate template -o MY_SITE.xlsx [--surface GROUND.asc] [--example-surface DEMO.asc]   Excel site template
    geooperate new-site --surface GROUND.asc --template MY_SITE.xlsx -o SITE.json [--detail FINE.asc] [--crs EPSG:xxxx]
    geooperate demo [open-pit|underground] [--copy DIR] [--inputs DIR]   open a packaged demo (or write template examples)
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import sys
import threading
import time
import webbrowser
from pathlib import Path

ASSETS = Path(__file__).parent / "viewer" / "assets"
EXAMPLES = Path(__file__).parent / "examples"
# packaged demo sites; the app lists them as ../../examples/<file> (the same path in a source checkout)
DEMOS = {"open-pit": "demo_open_pit.json", "underground": "demo_underground.json"}


# the app tells the server it is open (GET /__alive every few seconds, POST /__bye when the tab closes); once no app
# tab has been heard from, the server stops by itself. It never stops before the first tab has connected.
ALIVE_TIMEOUT_S = 60.0    # no heartbeat for this long (tab closed, browser quit or crashed) -> stop
BYE_GRACE_S = 8.0         # after a tab says goodbye: wait this long for a reload or another tab


def _serve(port: int, query: str = "", site: Path | None = None, no_browser: bool = False,
           keep_running: bool = False) -> int:
    seen: dict[str, float | None] = {"deadline": None}   # monotonic time to stop at; None = no tab has connected yet
    lock = threading.Lock()

    def heard(grace: float) -> None:
        with lock:
            seen["deadline"] = time.monotonic() + grace

    class Handler(http.server.SimpleHTTPRequestHandler):
        def _empty(self, code: int = 204) -> None:
            self.send_response(code); self.send_header("Cache-Control", "no-store"); self.end_headers()

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if self.path.split("?")[0] == "/__alive":
                heard(ALIVE_TIMEOUT_S); self._empty(); return
            super().do_GET()

        def do_POST(self) -> None:  # noqa: N802 - http.server API
            if self.path.split("?")[0] == "/__bye":
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                heard(BYE_GRACE_S); self._empty(); return
            self._empty(404)

        def translate_path(self, path: str) -> str:
            p = path.split("?")[0]
            if site and p == "/site.json":
                return str(site)
            if p.startswith("/examples/"):
                f = (EXAMPLES / p[len("/examples/"):]).resolve()
                return str(f) if f.parent == EXAMPLES.resolve() else str(EXAMPLES / "-")
            return super().translate_path(path)

        def log_message(self, *args) -> None:  # quiet
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=str(ASSETS)))
    url = f"http://127.0.0.1:{port}/index.html" + query
    print(f"GeoOperate at {url}  (Ctrl+C to stop" + ("" if keep_running else "; stops by itself when the app's tab is closed") + ")")
    if not no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    stopped = threading.Event()

    def watchdog() -> None:
        while not stopped.wait(1.0):
            with lock:
                dl = seen["deadline"]
            if dl is not None and time.monotonic() > dl:
                print("The app's browser tab was closed - GeoOperate stopped.")
                srv.shutdown(); return

    if not keep_running:
        threading.Thread(target=watchdog, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stopped.set(); srv.server_close()
    return 0


def _cmd_app(a: argparse.Namespace) -> int:
    site = Path(a.site).resolve() if a.site else None
    if site and not site.exists():
        raise FileNotFoundError(f"site file not found: {a.site}")
    return _serve(a.port, "?site=/site.json" if site else "", site, a.no_browser, a.keep_running)


def _cmd_from_geomineplan(a: argparse.Namespace) -> int:
    from .connectors.geomineplan import site_from_geomineplan

    res = site_from_geomineplan(a.project, crusher=tuple(a.crusher) if a.crusher else None,
                                workshop=tuple(a.workshop) if a.workshop else None)
    out = res.write(a.output)
    i = res.info
    print(f"{out}: {i['roads_km']:.2f} km of road, {i['junctions']} junctions, {len(res.site['config']['fleet'])} trucks")
    for s in i.get("assumed", []):
        print("  assumed:", s)
    return 0


def _cmd_check(a: argparse.Namespace) -> int:
    site = json.loads(Path(a.site).read_text(encoding="utf-8"))
    try:
        from .connectors.geotoolkit import issues_markdown, site_issues

        issues = site_issues(site)
        text = issues_markdown(issues, f"Site checks: {site.get('name', a.site)}")
        errors = sum(i.severity == "error" for i in issues)
    except ImportError:
        from .validate import check_site

        f = check_site(site)
        text = "\n".join(f"{x['severity']:8s} {x['item']}: {x['message']}" for x in f) + "\n"
        errors = sum(x["severity"] == "error" for x in f)
    if a.markdown:
        Path(a.markdown).write_text(text, encoding="utf-8")
    print(text)
    return 1 if errors else 0


def _cmd_to_minegeo(a: argparse.Namespace) -> int:
    from .connectors.minegeo import check_movements, movements_from_results

    res = json.loads(Path(a.results).read_text(encoding="utf-8"))
    df = movements_from_results(res, a.date, ore_class=a.ore_class)
    df.to_csv(a.output, index=False)
    print(f"{a.output}: {len(df)} movement rows, {df.loads.sum()} loads, {df.tonnes_dry.sum():,.0f} t")
    try:
        chk = check_movements(df)
        print("MineGeo check:", "no issues" if chk.issues.empty else chk.summary().to_string(index=False))
    except ImportError:
        print("(MineGeo not installed: table not checked)")
    return 0


def _cmd_template(a: argparse.Namespace) -> int:
    from .newsite import example_ground, write_ascii_grid, write_template

    if a.example_surface:
        print(f"{write_ascii_grid(example_ground(), a.example_surface)}: example surface (bowl pit) for the worked example")
    out = write_template(a.output, surface=a.surface)
    print(f"{out}: site template with a worked example" + (f" fitted to {a.surface}" if a.surface else "")
          + " - fill it in, then run: geooperate new-site --surface <ground> --template " + str(out) + " -o site.json")
    return 0


def _cmd_new_site(a: argparse.Namespace) -> int:
    from .newsite import TemplateError, assumed_markdown, site_from_template

    try:
        res = site_from_template(a.surface, a.template, detail=a.detail, crs=a.crs, name=a.name,
                                 underground=a.underground, log=print if a.underground else None)
    except TemplateError as exc:
        print(f"{a.template}: {len(exc.errors)} problem(s) - site not built")
        for e in exc.errors:
            print("  " + e)
        return 2
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}")
        return 2
    out = res.write(a.output)
    md = out.parent / "site_assumed.md"
    if a.underground:
        md.write_text("# Assumed values\n\n" + "\n".join(f"- {s_}" for s_ in res.info["assumed"]) + "\n", encoding="utf-8")
    else:
        md.write_text(assumed_markdown(res, surface=str(a.surface), template=str(a.template), output=str(out)), encoding="utf-8")
    i, cfg = res.info, res.site["config"]
    if a.underground:
        print(f"{out}: underground, {i['road_km']:.2f} km of tunnels, portals {', '.join(i['portals'])}, "
              f"{len(cfg['routes'])} routes, {len(cfg['fleet'])} trucks")
    else:
        print(f"{out}: {i['roads_km']:.2f} km of road, {i['junctions']} junctions, {len(cfg['routes'])} routes, "
              f"{len(cfg['fleet'])} trucks")
    print(f"assumed values ({len(i['assumed'])}), also in {md}:")
    for s_ in i["assumed"]:
        print("  - " + s_)
    return 0


def _cmd_ug_network(a: argparse.Namespace) -> int:
    import numpy as np

    from . import underground as U
    T = U.GridTransform(*a.grid) if a.grid else U.GridTransform()
    if a.fit_control:
        t = _read_table(a.fit_control).rename(columns=str.lower)
        need = {"x", "y", "z", "e", "n"}
        if not need <= set(t.columns):
            print(f"error: control points need columns x, y, z (mine grid) and E, N, RL (project) - have {', '.join(t.columns)}")
            return 2
        real = np.c_[t.e, t.n, t.rl if "rl" in t else t.z]
        T, mis = U.fit_transform(np.c_[t.x, t.y, t.z], real)
        print(f"fitted on {len(t)} points: rotation {T.rot_deg:.4f} deg, scale {T.scale:.6f}, shift E {T.tx:.2f} N {T.ty:.2f}, RL {T.dz:+.2f}; "
              f"misfit median {np.median(mis):.2f} m, max {mis.max():.2f} m")
    tri = U.read_solid(a.survey)
    print(f"{len(tri):,} triangles read from {a.survey}")
    if not T.identity:
        tri = T.apply(tri)
    net = U.network_from_solid(tri, voxel=a.voxel, tunnel_width=a.width, max_grade=a.max_grade / 100, log=print)
    for n in U.reconnect_lost_ramps(net):
        print("  " + n)
    net["transform"] = T.__dict__
    out = U.save_network(net, a.output)
    png = U.check_figure(net, Path(a.output).with_suffix(".png"), tri)
    print(f"{out}: network; check picture {png}")
    return 0


def _read_table(path: str):
    import pandas as pd
    return pd.read_excel(path) if str(path).lower().endswith((".xlsx", ".xls")) else pd.read_csv(path)


def _cmd_calibrate(a: argparse.Namespace) -> int:
    import json

    from .calibrate import auto_calibrate, calibrate_speed, calibration_report, load_results
    site = json.loads(Path(a.site).read_text(encoding="utf-8")) if a.site else None
    if a.results:                                    # one step from an exported run
        out = calibrate_speed(load_results(a.results), _read_table(a.observed),
                              (site or {}).get("config", {}).get("calib", {}).get("speedFactor"))
    elif site:                                       # run - compare - adjust until within the target
        out = auto_calibrate(site, _read_table(a.observed), hours=a.hours, target_pct=a.target, backend=a.engine)
    else:
        print("calibrate needs --results (an exported run) or --site (runs the engine itself)", file=sys.stderr)
        return 2
    md = calibration_report(out)
    print(md)
    if a.markdown:
        Path(a.markdown).write_text(md, encoding="utf-8")
    if site and a.output:
        site["config"].setdefault("calib", {})["speedFactor"] = round(out["speedFactor"], 4)
        Path(a.output).write_text(json.dumps(site, separators=(",", ":")), encoding="utf-8")
        print(f"{a.output}: site with speed factor {out['speedFactor']:.3f}")
    return 0


def _value(text: str):
    """--set values: JSON when it parses (numbers, true/false, lists, objects), otherwise text."""
    import json
    try:
        return json.loads(text)
    except ValueError:
        return text


def _cmd_run(a: argparse.Namespace) -> int:
    import json

    from .runner import EngineError, run
    opts = {}
    for kv in a.set or []:
        k, _, v = kv.partition("=")
        opts[k.strip()] = _value(v.strip())
    try:
        res = run(a.site, hours=a.hours, seed=a.seed, options=opts or None, replications=a.replications,
                  backend=a.engine, timeout=a.timeout)
    except EngineError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if "replications" in res:
        r = res["replications"]
        print(f"{r['n']} runs ({res['engine']}):")
        for name, key in (("t/h", "tPerH"), ("cycle min", "cycleMin"), ("fuel L/t", "litresPerT"), ("cost /t", "costPerT"),
                          ("truck availability", "truckAvailability")):
            q = r[key]
            print(f"  {name:20s} P10 {q['p10']:10,.2f}  P50 {q['p50']:10,.2f}  P90 {q['p90']:10,.2f}")
    else:
        k = res["kpis"]
        print(f"{k['hours']:.1f} h measured ({res['engine']}): {k['tons']:,.0f} t, {k['trips']} trips, {k['tPerH']:,.0f} t/h, "
              f"{k['litresPerT']:.3f} L/t, truck availability {k['truckAvailability'] * 100:.1f} %")
        for name, r in k["byRoute"].items():
            if r["loads"]:
                print(f"  {name}: {r['loads']} loads, {r['tons']:,.0f} t, cycle {r['avgCycleMin']:.2f} min")
        if res.get("missing"):
            print(f"  routes left out (no road): {', '.join(res['missing'])}")
    if a.output:
        Path(a.output).write_text(json.dumps(res, separators=(",", ":")), encoding="utf-8")
        print(f"{a.output}: results written")
    if a.report and "kpis" in res:
        from .report import write_report
        print(f"{write_report(res, a.report)}: report written")
    return 0


def _cmd_validate(a: argparse.Namespace) -> int:
    from .calibrate import compare_plain, compare_with_actual, load_results, validation_report
    act = _read_table(a.actual)
    cols = {c.lower() for c in act.columns}
    if "tonnes_dry" in cols:                         # MineGeo production movements
        t = compare_with_actual(load_results(a.results), act, a.date, by=tuple((a.by or "destination_type,material_class").split(",")),
                                tolerance_pct=a.tolerance)
    else:                                            # plain table: date, shift, source, destination, material, loads, tonnes
        t = compare_plain(load_results(a.results), act, a.date, by=tuple((a.by or "destination,material").split(",")),
                          tolerance_pct=a.tolerance)
    md = validation_report(t, a.date, a.tolerance)
    print(md)
    if a.markdown:
        Path(a.markdown).write_text(md, encoding="utf-8")
    return 0


def _cmd_import_sequence(a: argparse.Namespace) -> int:
    from . import sequence_import as SI
    kv = lambda items: dict(s.split("=", 1) for s in (items or []))  # noqa: E731
    try:
        table = SI.read_table(a.schedule, a.sheet)
        lv = SI.levels_from_template(a.template) if (a.levels and a.template) else None
        if a.levels and not lv:
            print("error: --levels needs a template whose Diggers sheet has RL values"); return 2
        imp = SI.import_schedule(table, mapping=kv(a.map), start_date=a.start_date, digger=a.digger,
                                 dest_by_material=kv(a.dest), digger_by_level=lv, material=a.material)
        if a.polygons:
            SI.attach_polygons(imp, SI.read_polygons(a.polygons, a.id_field))
    except (ValueError, KeyError, FileNotFoundError) as exc:
        print(f"error: {exc}"); return 2
    print(f"{len(imp.rows)} blocks for {len({r['digger'] for r in imp.rows})} digger(s); columns matched:")
    for n in imp.notes:
        print("  " + n)
    unmatched = [c for c in table.columns if c not in imp.mapping.values()]
    if unmatched:
        print(f"  not used: {', '.join(map(str, unmatched))}  (name them with --map field=column if needed)")
    if a.output:
        cols = [c for c in SI.SEQ_COLS if any(c in r for r in imp.rows)]
        imp.table()[cols].to_csv(a.output, index=False)
        print(f"{a.output}: sequence rows")
    if a.template and not a.dry_run:
        SI.write_into_template(imp, a.template, days=a.days)
        print(f"{a.template}: Sequence sheet replaced, Plan start {imp.start_date or '(unchanged)'}")
    return 0


def _cmd_demo(a: argparse.Namespace) -> int:
    if a.inputs:
        from .demo import build_demos
        out = build_demos(a.inputs)
        for name, files in out.items():
            print(f"{name.replace('_', ' ')} example:")
            for k, p in files.items():
                print(f"  {k:9s} {p}")
        print(f"open one with:  geooperate app --site {out['underground']['site']}")
        return 0
    f = EXAMPLES / DEMOS[a.kind]
    if not f.exists():
        raise FileNotFoundError(f"demo site missing from the package: {f}")
    if a.copy:
        dest = Path(a.copy); dest.mkdir(parents=True, exist_ok=True)
        (dest / f.name).write_bytes(f.read_bytes())
        print(f"{dest / f.name}: demo site copied")
        return 0
    return _serve(a.port, f"?site=../../examples/{f.name}", no_browser=a.no_browser, keep_running=a.keep_running)


def parse_whatif(text: str) -> dict:
    """``digger-down:EX01:4[:at_h]``, ``trucks:ROUTE:-2``, ``road-closed:E1,E2``, ``crusher-down:CR01:3[:at_h]``,
    ``wet-roads[:20]``, ``fleet-status:HT01,HT02[:EX02]`` (trucks, then loaders, not available)."""
    kind, *a = text.split(":")
    try:
        if kind in ("digger-down", "crusher-down"):
            return {"kind": kind, "id": a[0], "hours": float(a[1]) if len(a) > 1 else 4.0, "atH": float(a[2]) if len(a) > 2 else 0.0}
        if kind == "trucks":
            return {"kind": kind, "route": a[0], "delta": int(a[1])}
        if kind == "road-closed":
            return {"kind": kind, "edges": [e for e in a[0].split(",") if e]}
        if kind == "wet-roads":
            return {"kind": kind, "speedPct": float(a[0]) if a else 20.0}
        if kind == "fleet-status":
            return {"kind": kind, "trucks": [x for x in (a[0] if a else "").split(",") if x],
                    "loaders": [x for x in (a[1] if len(a) > 1 else "").split(",") if x]}
    except (IndexError, ValueError) as exc:
        raise ValueError(f"cannot read scenario {text!r}: {parse_whatif.__doc__}") from exc
    raise ValueError(f"unknown scenario kind {kind!r}: use digger-down, trucks, road-closed, crusher-down, wet-roads, fleet-status")


def read_fleet_status(path: str) -> dict:
    """A CSV / XLSX with columns ``id`` and ``available`` (Y/N): what is not available today."""
    import pandas as pd
    df = pd.read_excel(path) if str(path).lower().endswith((".xlsx", ".xls")) else pd.read_csv(path)
    df.columns = [str(c).strip().lower() for c in df.columns]
    if not {"id", "available"} <= set(df.columns):
        raise ValueError(f"{path}: needs columns id and available (Y/N)")
    out = df[df.available.astype(str).str.strip().str.upper().str[:1].isin(["N", "0", "F"])]["id"].astype(str).str.strip().tolist()
    return {"kind": "fleet-status", "ids": out}


def whatif_markdown(res: dict, title: str) -> str:
    b = res["base"]["summary"]
    rows = [("Base case", b, None)] + [(r["label"], r["summary"], r["diffPct"]) for r in res["runs"]]
    out = [f"# {title}", "", "| Scenario | Tonnes | vs base | t/h | Trips | Cycle min | Queue % | Busiest loader | Note |",
           "|---|---|---|---|---|---|---|---|---|"]
    for name, s, d in rows:
        note = ("no road: " + ", ".join(s.get("noRoad", []))) if s.get("noRoad") else ""
        vs = "" if d is None else "{:+.1f} %".format(d["tons"])
        out.append(f"| {name} | {s['tons']:,.0f} | {vs} | {s['tPerH']:,.0f} | {s['trips']:,} | "
                   f"{s['cycleMin']:.1f} | {s['queuePct']:.0f} | {s['busiestLoader']} | {note} |")
    return "\n".join(out) + "\n"


def _cmd_whatif(a: argparse.Namespace) -> int:
    from .runner import run
    site = json.loads(Path(a.site).read_text(encoding="utf-8"))
    cfg = site.get("config", {})
    scen = [parse_whatif(s) for s in a.scenario or []]
    if a.fleet_status:
        st = read_fleet_status(a.fleet_status)
        trucks = {f["id"] for f in cfg.get("fleet", [])}
        scen.insert(0, {"kind": "fleet-status", "trucks": [i for i in st["ids"] if i in trucks],
                        "loaders": [i for i in st["ids"] if i in cfg.get("loaders", {})]})
    if not scen:
        print("loaders:", ", ".join(cfg.get("loaders", {})), "| dumps:", ", ".join(cfg.get("dumps", {})),
              "| routes:", ", ".join(cfg.get("routes", {})))
        raise ValueError("give at least one --scenario (or --fleet-status)")
    res = run(site, hours=a.hours, whatif=scen)["whatif"]
    md = whatif_markdown(res, f"What-if: {site.get('name', a.site)}, {a.hours or cfg.get('durationH', 12)} h")
    print(md)
    if a.markdown:
        Path(a.markdown).write_text(md, encoding="utf-8")
        print(f"{a.markdown}: written")
    return 0


def brief_html(site: dict, res: dict, unavailable: list[str]) -> str:
    """One-page shift brief (HTML, print to PDF): base case, bottleneck, diggers, routes, dumps, what-if table."""
    import datetime as _dt
    import html as _h
    b, k = res["base"]["summary"], res["base"]["kpis"]
    st = k.get("stateTot", {}) or {}
    tot = sum(st.values()) or 1
    q_load, q_dump = st.get("Queue Load", 0) / tot * 100, st.get("Queue Dump", 0) / tot * 100
    loaders = sorted(k["byLoader"].values(), key=lambda x: -x["utilisation"])
    top = loaders[0] if loaders else None
    if top and top["utilisation"] > 0.85:
        neck = f"{top['id']} is the limit ({top['utilisation'] * 100:.0f} % busy): another truck there adds little."
    elif q_load > 15:
        neck = f"Trucks queue at the diggers ({q_load:.0f} % of truck time): fewer trucks would move about the same."
    elif q_dump > 10:
        neck = f"Trucks queue at the dumps ({q_dump:.0f} % of truck time): open another tipping spot."
    else:
        neck = "Diggers wait for trucks: one more truck on the busiest route adds tonnes."
    e = _h.escape

    def table(head, rows):
        return ("<table><tr>" + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr>"
                + "".join("<tr>" + "".join(f"<td>{e(str(v))}</td>" for v in r) + "</tr>" for r in rows) + "</table>")
    wi = [("Base case", f"{b['tons']:,.0f}", "", f"{b['tPerH']:,.0f}", b["trips"], f"{b['cycleMin']:.1f}", f"{b['queuePct']:.0f}")]
    wi += [(r["label"], f"{r['summary']['tons']:,.0f}", "{:+.1f} %".format(r["diffPct"]["tons"]), f"{r['summary']['tPerH']:,.0f}",
            r["summary"]["trips"], f"{r['summary']['cycleMin']:.1f}", f"{r['summary']['queuePct']:.0f}") for r in res["runs"]]
    day = _dt.date.today().strftime("%d/%m/%Y")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Shift brief {day}</title><style>
body{{font:12px/1.4 Segoe UI,Arial,sans-serif;margin:18mm;color:#111}} h1{{font-size:18px;margin:0}} .sub{{color:#555;margin:2px 0 12px}}
.kpis{{display:flex;gap:10px;margin:8px 0}} .kpi{{border:1px solid #ccc;border-radius:6px;padding:6px 10px;min-width:110px}}
.kpi b{{display:block;font-size:18px}} table{{border-collapse:collapse;width:100%;margin:6px 0}} td,th{{border-bottom:1px solid #ddd;padding:3px 6px;text-align:left}}
h2{{font-size:13px;margin:12px 0 4px}} .note{{color:#555}}</style></head><body>
<h1>Shift brief - {e(site.get("name", "site"))}</h1><div class="sub">{day} - {k["hours"]:.1f} h measured - simulated with GeoOperate</div>
<div class="kpis"><div class="kpi">Tonnes<b>{b["tons"]:,.0f}</b></div><div class="kpi">Tonnes / h<b>{b["tPerH"]:,.0f}</b></div>
<div class="kpi">Trips<b>{b["trips"]:,}</b></div><div class="kpi">Average cycle<b>{b["cycleMin"]:.1f} min</b></div>
<div class="kpi">Trucks queueing<b>{b["queuePct"]:.0f} %</b></div></div>
<p><b>Bottleneck:</b> {e(neck)}</p><p><b>Not available today:</b> {e(", ".join(unavailable) or "none")}</p>
<h2>Diggers</h2>{table(["Digger", "Face", "Loads", "Tonnes", "Busy"], [(x["id"], x.get("face") or "", x["loads"], f"{x['tons']:,.0f}", f"{x['utilisation'] * 100:.0f} %") for x in loaders])}
<h2>Routes</h2>{table(["Route", "Loads", "Tonnes", "Cycle min"], [(n, r["loads"], f"{r['tons']:,.0f}", f"{r.get('avgCycleMin', 0):.1f}") for n, r in k["byRoute"].items() if r["loads"]])}
<h2>Dumps</h2>{table(["Dump", "Loads", "Tonnes", "Grade"], [(d.get("name") or d["id"], d["loads"], f"{d['tons']:,.0f}", ", ".join(f"{g} {v:.2f}" for g, v in (d.get("grades") or {}).items())) for d in k["byDump"].values() if d["loads"]])}
{"<h2>What-if</h2>" + table(["Scenario", "Tonnes", "vs base", "t/h", "Trips", "Cycle min", "Queue %"], wi) if res["runs"] else ""}
<p class="note">Simulated, not measured: calibrate against observed cycle times before using the numbers for decisions.</p></body></html>"""


def _cmd_brief(a: argparse.Namespace) -> int:
    from .runner import run
    site = json.loads(Path(a.site).read_text(encoding="utf-8"))
    cfg = site.get("config", {})
    out_ids: list[str] = []
    if a.fleet_status:
        ids = read_fleet_status(a.fleet_status)["ids"]
        trucks = {f["id"] for f in cfg.get("fleet", [])}
        cfg["unavailable"] = {"trucks": [i for i in ids if i in trucks], "loaders": [i for i in ids if i in cfg.get("loaders", {})]}
        out_ids = cfg["unavailable"]["trucks"] + cfg["unavailable"]["loaders"]
    scen = [parse_whatif(s) for s in a.scenario or []]
    res = run(site, hours=a.hours, whatif=scen or [{"kind": "wet-roads", "speedPct": 0, "label": "(base again)"}])["whatif"]
    if not scen:
        res["runs"] = []
    Path(a.output).write_text(brief_html(site, res, out_ids), encoding="utf-8")
    print(f"{a.output}: shift brief (open it in a browser; print or save as PDF)")
    return 0


def _cmd_history(a: argparse.Namespace) -> int:
    from . import history as H
    if a.action == "add":
        if not a.results:
            raise ValueError("history add needs RESULTS.json (from `geooperate run -o` or the app's full results)")
        from .calibrate import load_results
        act = _read_table(a.actual) if a.actual else None
        h = H.add(a.file, load_results(a.results), a.date, act, a.note or "", a.site)
        print(f"{a.file}: {len(h)} rows")
        return 0
    md = H.report(a.file, window=a.window, plot=a.plot)
    print(md)
    if a.output:
        Path(a.output).write_text(md, encoding="utf-8")
        print(f"{a.output}: written")
    return 0


def _cmd_actual_templates(a: argparse.Namespace) -> int:
    from .calibrate import write_actual_templates
    for p in write_actual_templates(a.output):
        print(f"{p}: template")
    print(f"{Path(a.output) / 'README_actual_data.md'}: what goes in each column")
    return 0


def _cmd_report(a: argparse.Namespace) -> int:
    from .calibrate import load_results
    from .report import write_report
    print(f"{write_report(load_results(a.results), a.output)}: report written")
    return 0


def main(argv: list[str] | None = None) -> int:
    from . import __version__
    p = argparse.ArgumentParser(prog="geooperate", description="GeoOperate haulage simulation")
    p.add_argument("--version", action="version", version=f"geooperate {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("app", help="open the viewer"); s.add_argument("--site"); s.add_argument("--port", type=int, default=8590)
    s.add_argument("--no-browser", action="store_true"); s.add_argument("--keep-running", action="store_true", help="do not stop the server when the app's browser tab is closed"); s.set_defaults(fn=_cmd_app)
    s = sub.add_parser("from-geomineplan", help="GeoMinePlan project -> site"); s.add_argument("project")
    s.add_argument("-o", "--output", required=True); s.add_argument("--crusher", type=float, nargs=2)
    s.add_argument("--workshop", type=float, nargs=2); s.set_defaults(fn=_cmd_from_geomineplan)
    s = sub.add_parser("check", help="road-network checks"); s.add_argument("site"); s.add_argument("--markdown")
    s.set_defaults(fn=_cmd_check)
    s = sub.add_parser("to-minegeo", help="simulated shift -> MineGeo movements"); s.add_argument("results")
    s.add_argument("--date", required=True); s.add_argument("-o", "--output", required=True)
    s.add_argument("--ore-class", default="HG"); s.set_defaults(fn=_cmd_to_minegeo)
    s = sub.add_parser("template", help="write the Excel site template (with a worked example)")
    s.add_argument("-o", "--output", required=True, help="template .xlsx to write")
    s.add_argument("--surface", help="fit the example's positions to this surface")
    s.add_argument("--example-surface", help="also write the example's synthetic surface (.asc) here")
    s.set_defaults(fn=_cmd_template)
    s = sub.add_parser("new-site", help="surface + filled template -> site")
    s.add_argument("--surface", required=True, help="ground surface (ASC; XYZ/DXF/OBJ/TSurf/GeoTIFF with GeoToolkit)")
    s.add_argument("--template", required=True, help="filled Excel template")
    s.add_argument("-o", "--output", required=True, help="site .json to write (site_assumed.md goes beside it)")
    s.add_argument("--detail", help="finer surface over the pit(s)"); s.add_argument("--crs", help="CRS label, e.g. EPSG:32638")
    s.add_argument("--name", help="site name (default: Project sheet)")
    s.add_argument("--underground", metavar="SURVEY_OR_NETWORK",
                   help="underground mine: the as-built survey solid (DXF 3DFACE / OBJ) or a network .json from ug-network")
    s.set_defaults(fn=_cmd_new_site)
    s = sub.add_parser("ug-network", help="underground: as-built survey solid -> tunnel road network (+ check picture)")
    s.add_argument("survey", help="survey solid: DXF (3DFACE) or OBJ; other formats with GeoToolkit")
    s.add_argument("-o", "--output", required=True, help="network .json (the check picture goes beside it as .png)")
    s.add_argument("--voxel", type=float, default=2.0, help="grid cell, m (default 2)")
    s.add_argument("--width", type=float, default=5.5, help="typical tunnel width, m (default 5.5)")
    s.add_argument("--max-grade", type=float, default=45, help="steeper pieces are raises / shafts, %% (default 45)")
    s.add_argument("--grid", type=float, nargs=5, metavar=("ROT", "SCALE", "TX", "TY", "DZ"),
                   help="mine grid -> project coordinates (rotation deg, scale, shift E, shift N, RL shift)")
    s.add_argument("--fit-control", metavar="CSV", help="fit the mine-grid transform from control points: CSV with x, y, z (mine grid) and E, N, RL")
    s.set_defaults(fn=_cmd_ug_network)
    s = sub.add_parser("calibrate", help="observed cycle times -> speed factor (and a site with it)")
    s.add_argument("--results", help="full results JSON from the app (one step); leave out to run the engine and repeat")
    s.add_argument("--observed", required=True, help="observed cycles CSV/XLSX (route or source+destination, cycle_min, optional parts)")
    s.add_argument("--site", help="site .json (to update, or to run when --results is not given)")
    s.add_argument("-o", "--output", help="calibrated site .json to write")
    s.add_argument("--hours", type=float, default=12, help="shift length for each calibration run (default 12)")
    s.add_argument("--target", type=float, default=5.0, help="stop when every route's cycle is within this per cent (default 5)")
    s.add_argument("--engine", default="auto", choices=["auto", "mini-racer", "node"])
    s.add_argument("--markdown", help="calibration report .md"); s.set_defaults(fn=_cmd_calibrate)
    s = sub.add_parser("run", help="run the simulation engine (same as the app) and print / save the results")
    s.add_argument("site", nargs="?", help="site .json (leave out for the built-in sample pit)")
    s.add_argument("--hours", type=float, help="run length (default: the site's shift)")
    s.add_argument("--seed", type=int); s.add_argument("--replications", type=int, default=1, help="> 1: P10/P50/P90 over this many seeds")
    s.add_argument("--set", action="append", metavar="KEY=VALUE",
                   help="change a setting for this run, e.g. --set dispatch=dynamic --set roads.singleLaneRamps=true")
    s.add_argument("-o", "--output", help="results .json (same as the app's full results)")
    s.add_argument("--report", help="also write the Excel report")
    s.add_argument("--engine", default="auto", choices=["auto", "mini-racer", "node"])
    s.add_argument("--timeout", type=float, default=900, help="seconds (default 900)"); s.set_defaults(fn=_cmd_run)
    s = sub.add_parser("validate", help="simulated vs actual production (MineGeo movements)")
    s.add_argument("--results", required=True)
    s.add_argument("--actual", required=True, help="actual production for the same shifts: plain CSV/XLSX (date, shift, source, "
                                                  "destination, material, loads, tonnes) or MineGeo movements")
    s.add_argument("--date", help="date of the first simulated shift, YYYY-MM-DD (default: the plan start date)")
    s.add_argument("--tolerance", type=float, default=10.0, help="per cent (default 10)")
    s.add_argument("--by", help="columns to compare by (default destination,material; MineGeo: destination_type,material_class)")
    s.add_argument("--markdown", help="validation report .md"); s.set_defaults(fn=_cmd_validate)
    s = sub.add_parser("import-sequence", help="mining schedule (CSV/XLSX export) -> the template's Sequence sheet")
    s.add_argument("schedule", help="schedule export: CSV / XLSX with block, tonnes and (equipment, start, finish, material, destination ...)")
    s.add_argument("--template", help="Excel template whose Sequence sheet (and Plan) is filled")
    s.add_argument("-o", "--output", help="also write the sequence rows as CSV")
    s.add_argument("--sheet", help="sheet of an Excel schedule (default the first)")
    s.add_argument("--map", action="append", metavar="FIELD=COLUMN", help="name a column the automatic match misses, e.g. --map digger=Fleet")
    s.add_argument("--start-date", help="plan start YYYY-MM-DD (default the earliest date in the file)")
    s.add_argument("--digger", help="one digger for every row (no equipment column)")
    s.add_argument("--material", help="one material for every row (no material column)")
    s.add_argument("--dest", action="append", metavar="MATERIAL=DUMP", help="destination per material, e.g. --dest Ore=CR01")
    s.add_argument("--levels", action="store_true", help="underground: digger from the level RL (Diggers RL in the template)")
    s.add_argument("--polygons", help="block polygons (GeoJSON, DXF, shapefile) for E/N and RL, joined on the block id")
    s.add_argument("--id-field", help="polygon attribute holding the block id")
    s.add_argument("--days", type=int, help="plan length in days (default from the last finish date)")
    s.add_argument("--dry-run", action="store_true", help="show the match, write nothing into the template")
    s.set_defaults(fn=_cmd_import_sequence)
    s = sub.add_parser("demo", help="open a packaged demo site (synthetic): open-pit or underground")
    s.add_argument("kind", nargs="?", choices=sorted(DEMOS), default="open-pit", help="which demo (default open-pit)")
    s.add_argument("--port", type=int, default=8590); s.add_argument("--no-browser", action="store_true")
    s.add_argument("--keep-running", action="store_true", help="do not stop the server when the app's browser tab is closed")
    s.add_argument("--copy", metavar="DIR", help="copy the demo's site file to DIR instead of opening it")
    s.add_argument("--inputs", "-o", metavar="DIR", help="instead: write a small example built from the template "
                   "(surface, survey, filled Excel template and the site made from them) into DIR")
    s.set_defaults(fn=_cmd_demo)
    s = sub.add_parser("whatif", help="compare what-if scenarios with the base case (digger down, trucks, road closed ...)")
    s.add_argument("site"); s.add_argument("--hours", type=float)
    s.add_argument("--scenario", action="append", metavar="KIND:ARGS",
                   help="digger-down:EX01:4[:at_h] | trucks:ROUTE:-2 | road-closed:E1,E2 | crusher-down:CR01:3[:at_h] | "
                        "wet-roads[:20] | fleet-status:HT01,HT02[:EX02]; repeat for several")
    s.add_argument("--fleet-status", metavar="CSV", help="today's fleet: columns id, available (Y/N)")
    s.add_argument("--markdown", metavar="MD"); s.set_defaults(fn=_cmd_whatif)
    s = sub.add_parser("brief", help="one-page shift brief (HTML): base case, bottleneck, diggers, routes, dumps, what-if")
    s.add_argument("site"); s.add_argument("--hours", type=float)
    s.add_argument("--fleet-status", metavar="CSV", help="today's fleet: columns id, available (Y/N)")
    s.add_argument("--scenario", action="append", metavar="KIND:ARGS", help="what-if scenarios as for `geooperate whatif`")
    s.add_argument("-o", "--output", required=True, metavar="HTML"); s.set_defaults(fn=_cmd_brief)
    s = sub.add_parser("history", help="run history: each simulated shift next to the actual, with the accuracy trend")
    s.add_argument("action", choices=["add", "report"]); s.add_argument("results", nargs="?", help="RESULTS.json (add)")
    s.add_argument("--file", required=True, help="history CSV (one per site or shared)")
    s.add_argument("--date", help="date of the first simulated shift YYYY-MM-DD"); s.add_argument("--actual", help="actual production CSV/XLSX")
    s.add_argument("--site", help="site name in the history (default the site's)"); s.add_argument("--note")
    s.add_argument("--window", type=int, default=7, help="days for the rolling accuracy (report)")
    s.add_argument("--plot", help="accuracy trend PNG (report)"); s.add_argument("-o", "--output", help="report .md")
    s.set_defaults(fn=_cmd_history)
    s = sub.add_parser("actual-templates", help="CSV templates for actual production and observed cycle times")
    s.add_argument("-o", "--output", required=True, help="folder to write them to"); s.set_defaults(fn=_cmd_actual_templates)
    s = sub.add_parser("report", help="results JSON -> Excel report (summary, trucks, diggers, routes, hourly, sequence)")
    s.add_argument("results"); s.add_argument("-o", "--output", required=True); s.set_defaults(fn=_cmd_report)
    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except (ValueError, KeyError, FileNotFoundError, ImportError) as exc:      # a clear message, not a traceback
        msg = exc.args[0] if isinstance(exc, KeyError) and exc.args else exc
        print(f"error: {msg}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
