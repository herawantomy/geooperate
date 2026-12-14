"""Mining plans into GeoOperate: a schedule exported from a planning package (CSV / Excel), block or dig polygons,
or an underground stope list -> rows of the template's Sequence sheet.

Column names are matched automatically (case, spaces, units and common synonyms ignored); the match is printed so it
can be checked, and any column can be named explicitly with ``mapping``. Dates (start / finish) become hours from the
plan start. Block positions and RLs can come from polygons (GeoJSON, DXF closed polylines, or shapefile with GDAL),
joined on the block id.

Typical exports work as they are, e.g. a schedule with columns like ``Block``, ``Equipment``, ``Start``, ``Finish``,
``Tonnes``, ``Material``, ``Destination``; an underground list with ``Stope``, ``Level``, ``Tonnes``, ``Start``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

# target field -> accepted column names (normalised: lower case, letters and digits only)
SYNONYMS: dict[str, tuple[str, ...]] = {
    "block": ("block", "blockid", "blockname", "id", "name", "digblock", "polygon", "polygonid", "stope", "stopeid",
              "stopename", "solid", "solidname", "task", "taskname", "activity", "cut", "flitch"),
    "seq": ("seq", "sequence", "order", "rank", "priority", "step", "no", "number"),
    "digger": ("digger", "loader", "excavator", "shovel", "equipment", "unit", "fleet", "resource", "machine", "lhd"),
    "pit": ("pit", "stage", "pushback", "phase", "area", "zone", "mine", "orebody"),
    "bench_rl": ("benchrl", "bench", "rl", "level", "elevation", "elev", "z", "toerl", "floorrl", "levelrl", "sublevel"),
    "material": ("material", "materialtype", "rocktype", "rock", "orewaste", "type", "class", "materialclass", "category"),
    "tonnes": ("tonnes", "tonne", "tons", "ton", "t", "mass", "drytonnes", "wettonnes", "totaltonnes", "ore", "quantity", "qty"),
    "dest": ("dest", "destination", "dump", "dumpid", "to", "target", "stockpile", "processor", "sink"),
    "start": ("start", "startdate", "starttime", "begin", "from", "periodstart", "plannedstart"),
    "finish": ("finish", "end", "enddate", "finishdate", "due", "duedate", "plannedfinish", "periodend", "complete"),
    "ready": ("ready", "readydate", "blasted", "blastdate", "available", "availabledate"),
    "E": ("e", "east", "easting", "x", "centroidx", "xcentre", "xcenter", "midx"),
    "N": ("n", "north", "northing", "y", "centroidy", "ycentre", "ycenter", "midy"),
    "after": ("after", "predecessor", "dependson", "pred", "follows"),
}


def _norm(s: Any) -> str:
    s = re.sub(r"\(.*?\)|\[.*?\]", "", str(s))               # drop units in brackets
    return re.sub(r"[^a-z0-9]", "", s.lower())


@dataclass
class Imported:
    rows: list[dict[str, Any]]
    mapping: dict[str, str]
    notes: list[str] = field(default_factory=list)
    start_date: str | None = None

    def table(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows)


def read_table(path: str | Path, sheet: str | int | None = None) -> pd.DataFrame:
    p = Path(path)
    if p.suffix.lower() in (".xlsx", ".xlsm", ".xls"):
        return pd.read_excel(p, sheet_name=sheet or 0)
    for sep in (",", ";", "\t"):
        df = pd.read_csv(p, sep=sep)
        if df.shape[1] > 1:
            return df
    return df


def match_columns(columns: list[str], mapping: dict[str, str] | None = None) -> dict[str, str]:
    """Target field -> source column. Explicit ``mapping`` wins; then exact synonyms, first match in SYNONYMS order."""
    out: dict[str, str] = {}
    norm = {c: _norm(c) for c in columns}
    used: set[str] = set()
    for f, col in (mapping or {}).items():
        if col not in columns:
            raise ValueError(f"column '{col}' (for {f}) is not in the file (has: {', '.join(map(str, columns))})")
        out[f] = col; used.add(col)
    for f, syn in SYNONYMS.items():
        if f in out:
            continue
        for s in syn:
            hit = next((c for c in columns if norm[c] == s and c not in used), None)
            if hit is not None:
                out[f] = hit; used.add(hit)
                break
    return out


_ISO = re.compile(r"^\s*\d{4}-\d{1,2}-\d{1,2}")


def _to_dt(v: Any):
    """A date: ISO (yyyy-mm-dd) as written, anything else day first (d/m/yyyy); Excel dates pass through."""
    if isinstance(v, pd.Series):
        return v.map(_to_dt)
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return pd.NaT
    if isinstance(v, (pd.Timestamp,)) or hasattr(v, "year"):
        return pd.Timestamp(v)
    s = str(v)
    return pd.to_datetime(s, dayfirst=not _ISO.match(s), errors="coerce")


def _hours(v: Any, t0: pd.Timestamp) -> float | None:
    if v is None or (isinstance(v, float) and np.isnan(v)) or v == "":
        return None
    if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
        return float(v)                                         # already hours from the plan start
    ts = _to_dt(v)
    return None if pd.isna(ts) else round((ts - t0).total_seconds() / 3600, 2)


def import_schedule(table: pd.DataFrame, *, mapping: dict[str, str] | None = None, start_date: str | None = None,
                    digger: str | None = None, dest_by_material: dict[str, str] | None = None,
                    digger_by_level: dict[float, str] | None = None, level_tol: float = 10.0,
                    material: str | None = None) -> Imported:
    """Schedule table -> Sequence rows.

    Args:
        mapping: field -> column, for columns the automatic match misses (fields: see :data:`SYNONYMS`).
        start_date: plan start (YYYY-MM-DD); default the earliest start in the file.
        digger: one digger for every row (when the file has no equipment column).
        dest_by_material: destination per material when the file has no destination column, e.g. {"Ore": "CR01"}.
        digger_by_level: underground - loading point per level RL, e.g. {1445: "SA-LHD1"}; rows take the digger of the
            nearest level within ``level_tol`` m.
        material: one material for every row (when the file has none).
    """
    df = table.copy()
    df.columns = [str(c).strip() for c in df.columns]
    m = match_columns(list(df.columns), mapping)
    notes = [f"{f} <- column '{c}'" for f, c in m.items()]
    for need in ("block", "tonnes"):
        if need not in m:
            raise ValueError(f"no {need} column found (columns: {', '.join(df.columns)}) - name it with mapping, e.g. {need}=<column>")
    df = df[df[m["block"]].notna() & pd.to_numeric(df[m["tonnes"]], errors="coerce").notna()]
    t0 = None
    if start_date:
        t0 = pd.Timestamp(start_date)
    else:
        for f in ("start", "ready", "finish"):
            if f in m:
                d = pd.to_datetime(_to_dt(df[m[f]]), errors="coerce")
                if d.notna().any():
                    t0 = d.min().normalize(); break
    if t0 is not None:
        notes.append(f"plan start {t0.date()}" + ("" if start_date else " (earliest date in the file)"))
    gcols = grade_columns(list(df.columns))
    if gcols:
        notes.append("grades <- " + ", ".join(f"{k} '{c}'" for c, k in gcols.items()))
    rows: list[dict[str, Any]] = []
    errs: list[str] = []
    for k, (_, r) in enumerate(df.iterrows(), start=2):
        g = lambda f, r=r: r[m[f]] if f in m and pd.notna(r[m[f]]) else None  # noqa: E731
        row: dict[str, Any] = {"block": str(g("block")).strip(), "tonnes": float(g("tonnes") or 0)}
        lvl = g("bench_rl")
        if lvl is not None:
            try:
                row["bench_rl"] = float(re.sub(r"[^0-9.\-]", "", str(lvl)) or "nan")
            except ValueError:
                pass
            if row.get("bench_rl") is not None and np.isnan(row["bench_rl"]):
                row.pop("bench_rl")
        dg = g("digger")
        if dg is None and digger_by_level and "bench_rl" in row:
            lv = min(digger_by_level, key=lambda z: abs(z - row["bench_rl"]))
            if abs(lv - row["bench_rl"]) <= level_tol:
                dg = digger_by_level[lv]
        row["digger"] = str(dg).strip() if dg is not None else digger
        if row["digger"] is None:
            errs.append(f"row {k} (block {row['block']}): no digger - give an equipment column, digger=..., or levels")
            continue
        mat = g("material")
        row["material"] = str(mat).strip() if mat is not None else material
        if row["material"] is None:
            errs.append(f"row {k} (block {row['block']}): no material - give a material column or material=...")
            continue
        de = g("dest")
        row["dest"] = str(de).strip() if de is not None else (dest_by_material or {}).get(row["material"])
        if row["dest"] is None:
            errs.append(f"row {k} (block {row['block']}): no destination for {row['material']} - give a destination column or "
                        "dest_by_material")
            continue
        for f in ("pit", "after"):
            if g(f) is not None:
                row[f] = str(g(f)).strip()
        if "E" in m and "N" in m and g("E") is not None and g("N") is not None:
            row["E"], row["N"] = float(g("E") or 0), float(g("N") or 0)
        if t0 is not None:
            st, rd, fi = _hours(g("start"), t0), _hours(g("ready"), t0), _hours(g("finish"), t0)
            if rd is not None or st is not None:
                row["ready_at_h"] = rd if rd is not None else st
            if fi is not None:
                row["due_h"] = fi
        for src_col, key in gcols.items():                       # block grades (Au_gpt ...)
            try:
                v = float(r.get(src_col))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
            if np.isfinite(v):
                row[key] = v
        row["_order"] = (float(g("seq") or 0) if g("seq") is not None else None, row.get("ready_at_h", 0.0) or 0.0, k)
        rows.append(row)
    if errs:
        raise ValueError("schedule problems:\n  " + "\n  ".join(errs))
    seen: dict[str, int] = {}
    for rw in rows:
        if rw["block"] in seen:
            rw["block"] = f"{rw['block']}#{seen[rw['block']] + 1}"
            notes.append(f"block id {rw['block']} made unique (listed more than once)")
        seen[rw["block"].split('#')[0]] = seen.get(rw["block"].split('#')[0], 0) + 1
    by: dict[str, list] = {}
    for rw in rows:
        by.setdefault(rw["digger"], []).append(rw)
    for lst in by.values():                                     # order per digger: seq column, else start time, else file
        lst.sort(key=lambda x: (x["_order"][0] if x["_order"][0] is not None else 1e18, x["_order"][1], x["_order"][2]))
        for i, rw in enumerate(lst, start=1):
            rw["seq"] = i
    for rw in rows:
        rw.pop("_order")
    if "seq" not in m:
        notes.append("order per digger from the start dates (or file order)")
    return Imported(rows=sorted(rows, key=lambda r: (r["digger"], r["seq"])), mapping=m, notes=notes,
                    start_date=str(t0.date()) if t0 is not None else None)


# ------------------------------------------------------------------------------------------ polygons
def read_polygons(path: str | Path, id_field: str | None = None) -> dict[str, dict[str, float]]:
    """Block polygons -> {block id: {E, N, RL, area_m2}} (centroid; RL = mean vertex height when the polygon has z).

    GeoJSON (Polygon / MultiPolygon, id from ``id_field`` or the first of block/id/name), DXF closed LWPOLYLINE /
    POLYLINE (id = layer, or the text the polygon contains), shapefile / GeoPackage through GDAL (osgeo) if installed.
    """
    p = Path(path)
    ext = p.suffix.lower()
    if ext in (".geojson", ".json"):
        feats = json.loads(p.read_text(encoding="utf-8"))["features"]
        out = {}
        for f in feats:
            props = f.get("properties") or {}
            key = props.get(id_field) if id_field else next((props[k] for k in props if _norm(k) in ("block", "blockid", "id", "name", "stope")), None)
            g = f["geometry"]
            rings = [g["coordinates"][0]] if g["type"] == "Polygon" else [poly[0] for poly in g["coordinates"]]
            if key is not None:
                out[str(key)] = _poly_stats([pt for ring in rings for pt in ring])
        return out
    if ext == ".dxf":
        return _dxf_polygons(p)
    try:
        from osgeo import ogr
    except ImportError as exc:
        raise ValueError(f"{p.name}: polygons as GeoJSON or DXF here; shapefiles need GDAL (osgeo)") from exc
    ds = ogr.Open(str(p))
    if ds is None:
        raise ValueError(f"cannot open {p}")
    lyr = ds.GetLayer(); out = {}
    names = [lyr.GetLayerDefn().GetFieldDefn(i).GetName() for i in range(lyr.GetLayerDefn().GetFieldCount())]
    fld = id_field or next((n for n in names if _norm(n) in ("block", "blockid", "id", "name", "stope")), None)
    if fld is None:
        raise ValueError(f"{p.name}: no block id field (fields: {', '.join(names)}) - give id_field")
    for f in lyr:
        g = f.GetGeometryRef()
        pts = json.loads(g.ExportToJson())["coordinates"]
        while isinstance(pts[0][0], list):
            pts = pts[0]
        out[str(f.GetField(fld))] = _poly_stats(pts)
    return out


def _poly_stats(pts: list) -> dict[str, float]:
    a = np.asarray(pts, float)
    x, y = a[:, 0], a[:, 1]
    cross = x[:-1] * y[1:] - x[1:] * y[:-1]
    area = cross.sum() / 2
    if abs(area) < 1e-9:
        cx, cy = x.mean(), y.mean()
    else:
        cx = ((x[:-1] + x[1:]) * cross).sum() / (6 * area); cy = ((y[:-1] + y[1:]) * cross).sum() / (6 * area)
    out = {"E": round(float(cx), 2), "N": round(float(cy), 2), "area_m2": round(abs(float(area)), 1)}
    if a.shape[1] > 2:
        out["RL"] = round(float(a[:, 2].mean()), 2)
    return out


def _dxf_polygons(p: Path) -> dict[str, dict[str, float]]:
    ents: list[dict] = []
    texts: list[dict] = []
    cur: dict | None = None          # entity being read
    poly: dict | None = None         # old-style POLYLINE that VERTEX entities belong to
    lines = p.read_text(encoding="latin-1", errors="replace").splitlines()
    for i in range(0, len(lines) - 1, 2):
        code, val = lines[i].strip(), lines[i + 1].strip()
        if code == "0":
            if val == "VERTEX" and poly is not None:
                cur = {"type": "VERTEX"}
            elif val in ("LWPOLYLINE", "POLYLINE"):
                cur = {"type": val, "pts": [], "layer": "", "elev": None}
                ents.append(cur)
                poly = cur if val == "POLYLINE" else None
            elif val in ("TEXT", "MTEXT"):
                cur = {"type": "TEXT", "pts": [], "text": ""}
                texts.append(cur)
                poly = None
            else:
                if val != "VERTEX":
                    poly = None                      # SEQEND or any other entity ends an old-style POLYLINE
                cur = None
            continue
        if cur is None:
            continue
        if cur["type"] == "VERTEX":
            tgt = poly["pts"]  # type: ignore[index]
            if code == "10":
                tgt.append([float(val), 0.0, 0.0])
            elif code == "20" and tgt:
                tgt[-1][1] = float(val)
            elif code == "30" and tgt:
                tgt[-1][2] = float(val)
            continue
        if code == "8" and "layer" in cur:
            cur["layer"] = val
        elif code == "1" and cur["type"] == "TEXT":
            cur["text"] = val
        elif code == "38" and "elev" in cur:
            cur["elev"] = float(val)
        elif code == "10" and not (cur["type"] == "POLYLINE"):
            cur["pts"].append([float(val), 0.0, 0.0])
        elif code == "20" and cur["pts"] and cur["type"] != "POLYLINE":
            cur["pts"][-1][1] = float(val)
        elif code == "30" and cur["pts"] and cur["type"] != "POLYLINE":
            cur["pts"][-1][2] = float(val)
        elif code == "30" and cur["type"] == "POLYLINE":
            cur["elev"] = float(val)
    out = {}
    polys = [e for e in ents if e["type"] in ("LWPOLYLINE", "POLYLINE") and len(e["pts"]) >= 3]
    for k, e in enumerate(polys):
        pts = [q[:] for q in e["pts"]]
        if e["elev"] is not None:
            for q in pts:
                q[2] = e["elev"]
        if pts[0] != pts[-1]:
            pts.append(pts[0])
        st = _poly_stats(pts)
        if e["elev"] is None and not any(q[2] for q in pts):
            st.pop("RL", None)
        # id: a text inside the polygon, else the layer, else a number
        inside = [t["text"] for t in texts if t["pts"] and _inside(t["pts"][0][:2], pts)]
        key = inside[0] if inside else (e["layer"] if sum(1 for o in polys if o["layer"] == e["layer"]) == 1 else f"{e['layer'] or 'poly'}_{k + 1}")
        out[str(key)] = st
    return out


def _inside(pt, poly) -> bool:
    x, y = pt; c = False
    for (x1, y1, *_), (x2, y2, *_) in zip(poly[:-1], poly[1:], strict=True):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            c = not c
    return c


def attach_polygons(imp: Imported, polys: dict[str, dict[str, float]], *, set_rl: bool = True) -> list[str]:
    """Fill E / N (and bench RL) of the imported rows from polygons with the same block id. Returns notes."""
    hit = miss = 0
    for r in imp.rows:
        q = polys.get(r["block"].split("#")[0])
        if q is None:
            miss += 1; continue
        hit += 1
        r.setdefault("E", q["E"]); r.setdefault("N", q["N"])
        if set_rl and "RL" in q:
            r.setdefault("bench_rl", q["RL"])
    notes = [f"polygons: {hit} blocks placed at their polygon centroid" + (f", {miss} without a polygon" if miss else "")]
    imp.notes += notes
    return notes


# ------------------------------------------------------------------------------------------ into the template
SEQ_COLS = ("seq", "digger", "block", "pit", "bench_rl", "material", "tonnes", "dest", "ready_at_h", "due_h", "E", "N", "after")


GRADE_COL = re.compile(r"(?i)^\s*(au|ag|cu|zn|pb|mo|ni|co)\s*[_ (]*\s*(g/t|gpt|ppm|ppb|%|pct)?\s*\)?\s*$")
UNIT = {"g/t": "gpt", "gpt": "gpt", "ppm": "ppm", "ppb": "ppb", "%": "pct", "pct": "pct"}


def grade_columns(columns: list[str]) -> dict[str, str]:
    """Schedule column -> grade key (``Au_gpt`` ...): 'Au', 'Au g/t', 'AU_PPM', 'Cu %' ... (Au/Ag default g/t, others %)."""
    out = {}
    for c in columns:
        m = GRADE_COL.match(str(c))
        if m:
            el = m.group(1).capitalize()
            unit = UNIT.get((m.group(2) or "").lower()) or ("gpt" if el in ("Au", "Ag") else "pct")
            out[c] = f"{el}_{unit}"
    return out


def write_into_template(imp: Imported, template: str | Path, *, days: int | None = None) -> Path:
    """Replace the Sequence sheet (and fill Plan start_date / days when blank) of an Excel template."""
    import openpyxl
    wb = openpyxl.load_workbook(template)
    ws = wb["Sequence"]
    head = [c.value for c in ws[1]]
    extra = sorted({k for r in imp.rows for k in r if re.match(r"^[A-Z][a-z]?_(gpt|ppm|ppb|pct)$", k) and k not in head})
    for k in extra:                                             # grade columns of the schedule
        ws.cell(1, len(head) + 1).value = k
        head.append(k)
    ws.delete_rows(2, ws.max_row)
    for r in imp.rows:
        ws.append([r.get(h) for h in head])
    pl = wb["Plan"]
    ph = [c.value for c in pl[1]]
    if pl.max_row < 2:
        pl.append([None] * len(ph))
    if imp.start_date and pl.cell(2, ph.index("start_date") + 1).value in (None, ""):
        pl.cell(2, ph.index("start_date") + 1).value = imp.start_date
    span = max([r.get("due_h") or r.get("ready_at_h") or 0 for r in imp.rows] + [0])
    if pl.cell(2, ph.index("days") + 1).value in (None, ""):
        pl.cell(2, ph.index("days") + 1).value = days or max(1, int(np.ceil(span / 24)) + 1)
    wb.save(template)
    return Path(template)


def levels_from_template(template: str | Path) -> dict[float, str]:
    """{level RL: digger id} from the template's Diggers sheet (underground loading points)."""
    import openpyxl
    ws = openpyxl.load_workbook(template, data_only=True)["Diggers"]
    head = [c.value for c in ws[1]]
    if "RL" not in head:
        return {}
    out = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        d = dict(zip(head, row, strict=False))
        if d.get("id") and d.get("RL") is not None:
            out[float(d["RL"])] = str(d["id"])
    return out
