"""Underground: survey solid -> network -> site, on the synthetic example mine (no real data)."""
import json

import numpy as np
import openpyxl
import pytest

from geooperate import underground as U
from geooperate.cli import main
from geooperate.newsite import write_ascii_grid, write_template


@pytest.fixture(scope="module")
def mine():
    tri, g, info = U.example_mine()
    return tri, g, info


@pytest.fixture(scope="module")
def net(mine):
    return U.network_from_solid(mine[0], voxel=1.0)


def test_dxf_and_obj_round_trip(tmp_path, mine):
    tri = mine[0][:50]
    back = U.read_solid(U.write_dxf_3dface(tri, tmp_path / "s.dxf"))
    assert back.shape == tri.shape and np.allclose(back, tri, atol=1e-3)
    v = tri.reshape(-1, 3)
    obj = tmp_path / "s.obj"
    obj.write_text("".join(f"v {a} {b} {c}\n" for a, b, c in v) + "".join(f"f {3 * i + 1} {3 * i + 2} {3 * i + 3}\n" for i in range(len(tri))))
    assert np.allclose(U.read_solid(obj), tri)


def test_fit_transform_recovers_the_grid():
    T0 = U.GridTransform(23.4, 0.99998, 5120.5, -830.25, 40.0)          # made-up grid, not a real mine
    rng = np.random.default_rng(1)
    grid = np.c_[rng.uniform(3000, 6000, 30), rng.uniform(2000, 5000, 30), rng.uniform(1300, 1700, 30)]
    T, mis = U.fit_transform(grid, T0.apply(grid))
    assert T.rot_deg == pytest.approx(23.4, abs=1e-6) and T.dz == pytest.approx(40.0)
    assert mis.max() < 1e-6


def test_network_matches_the_design(mine, net):
    tri, g, info = mine
    km = sum(e["len"] for e in net["edges"].values()) / 1000
    assert km == pytest.approx(info["design_km"], rel=0.1)                         # all declines and drives, no raise
    assert max(e["grade"] for e in net["edges"].values()) < 0.2
    assert {e["class"] for e in net["edges"].values()} == {"decline", "drive"}
    ends = [k for k, d in U.degrees(net).items() if d == 1]
    for lv in info["levels"]:
        assert sum(abs(net["nodes"][k][2] - lv) < 3 for k in ends) == 2            # two drive ends per level
    (pn, cover), = U.find_portals(net, g.at, n=1)
    assert np.hypot(*(np.array(net["nodes"][pn][:2]) - info["portal"][:2])) < 10 and cover < 8


def test_lost_ramp_is_rebuilt(net):
    n2 = json.loads(json.dumps(net))
    # cut the spiral: drop the decline piece that holds the deepest level's junction
    deep = min(n2["edges"].items(), key=lambda kv: min(p[2] for p in kv[1]["pts"]) if kv[1]["class"] == "decline" else 1e9)
    del n2["edges"][deep[0]]
    notes = U.reconnect_lost_ramps(n2, min_piece=100, max_gap=60)
    assert notes and "spiral" in notes[0]


def _fill(path, sheet, rows):
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    head = [c.value for c in ws[1]]
    ws.delete_rows(2, ws.max_row)
    for r in rows:
        ws.append([r.get(h) for h in head])
    wb.save(path)


def test_underground_site_from_the_template_and_a_run(tmp_path, mine):
    tri, g, info = mine
    survey = U.write_dxf_3dface(tri, tmp_path / "as_built.dxf")
    ground = write_ascii_grid(g, tmp_path / "ground.asc")
    tpl = write_template(tmp_path / "ug.xlsx")
    wb = openpyxl.load_workbook(tpl); cls = wb["TruckClasses"]["A2"].value; wb.close()
    lv = info["levels"]
    _fill(tpl, "Diggers", [{"id": "LHD1", "material": "Ore", "RL": lv[0], "bucket_m3": 4.6},
                           {"id": "LHD2", "material": "Ore", "RL": lv[2], "bucket_m3": 4.6}])
    _fill(tpl, "Dumps", [{"id": "ROM", "name": "ROM pad", "kind": "stockpile"}])
    _fill(tpl, "Routes", [{"name": "upper", "digger": "LHD1", "dump": "ROM"}, {"name": "lower", "digger": "LHD2", "dump": "ROM"}])
    _fill(tpl, "Fleet", [{"id": "UT", "route": "upper", "class": cls, "count": 2}, {"id": "VT", "route": "lower", "class": cls, "count": 2}])
    for sh in ("Workshop", "Sequence", "Plan", "Portals"):
        _fill(tpl, sh, [])
    _fill(tpl, "Underground", [{"voxel_m": 1.0, "speed_limit_kmh": 15}])
    out = tmp_path / "site.json"
    assert main(["new-site", "--surface", str(ground), "--template", str(tpl), "-o", str(out), "--underground", str(survey)]) == 0
    site = json.loads(out.read_text())
    assert site["underground"] is True
    nodes = site["network"]["nodes"]
    assert nodes["LHD1"]["kind"] == "loader" and abs(nodes["LHD1"]["p"][2] - lv[0]) < 3
    assert abs(nodes["LHD2"]["p"][2] - lv[2]) < 3 and nodes["ROM"]["kind"] == "dump"
    assert all(e.get("oneLane") for e in site["network"]["edges"].values() if e["class"] != "surface")
    assert "Portals sheet empty" in " ".join(site["config"]["notes"])
    from geooperate import runner as R
    if R.available_backends():
        k = R.run(site, hours=4)["kpis"]
        assert k["tons"] > 0 and all(r["loads"] > 0 for r in k["byRoute"].values())


def test_level_without_a_drive_is_a_clear_error(tmp_path, mine):
    tri, g, info = mine
    survey = U.write_dxf_3dface(tri, tmp_path / "as_built.dxf")
    ground = write_ascii_grid(g, tmp_path / "ground.asc")
    tpl = write_template(tmp_path / "ug.xlsx")
    wb = openpyxl.load_workbook(tpl); cls = wb["TruckClasses"]["A2"].value; wb.close()
    _fill(tpl, "Diggers", [{"id": "LHD1", "material": "Ore", "RL": 175}])
    _fill(tpl, "Dumps", [{"id": "ROM", "kind": "stockpile"}])
    _fill(tpl, "Routes", [{"name": "r", "digger": "LHD1", "dump": "ROM"}])
    _fill(tpl, "Fleet", [{"route": "r", "class": cls}])
    for sh in ("Workshop", "Sequence", "Plan", "Portals"):
        _fill(tpl, sh, [])
    _fill(tpl, "Underground", [{"voxel_m": 1.0}])
    assert main(["new-site", "--surface", str(ground), "--template", str(tpl), "-o", str(tmp_path / "s.json"),
                 "--underground", str(survey)]) == 2


def test_ug_network_command(tmp_path, mine, net):
    tri = mine[0]
    th = np.radians(-10)                                       # write the survey in a rotated, shifted "mine grid"
    grid = tri.copy()
    x, y = tri[..., 0] - 500, tri[..., 1] + 300
    grid[..., 0], grid[..., 1], grid[..., 2] = np.cos(th) * x - np.sin(th) * y, np.sin(th) * x + np.cos(th) * y, tri[..., 2] - 50
    survey = U.write_dxf_3dface(grid, tmp_path / "grid.dxf")
    out = tmp_path / "net.json"
    assert main(["ug-network", str(survey), "-o", str(out), "--voxel", "1", "--grid", "10", "1", "500", "-300", "50"]) == 0
    n = json.loads(out.read_text())
    assert (tmp_path / "net.png").exists() and n["transform"]["rot_deg"] == 10
    # converted back, the network lands where the network of the unrotated survey is
    P = np.array(list(n["nodes"].values())); Q = np.array(list(net["nodes"].values()))
    from scipy.spatial import cKDTree
    assert cKDTree(Q).query(P)[0].max() < 2.0
    assert sum(e["len"] for e in n["edges"].values()) == pytest.approx(sum(e["len"] for e in net["edges"].values()), rel=0.03)
