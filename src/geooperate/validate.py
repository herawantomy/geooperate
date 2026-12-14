"""Checks of a site's road network (the same checks as the viewer's Validation tab).

Each finding is a dict ``{check, severity, item, message, details}``; severity is ``error``, ``warning`` or ``info``.
"""

from __future__ import annotations

import heapq
from typing import Any

import numpy as np


def _adjacency(net: dict[str, Any]) -> dict[str, list[tuple[str, float]]]:
    adj: dict[str, list[tuple[str, float]]] = {}
    for e in net["edges"].values():
        p = np.asarray(e["pts"], float)
        L = float(np.sum(np.linalg.norm(np.diff(p, axis=0), axis=1)))
        adj.setdefault(e["from"], []).append((e["to"], L)); adj.setdefault(e["to"], []).append((e["from"], L))
    return adj


def path_length(net: dict[str, Any], a: str, b: str) -> float | None:
    """Shortest road distance between two nodes, or None when they are not connected."""
    adj, dist, q = _adjacency(net), {a: 0.0}, [(0.0, a)]
    while q:
        d, u = heapq.heappop(q)
        if u == b:
            return d
        if d > dist.get(u, np.inf):
            continue
        for v, L in adj.get(u, []):
            if d + L < dist.get(v, np.inf):
                dist[v] = d + L; heapq.heappush(q, (d + L, v))
    return None


def check_site(site: dict[str, Any], grade_limit: float = 0.15, grade_warn: float = 0.10, min_radius: float = 12.0) -> list[dict]:
    net, cfg = site["network"], site.get("config", {})
    out: list[dict] = []

    def add(check, severity, item, message, **details):
        out.append({"check": check, "severity": severity, "item": item, "message": message, "details": details})

    for rn, r in cfg.get("routes", {}).items():
        for role in ("loader", "dump"):
            if r[role] not in net["nodes"]:
                add("route_node_missing", "error", rn, f"{role} {r[role]} is not on the road network")
        if r["loader"] in net["nodes"] and r["dump"] in net["nodes"]:
            L = path_length(net, r["loader"], r["dump"])
            if L is None:
                add("route_not_connected", "error", rn, "no road from digger to dump")
            else:
                add("route_ok", "info", rn, f"road found, {L / 1000:.2f} km", length_m=L)
        if not any(f.get("route") == rn for f in cfg.get("fleet", [])):
            add("route_no_trucks", "warning", rn, "no trucks assigned")
    ws = cfg.get("workshop")
    if ws:
        if ws not in net["nodes"]:
            add("workshop_missing", "warning", "Workshop", "workshop node missing - trucks cannot refuel")
        else:
            for d in cfg.get("dumps", {}):
                if d in net["nodes"] and path_length(net, d, ws) is None:
                    add("workshop_not_connected", "warning", "Workshop", f"no road from {d} to the workshop")
    for e in net["edges"].values():
        p = np.asarray(e["pts"], float)
        h = np.r_[0, np.cumsum(np.hypot(*np.diff(p[:, :2], axis=0).T))]
        gmax = 0.0
        for i in range(len(p)):
            j = int(np.searchsorted(h, h[i] + 20))
            if j < len(p) and h[j] - h[i] > 10:
                gmax = max(gmax, abs(p[j, 2] - p[i, 2]) / (h[j] - h[i]))
        name = e.get("name", e["id"])
        if gmax > grade_limit:
            add("road_grade", "error", name, f"grade {gmax:.1%} over 20 m (limit {grade_limit:.0%})", grade=gmax)
        elif gmax > grade_warn:
            add("road_grade", "warning", name, f"grade {gmax:.1%} over 20 m", grade=gmax)
        rmin = np.inf
        for i in range(len(p)):
            a = int(np.searchsorted(h, h[i] - 15)); b = int(np.searchsorted(h, h[i] + 15))
            a, b = max(0, min(a, i - 1)), min(len(p) - 1, max(b, i + 1))
            if a == i or b == i or a < 0 or b >= len(p):
                continue
            A, B, C = p[a, :2], p[i, :2], p[b, :2]
            area2 = abs((B[0] - A[0]) * (C[1] - A[1]) - (B[1] - A[1]) * (C[0] - A[0]))
            if area2 > 1e-6:
                rmin = min(rmin, np.linalg.norm(B - A) * np.linalg.norm(C - B) * np.linalg.norm(A - C) / (2 * area2))
        if rmin < min_radius:
            add("road_bend", "warning", name, f"tight bend, radius about {rmin:.0f} m", radius=float(rmin))
    adj = _adjacency(net)
    for nid, n in net["nodes"].items():
        deg = len(adj.get(nid, []))
        if deg == 0:
            add("node_isolated", "warning", n.get("name", nid), "not connected to any road")
        elif deg == 1 and n.get("kind") in ("node", "junction"):
            add("dead_end", "warning", n.get("name", nid), "dead end")
    return out
