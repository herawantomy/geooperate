"""Calibration and validation of a GeoOperate run against what happened on site.

Both work on the app's *full results* JSON (Report -> Download full results), so no simulation runs here:

- :func:`calibrate_speed` compares simulated cycle times with observed ones (dispatch system, GPS or time study)
  and returns the speed factor that makes simulated travel match observed travel, plus spot/queue/load gaps.
- :func:`compare_with_actual` puts simulated and actual production side by side (MineGeo ``movements`` rows for the
  same shifts) by destination and material class, with the difference and a verdict.

Observed cycles CSV: one row per truck cycle (or per route with averages). Columns (case-insensitive):

==================  ====================================================================
``route``           route name as in the site, or give ``source`` + ``destination``
``cycle_min``       total cycle, minutes (required)
``travel_loaded_min``, ``travel_empty_min``, ``queue_min``, ``spot_min``, ``load_min``, ``dump_min``  optional parts
==================  ====================================================================
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .connectors.minegeo import movements_from_results

TRAVEL = ("Travel Empty", "Travel Loaded")
PARTS = {"travel_loaded_min": ("Travel Loaded",), "travel_empty_min": ("Travel Empty",), "queue_min": ("Queue Load", "Queue Dump", "Blocked"),
         "spot_min": ("Spotting", "Spotting Dump"), "load_min": ("Loading",), "dump_min": ("Dumping",)}


def load_results(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _routes(results: dict[str, Any]) -> dict[str, dict]:
    return {**results["config"].get("routes", {}), **results.get("routes", {})}


def simulated_cycles(results: dict[str, Any]) -> pd.DataFrame:
    """One row per simulated cycle with its parts in minutes."""
    rows = []
    if results.get("cycles") and "total" not in results["cycles"][0]:
        raise ValueError("these results have no cycle times - download 'full results (JSON)' from the app's Report")
    for c in results.get("cycles", []):
        p = c.get("parts", {})
        r = {"route": c["route"], "truck": c["truck"], "cycle_min": c["total"] / 60}
        for col, states in PARTS.items():
            r[col] = sum(p.get(s, 0) for s in states) / 60
        rows.append(r)
    if not rows:
        raise ValueError("the results hold no completed cycles")
    return pd.DataFrame(rows)


def _observed(observed: pd.DataFrame, results: dict[str, Any]) -> pd.DataFrame:
    df = observed.rename(columns=str.lower).copy()
    if "route" in df and df["route"].replace("", np.nan).isna().all():
        df = df.drop(columns="route")                  # an empty route column: use source + destination
    if "cycle_min" not in df:
        raise ValueError("observed cycles need a cycle_min column")
    if "route" not in df:
        if not {"source", "destination"} <= set(df):
            raise ValueError("observed cycles need route, or source + destination")
        cfg, look = results["config"], {}
        for name, r in _routes(results).items():
            L, D = cfg["loaders"].get(r["loader"], {}), cfg["dumps"].get(r["dump"], {})
            for s in {r["loader"], L.get("name"), L.get("face")} - {None}:
                for d in {r["dump"], D.get("name")} - {None}:
                    look[(str(s).lower(), str(d).lower())] = name
        df["route"] = [look.get((str(s).lower(), str(d).lower())) for s, d in zip(df.source, df.destination, strict=True)]
        bad = df[df.route.isna()]
        if len(bad):
            raise ValueError(f"observed rows {list(bad.index[:5] + 2)} match no route (source/destination names)")
    return df


def calibrate_speed(results: dict[str, Any], observed: pd.DataFrame, current_factor: float | None = None) -> dict[str, Any]:
    """Speed factor so simulated travel matches observed travel, weighted by the number of observed cycles.

    Only travel depends on speed. Observed travel = observed travel parts when given, otherwise observed cycle minus
    the simulated non-travel time of that route. Returns ``{"speedFactor", "routes": DataFrame, "notes": [...]}``.
    """
    sim = simulated_cycles(results).groupby("route").mean(numeric_only=True)
    obs_rows = _observed(observed, results)
    n_obs = obs_rows.groupby("route").size()
    obs = obs_rows.groupby("route").mean(numeric_only=True)
    factor0 = current_factor if current_factor is not None else results["config"].get("calib", {}).get("speedFactor", 1.0)
    out, notes, num, den = [], [], 0.0, 0.0
    for route, o in obs.iterrows():
        if route not in sim.index:
            notes.append(f"{route}: no simulated cycles - run longer or check the route name")
            continue
        s = sim.loc[route]  # type: ignore[call-overload]
        trav_sim = s.travel_loaded_min + s.travel_empty_min
        other_sim = s.cycle_min - trav_sim
        has_parts = {"travel_loaded_min", "travel_empty_min"} <= set(o.index) and not np.isnan(o.get("travel_loaded_min", np.nan))
        trav_obs = (o.travel_loaded_min + o.travel_empty_min) if has_parts else max(0.2, o.cycle_min - other_sim)
        w = int(n_obs[route])  # type: ignore[call-overload]
        num += trav_sim * w
        den += trav_obs * w
        row = {"route": route, "observed_cycles": w, "sim_cycle_min": s.cycle_min, "obs_cycle_min": o.cycle_min,
               "diff_pct": (s.cycle_min - o.cycle_min) / o.cycle_min * 100, "sim_travel_min": trav_sim, "obs_travel_min": trav_obs,
               "route_factor": round(factor0 * trav_sim / trav_obs, 3),
               "travel_basis": "observed parts" if has_parts else "cycle minus simulated non-travel"}
        for col in ("queue_min", "spot_min", "load_min", "dump_min"):
            if col in o.index and not np.isnan(o[col]):
                row[f"{col}_sim"], row[f"{col}_obs"] = s[col], o[col]
                if abs(s[col] - o[col]) > max(0.5, 0.25 * o[col]):
                    notes.append(f"{route}: {col.replace('_min', '')} simulated {s[col]:.1f} min vs observed {o[col]:.1f} min - "
                                 + {"queue_min": "check fleet size / dispatch", "spot_min": "set spotLoadS / spotDumpS",
                                    "load_min": "set bucket, fill or passS", "dump_min": "set dumpS"}[col])
        out.append(row)
    if not den:
        raise ValueError("no observed route matched a simulated route")
    factor = float(np.clip(factor0 * num / den, 0.3, 2.0))
    if abs(factor - factor0 * num / den) > 1e-9:
        notes.append("speed factor clipped to 0.3-2.0 - check the observed data")
    notes.append("speed limits cap the factor's effect: run again with the new factor and repeat until the cycle gap is under 5 %")
    return {"speedFactor": factor, "previousFactor": factor0, "routes": pd.DataFrame(out), "notes": notes}


def auto_calibrate(site: dict[str, Any], observed: pd.DataFrame, *, hours: float = 12, target_pct: float = 5.0,
                   max_iter: int = 6, backend: str = "auto") -> dict[str, Any]:
    """Run, compare, adjust the speed factor, and repeat until every route's cycle is within ``target_pct``.

    Needs a JavaScript engine (see :mod:`geooperate.runner`). Returns :func:`calibrate_speed`'s result plus
    ``history`` (factor and worst cycle gap per run), ``converged`` and the calibrated ``site``.
    """
    import copy

    from .runner import run
    site = copy.deepcopy(site)
    history, out, worst = [], None, float("inf")
    for i in range(max_iter):
        res = run(site, hours=hours, backend=backend)
        out = calibrate_speed(res, observed)
        worst = float(out["routes"].diff_pct.abs().max())
        history.append({"run": i + 1, "speed_factor": out["previousFactor"], "worst_cycle_gap_pct": worst})
        if worst <= target_pct:
            break
        site["config"].setdefault("calib", {})["speedFactor"] = round(out["speedFactor"], 4)
    assert out is not None
    hist = pd.DataFrame(history)
    converged = worst <= target_pct
    if converged:
        out["speedFactor"] = site["config"].get("calib", {}).get("speedFactor", 1.0)
    else:                                            # keep the best run, not the last one tried
        best = hist.loc[hist.worst_cycle_gap_pct.idxmin()]  # type: ignore[call-overload]
        out["speedFactor"] = float(best.speed_factor)
        site["config"].setdefault("calib", {})["speedFactor"] = round(out["speedFactor"], 4)
        rf = out["routes"].set_index("route")["route_factor"] if "route_factor" in out["routes"] else pd.Series(dtype=float)
        if len(rf) > 1 and rf.max() / max(rf.min(), 1e-9) > 1.15:
            out["notes"].append("the routes need different speed factors (" + ", ".join(f"{r} {v:.2f}" for r, v in rf.items())
                                + ") - one factor cannot fit them all: check road conditions / speed limits per route, or the "
                                "observed data")
        out["notes"].append(f"not within {target_pct:g} % after {max_iter} runs - kept the best run (factor "
                            f"{out['speedFactor']:.3f}, worst gap {best.worst_cycle_gap_pct:.1f} %)")
    out["previousFactor"] = float(hist.speed_factor.iloc[0])          # the factor the site started with
    out["history"], out["converged"], out["site"] = hist, converged, site
    return out


ACTUAL_COLUMNS = ["date", "shift", "source", "destination", "material", "loads", "tonnes"]
CYCLE_COLUMNS = ["date", "route", "source", "destination", "truck", "cycle_min", "travel_loaded_min", "travel_empty_min",
                 "queue_min", "spot_min", "load_min", "dump_min"]


def write_actual_templates(folder: str | Path) -> list[Path]:
    """Empty-but-explained CSV templates for actual production and observed cycle times (two example rows each)."""
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    # example rows use the ids of the template's worked example (diggers EX01 / EX02, dumps CR01 / WD01); ids, names
    # and face labels of your own site all work
    prod = pd.DataFrame([["2027-01-04", "Day", "EX01", "CR01", "Ore", 42, 1638.0],
                         ["2027-01-04", "Day", "EX02", "WD01", "Waste", 60, 2310.0]], columns=ACTUAL_COLUMNS)
    cyc = pd.DataFrame([["2027-01-04", "", "EX01", "CR01", "HT01", 14.2, 5.1, 3.6, 1.2, 0.8, 2.6, 0.9],
                        ["2027-01-04", "", "EX02", "WD01", "HT04", 12.8, "", "", "", "", "", ""]], columns=CYCLE_COLUMNS)
    a, b = folder / "actual_production.csv", folder / "observed_cycles.csv"
    prod.to_csv(a, index=False); cyc.to_csv(b, index=False)
    (folder / "README_actual_data.md").write_text(
        "# Actual data for GeoOperate\n\n"
        "## actual_production.csv (geooperate validate)\n"
        "One row per shift x source x destination x material (or per load). `destination` = the dump's id or name in the "
        "site; `material` = a material name in the site; `shift` Day / Night (optional); `loads` optional.\n\n"
        "## observed_cycles.csv (geooperate calibrate)\n"
        "One row per truck cycle (or per route with averages). Give `route` (the site's route name) or `source` + "
        "`destination` (digger face / id and dump name / id). `cycle_min` is required; the parts (travel, queue, spot, "
        "load, dump in minutes) are optional - with travel parts the speed factor uses them directly.\n", encoding="utf-8")
    return [a, b]


def compare_plain(results: dict[str, Any], actual: pd.DataFrame, date: str | None = None, *,
                  by: tuple[str, ...] = ("destination", "material"), tolerance_pct: float = 10.0) -> pd.DataFrame:
    """Simulated vs actual from a plain production table (:data:`ACTUAL_COLUMNS`), no MineGeo needed."""
    cfg = results["config"]
    routes = _routes(results)
    dumps, loaders = cfg["dumps"], cfg["loaders"]
    start = cfg.get("startClock", 6 * 3600)
    day0 = pd.Timestamp(date or cfg.get("plan", {}).get("startDate") or pd.Timestamp.today().date())
    rows = []
    for c in results.get("cycles", []):
        r = routes.get(c["route"], {})
        did, lid = c.get("dest") or r.get("dump"), c.get("loader") or r.get("loader")
        clock = start + c["t"]; hour = (clock / 3600) % 24
        rows.append({"date": (day0 + pd.Timedelta(days=int(clock // 86400) - (1 if hour < 6 else 0))).strftime("%Y-%m-%d"),
                     "shift": "Day" if 6 <= hour < 18 else "Night",
                     "source": loaders.get(lid, {}).get("face") or lid, "destination": dumps.get(did, {}).get("name", did),
                     "material": c["material"], "loads": 1, "tonnes": c["tons"]})
    sim = pd.DataFrame(rows)
    if sim.empty:
        raise ValueError("the results hold no completed cycles")
    act = actual.rename(columns=str.lower).copy()
    missing = [c for c in ("destination", "material", "tonnes") if c not in act]
    if missing:
        raise ValueError(f"actual production needs columns {', '.join(missing)} (template: geooperate actual-templates)")
    names = {k: v.get("name", k) for k, v in dumps.items()}
    act["destination"] = act["destination"].astype(str).map(lambda d: names.get(d, d))
    for col in ("loads", "tonnes"):
        act[col] = pd.to_numeric(act[col], errors="coerce").fillna(0) if col in act else 0
    if "date" in act and act["date"].notna().any():
        act = act[act["date"].astype(str).str[:10].isin(set(sim.date))]
        if act.empty:
            raise ValueError(f"no actual rows on the simulated dates {sorted(set(sim.date))}")
    keys = [k for k in by if k in sim and k in act]
    g = lambda df: df.groupby(keys)[["loads", "tonnes"]].sum()  # noqa: E731
    t = g(sim).add_suffix("_sim").join(g(act).add_suffix("_actual"), how="outer").fillna(0)
    t.loc[("Total",) + ("",) * (len(keys) - 1), :] = t.sum()
    t["tonnes_diff_pct"] = np.where(t.tonnes_actual > 0, (t.tonnes_sim - t.tonnes_actual) / t.tonnes_actual * 100, np.nan)
    t["verdict"] = np.select([t.tonnes_actual == 0, t.tonnes_diff_pct.abs() <= tolerance_pct],
                             ["no actual", "within tolerance"], default="outside tolerance")
    return t.reset_index().rename(columns={"tonnes_sim": "tonnes_dry_sim", "tonnes_actual": "tonnes_dry_actual"})


def compare_with_actual(results: dict[str, Any], actual: pd.DataFrame, date: str | None, *, by: tuple[str, ...] = ("destination_type", "material_class"),
                        tolerance_pct: float = 10.0) -> pd.DataFrame:
    """Simulated vs actual production (MineGeo movements rows), grouped by ``by`` plus a total row."""
    date = date or results["config"].get("plan", {}).get("startDate") or str(pd.Timestamp.today().date())
    sim = movements_from_results(results, date)
    act = actual.rename(columns=str.lower).copy()
    for col in ("loads", "tonnes_dry"):
        act[col] = pd.to_numeric(act[col], errors="coerce").fillna(0) if col in act else 0   # a missing column counts as 0
    if "date" in act and "date" in sim:
        dates = set(sim.date)
        act = act[act.date.astype(str).str[:10].isin(dates)]
        if act.empty:
            raise ValueError(f"no actual rows on the simulated dates {sorted(dates)}")
    keys = list(by)
    g = lambda df: df.groupby(keys)[["loads", "tonnes_dry"]].sum()  # noqa: E731
    t = g(sim).add_suffix("_sim").join(g(act).add_suffix("_actual"), how="outer").fillna(0)
    t.loc[("Total",) + ("",) * (len(keys) - 1), :] = t.sum()
    t["tonnes_diff_pct"] = np.where(t.tonnes_dry_actual > 0, (t.tonnes_dry_sim - t.tonnes_dry_actual) / t.tonnes_dry_actual * 100, np.nan)
    t["verdict"] = np.select([t.tonnes_dry_actual == 0, t.tonnes_diff_pct.abs() <= tolerance_pct],
                             ["no actual", "within tolerance"], default="outside tolerance")
    return t.reset_index()


def markdown_table(df: pd.DataFrame, floatfmt: str = "{:,.1f}") -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(floatfmt.format(v) if isinstance(v, float) and not np.isnan(v) else ("" if isinstance(v, float) else str(v)) for v in r) + " |")
    return "\n".join(lines)


def calibration_report(res: dict[str, Any]) -> str:
    return "\n".join([
        "# GeoOperate calibration", "",
        f"Speed factor: **{res['speedFactor']:.3f}** (was {res['previousFactor']:.3f}).", "",
        markdown_table(res["routes"]), "",
        *(["## Runs", "", markdown_table(res["history"]), "", f"Converged: **{'yes' if res['converged'] else 'no'}**.", ""]
          if "history" in res else []),
        "## Notes", "", *[f"- {n}" for n in res["notes"]], ""])


def validation_report(table: pd.DataFrame, date: str | None, tolerance_pct: float) -> str:
    total = table[table.iloc[:, 0] == "Total"].iloc[0]
    head = (f"Simulated {total.tonnes_dry_sim:,.0f} t vs actual {total.tonnes_dry_actual:,.0f} t "
            f"({total.tonnes_diff_pct:+.1f} %): **{total.verdict}** (tolerance +/-{tolerance_pct:g} %).")
    return "\n".join(["# GeoOperate validation - simulated vs actual", "", f"First shift date: {date or 'plan start'}.", "", head, "",
                      markdown_table(table), "",
                      "A simulation outside tolerance is not wrong by itself: first check availability, delays and the actual "
                      "fleet on those shifts (the simulation uses the configured fleet and shift rules).", ""])
