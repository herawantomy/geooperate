import json

import numpy as np
import pytest

from geooperate.site import Ground, Place, SiteOptions, build_site, default_config
from geooperate.validate import check_site


def cone_ground(cell=5.0):
    """A conical pit (floor RL 100, rim RL 200) in a gently sloping plain, 1.2 x 1.2 km."""
    n = int(1200 / cell) + 1
    x, y = np.meshgrid(np.arange(n) * cell, np.arange(n) * cell)
    r = np.hypot(x - 600, y - 600)
    plain = 200 + 0.01 * x
    pit = 100 + np.clip(r - 60, 0, None) * 0.4              # 0.4 = steeper than any road
    z = np.minimum(plain, pit)
    # a spiral ramp at 10 % so the floor can be reached
    for a in np.linspace(0, 4 * np.pi, 4000):
        rr = 60 + a / (4 * np.pi) * 260
        px, py = 600 + rr * np.cos(a), 600 + rr * np.sin(a)
        zr = 100 + (rr - 60) * 0.385
        j, i = int(round(py / cell)), int(round(px / cell))
        z[max(0, j - 2):j + 3, max(0, i - 2):i + 3] = np.minimum(z[max(0, j - 2):j + 3, max(0, i - 2):i + 3] + 0, zr) if zr < 200 else z[max(0, j - 2):j + 3, max(0, i - 2):i + 3]
    return Ground(0.0, 0.0, cell, z), r < 300


def test_build_site_routes_and_validates():
    g, pit = cone_ground()
    places = [Place("EX01", 600, 610, "loader", name="Pit floor", material="Ore"),
              Place("ROM", 1100, 600, "crusher", name="ROM Crusher"),
              Place("WS", 1100, 800, "workshop", name="Workshop")]
    cfg = default_config("Cone", {"EX01": {"name": "EX01", "face": "Pit floor", "material": "Ore", "bucketM3": 3.5, "fill": 0.9,
                                           "passS": 30, "lphWorking": 25, "lphIdle": 8}},
                         {"ROM": {"name": "ROM Crusher", "spots": 1, "kind": "crusher"}},
                         [{"id": "HT01", "fleet": "A", "route": "Ore", "cls": "40 t class"}])
    res = build_site(g, places, {"Ore": ("EX01", "ROM")}, cfg, name="Cone", pit_mask=pit,
                     opts=SiteOptions(gmax=0.15, out_cell=5.0))
    site = res.site
    assert {"terrain", "network", "config"} <= set(site)
    assert "EX01" in site["network"]["nodes"] and "ROM" in site["network"]["nodes"]
    findings = check_site(site, grade_limit=0.2)
    assert not [f for f in findings if f["check"] == "route_not_connected"]
    assert res.road.any() and res.info["roads_km"] > 0.3


def test_geomineplan_connector(gmp_project):
    from geooperate.connectors.geomineplan import site_from_geomineplan

    res = site_from_geomineplan(gmp_project, opts=SiteOptions(gmax=0.15, out_cell=5.0))
    s = res.site
    assert s["config"]["routes"] and s["config"]["fleet"]
    assert "blocks" in s and len(s["blocks"]["x"]) > 0
    assert not [f for f in check_site(s, grade_limit=0.2) if f["severity"] == "error" and f["check"].startswith("route")]


def test_minegeo_movements():
    pytest.importorskip("minegeo")
    from geooperate.connectors.minegeo import check_movements, movements_from_results

    cfg = {"startClock": 6 * 3600, "routes": {"R1": {"loader": "EX01", "dump": "ROM"}, "R2": {"loader": "EX02", "dump": "WD"}},
           "loaders": {"EX01": {"face": "1240_B03"}, "EX02": {"face": "1240_B04"}},
           "dumps": {"ROM": {"name": "CR01", "kind": "crusher"}, "WD": {"name": "WD-North"}},
           "fleet": [{"id": "T1", "fleet": "Fleet A"}, {"id": "T2", "fleet": "Fleet B"}]}
    cycles = [{"t": 3600 * k, "truck": "T1", "route": "R1", "material": "Ore", "tons": 90.0} for k in range(3)] + \
             [{"t": 3600 * k + 600, "truck": "T2", "route": "R2", "material": "Waste", "tons": 95.0} for k in range(14)]
    df = movements_from_results({"config": cfg, "cycles": cycles}, "2026-12-13")
    assert df.loads.sum() == 17 and df.tonnes_dry.sum() == pytest.approx(3 * 90 + 14 * 95)
    assert set(df["shift"]) == {"Day", "Night"}                 # 14 waste loads run past 18:00
    chk = check_movements(df)
    assert chk.issues.empty or not (chk.issues.level == "error").any()


def test_geotoolkit_surface_and_issues(tmp_path):
    pytest.importorskip("geotoolkit")
    from geotoolkit.mining_io.grids import Grid as GtGrid
    from geotoolkit.mining_io.grids import write_ascii_grid

    from geooperate.connectors.geotoolkit import ground_from_file, issues_markdown, site_issues

    vals = np.arange(20, dtype=float).reshape(4, 5)
    write_ascii_grid(GtGrid(vals, 1000.0, 2000.0, 10.0), tmp_path / "s.asc")
    g = ground_from_file(tmp_path / "s.asc")
    assert g.z.shape == (4, 5) and g.x0 == 1005.0 and g.z[0, 0] == vals[-1, 0]      # row 0 = south
    site = {"network": {"nodes": {"A": {"id": "A", "p": [0, 0, 0], "kind": "loader"}, "B": {"id": "B", "p": [100, 0, 30], "kind": "dump"}},
                        "edges": {"e1": {"id": "e1", "from": "A", "to": "B", "pts": [[0, 0, 0], [50, 0, 15], [100, 0, 30]]}}},
            "config": {"routes": {"R": {"loader": "A", "dump": "B"}}, "fleet": []}}
    issues = site_issues(site)
    assert any(i.check == "road_grade" and i.severity == "error" for i in issues)       # 30 % road
    assert "road_grade" in issues_markdown(issues)


def test_cli_check(tmp_path):
    from geooperate.cli import main

    site = {"name": "t", "network": {"nodes": {"A": {"id": "A", "p": [0, 0, 0], "kind": "loader"}, "B": {"id": "B", "p": [100, 0, 2], "kind": "dump"}},
                                     "edges": {"e1": {"id": "e1", "from": "A", "to": "B", "pts": [[0, 0, 0], [50, 0, 1], [100, 0, 2]]}}},
            "config": {"routes": {"R": {"loader": "A", "dump": "B"}}, "fleet": [{"id": "T", "route": "R"}]}}
    p = tmp_path / "s.json"; p.write_text(json.dumps(site))
    assert main(["check", str(p), "--markdown", str(tmp_path / "r.md")]) == 0
