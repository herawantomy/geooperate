"""GeoToolkit <-> GeoOperate.

* :func:`ground_from_file` - any surface GeoToolkit's ``mining_io`` reads (ESRI ASCII grid, XYZ, DXF 3DFACE /
  polyface, OBJ, GOCAD TSurf) as a :class:`~geooperate.site.Ground`; triangulated surfaces are gridded.
* :func:`check_surface_files` - GeoToolkit's surface QC on input files (holes, spikes, bad triangles...).
* :func:`site_issues` - the site's road-network checks (:mod:`geooperate.validate`) as GeoToolkit ``Issue`` objects,
  so they join GeoToolkit's other reports; :func:`issues_markdown` writes them as one table.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from scipy.interpolate import LinearNDInterpolator

from ..site import Ground
from ..validate import check_site
from . import need

SEVERITY = {"error": "error", "warning": "warning", "info": "info"}


def _grid_points(x: np.ndarray, y: np.ndarray, z: np.ndarray, cell: float) -> Ground:
    x0, y0 = float(np.floor(x.min())), float(np.floor(y.min()))
    nx, ny = int((x.max() - x0) / cell) + 1, int((y.max() - y0) / cell) + 1
    gx, gy = np.meshgrid(x0 + np.arange(nx) * cell, y0 + np.arange(ny) * cell)
    zz = LinearNDInterpolator(np.c_[x, y], z)(gx, gy)
    return Ground(x0, y0, cell, zz)


def ground_from_file(path: str | Path, cell: float = 2.0) -> Ground:
    """Read a surface with GeoToolkit and return it as a regular grid (``cell`` for point / triangle data)."""
    need("geotoolkit", "geotoolkit")
    from geotoolkit.mining_io.detect import detect_format

    path = Path(path)
    info = detect_format(path)
    fmt = (getattr(info, "format", "") or getattr(info, "kind", "") or "").lower()
    ext = path.suffix.lower()
    if ext == ".asc" or "ascii" in fmt:
        from geotoolkit.mining_io.grids import read_ascii_grid

        g = read_ascii_grid(path)
        return Ground(g.xll + g.cellsize / 2, g.yll + g.cellsize / 2, g.cellsize, np.flipud(g.values))   # row 0 = south
    if ext in (".xyz", ".csv", ".txt") or "xyz" in fmt:
        from geotoolkit.mining_io.grids import read_xyz

        p = read_xyz(path)
        return _grid_points(p.x.values, p.y.values, p.z.values, cell)
    if ext == ".dxf":
        from geotoolkit.mining_io.dxf import read_dxf

        s = read_dxf(path).surface
    elif ext == ".obj":
        from geotoolkit.mining_io.mesh import read_obj

        s = read_obj(path)
    elif ext in (".ts", ".tsurf"):
        from geotoolkit.mining_io.tsurf import read_tsurf

        s = read_tsurf(path)
    else:
        raise ValueError(f"{path.name}: not a surface format GeoToolkit reads ({fmt or ext})")
    v = np.asarray(s.vertices, float)
    if not len(v):
        raise ValueError(f"{path.name}: no triangles found")
    return _grid_points(v[:, 0], v[:, 1], v[:, 2], cell)


def check_surface_files(paths) -> list:
    """GeoToolkit surface QC for each file; returns GeoToolkit ``Issue`` objects."""
    need("geotoolkit", "geotoolkit")
    from geotoolkit.mining_io.qc import check_file

    out = []
    for p in paths:
        out.extend(check_file(p))
    return out


def site_issues(site: dict[str, Any]) -> list:
    """The site's road-network checks as GeoToolkit ``Issue`` objects (table ``network``)."""
    need("geotoolkit", "geotoolkit")
    from geotoolkit.common import Issue

    return [Issue(check=f["check"], severity=SEVERITY[f["severity"]], table="network", message=f"{f['item']}: {f['message']}",
                  details={"object": f["item"], **f["details"]}) for f in check_site(site)]


def issues_markdown(issues, title: str = "GeoOperate site checks") -> str:
    """One Markdown table for GeoToolkit issues (any table)."""
    rows = [f"# {title}", "", "| Severity | Table | Check | Message |", "|---|---|---|---|"]
    order = {"error": 0, "warning": 1, "info": 2}
    for i in sorted(issues, key=lambda i: order.get(i.severity, 3)):
        rows.append(f"| {i.severity} | {i.table} | {i.check} | {i.message} |")
    n = {s: sum(i.severity == s for i in issues) for s in ("error", "warning", "info")}
    rows += ["", f"{n['error']} errors, {n['warning']} warnings, {n['info']} notes."]
    return "\n".join(rows) + "\n"
