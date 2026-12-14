"""Shift / plan report workbook from the app's full results JSON (Report -> Download full results)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from .calibrate import PARTS
from .connectors.minegeo import is_waste


def _sheets(results: dict[str, Any]) -> dict[str, pd.DataFrame]:
    cfg, k = results["config"], results.get("kpis", {})
    cyc = pd.DataFrame(results.get("cycles", []))
    out: dict[str, pd.DataFrame] = {}
    cur = cfg.get("costs", {}).get("currency", "USD")
    summ = [("Project", cfg.get("project", "")), ("Measured hours", k.get("hours")), ("Tonnes moved", k.get("tons")),
            ("bcm moved", k.get("bcm")), ("Trips", k.get("trips")), ("t/h", k.get("tPerH")), ("bcm/h", k.get("bcmPerH")),
            ("Truck fuel L", k.get("truckFuelL")), ("Fuel L/t", k.get("litresPerT")), ("Truck availability", k.get("truckAvailability")),
            ("Repairs", k.get("repairs")), ("Refuels", k.get("refuels")), (f"Cost total {cur}", k.get("costs", {}).get("total")),
            (f"Cost {cur}/t", k.get("costs", {}).get("perT")), (f"Cost {cur}/bcm", k.get("costs", {}).get("perBcm"))]
    if not cyc.empty:
        ore = cyc[[not is_waste(cfg, m) for m in cyc.material]].tons.sum()
        summ += [("Ore t", ore), ("Waste t", cyc.tons.sum() - ore)]
    out["Summary"] = pd.DataFrame(summ, columns=["Item", "Value"])
    if k.get("byTruck"):
        t = pd.DataFrame(k["byTruck"].values())
        st = pd.DataFrame(list(t.pop("stateS"))).div(60).add_suffix(" min")
        out["Trucks"] = pd.concat([t, st], axis=1)
    if k.get("byLoader"):
        out["Diggers"] = pd.DataFrame(k["byLoader"].values())
    if k.get("byDump"):
        rows = []
        for d in k["byDump"].values():                       # grades and metal as their own columns (Au_gpt, metal_Au_gpt ...)
            r = {kk: v for kk, v in d.items() if kk not in ("grades", "metal")}
            r.update({g: round(v, 4) for g, v in (d.get("grades") or {}).items()})
            r.update({f"metal_{g}": round(v, 1) for g, v in (d.get("metal") or {}).items()})
            rows.append(r)
        out["Dumps"] = pd.DataFrame(rows)
    if not cyc.empty and "parts" in cyc:
        parts = pd.DataFrame([{col: sum(p.get(s, 0) for s in states) / 60 for col, states in PARTS.items()} for p in cyc.parts])
        c2 = pd.concat([cyc.drop(columns=["parts"]), parts], axis=1)
        c2["cycle_min"] = c2.pop("total") / 60 if "total" in c2 else None
        c2["time_h"] = c2.pop("t") / 3600
        out["Routes"] = (c2.groupby("route").agg(loads=("tons", "size"), tonnes=("tons", "sum"), cycle_min=("cycle_min", "mean"),
                                                 **{c: (c, "mean") for c in PARTS}).reset_index())
        c2["hour"] = c2.time_h.astype(int)
        out["Hourly"] = c2.pivot_table(index="hour", columns="material", values="tons", aggfunc="sum", fill_value=0).reset_index()
        out["Cycles"] = c2
    if k.get("sequence"):
        s = pd.DataFrame(k["sequence"])
        s["late_h"] = (s.endH - s.dueH).where(s.dueH.notna() & s.endH.notna())
        out["Sequence"] = s
    return out


def write_report(results: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    sheets = _sheets(results)
    with pd.ExcelWriter(path, engine="openpyxl") as xw:
        for name, df in sheets.items():
            df.to_excel(xw, sheet_name=name, index=False)
            ws = xw.sheets[name]
            ws.freeze_panes = "A2"
            for col in ws.columns:                                   # readable widths and number formats
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col[:200])
                ws.column_dimensions[col[0].column_letter].width = min(40, max(9, width + 2))
                for c in col[1:]:
                    if isinstance(c.value, float):
                        c.number_format = "0.000" if abs(c.value) < 1 else "#,##0.0"
    return path
