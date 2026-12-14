"""Run history: every simulated shift kept next to what was actually moved, with the accuracy trend.

One CSV file per site (``history.csv``): one row per site and date. Adding a run for a date that is already there
replaces that row, so a re-run after a calibration does not count twice.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

COLUMNS = ["date", "site", "sim_tonnes", "sim_trips", "actual_tonnes", "actual_trips", "diff_pct", "speed_factor",
           "recorded", "note"]


def _actual_by_date(actual: pd.DataFrame) -> pd.DataFrame:
    """Actual tonnes and loads per date: MineGeo movements (``tonnes_dry``) or a plain table (``tonnes``)."""
    a = actual.rename(columns=str.lower).copy()
    tcol = "tonnes_dry" if "tonnes_dry" in a else ("tonnes" if "tonnes" in a else None)
    if tcol is None or "date" not in a:
        raise ValueError("actual production needs columns date and tonnes (or tonnes_dry); loads is optional")
    a["date"] = pd.to_datetime(a["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    a["t"] = pd.to_numeric(a[tcol], errors="coerce").fillna(0)
    a["n"] = pd.to_numeric(a["loads"], errors="coerce").fillna(0) if "loads" in a else np.nan
    return a.groupby("date").agg(actual_tonnes=("t", "sum"), actual_trips=("n", "sum"))


def entries(results: dict[str, Any], date: str | None = None, actual: pd.DataFrame | None = None,
            note: str = "") -> pd.DataFrame:
    """History rows of one run (one per simulated date)."""
    from .connectors.minegeo import movements_from_results
    cfg = results["config"]
    date = date or cfg.get("plan", {}).get("startDate") or str(_dt.date.today())
    mv = movements_from_results(results, date)
    sim = mv.groupby("date").agg(sim_tonnes=("tonnes_dry", "sum"), sim_trips=("loads", "sum"))
    if actual is not None:
        sim = sim.join(_actual_by_date(actual), how="left")
    else:
        sim["actual_tonnes"], sim["actual_trips"] = np.nan, np.nan
    sim["diff_pct"] = np.where(sim.actual_tonnes > 0, (sim.sim_tonnes / sim.actual_tonnes - 1) * 100, np.nan)
    proj = cfg.get("project")
    sim["site"] = results.get("site_name") or (proj.get("name") if isinstance(proj, dict) else proj) or cfg.get("name") or "site"
    sim["speed_factor"] = (cfg.get("calib") or {}).get("speedFactor", 1.0)
    sim["recorded"] = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    sim["note"] = note
    return sim.reset_index()[COLUMNS]


def add(history: str | Path, results: dict[str, Any], date: str | None = None, actual: pd.DataFrame | None = None,
        note: str = "", site: str | None = None) -> pd.DataFrame:
    """Add (or replace) the rows of one run in the history file; returns the whole history."""
    new = entries(results, date, actual, note)
    if site:
        new["site"] = site
    path = Path(history)
    old = pd.read_csv(path, dtype={"date": str}) if path.exists() else pd.DataFrame(columns=COLUMNS)
    if len(old):
        keep = ~old.set_index(["site", "date"]).index.isin(new.set_index(["site", "date"]).index)
        old = old[keep]
    out = pd.concat([old, new], ignore_index=True) if len(old) else new
    out = out.sort_values(["site", "date"]).reset_index(drop=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False)
    return out


def report(history: str | Path, window: int = 7, plot: str | Path | None = None) -> str:
    """Markdown report: each date simulated vs actual, rolling accuracy and bias, and how the calibration changed."""
    h = pd.read_csv(history, dtype={"date": str})
    lines = ["# GeoOperate run history", ""]
    for site, g in h.groupby("site"):
        g = g.sort_values("date").copy()
        d = g.dropna(subset=["diff_pct"])
        lines += [f"## {site}", "", f"{len(g)} simulated days, {len(d)} with actual production.", ""]
        if len(d):
            mad = float(d.diff_pct.abs().mean())
            recent = d.tail(window)
            lines += [f"- Mean absolute difference: **{mad:.1f} %** (last {len(recent)}: {recent.diff_pct.abs().mean():.1f} %).",
                      f"- Bias: simulated is on average **{d.diff_pct.mean():+.1f} %** against actual "
                      f"({'too high' if d.diff_pct.mean() > 0 else 'too low'}).",
                      f"- Days within 10 %: **{(d.diff_pct.abs() <= 10).mean() * 100:.0f} %**.", ""]
            if len(d) >= 2 * window:
                first, last = d.head(window).diff_pct.abs().mean(), d.tail(window).diff_pct.abs().mean()
                lines += [f"- Trend: first {window} days {first:.1f} %, last {window} days {last:.1f} % "
                          f"({'improving' if last < first else 'not improving'}).", ""]
        lines += ["| Date | Simulated t | Actual t | Difference | Speed factor | Note |", "|---|---|---|---|---|---|"]
        for r in g.itertuples():
            act = "" if pd.isna(r.actual_tonnes) else f"{r.actual_tonnes:,.0f}"
            dif = "" if pd.isna(r.diff_pct) else f"{r.diff_pct:+.1f} %"
            note = "" if pd.isna(r.note) else str(r.note)
            lines.append(f"| {r.date!s} | {r.sim_tonnes:,.0f} | {act} | {dif} | {r.speed_factor:.3f} | {note} |")
        lines.append("")
    if plot is not None:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(9, 3.5))
        for site_name, g in h.dropna(subset=["diff_pct"]).groupby("site"):
            x = pd.to_datetime(g.date)
            ax.plot(x, g.diff_pct, "o-", ms=3, lw=1, label=str(site_name))
            ax.plot(x, g.diff_pct.rolling(window, min_periods=1).mean(), lw=2, alpha=.6)
        ax.axhspan(-10, 10, color="#16a34a", alpha=.08)
        ax.axhline(0, color="#555", lw=.8)
        ax.set_ylabel("simulated vs actual tonnes (%)")
        ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(plot, dpi=130)
        plt.close(fig)
        lines += [f"![accuracy trend]({Path(plot).name})", ""]
    return "\n".join(lines)
