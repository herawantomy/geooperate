"""Build a GeoOperate site file (terrain + haul-road network + configuration + optional block model).

A site is what the viewer loads with ``index.html?site=<file>``. This module turns a ground grid plus the places that
matter - loading faces, dumps / crusher, workshop - into a drivable road network:

* roads are routed on the ground grid as least-cost paths that never exceed the ramp grade (``gmax``), one after
  another so later roads reuse earlier ones instead of running parallel;
* the cell paths are merged into a graph (nodes where roads meet or end), smoothed into centre lines, held to the
  grade limit, and junctions closer than ``merge_m`` are merged;
* the roads are cut into the ground at their widths with smooth batters (no vertical walls);
* the terrain is written as a coarse grid over everything plus an optional fine "detail" grid (e.g. 1 m over the pits),
  with a road flag in every cell, and the block model is aggregated to regular blocks for the view.

Connectors (:mod:`geooperate.connectors`) prepare the inputs from GeoMinePlan, MineGeo or GeoToolkit data.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import ndimage, sparse
from scipy.sparse.csgraph import dijkstra

OFFSETS = [(0, 1), (1, 0), (1, 1), (1, -1), (1, 2), (2, 1), (1, -2), (2, -1)]


@dataclass
class Ground:
    """Elevation grid: cell centres at ``x0 + i * cell`` (columns), ``y0 + j * cell`` (rows); ``z`` shape (ny, nx)."""

    x0: float
    y0: float
    cell: float
    z: np.ndarray

    @property
    def shape(self) -> tuple[int, int]:
        return int(self.z.shape[0]), int(self.z.shape[1])

    def ij(self, x: float, y: float) -> tuple[int, int]:
        return int(round((y - self.y0) / self.cell)), int(round((x - self.x0) / self.cell))

    def xy(self, j: float, i: float) -> tuple[float, float]:
        return self.x0 + i * self.cell, self.y0 + j * self.cell

    def at(self, x: float, y: float) -> float:
        j, i = self.ij(x, y)
        j = min(max(j, 0), self.shape[0] - 1); i = min(max(i, 0), self.shape[1] - 1)
        return float(self.z[j, i])


@dataclass
class Place:
    """A loading face, dump tip, crusher or workshop. ``kind``: loader, dump, crusher or workshop."""

    id: str
    x: float
    y: float
    kind: str
    name: str = ""
    material: str = "Waste"          # loaders
    spots: int = 1                   # dumps / crusher
    ramp: list[list[float]] | None = None   # optional fixed access ramp [[x, y, z], ...] ending at this place


@dataclass
class SiteOptions:
    gmax: float = 0.13               # steepest road step (FS-style 12 % ramp on a fine grid)
    ramp_width: float = 10.0         # in-pit ramps
    haul_width: float = 25.0         # two-way haul roads
    dump_ramp_width: float = 12.0
    merge_m: float = 35.0            # junctions closer than this along a road are merged
    batter: float = 1.5              # cut / fill batter beside roads (H:V)
    prefer: np.ndarray | None = None  # optional (ny, nx) multiplier < 1 where roads are preferred (e.g. design roads)
    out_cell: float = 2.5            # coarse output grid
    detail_margin_m: float = 100.0   # 1 m detail kept over the pits plus this margin
    block_size: float = 2.5


# ------------------------------------------------------------------------------------------ routing
def _base_edges(g: Ground, gmax: float, prefer: np.ndarray | None):
    H, W = g.shape
    idx = np.arange(H * W, dtype=np.int64).reshape(H, W)
    A, B, Wt, P = [], [], [], []
    pf = None if prefer is None else prefer.ravel()
    for dj, di in OFFSETS:
        j0, j1, i0, i1 = max(0, -dj), H - max(0, dj), max(0, -di), W - max(0, di)
        a = idx[j0:j1, i0:i1].ravel(); b = idx[j0 + dj:j1 + dj, i0 + di:i1 + di].ravel()
        za = g.z[j0:j1, i0:i1].ravel(); zb = g.z[j0 + dj:j1 + dj, i0 + di:i1 + di].ravel()
        run = g.cell * np.hypot(dj, di)
        grade = np.abs(zb - za) / run
        ok = np.isfinite(grade) & (grade <= gmax)
        A.append(a[ok]); B.append(b[ok]); Wt.append((run * (1 + 2.5 * grade[ok])).astype(np.float32))
        P.append(np.ones(ok.sum(), np.float32) if pf is None else pf[a[ok]].astype(np.float32))
    return np.concatenate(A), np.concatenate(B), np.concatenate(Wt), np.concatenate(P)


def route_roads(g: Ground, pairs: list[tuple[tuple[int, int], tuple[int, int]]], opts: SiteOptions) -> list[list[int]]:
    """Least-cost cell paths for each (start cell, end cell), one after another; later roads reuse earlier ones."""
    EA, EB, EW, EP = _base_edges(g, opts.gmax, opts.prefer)
    n = g.z.size
    used = np.zeros(n, bool)
    paths = []
    for start, end in pairs:
        w = np.where(used[EA] & used[EB], EW * 0.25, EW * EP)
        graph = sparse.csr_matrix((w, (EA, EB)), shape=(n, n))
        s = start[0] * g.shape[1] + start[1]; t = end[0] * g.shape[1] + end[1]
        dist, pred = dijkstra(graph, directed=False, indices=t, return_predecessors=True)
        if not np.isfinite(dist[s]):
            raise ValueError(f"no road at {opts.gmax:.0%} from cell {start} to {end}")
        path = [s]
        while pred[path[-1]] >= 0:
            path.append(int(pred[path[-1]]))
        used[path] = True
        paths.append(path)
    return paths


def reachable(g: Ground, from_cell: tuple[int, int], gmax: float) -> np.ndarray:
    EA, EB, EW, _ = _base_edges(g, gmax, None)
    n = g.z.size
    d = dijkstra(sparse.csr_matrix((EW, (EA, EB)), shape=(n, n)), directed=False,
                 indices=from_cell[0] * g.shape[1] + from_cell[1], limit=np.inf)
    return np.isfinite(d).reshape(g.shape)


def road_profile(raw: np.ndarray, gmax: float, step: float = 2.0) -> np.ndarray:
    """Grid-cell road -> drivable centre line: plan smoothed, heights carried by distance, smoothed, grade-limited."""
    if len(raw) < 3:
        return raw
    s0 = np.r_[0, np.cumsum(np.hypot(*np.diff(raw[:, :2], axis=0).T))]
    xy = raw[:, :2].copy()
    for _ in range(4):
        if len(xy) > 8:
            sm = np.vstack([np.convolve(np.pad(xy[:, d], 4, mode="edge"), np.ones(9) / 9, mode="valid") for d in range(2)]).T
            sm[0], sm[-1] = xy[0], xy[-1]
            xy = sm
    s1 = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
    n = max(2, int(np.ceil(s1[-1] / step)) + 1)
    t = np.linspace(0, s1[-1], n)
    x = np.interp(t, s1, xy[:, 0]); y = np.interp(t, s1, xy[:, 1])
    z = np.interp(t / max(s1[-1], 1e-6) * s0[-1], s0, raw[:, 2])
    if n > 6:
        zs = np.convolve(np.pad(z, 3, mode="edge"), np.ones(7) / 7, mode="valid"); zs[0], zs[-1] = z[0], z[-1]; z = zs
    run = np.hypot(np.diff(x), np.diff(y))
    f, b = z.copy(), z.copy()
    for i in range(1, n):
        f[i] = np.clip(f[i], f[i - 1] - gmax * run[i - 1], f[i - 1] + gmax * run[i - 1])
    for i in range(n - 2, -1, -1):
        b[i] = np.clip(b[i], b[i + 1] - gmax * run[i], b[i + 1] + gmax * run[i])
    z = (f + b) / 2
    z[0], z[-1] = raw[0, 2], raw[-1, 2]
    return np.c_[x, y, z]


def _plen(pts) -> float:
    p = np.asarray(pts)
    return float(np.sum(np.hypot(*np.diff(p[:, :2], axis=0).T)))


def build_network(g: Ground, paths: list[list[int]], named: dict[int, str], pit_mask: np.ndarray | None,
                  origin: tuple[float, float], opts: SiteOptions, protect: set[str]) -> tuple[dict, dict]:
    """Merge cell paths into nodes and edges (local coordinates = world - origin)."""
    W_ = g.shape[1]
    adj: dict[int, set[int]] = {}
    for p in paths:
        for u, v in zip(p[:-1], p[1:], strict=True):
            adj.setdefault(u, set()).add(v); adj.setdefault(v, set()).add(u)
    ends = {p[0] for p in paths} | {p[-1] for p in paths}
    node_cells = {c for c, nb in adj.items() if len(nb) != 2} | ends
    ids: dict[int, str] = {}
    for c in sorted(node_cells):
        ids[c] = named.get(c, f"J{sum(v.startswith('J') for v in ids.values()) + 1}")

    def cxyz(c):
        j, i = divmod(c, W_)
        x, y = g.xy(j, i)
        return [x - origin[0], y - origin[1], float(g.z[j, i])]

    edges: dict[Any, dict[str, Any]] = {}
    seen: set[Any] = set()
    for c in node_cells:
        for nb in adj[c]:
            if (c, nb) in seen:
                continue
            chain = [c, nb]
            while chain[-1] not in node_cells:
                chain.append([q for q in adj[chain[-1]] if q != chain[-2]][0])
            for u, v in zip(chain[:-1], chain[1:], strict=True):
                seen.add((u, v)); seen.add((v, u))
            inpit = bool(pit_mask is not None and np.mean([pit_mask[divmod(q, W_)] for q in chain]) > 0.5)
            eid = f"e{len(edges) + 1}"
            edges[eid] = {"id": eid, "from": ids[c], "to": ids[chain[-1]], "inpit": inpit,
                          "pts": np.round(road_profile(np.array([cxyz(q) for q in chain]), opts.gmax), 2).tolist()}
    pos = {nid: cxyz(c) for c, nid in ids.items()}
    # merge junctions closer than merge_m along a road
    changed = True
    while changed:
        changed = False
        for eid, e in list(edges.items()):
            a, b = e["from"], e["to"]
            if a == b:
                del edges[eid]; changed = True; break
            if _plen(e["pts"]) < opts.merge_m and not (a in protect and b in protect):
                keep, drop = (a, b) if b not in protect else (b, a)
                for e2 in edges.values():
                    if e2 is e:
                        continue
                    if e2["from"] == drop:
                        e2["from"] = keep; e2["pts"] = [pos[keep]] + e2["pts"]
                    if e2["to"] == drop:
                        e2["to"] = keep; e2["pts"] = e2["pts"] + [pos[keep]]
                del edges[eid]; pos.pop(drop, None); changed = True
                break
    pairs: dict[tuple[str, str], str] = {}
    for eid, e in list(edges.items()):
        k = tuple(sorted((e["from"], e["to"])))
        if k in pairs and _plen(edges[pairs[k]]["pts"]) <= _plen(e["pts"]):
            del edges[eid]
        else:
            if k in pairs:
                del edges[pairs[k]]
            pairs[k] = eid
    return edges, pos


def cut_roads(g: Ground, edges: dict, origin: tuple[float, float], batter: float) -> np.ndarray:
    """Cut the roads into ``g.z`` (in place): flat across the width, then a batter back to the ground. Road mask."""
    ny, nx = g.shape
    best = np.full(g.shape, np.inf, np.float32); zr = np.zeros(g.shape, np.float32); half = np.zeros(g.shape, np.float32)
    for e in sorted(edges.values(), key=lambda e: e["width"]):
        p = np.array([[x + origin[0], y + origin[1], z] for x, y, z in e["pts"]], float)
        seg = np.hypot(*np.diff(p[:, :2], axis=0).T)
        dl = [p[0]]
        for k in range(len(p) - 1):
            n = max(1, int(np.ceil(seg[k] / (g.cell / 2))))
            dl.extend(p[k] + (p[k + 1] - p[k]) * np.linspace(0, 1, n + 1)[1:, None])
        dense = np.array(dl)
        jc = np.round((dense[:, 1] - g.y0) / g.cell).astype(int); ic = np.round((dense[:, 0] - g.x0) / g.cell).astype(int)
        h = e["width"] / 2; reach = h + 25.0; R = int(reach / g.cell) + 1
        for dj in range(-R, R + 1):
            for di in range(-R, R + 1):
                d = np.hypot(dj, di) * g.cell
                if d > reach:
                    continue
                jj, ii = jc + dj, ic + di
                ok = (jj >= 0) & (jj < ny) & (ii >= 0) & (ii < nx)
                jj, ii, zz = jj[ok], ii[ok], dense[ok, 2]
                closer = d < best[jj, ii]
                best[jj[closer], ii[closer]] = d; zr[jj[closer], ii[closer]] = zz[closer]; half[jj[closer], ii[closer]] = h
    on = best <= half
    out = best - half
    near = np.isfinite(best) & ~on
    g.z[on] = zr[on]
    lo, hi = zr - out / batter, zr + out / batter
    g.z[near] = np.clip(g.z[near], lo[near], hi[near])
    return on


# ------------------------------------------------------------------------------------------ encoding
def _fill_nan(z: np.ndarray) -> np.ndarray:
    m = np.isnan(z)
    if not m.any():
        return z
    return z[tuple(ndimage.distance_transform_edt(m, return_distances=False, return_indices=True))]


def encode_grid(z: np.ndarray, x0: float, y0: float, cell: float, road: np.ndarray | None = None) -> dict[str, Any]:
    """uint16 little-endian base64; bits 0-14 = (z - zmin) / 0.1 m, bit 15 = road running surface."""
    zmin = float(np.nanmin(z))
    v = np.round((_fill_nan(z) - zmin) * 10).astype(np.uint32)
    if int(np.max(v)) >= 32768:
        raise ValueError("relief over 3276 m does not fit the site grid encoding")
    if road is not None:
        v |= road.astype(np.uint32) << 15
    return {"x0": x0, "y0": y0, "cell": cell, "nx": int(z.shape[1]), "ny": int(z.shape[0]), "zmin": zmin, "scale": 0.1,
            "encoding": "uint16-le-base64", "roadBit": road is not None, "data": base64.b64encode(v.astype("<u2").tobytes()).decode()}


def resample(z: np.ndarray, x0: float, y0: float, cell: float, tx0: float, ty0: float, nx: int, ny: int,
             tcell: float, order: int = 1) -> np.ndarray:
    jj, ii = np.mgrid[0:ny, 0:nx]
    fj = (ty0 + jj * tcell - y0) / cell; fi = (tx0 + ii * tcell - x0) / cell
    return ndimage.map_coordinates(np.nan_to_num(z, nan=float(np.nanmean(z))), [fj, fi], order=order, mode="nearest")


def blocks_payload(blocks: pd.DataFrame, origin: tuple[float, float], size: float, cutoff: float, grade: str = "au",
                   tonnes: str | None = "tonnage", element: str = "Au", unit: str = "g/t",
                   cats: dict[str, pd.Series] | None = None, limit: int = 200_000) -> dict[str, Any]:
    """Aggregate a block model (any block size, sub-blocks too) to regular ``size`` blocks for the view."""
    b = blocks[blocks[grade] > 0].copy()
    w = b[tonnes] if tonnes and tonnes in b else pd.Series(1.0, index=b.index)
    b["_w"] = w; b["_m"] = w * b[grade]
    b["_i"] = np.floor(b.x / size).astype(int); b["_j"] = np.floor(b.y / size).astype(int); b["_k"] = np.floor(b.z / size).astype(int)
    aggs = {"t": ("_w", "sum"), "m": ("_m", "sum")}
    for name, s in (cats or {}).items():
        b["_c_" + name] = s.loc[b.index].astype(str); aggs["c_" + name] = ("_c_" + name, "first")
    a = b.groupby(["_i", "_j", "_k"]).agg(**aggs).reset_index()
    a = a[a.t > 0]
    if len(a) > limit:
        a = a.sort_values("m", ascending=False).head(limit)
    a["g"] = a.m / a.t
    out: dict[str, Any] = {"element": element, "unit": unit, "size": size, "cutoff": cutoff,
                           "x": np.round((a._i + 0.5) * size - origin[0], 2).tolist(),
                           "y": np.round((a._j + 0.5) * size - origin[1], 2).tolist(),
                           "z": np.round((a._k + 0.5) * size, 2).tolist(), "g": np.round(a.g, 3).tolist(),
                           "t": np.round(a.t, 1).tolist(), "o": (a.g >= cutoff).astype(int).tolist(), "cat": {}}
    for name in (cats or {}):
        labels = sorted(a["c_" + name].unique())
        out["cat"][name] = {"v": a["c_" + name].map({v: k for k, v in enumerate(labels)}).tolist(), "labels": labels}
    return out


# ------------------------------------------------------------------------------------------ the whole site
@dataclass
class SiteResult:
    site: dict[str, Any]
    ground: Ground
    road: np.ndarray
    info: dict[str, Any] = field(default_factory=dict)

    def write(self, path: str | Path) -> Path:
        path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.site, separators=(",", ":")))
        return path


def build_site(ground: Ground, places: list[Place], routes: dict[str, tuple[str, str]], config: dict[str, Any], *,
               name: str, source: str = "", crs: str = "", pit_mask: np.ndarray | None = None,
               blocks: dict[str, Any] | None = None, outer: Ground | None = None, opts: SiteOptions | None = None,
               workshop: str | None = None) -> SiteResult:
    """Route the roads for ``routes`` (route name -> (loader id, dump id)) and write a site.

    Args:
        ground: work grid (the roads are routed and cut in on it; a copy is modified).
        places: loaders, dumps / crusher, workshop on the ground (world coordinates).
        routes: route name -> (loader place id, dump place id).
        config: GeoOperate configuration (truck classes, loaders, dumps, routes, fleet...); ``routes`` and
            ``workshop`` are filled in when missing.
        pit_mask: cells inside pits (road widths, detail window); optional.
        blocks: block payload from :func:`blocks_payload`; optional.
        outer: larger, coarser ground shown around the work grid; optional.
    """
    opts = opts or SiteOptions()
    g = Ground(ground.x0, ground.y0, ground.cell, ground.z.astype(float).copy())
    P = {p.id: p for p in places}
    ws = workshop or next((p.id for p in places if p.kind == "workshop"), None)
    oxy = np.round(np.mean([[p.x, p.y] for p in places], axis=0) / 10) * 10
    origin = (float(oxy[0]), float(oxy[1]))
    # fixed ramps (dump ramps) are cut in first so the routing can use them; their toe is the routing target
    target = {}
    for p in places:
        if p.ramp:
            r = np.asarray(p.ramp, float)
            cut_roads(g, {"r": {"pts": (r - [origin[0], origin[1], 0]).tolist(), "width": opts.dump_ramp_width}}, origin, opts.batter)
            target[p.id] = g.ij(r[0, 0], r[0, 1])
        else:
            target[p.id] = g.ij(p.x, p.y)
    pairs, seen = [], set()
    for ld, dp in routes.values():
        if (ld, dp) not in seen:
            pairs.append((g.ij(P[ld].x, P[ld].y), target[dp])); seen.add((ld, dp))
    if ws:
        for dp in {d for _, d in routes.values()}:
            pairs.append((target[dp], g.ij(P[ws].x, P[ws].y)))
    paths = route_roads(g, pairs, opts)
    named = {g.ij(P[k].x, P[k].y)[0] * g.shape[1] + g.ij(P[k].x, P[k].y)[1]: k for k in P if not P[k].ramp}
    for k, p in P.items():
        if p.ramp:
            named[target[k][0] * g.shape[1] + target[k][1]] = f"{k}_TOE"
    protect = set(P) | {f"{k}_TOE" for k in P}
    edges, pos = build_network(g, paths, named, pit_mask, origin, opts, protect)
    for k, p in P.items():
        if p.ramp:
            r = np.asarray(p.ramp, float) - [origin[0], origin[1], 0]
            edges[f"r_{k}"] = {"id": f"r_{k}", "from": f"{k}_TOE", "to": k, "pts": np.round(r, 2).tolist(), "inpit": False,
                               "dumpramp": True, "name": f"{p.name or k} ramp"}
            pos[k] = [p.ramp[-1][0] - origin[0], p.ramp[-1][1] - origin[1], p.ramp[-1][2]]
    deg: dict[str, int] = {}
    for e in edges.values():
        deg[e["from"]] = deg.get(e["from"], 0) + 1; deg[e["to"]] = deg.get(e["to"], 0) + 1
    nodes = {}
    for nid, p in pos.items():
        if nid not in deg:
            continue
        pl = P.get(nid)
        kind = {"loader": "loader", "dump": "dump", "crusher": "dump", "workshop": "workshop"}[pl.kind] if pl else \
            ("junction" if deg[nid] >= 3 else "node")
        nodes[nid] = {"id": nid, "p": [round(v, 2) for v in p], "kind": kind,
                      "name": (pl.name or nid) if pl else (f"Junction {nid}" if kind == "junction" else nid)}
        j, i = g.ij(p[0] + origin[0], p[1] + origin[1])
        if kind == "junction" and not (pit_mask is not None and pit_mask[min(max(j, 0), g.shape[0] - 1), min(max(i, 0), g.shape[1] - 1)]):
            nodes[nid]["stop"] = True
    for e in edges.values():
        pa = np.array(e["pts"]); run = np.hypot(*np.diff(pa[:, :2], axis=0).T)
        steep = len(run) and np.percentile(np.abs(np.diff(pa[:, 2])) / np.maximum(run, 0.1), 90) > 0.06
        e["width"] = opts.dump_ramp_width if e.get("dumpramp") else (opts.ramp_width if e["inpit"] else opts.haul_width)
        e["limit"] = 30 if e.get("dumpramp") else (20 if e["inpit"] else (30 if steep else 40))
        e["ramp"] = bool(e.get("dumpramp") or (e["inpit"] and steep))
        e.setdefault("name", ("In-pit ramp" if e["inpit"] else "Haul road") + f" {e['from']}-{e['to']}")
    road = cut_roads(g, edges, origin, opts.batter)
    # output grids: coarse over everything (outer ground if given), fine detail over the pits
    base = outer or g
    oc = max(opts.out_cell, g.cell)
    x1 = base.x0 + (base.shape[1] - 1) * base.cell; y1 = base.y0 + (base.shape[0] - 1) * base.cell
    nxc, nyc = int((x1 - base.x0) / oc) + 1, int((y1 - base.y0) / oc) + 1
    zc = resample(base.z, base.x0, base.y0, base.cell, base.x0, base.y0, nxc, nyc, oc)
    inside = resample(np.ones(g.shape), g.x0, g.y0, g.cell, base.x0, base.y0, nxc, nyc, oc, order=0)
    gx0, gy0 = g.x0, g.y0; gx1 = g.x0 + (g.shape[1] - 1) * g.cell; gy1 = g.y0 + (g.shape[0] - 1) * g.cell
    jj, ii = np.mgrid[0:nyc, 0:nxc]
    X = base.x0 + ii * oc; Y = base.y0 + jj * oc
    inw = (X >= gx0) & (X <= gx1) & (Y >= gy0) & (Y <= gy1) & (inside > 0)
    zf = resample(g.z, g.x0, g.y0, g.cell, base.x0, base.y0, nxc, nyc, oc)
    rf = resample(road.astype(float), g.x0, g.y0, g.cell, base.x0, base.y0, nxc, nyc, oc, order=0) > 0.5
    zc = np.where(inw, zf, zc); rc = inw & rf
    site: dict[str, Any] = {"name": name, "crs": crs, "origin": list(origin), "source": source,
                            "terrain": encode_grid(zc, base.x0 - origin[0], base.y0 - origin[1], oc, rc),
                            "network": {"nodes": nodes, "edges": edges, "junctions": [k for k, v in nodes.items() if v["kind"] == "junction"]}}
    if g.cell < oc:
        win = pit_mask if pit_mask is not None and pit_mask.any() else np.ones(g.shape, bool)
        pj, pi = np.nonzero(ndimage.binary_dilation(win, iterations=max(1, int(opts.detail_margin_m / g.cell))))
        j0, j1, i0, i1 = pj.min(), pj.max(), pi.min(), pi.max()
        site["detail"] = encode_grid(g.z[j0:j1 + 1, i0:i1 + 1], g.x0 + i0 * g.cell - origin[0], g.y0 + j0 * g.cell - origin[1],
                                     g.cell, road[j0:j1 + 1, i0:i1 + 1])
    if blocks:
        site["blocks"] = blocks
    cfg = dict(config)
    cfg.setdefault("routes", {rn: {"loader": ld, "dump": dp} for rn, (ld, dp) in routes.items()})
    if ws:
        cfg.setdefault("workshop", ws)
    site["config"] = cfg
    info = {"roads_km": sum(_plen(e["pts"]) for e in edges.values()) / 1000, "edges": len(edges), "nodes": len(nodes),
            "junctions": len(site["network"]["junctions"]), "road_ha": float(road.sum() * g.cell ** 2 / 1e4)}
    return SiteResult(site, g, road, info)


def default_config(project: str, loaders: dict[str, dict], dumps: dict[str, dict], fleet: list[dict],
                   truck: dict[str, Any] | None = None, materials: dict[str, dict] | None = None) -> dict[str, Any]:
    """A GeoOperate configuration with sensible defaults; ``truck`` overrides the default 40 t class."""
    cls = {"payloadT": 39, "emptyT": 31, "powerKW": 350, "eff": 0.8, "vmaxEmpty": 55, "vmaxLoaded": 50, "vDownLoaded": 25,
           "vDownEmpty": 35, "accel": 0.5, "decel": 1.2, "tankL": 480, "idleLph": 8, "lphPerKW": 0.22, "spotLoadS": 30,
           "spotDumpS": 25, "dumpS": 30, **(truck or {})}
    return {"project": project, "durationH": 12, "warmupH": 0.5, "startClock": 6 * 3600, "dt": 0.5, "seed": 11,
            "truckClasses": {cls.pop("name", "40 t class"): cls}, "loaders": loaders, "dumps": dumps,
            "materials": materials or {"Ore": {"density": 2.7, "swell": 1.3, "color": "#c2410c"},
                                       "Waste": {"density": 2.6, "swell": 1.3, "color": "#78716c"}},
            "fleet": fleet, "roads": {"rollingResistPct": 3.0, "followGapM": 30, "junctionClearM": 20,
                                      "trolleyOnRamp": False, "trolleyKW": 600},
            "refuel": {"belowPct": 25, "minutes": 12, "startMinPct": 20},
            "costs": {"dieselPerL": 1.0, "electricityPerKWh": 0.1, "truckPerH": 60, "loaderPerH": 75, "currency": "USD"},
            "calib": {"speedFactor": 1.0}}
