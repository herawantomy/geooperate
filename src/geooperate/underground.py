"""Underground mines: an as-built survey solid -> a haulage network (tunnel centre lines) -> a GeoOperate site.

The survey solid is the shell of the workings (drives, declines, raises, stopes) as triangles, e.g. a DXF of 3DFACEs
or an OBJ. :func:`network_from_solid` turns it into roads:

1. the shell is marked on a voxel grid and grown by half a tunnel width, so every tunnel becomes a solid tube;
2. the solid is thinned to its 3D centre lines (scikit-image ``skeletonize``);
3. only tunnel axes are kept (a tunnel axis lies a tunnel radius inside the solid);
4. raises and shafts (steeper than ``max_grade``) and short dead-end spurs are dropped;
5. pieces closer than ``bridge`` m are joined where the join is drivable, and a piece left over because thinning lost
   a ramp next to a stope can be rejoined with a reconstructed spiral ramp (:func:`reconnect_lost_ramps`),
   reported as assumed.

Mine-grid surveys are converted with :class:`GridTransform` (rotation, scale, shift), which
:func:`fit_transform` can fit from control points (the same points in both systems, e.g. drill collars).
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

UG_SPEED_KMH = 15.0


# ------------------------------------------------------------------------------------------ reading the solid
def read_solid(path: str | Path) -> np.ndarray:
    """Triangles ``(n, 3, 3)`` from a DXF (3DFACE entities) or an OBJ; other formats through GeoToolkit if installed."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".dxf":
        return _read_dxf_3dface(p)
    if ext == ".obj":
        return _read_obj(p)
    try:
        from geotoolkit.io import read_mesh
    except ImportError as exc:
        raise ValueError(f"{p.name}: read DXF (3DFACE) or OBJ here; other formats need GeoToolkit "
                         "(pip install geooperate[geotoolkit])") from exc
    v, f = read_mesh(p)
    v = np.asarray(v, float); f = np.asarray(f, int)
    return v[f]


def _read_dxf_3dface(p: Path) -> np.ndarray:
    faces = []
    with open(p, encoding="latin-1", errors="replace") as fh:
        it = iter(fh)
        in_face = False
        cur: dict[Any, Any] = {}
        for code in it:
            code = code.strip()
            try:
                val = next(it).strip()
            except StopIteration:
                break
            if code == "0":
                if in_face and len(cur) >= 9:
                    faces.append([cur.get(k, 0.0) for k in (10, 20, 30, 11, 21, 31, 12, 22, 32, 13, 23, 33)])
                in_face, cur = val == "3DFACE", {}
            elif in_face and code.isdigit() and 10 <= int(code) <= 33:
                cur[int(code)] = float(val)
    if not faces:
        raise ValueError(f"{p.name}: no 3DFACE entities (export the solid as 3D faces)")
    F = np.asarray(faces, float).reshape(-1, 4, 3)
    quad = np.any(np.abs(F[:, 3] - F[:, 2]) > 1e-6, axis=1)
    return np.concatenate([F[:, [0, 1, 2]], F[quad][:, [0, 2, 3]]])


def _read_obj(p: Path) -> np.ndarray:
    v, f = [], []
    for line in p.read_text(encoding="latin-1", errors="replace").splitlines():
        if line.startswith("v "):
            v.append([float(t) for t in line.split()[1:4]])
        elif line.startswith("f "):
            idx = [int(t.split("/")[0]) for t in line.split()[1:]]
            idx = [i - 1 if i > 0 else len(v) + i for i in idx]
            f += [[idx[0], idx[k], idx[k + 1]] for k in range(1, len(idx) - 1)]
    if not f:
        raise ValueError(f"{p.name}: no faces")
    return np.asarray(v, float)[np.asarray(f, int)]


# ------------------------------------------------------------------------------------------ mine grid
@dataclass
class GridTransform:
    """Mine grid -> project coordinates: E = s(cos r x - sin r y) + tx, N = s(sin r x + cos r y) + ty, Z = z + dz."""

    rot_deg: float = 0.0
    scale: float = 1.0
    tx: float = 0.0
    ty: float = 0.0
    dz: float = 0.0

    def apply(self, pts: np.ndarray) -> np.ndarray:
        th = math.radians(self.rot_deg); ca, sa = self.scale * math.cos(th), self.scale * math.sin(th)
        p = np.asarray(pts, float)
        out = np.empty_like(p)
        out[..., 0] = ca * p[..., 0] - sa * p[..., 1] + self.tx
        out[..., 1] = sa * p[..., 0] + ca * p[..., 1] + self.ty
        out[..., 2] = p[..., 2] + self.dz
        return out

    @property
    def identity(self) -> bool:
        return self.rot_deg == 0 and self.scale == 1 and self.tx == 0 and self.ty == 0 and self.dz == 0


def fit_transform(grid_xyz: np.ndarray, real_xyz: np.ndarray) -> tuple[GridTransform, np.ndarray]:
    """Least-squares similarity transform from control points; returns it and the horizontal misfit of each point (m)."""
    a = np.asarray(grid_xyz, float); b = np.asarray(real_xyz, float)
    if len(a) < 2:
        raise ValueError("need at least 2 control points")
    ac, bc = a[:, :2].mean(0), b[:, :2].mean(0)
    A, B = a[:, :2] - ac, b[:, :2] - bc
    s_xx = (A * B).sum(); s_xy = (A[:, 0] * B[:, 1] - A[:, 1] * B[:, 0]).sum()
    rot = math.atan2(s_xy, s_xx)
    scale = math.hypot(s_xx, s_xy) / (A ** 2).sum()
    ca, sa = scale * math.cos(rot), scale * math.sin(rot)
    t = bc - np.array([ca * ac[0] - sa * ac[1], sa * ac[0] + ca * ac[1]])
    dz = float(np.median(b[:, 2] - a[:, 2])) if a.shape[1] > 2 and b.shape[1] > 2 else 0.0
    T = GridTransform(math.degrees(rot), scale, float(t[0]), float(t[1]), dz)
    mis = np.linalg.norm(T.apply(np.c_[a[:, :2], np.zeros(len(a))])[:, :2] - b[:, :2], axis=1)
    return T, mis


# ------------------------------------------------------------------------------------------ solid -> network
def network_from_solid(tri: np.ndarray, *, voxel: float = 2.0, tunnel_width: float = 5.5, max_grade: float = 0.45,
                       bridge: float = 12.0, spur: float = 12.0, min_piece: float = 300.0, decline_grade: float = 0.06,
                       log: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Tunnel centre lines from an as-built shell (see the module notes). Returns ``{"nodes", "edges", ...}``.

    Each edge: ``from``, ``to``, ``pts`` (centre line, x y z), ``len``, ``grade`` (rise / horizontal run) and
    ``class``: ``decline`` (grade > ``decline_grade``) or ``drive``. Pieces with less than ``min_piece`` m of road are
    dropped. ``components_m`` lists the road length of each connected piece kept.
    """
    say = log or (lambda s: None)
    H, grow = voxel, tunnel_width / 2
    axis_min = grow + 0.25
    T = np.asarray(tri, float)
    lo = T.reshape(-1, 3).min(0) - 3 * grow; hi = T.reshape(-1, 3).max(0) + 3 * grow
    shape = np.ceil((hi - lo) / H).astype(int) + 1
    if np.prod(shape) > 1.5e9:
        raise ValueError(f"grid of {np.prod(shape) / 1e6:.0f} M voxels - use a larger voxel")
    shell = np.zeros(shape, bool)
    e = np.max(np.stack([np.linalg.norm(T[:, 1] - T[:, 0], axis=1), np.linalg.norm(T[:, 2] - T[:, 1], axis=1),
                         np.linalg.norm(T[:, 0] - T[:, 2], axis=1)]), axis=0)
    nseg = np.clip(np.ceil(e / (H / 2)).astype(int), 1, 200)
    for n in np.unique(nseg):
        sel = T[nseg == n]
        a, b = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij"); m = a + b <= n
        w = np.stack([a[m], b[m]], 1) / n
        for k in range(0, len(sel), 20000):
            s = sel[k:k + 20000]
            p = s[:, None, 0] + w[None, :, :1] * (s[:, None, 1] - s[:, None, 0]) + w[None, :, 1:] * (s[:, None, 2] - s[:, None, 0])
            ijk = np.floor((p.reshape(-1, 3) - lo) / H).astype(int)
            shell[ijk[:, 0], ijk[:, 1], ijk[:, 2]] = True
    say(f"shell: {shell.sum():,} voxels of {H:g} m")
    r = int(round(grow / H))
    ball = np.sum(np.stack(np.meshgrid(*[np.arange(-r, r + 1)] * 3, indexing="ij")) ** 2, 0) <= (grow / H) ** 2
    solid = ndimage.binary_fill_holes(ndimage.binary_dilation(shell, structure=ball))
    del shell
    dist = ndimage.distance_transform_edt(solid).astype("float32") * H
    from skimage.morphology import skeletonize
    lab, _ = ndimage.label(solid)
    skel = np.zeros_like(solid)
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        sub = lab[sl] == i
        if sub.sum() >= 200:
            skel[sl] |= skeletonize(sub)
    del lab, solid
    skel &= dist >= axis_min
    say(f"centre-line voxels: {skel.sum():,}")

    # voxels -> graph (diagonal links dropped where a shorter two-step link exists)
    idx = np.argwhere(skel)
    key = {tuple(v): k for k, v in enumerate(idx)}
    nb = [d for d in np.stack(np.meshgrid(*[[-1, 0, 1]] * 3, indexing="ij")).reshape(3, -1).T if any(d)]
    adjs = [set(key[t] for t in (tuple(v + d) for d in nb) if t in key) for v in idx]
    for u in range(len(idx)):
        for v in list(adjs[u]):
            if v < u:
                continue
            d2 = int(((idx[u] - idx[v]) ** 2).sum())
            if d2 > 1 and any(((idx[u] - idx[w]) ** 2).sum() < d2 and ((idx[v] - idx[w]) ** 2).sum() < d2 for w in adjs[u] & adjs[v]):
                adjs[u].discard(v); adjs[v].discard(u)
    adj = [sorted(s) for s in adjs]
    isnode = np.array([len(a) != 2 for a in adj])
    seen: set[tuple[int, int]] = set()
    pieces: list[list[int]] = []
    for s in map(int, np.flatnonzero(isnode)):
        for nxt in adj[s]:
            if (s, nxt) in seen:
                continue
            path, prev, cur = [s], s, nxt
            while True:
                path.append(cur)
                if isnode[cur]:
                    break
                step = [q for q in adj[cur] if q != prev]
                if not step:
                    break
                prev, cur = cur, step[0]
                if cur == s:
                    break
            seen.add((s, nxt)); seen.add((path[-1], path[-2]))
            pieces.append(path)
    xyz = lo + (idx + 0.5) * H

    def plen(p):
        return float(np.linalg.norm(np.diff(xyz[p], axis=0), axis=1).sum())

    def grade(p):
        q = xyz[p]
        return abs(q[-1, 2] - q[0, 2]) / max(np.linalg.norm(np.diff(q[:, :2], axis=0), axis=1).sum(), 1e-6)

    pieces = [p for p in pieces if len(p) > 1 and not (grade(p) > max_grade and plen(p) > 6)]
    for _ in range(6):
        cnt: dict[int, int] = {}
        for p in pieces:
            for n in (p[0], p[-1]):
                cnt[n] = cnt.get(n, 0) + 1
        keep = [p for p in pieces if not ((cnt[p[0]] == 1 or cnt[p[-1]] == 1) and plen(p) < spur)]
        if len(keep) == len(pieces):
            break
        pieces = keep
    # merge chains through degree-2 nodes
    cnt = {}
    ends: dict[int, list[int]] = {}
    for i, p in enumerate(pieces):
        for n in (p[0], p[-1]):
            cnt[n] = cnt.get(n, 0) + 1; ends.setdefault(n, []).append(i)
    used, chains = set(), []
    for i, p in enumerate(pieces):
        if i in used:
            continue
        used.add(i); ch = list(p)
        for side in (0, 1):
            while True:
                n = ch[-1] if side else ch[0]
                if cnt.get(n, 0) != 2:
                    break
                free = [j for j in ends[n] if j not in used]
                if not free:
                    break
                j = free[0]; used.add(j); q = pieces[j]
                q = q if q[0] == n else q[::-1]
                ch = ch + q[1:] if side else q[::-1][:-1] + ch
        chains.append(ch)
    names: dict[int, str] = {}
    nid = lambda v: names.setdefault(int(v), f"N{len(names) + 1}")  # noqa: E731
    edges: dict[str, dict] = {}
    for i, ch in enumerate(chains):
        q = _smooth(xyz[ch])[:: max(1, int(4 / H))]  # type: ignore[assignment]
        if len(q) < 2:
            continue
        a_, b_ = nid(ch[0]), nid(ch[-1])
        if a_ == b_ and plen(ch) < 30:
            continue
        g = grade(ch)
        edges[f"u{i + 1}"] = {"from": a_, "to": b_, "pts": np.round(q, 2).tolist(), "len": round(plen(ch), 1),
                              "grade": round(g, 3), "class": "decline" if g > decline_grade else "drive"}
    nodes = {nm: np.round(xyz[v], 2).tolist() for v, nm in names.items()}
    nbr = _bridge(nodes, edges, bridge)
    say(f"joined {nbr} gaps")
    comps, par = _components(nodes, edges)
    keep_c = {c for c, (L, _) in comps.items() if L >= min_piece}
    edges = {k: e for k, e in edges.items() if _find(par, e["from"]) in keep_c}
    used_n = {e["from"] for e in edges.values()} | {e["to"] for e in edges.values()}
    nodes = {k: v for k, v in nodes.items() if k in used_n}
    comp_m = sorted((round(L) for c, (L, _) in comps.items() if c in keep_c), reverse=True)
    tot = sum(e["len"] for e in edges.values())
    say(f"network: {len(nodes)} nodes, {len(edges)} roads, {tot / 1000:.2f} km in {len(comp_m)} piece(s)")
    return {"nodes": nodes, "edges": edges, "components_m": comp_m, "voxel_m": H, "tunnel_width_m": tunnel_width,
            "max_grade": max_grade}


def _smooth(q: np.ndarray, k: int = 3) -> np.ndarray:
    if len(q) <= 2 * k:
        return q
    c = np.cumsum(np.vstack([np.zeros(3), q]), 0)
    return np.vstack([q[:k], (c[2 * k + 1:] - c[:-2 * k - 1]) / (2 * k + 1), q[-k:]])


def _components(nodes: dict, edges: dict) -> tuple[dict[str, tuple[float, set]], dict[str, str]]:
    """Connected pieces: ``({root: (road length m, node set)}, parent map for _find)``."""
    par = {n: n for n in nodes}

    def find(n):
        while par[n] != n:
            par[n] = par[par[n]]; n = par[n]
        return n
    for e in edges.values():
        par[find(e["from"])] = find(e["to"])
    out: dict[str, list] = {}
    for e in edges.values():
        c = find(e["from"]); out.setdefault(c, [0.0, set()]); out[c][0] += e["len"]; out[c][1].update((e["from"], e["to"]))
    return {c: (L, s) for c, (L, s) in out.items()}, par


def _find(par: dict, n: str) -> str:
    while par[n] != n:
        n = par[n]
    return n


def _split(nodes: dict, edges: dict, k: str, i: int) -> str:
    e = edges[k]
    if i == 0:
        return e["from"]
    if i == len(e["pts"]) - 1:
        return e["to"]
    m = f"N{len(nodes) + 1}"
    while m in nodes:
        m += "x"
    nodes[m] = [round(v, 2) for v in e["pts"][i]]
    L = lambda pp: round(float(np.linalg.norm(np.diff(np.asarray(pp), axis=0), axis=1).sum()), 1)  # noqa: E731
    p1, p2 = e["pts"][: i + 1], e["pts"][i:]
    edges[k] = {**e, "to": m, "pts": p1, "len": L(p1)}
    edges[k + "s"] = {**e, "from": m, "pts": p2, "len": L(p2)}
    return m


def _bridge(nodes: dict, edges: dict, limit: float) -> int:
    """Join pieces closer than ``limit`` m once, at their closest points, where the join is drivable (<= 20 %)."""
    n_added = 0
    for _ in range(80):
        _, par = _components(nodes, edges)
        vk, vi, vp, vc = [], [], [], []
        for k, e in edges.items():
            c = _find(par, e["from"])
            for i, q in enumerate(e["pts"]):
                vk.append(k); vi.append(i); vp.append(q); vc.append(c)
        if not vp:
            return n_added
        vp_a = np.asarray(vp); vc_a = np.asarray(vc)
        pairs = cKDTree(vp_a).query_pairs(limit, output_type="ndarray")
        if not len(pairs):
            break
        pairs = pairs[vc_a[pairs[:, 0]] != vc_a[pairs[:, 1]]]
        dz = np.abs(vp_a[pairs[:, 0], 2] - vp_a[pairs[:, 1], 2]); dh = np.linalg.norm(vp_a[pairs[:, 0], :2] - vp_a[pairs[:, 1], :2], axis=1)
        pairs = pairs[dz <= 0.2 * dh + 1.0]
        if not len(pairs):
            break
        dd = np.linalg.norm(vp_a[pairs[:, 0]] - vp_a[pairs[:, 1]], axis=1)
        best: dict[tuple, tuple] = {}
        for (u, v), d in zip(pairs, dd, strict=True):
            key = tuple(sorted((vc_a[u], vc_a[v])))
            if key not in best or d < best[key][0]:
                best[key] = (d, u, v)
        joined: set = set()
        for key, (_d, u, v) in sorted(best.items(), key=lambda kv: kv[1][0]):
            if key[0] in joined or key[1] in joined:
                continue
            a = _split(nodes, edges, vk[u], vi[u]); b = _split(nodes, edges, vk[v], vi[v])
            pa, pb = np.asarray(nodes[a]), np.asarray(nodes[b])
            g = abs(pb[2] - pa[2]) / max(np.linalg.norm(pb[:2] - pa[:2]), 1e-6)
            n_added += 1
            edges[f"b{n_added}"] = {"from": a, "to": b, "pts": [pa.round(2).tolist(), pb.round(2).tolist()],
                                    "len": round(float(np.linalg.norm(pb - pa)), 1), "grade": round(min(g, 0.2), 3),
                                    "class": "drive", "bridge": True}
            joined.update(key)
    return n_added


def reconnect_lost_ramps(net: dict[str, Any], *, max_gap: float = 30.0, min_piece: float = 1000.0, ramp_grade: float = 0.14,
                         radius: float = 8.0) -> list[str]:
    """Rejoin pieces of road that are cut off from the main network only by a short height gap (a ramp lost in
    thinning, usually where it passes a stope) with a reconstructed spiral ramp. Returns one note per ramp added."""
    nodes, edges = net["nodes"], net["edges"]
    notes: list[str] = []
    for _ in range(10):
        comps, _ = _components(nodes, edges)
        parts = sorted(comps.values(), key=lambda t: -t[0])
        if len(parts) < 2:
            break
        main = list(parts[0][1]); pm = np.array([nodes[n] for n in main]); tree = cKDTree(pm)
        done = False
        for L, piece in parts[1:]:
            if L < min_piece:
                continue
            A = list(piece); pa = np.array([nodes[n] for n in A])
            dd, ii = tree.query(pa); k = int(np.argmin(dd))
            if dd[k] > max_gap:
                continue
            a, b = pa[k], pm[ii[k]]
            dz = b[2] - a[2]; run = max(abs(dz) / ramp_grade, np.linalg.norm(b[:2] - a[:2]))
            turns = run / (2 * math.pi * radius); th = np.linspace(0, 2 * math.pi * turns, max(8, int(run / 4)))
            cx, cy = (a[:2] + b[:2]) / 2
            pts = [a.tolist()] + [[cx + radius * math.cos(t), cy + radius * math.sin(t), a[2] + dz * t / th[-1]] for t in th] + [b.tolist()]
            edges[f"spiral{len(notes) + 1}"] = {"from": A[k], "to": main[ii[k]], "pts": [[round(v, 2) for v in p] for p in pts],
                                                "len": round(run, 1), "grade": ramp_grade, "class": "decline", "reconstructed": True}
            notes.append(f"Ramp reconstructed ({ramp_grade * 100:.0f} % spiral, {run:.0f} m) joining a {L:.0f} m piece cut off by a "
                         f"{abs(dz):.0f} m height gap near E {a[0]:.0f} N {a[1]:.0f} RL {min(a[2], b[2]):.0f}-{max(a[2], b[2]):.0f} "
                         "- check against the mine plan")
            done = True
            break
        if not done:
            break
    return notes


def degrees(net: dict[str, Any]) -> dict[str, int]:
    deg: dict[str, int] = {}
    for e in net["edges"].values():
        for n in (e["from"], e["to"]):
            deg[n] = deg.get(n, 0) + 1
    return deg


def find_portals(net: dict[str, Any], ground_at: Callable[[float, float], float], n: int = 2,
                 near: list[tuple[float, float]] | None = None) -> list[tuple[str, float]]:
    """Tunnel ends that reach (nearest) the ground surface: ``[(node, depth below ground m), ...]``.

    With ``near`` (E, N per portal), the dead end nearest each point is used instead of the n shallowest.
    """
    deg = degrees(net)
    ends = [k for k, d in deg.items() if d == 1]
    if not ends:
        raise ValueError("the network has no tunnel ends")
    P = np.array([net["nodes"][k] for k in ends])
    cover = np.array([ground_at(x, y) - z for x, y, z in P])
    if near:
        out = []
        for x, y in near:
            k = int(np.argmin(np.hypot(P[:, 0] - x, P[:, 1] - y)))
            out.append((ends[k], float(cover[k])))
        return out
    order = np.argsort(np.where(np.isfinite(cover), cover, 1e9))
    return [(ends[i], float(cover[i])) for i in order[:n]]


def loading_point(net: dict[str, Any], x: float | None, y: float | None, rl: float, *, tol: float = 6.0,
                  exclude: set[str] | None = None) -> str | None:
    """The drive end on level ``rl`` (+/- tol) nearest (x, y); without x, y the drive end on that level furthest from
    the level's mean position is not used - the one nearest the level centre is."""
    deg = degrees(net)
    ends = [k for k, d in deg.items() if d == 1 and abs(net["nodes"][k][2] - rl) <= tol and k not in (exclude or set())]
    if not ends:
        return None
    P = np.array([net["nodes"][k] for k in ends])
    cx, cy = (x, y) if x is not None and y is not None else (P[:, 0].mean(), P[:, 1].mean())
    return ends[int(np.argmin(np.hypot(P[:, 0] - cx, P[:, 1] - cy)))]


def _connected(edges: dict, a: str, b: str) -> bool:
    adj: dict[str, list[str]] = {}
    for e in edges.values():
        adj.setdefault(e["from"], []).append(e["to"]); adj.setdefault(e["to"], []).append(e["from"])
    seen, todo = {a}, [a]
    while todo:
        n = todo.pop()
        if n == b:
            return True
        for m in adj.get(n, []):
            if m not in seen:
                seen.add(m); todo.append(m)
    return False


def ug_site_from_rows(underground: str | Path | dict, surface, *, book: dict, places: dict, loaders: dict, dumps: dict,
                      routes: dict, cfg: dict, ws_id: str | None, assumed: list[str], name: str, crs: str, source: str,
                      log: Callable[[str], None] | None = None):
    """Underground site from a parsed template (called by :func:`geooperate.newsite.site_from_template`)."""
    from .newsite import TemplateError
    from .site import SiteResult, encode_grid
    # open-pit road settings do not apply underground: drop them from the assumed list
    surface_only = ("trolley_on_ramp", "trolley_kw", "max_grade_pct", "haul_road_width_m", "ramp_width_m", "in_pit_radius_m")
    assumed[:] = [a for a in assumed if not (a.startswith("Roads:") and any(k in a for k in surface_only))]
    A, errs = assumed, []
    say = log or (lambda s: None)
    u = (book.get("Underground") or [{}])[0]
    opt = {k: u.get(k, d) for k, d in (("voxel_m", 2.0), ("tunnel_width_m", 5.5), ("max_grade_pct", 45.0), ("speed_limit_kmh", 15.0),
                                       ("single_lane", True), ("rom_distance_m", 70.0), ("grid_rot_deg", 0.0), ("grid_scale", 1.0),
                                       ("grid_tx", 0.0), ("grid_ty", 0.0), ("grid_dz", 0.0))}
    for k in ("speed_limit_kmh", "tunnel_width_m"):
        if k not in u:
            A.append(f"Underground: {k} not given - {opt[k]:g}")
    # 1. network
    if isinstance(underground, dict):
        net = underground
    elif str(underground).lower().endswith(".json"):
        net = load_network(underground)
        say(f"network read from {Path(underground).name}")
    else:
        tri = read_solid(underground)
        T = GridTransform(opt["grid_rot_deg"], opt["grid_scale"], opt["grid_tx"], opt["grid_ty"], opt["grid_dz"])
        if not T.identity:
            tri = T.apply(tri)
            A.append(f"Survey converted from the mine grid: rotation {T.rot_deg:.4f} deg, scale {T.scale:.6f}, shift E {T.tx:.2f} N {T.ty:.2f}, RL {T.dz:+.2f}")
        say(f"{len(tri):,} survey triangles; finding tunnel centre lines ...")
        net = network_from_solid(tri, voxel=opt["voxel_m"], tunnel_width=opt["tunnel_width_m"], max_grade=opt["max_grade_pct"] / 100, log=say)
        A += reconnect_lost_ramps(net)
    N, E = net["nodes"], net["edges"]
    taken: set[str] = set()
    clash = set(N) & (set(loaders) | set(dumps) | ({ws_id} if ws_id else set()))
    if clash:
        raise TemplateError([f"id '{c}' clashes with an automatic tunnel node name - rename it" for c in sorted(clash)])
    ground_at = surface.at

    # 2. portals
    prow = book.get("Portals") or []
    if prow:
        near = [(r["E"], r["N"]) if "E" in r and "N" in r else None for r in prow]
        auto = find_portals(net, ground_at, n=sum(1 for x in near if x is None)) if any(x is None for x in near) else []
        portals = []
        for r, xy in zip(prow, near, strict=True):
            pn, cover = find_portals(net, ground_at, near=[xy])[0] if xy else auto.pop(0)
            portals.append({"id": r["id"], "node": pn, "cover": cover, "dump": r.get("rom_dump"), "_row": r["_row"]})
            if xy is None:
                A.append(f"Portal {r['id']}: E/N not given - tunnel end nearest the ground ({cover:.0f} m below the surface)")
    else:
        found = find_portals(net, ground_at, n=max(1, len(dumps)))
        portals = [{"id": f"Portal {i + 1}", "node": pn, "cover": c, "dump": None, "_row": None} for i, (pn, c) in enumerate(found)]
        A.append(f"Portals sheet empty - {len(portals)} portal(s) at the tunnel ends nearest the ground "
                 f"({', '.join(f'{c:.0f} m' for _, c in found)} below the surface)")
    for p in portals:
        if p["dump"] and p["dump"] not in dumps:
            errs.append(f"sheet 'Portals' row {p['_row']}, column 'rom_dump': dump '{p['dump']}' is not on the Dumps sheet")
        taken.add(p["node"])
    # each dump -> a portal
    free = [d for d in dumps if d not in {p["dump"] for p in portals}]
    for i, d in enumerate(free):
        if places[d]["xy"] is not None:
            x, y = places[d]["xy"]
            p = min(portals, key=lambda q: math.hypot(N[q["node"]][0] - x, N[q["node"]][1] - y))
        else:
            p = portals[i % len(portals)]
        if p["dump"] is None:
            p["dump"] = d
        else:
            portals.append({**p, "dump": d})
        A.append(f"Dump {d}: reached through {p['id']}")

    # 3. surface roads portal -> dump (ROM pad), draped on the ground
    nodes = {k: {"id": k, "p": v, "kind": "node"} for k, v in N.items()}
    edges = {k: {**e} for k, e in E.items()}

    def surface_road(a_node: str, to_xy: tuple[float, float], nid: str, kind: str, label: str):
        a = np.array(N[a_node]); n = max(6, int(math.hypot(to_xy[0] - a[0], to_xy[1] - a[1]) / 5))
        pts = []
        for t in np.linspace(0, 1, n):
            x, y = a[0] + (to_xy[0] - a[0]) * t, a[1] + (to_xy[1] - a[1]) * t
            g = ground_at(x, y)
            g = a[2] if not np.isfinite(g) else g
            pts.append([round(x, 2), round(y, 2), round(a[2] + (g - a[2]) * min(1.0, t * 2.5), 2)])
        nodes[nid] = {"id": nid, "p": pts[-1], "kind": kind, "name": label}
        edges[f"s_{nid}"] = {"from": a_node, "to": nid, "pts": pts, "len": round(float(np.linalg.norm(np.diff(np.array(pts), axis=0), axis=1).sum()), 1),
                             "class": "surface", "width": 10, "limit": 25}

    for p in portals:
        nodes[p["node"]]["name"] = p["id"]
        d = p["dump"]
        if d is None or d in nodes:
            continue
        if places[d]["xy"] is not None:
            to = places[d]["xy"]
        else:
            inc = next(e for e in E.values() if p["node"] in (e["from"], e["to"]))
            P = np.array(inc["pts"] if inc["to"] == p["node"] else inc["pts"][::-1])
            v = P[-1, :2] - P[max(0, len(P) - 6), :2]; v /= np.linalg.norm(v) or 1
            to = tuple(P[-1, :2] + v * opt["rom_distance_m"])
            A.append(f"Dump {d}: E/N not given - ROM pad {opt['rom_distance_m']:g} m outside {p['id']}")
        surface_road(p["node"], to, d, "dump", dumps[d]["name"])
    if ws_id and places.get(ws_id, {}).get("xy") is not None:
        x, y = places[ws_id]["xy"]
        p = min(portals, key=lambda q: math.hypot(N[q["node"]][0] - x, N[q["node"]][1] - y))
        surface_road(p["node"], (x, y), ws_id, "workshop", "Workshop & Fuel")
        cfg["workshop"] = ws_id

    # 4. loading points: the drive end on each digger's level
    levels = sorted({round(float(N[k][2])) for k, dg in degrees(net).items() if dg == 1})
    for did in loaders:
        r = places[did]["row"]
        if "RL" not in r:
            errs.append(f"sheet 'Diggers' row {r['_row']}, column 'RL': underground loading points need the level RL")
            continue
        xy = places[did]["xy"] or (None, None)
        lp = loading_point(net, xy[0], xy[1], r["RL"], exclude=taken)
        if lp is None:
            near_lv = sorted(levels, key=lambda z: abs(z - r["RL"]))[:6]
            errs.append(f"sheet 'Diggers' row {r['_row']}, column 'RL': no drive end within 6 m of RL {r['RL']:g} "
                        f"(drive ends near that level: {', '.join(map(str, sorted(near_lv)))})")
            continue
        taken.add(lp)
        nodes[did] = {**nodes.pop(lp), "id": did, "kind": "loader", "name": loaders[did]["name"]}
        nodes[did]["p"] = N[lp]
        for e in edges.values():
            e["from"] = did if e["from"] == lp else e["from"]; e["to"] = did if e["to"] == lp else e["to"]
        if places[did]["xy"] is None:
            A.append(f"Digger {did}: E/N not given - drive end on RL {r['RL']:g} nearest the level centre")
    if errs:
        raise TemplateError(errs)
    for rn, (ld, dp) in routes.items():
        if not _connected(edges, ld, dp):
            errs.append(f"route '{rn}': no tunnel connects {ld} to {dp} - check the portal and the level")
    if errs:
        raise TemplateError(errs)

    # 5. local coordinates, road attributes, ground grid
    allp = np.array([n["p"] for n in nodes.values()])
    E0, N0 = float(np.floor(allp[:, 0].min() / 100) * 100 - 500), float(np.floor(allp[:, 1].min() / 100) * 100 - 500)
    loc = lambda q: [round(q[0] - E0, 2), round(q[1] - N0, 2), round(q[2], 2)]  # noqa: E731
    w = opt["tunnel_width_m"]
    site_nodes = {k: {**n, "p": loc(n["p"])} for k, n in nodes.items()}
    site_edges = {}
    for k, e in edges.items():
        ug = e["class"] != "surface"
        site_edges[k] = {"name": e.get("name") or (f"{'Decline' if e['class'] == 'decline' else 'Drive'} {k}" if ug else f"Surface {k}"),
                         "from": e["from"], "to": e["to"], "pts": [loc(q) for q in e["pts"]], "class": e["class"],
                         "width": e.get("width", w if e["class"] == "decline" else round(w * 0.82, 1)),
                         "limit": e.get("limit", opt["speed_limit_kmh"]), "ramp": e["class"] == "decline",
                         **({"oneLane": bool(opt["single_lane"])} if ug else {})}
    deg: dict[str, int] = {}
    for e in site_edges.values():
        for n in (e["from"], e["to"]):
            deg[n] = deg.get(n, 0) + 1
    x1, y1 = allp[:, 0].max() + 500, allp[:, 1].max() + 500
    g = surface
    i0 = max(0, int((E0 - g.x0) / g.cell)); i1 = min(g.shape[1], int((x1 - g.x0) / g.cell) + 1)
    j0 = max(0, int((N0 - g.y0) / g.cell)); j1 = min(g.shape[0], int((y1 - g.y0) / g.cell) + 1)
    z = g.z[j0:j1, i0:i1]
    terrain = encode_grid(z, round(g.x0 + i0 * g.cell - E0, 2), round(g.y0 + j0 * g.cell - N0, 2), g.cell)
    cfg.setdefault("routes", {rn: {"loader": ld, "dump": dp} for rn, (ld, dp) in routes.items()})
    cfg.setdefault("roads", {})["singleLaneRamps"] = bool(opt["single_lane"])
    if "workshop" not in cfg:
        cfg["workshop"] = None
    site = {"name": name, "underground": True, "crs": crs, "origin": [E0, N0], "source": source, "terrain": terrain,
            "network": {"nodes": site_nodes, "edges": site_edges, "junctions": [n for n, d in deg.items() if d >= 3]},
            "config": cfg}
    km = sum(e["len"] for e in E.values()) / 1000
    info = {"assumed": A, "road_km": round(km, 2), "portals": {p["id"]: p["node"] for p in portals},
            "components_m": net.get("components_m")}
    say(f"underground site: {km:.1f} km of tunnels, {len(portals)} portal(s), {len(loaders)} loading point(s)")
    return SiteResult(site=site, ground=surface, road=np.zeros((1, 1), bool), info=info)


def check_figure(net: dict[str, Any], path: str | Path, tri: np.ndarray | None = None, marks: dict[str, Any] | None = None) -> Path:
    """Plan and long section of the network (declines orange, drives blue), the shell in grey."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(16, 8))
    if tri is not None:
        t = np.asarray(tri).reshape(-1, 3)[:: max(1, len(tri) * 3 // 300000)]
        ax[0].scatter(t[:, 0], t[:, 1], s=0.05, c="#ced4da"); ax[1].scatter(t[:, 0], t[:, 2], s=0.05, c="#ced4da")
    col = {"decline": "#d9480f", "drive": "#1c7ed6"}
    for e in net["edges"].values():
        p = np.array(e["pts"]); c = "#2b8a3e" if e.get("reconstructed") else col.get(e["class"], "#868e96")
        ax[0].plot(p[:, 0], p[:, 1], c=c, lw=1); ax[1].plot(p[:, 0], p[:, 2], c=c, lw=1)
    for name, (x, y, z) in (marks or {}).items():
        ax[0].plot(x, y, "k^", ms=8); ax[0].annotate(name, (x, y), fontsize=8)
        ax[1].plot(x, z, "k^", ms=8)
    ax[0].set_aspect("equal"); ax[0].set_title("Plan: declines orange, drives blue, reconstructed ramps green")
    ax[1].set_title("Long section (E - RL)")
    fig.tight_layout(); fig.savefig(path, dpi=110); plt.close(fig)
    return Path(path)


# ------------------------------------------------------------------------------------------ synthetic example mine
def _tube(pts: np.ndarray, r: float, k: int = 10) -> np.ndarray:
    """Triangles of a closed-ring tube of radius r along a polyline (open ends)."""
    pts = np.asarray(pts, float)
    rings = []
    for i in range(len(pts)):
        d = pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]
        d /= np.linalg.norm(d) or 1
        up = np.array([0, 0, 1.0]) if abs(d[2]) < 0.9 else np.array([1.0, 0, 0])
        u = np.cross(d, up); u /= np.linalg.norm(u); v = np.cross(d, u)
        a = np.linspace(0, 2 * np.pi, k, endpoint=False)
        rings.append(pts[i] + r * (np.outer(np.cos(a), u) + np.outer(np.sin(a), v)))
    tri = []
    for i in range(len(rings) - 1):
        A, B = rings[i], rings[i + 1]
        for j in range(k):
            j2 = (j + 1) % k
            tri += [[A[j], B[j], B[j2]], [A[j], B[j2], A[j2]]]
    return np.asarray(tri)


def example_mine(x0: float = 10000.0, y0: float = 20000.0):
    """A small synthetic underground mine (no real place): portal in a hillside, 1:7 decline, three levels with drives
    and a raise. Returns ``(triangles, ground, info)``; ``info`` has the portal position and the level RLs."""
    from .site import Ground
    r = 2.75
    top = 200.0
    portal = np.array([x0 + 100, y0 + 400, top - 2])
    # straight decline from the portal, then a spiral (radius 25 m) down through three levels at 1:7
    run1 = 210.0
    d1 = np.array([[portal[0] + t, portal[1], portal[2] - t / 7] for t in np.linspace(0, run1, 43)])
    c = np.array([d1[-1, 0], d1[-1, 1] - 25])
    sp, z0 = [], d1[-1, 2]
    for t in np.linspace(0, 2.6 * 2 * np.pi, 240):
        L = 25 * t
        sp.append([c[0] + 25 * np.sin(t), c[1] + 25 * np.cos(t), z0 - L / 7])
    spiral = np.array(sp)
    levels = [round(z0 - 25 * 2 * np.pi * f / 7) for f in (0.75, 1.55, 2.4)]
    parts = [d1, spiral]
    for lv in levels:
        k = int(np.argmin(np.abs(spiral[:, 2] - lv)))
        a = spiral[k]
        parts.append(np.array([[a[0] + t, a[1] - 0.2 * t, a[2]] for t in np.linspace(0, 120, 25)]))   # level drive east
        parts.append(np.array([[a[0] - t, a[1] + 0.1 * t, a[2]] for t in np.linspace(0, 90, 19)]))    # level drive west
    rx = spiral[0, 0] + 60
    parts.append(np.array([[rx, spiral[0, 1] - 10, z] for z in np.linspace(levels[-1], top + 5, 40)]))  # raise to surface
    tri = np.concatenate([_tube(p, r) for p in parts])
    # ground: a hill rising to the west of the portal
    cell = 5.0
    nx, ny = 160, 160
    gx0, gy0 = x0 - 200, y0
    ii, jj = np.meshgrid(np.arange(nx), np.arange(ny))
    X = gx0 + ii * cell
    z = top + np.clip(portal[0] - X, 0, None) * 0.25 + 2 * np.sin(jj / 9)
    g = Ground(gx0, gy0, cell, z.astype(float))
    return tri, g, {"portal": portal.tolist(), "levels": levels, "design_km": round(sum(
        float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum()) for p in parts[:-1]) / 1000, 3)}


def write_dxf_3dface(tri: np.ndarray, path: str | Path) -> Path:
    """Write triangles as a minimal DXF of 3DFACE entities (layer UG)."""
    out = ["0", "SECTION", "2", "ENTITIES"]
    for t in np.asarray(tri):
        q = [t[0], t[1], t[2], t[2]]
        out += ["0", "3DFACE", "8", "UG"]
        for k, p in enumerate(q):
            out += [str(10 + k), f"{p[0]:.3f}", str(20 + k), f"{p[1]:.3f}", str(30 + k), f"{p[2]:.3f}"]
    out += ["0", "ENDSEC", "0", "EOF"]
    Path(path).write_text("\n".join(out) + "\n", encoding="ascii")
    return Path(path)


def save_network(net: dict[str, Any], path: str | Path) -> Path:
    Path(path).write_text(json.dumps(net, separators=(",", ":")), encoding="utf-8")
    return Path(path)


def load_network(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
