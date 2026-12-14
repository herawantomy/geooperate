"""geooperate template / new-site: Excel template + surface -> site."""

import json

import numpy as np
import openpyxl
import pytest

from geooperate.cli import main
from geooperate.newsite import (
    TemplateError,
    example_ground,
    read_ascii_grid,
    read_surface,
    site_from_template,
    write_ascii_grid,
    write_template,
)
from geooperate.validate import check_site

CONFIG_KEYS = {"project", "durationH", "warmupH", "startClock", "dt", "seed", "replications", "dispatch", "shift",
               "truckClasses", "loaders", "dumps", "materials", "routes", "fleet", "roads", "costs", "variability", "calib"}
TRUCK_KEYS = {"payloadT", "emptyT", "powerKW", "eff", "vmaxEmpty", "vmaxLoaded", "vDownLoaded", "vDownEmpty", "accel",
              "decel", "tankL", "idleLph", "lphPerKW", "spotLoadS", "spotDumpS", "dumpS"}


@pytest.fixture
def ground_asc(tmp_path):
    return write_ascii_grid(example_ground(), tmp_path / "ground.asc")


def _set(path, sheet, row, col, value):
    """Set (or blank with None) a cell by its header name."""
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    k = [c.value for c in ws[1]].index(col) + 1
    ws.cell(row, k).value = value
    wb.save(path)


def _clear_rows(path, sheet):
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    if ws.max_row > 1:
        ws.delete_rows(2, ws.max_row)
    wb.save(path)


def _routes_ok(site):
    f = check_site(site, grade_limit=0.2)
    return not [x for x in f if x["check"] in ("route_not_connected", "route_node_missing")]


def test_ascii_grid_round_trip(tmp_path):
    g = example_ground(cell=20.0)
    g.z[3, 4] = np.nan
    p = write_ascii_grid(g, tmp_path / "g.asc")
    for h in (read_ascii_grid(p), read_surface(p)):
        assert h.shape == g.shape and h.x0 == pytest.approx(g.x0) and h.y0 == pytest.approx(g.y0)
        assert np.isnan(h.z[3, 4]) and np.nanmax(np.abs(h.z - g.z)) < 1e-3       # row 0 = south


def test_cli_template_and_new_site(tmp_path, ground_asc, capsys):
    xlsx = tmp_path / "my_site.xlsx"
    assert main(["template", "-o", str(xlsx)]) == 0
    wb = openpyxl.load_workbook(xlsx)
    assert wb.sheetnames[0] == "README" and {"Project", "Diggers", "Dumps", "Fleet", "Sequence", "Plan"} <= set(wb.sheetnames)
    assert [c.value for c in wb["Diggers"][1]][:6] == ["id", "name", "face", "material", "E", "N"]
    assert wb["Dumps"].data_validations.dataValidation                   # kind drop-down
    out = tmp_path / "run" / "site.json"
    assert main(["new-site", "--surface", str(ground_asc), "--template", str(xlsx), "-o", str(out), "--crs", "EPSG:32600"]) == 0
    printed = capsys.readouterr().out
    assert "assumed values" in printed
    site = json.loads(out.read_text())
    assert (out.parent / "site_assumed.md").read_text(encoding="utf-8").startswith("# Assumed values")
    nodes = site["network"]["nodes"]
    assert {"EX01", "EX02", "CR01", "WD01", "WS"} <= set(nodes)
    assert nodes["EX01"]["kind"] == "loader" and nodes["CR01"]["kind"] == "dump" and nodes["WS"]["kind"] == "workshop"
    assert _routes_ok(site)
    cfg = site["config"]
    assert CONFIG_KEYS <= set(cfg) and site["crs"] == "EPSG:32600"
    assert cfg["startClock"] == 6 * 3600 and cfg["dispatch"] == "fixed" and cfg["workshop"] == "WS"
    assert TRUCK_KEYS | {"mtbfH", "mttrH"} <= set(cfg["truckClasses"]["ADT40"])
    assert cfg["shift"]["breaks"] == [{"at": "12:00", "minutes": 30}] and cfg["shift"]["changeMinutes"] == 20
    assert cfg["shift"]["blasts"][0]["at"] == "13:00"
    assert cfg["dumps"]["CR01"] == {"name": "Crusher", "spots": 1, "kind": "crusher", "maxTph": 600}
    assert [f["id"] for f in cfg["fleet"]] == ["HT01", "HT02", "HT03", "HT04", "HT05", "HT06"]
    assert cfg["plan"] == {"startDate": "2027-01-04", "shiftsPerDay": 2, "days": 14}
    # sequence rows in local coordinates: x = E - origin
    ox, oy = site["origin"]
    wb = openpyxl.load_workbook(xlsx)
    hdr = [c.value for c in wb["Sequence"][1]]
    rows = {r[hdr.index("block")]: r for r in wb["Sequence"].iter_rows(min_row=2, values_only=True) if r[0] is not None}
    seq = {s["block"]: s for s in cfg["sequence"]}
    assert set(seq) == set(rows) and seq["W02"]["after"] == "W01" and seq["B02"]["readyAt"] == 24
    for b, s in seq.items():
        assert s["x"] == pytest.approx(rows[b][hdr.index("E")] - ox, abs=0.01)
        assert s["y"] == pytest.approx(rows[b][hdr.index("N")] - oy, abs=0.01)


def test_blank_cells_are_assumed_and_placed(tmp_path, ground_asc):
    xlsx = write_template(tmp_path / "t.xlsx")
    _set(xlsx, "Diggers", 3, "E", None); _set(xlsx, "Diggers", 3, "N", None)          # EX02 placed automatically
    _set(xlsx, "Dumps", 3, "E", None); _set(xlsx, "Dumps", 3, "N", None)              # WD01 placed automatically
    _set(xlsx, "TruckClasses", 2, "mtbf_h", None); _set(xlsx, "TruckClasses", 2, "mttr_h", None)
    _set(xlsx, "TruckClasses", 2, "tank_l", None)
    _set(xlsx, "Workshop", 2, "E", None); _set(xlsx, "Workshop", 2, "N", None)
    _set(xlsx, "Fleet", 2, "class", None)
    _clear_rows(xlsx, "Variability"); _clear_rows(xlsx, "Sequence"); _clear_rows(xlsx, "Roster")
    # a speed curve for the class
    wb = openpyxl.load_workbook(xlsx)
    for row in (["ADT40", "Y", 0, 50], ["ADT40", "Y", 10, 12], ["ADT40", "N", 0, 55], ["ADT40", "N", 10, 25]):
        wb["SpeedCurves"].append(row)
    wb["Project"]["A2"].value = "Test site"
    wb.save(xlsx)
    res = site_from_template(ground_asc, xlsx)
    a = "\n".join(res.info["assumed"])
    assert "Digger EX02: E/N not given" in a and "Dump WD01: E/N not given" in a
    assert "TruckClass ADT40: mtbf_h / mttr_h / availability_pct not given - no breakdowns" in a
    assert "TruckClass ADT40: tank_l not given - 480" in a
    assert "no workshop, refuelling off" in a and "Variability sheet empty" in a and "Fleet row 2: class not given" in a
    site = res.site
    cfg = site["config"]
    assert cfg["truckClasses"]["ADT40"]["tankL"] == 480 and "mtbfH" not in cfg["truckClasses"]["ADT40"]
    assert cfg["truckClasses"]["ADT40"]["speedTable"] == {"loaded": [[0, 50], [10, 12]], "empty": [[0, 55], [10, 25]]}
    assert "workshop" not in cfg and "refuel" not in cfg and "sequence" not in cfg
    assert cfg["variability"] == {"loadCV": 0.1, "spotCV": 0.15, "dumpCV": 0.15, "speedCV": 0.05}
    assert cfg["project"] == "Test site"
    assert {"EX01", "EX02", "CR01", "WD01"} <= set(site["network"]["nodes"]) and _routes_ok(site)
    ex2 = res.info["positions"]["EX02"]; ex1 = res.info["positions"]["EX01"]
    assert np.hypot(ex2[0] - ex1[0], ex2[1] - ex1[1]) >= 80


def test_template_errors_name_sheet_row_column(tmp_path, ground_asc):
    xlsx = write_template(tmp_path / "t.xlsx")
    _set(xlsx, "Diggers", 3, "material", "Unobtainium")
    _set(xlsx, "Routes", 2, "digger", "EX09")
    _set(xlsx, "Dumps", 2, "E", 10.0)                       # far outside the surface
    _set(xlsx, "Fleet", 3, "route", "Nowhere")
    _set(xlsx, "Project", 2, "start_time", "25:99")
    with pytest.raises(TemplateError) as ei:
        site_from_template(ground_asc, xlsx)
    msgs = ei.value.errors
    assert any("'Project' row 2, column 'start_time'" in m for m in msgs)
    _set(xlsx, "Project", 2, "start_time", "06:00")
    with pytest.raises(TemplateError) as ei:
        site_from_template(ground_asc, xlsx)
    msgs = "\n".join(ei.value.errors)
    assert "sheet 'Diggers' row 3, column 'material': unknown material 'Unobtainium'" in msgs
    assert "sheet 'Routes' row 2, column 'digger': digger 'EX09'" in msgs
    assert "sheet 'Dumps' row 2, column 'E'" in msgs and "outside the surface" in msgs
    assert "sheet 'Fleet' row 3, column 'route'" in msgs
    assert main(["new-site", "--surface", str(ground_asc), "--template", str(xlsx), "-o", str(tmp_path / "s.json")]) == 2
    assert not (tmp_path / "s.json").exists()


def test_template_fitted_to_surface_with_detail(tmp_path):
    # a different bowl somewhere else; the template positions are fitted to it, roads routed on a fine detail grid
    g = example_ground(cell=10.0, x0=300000.0, y0=2500000.0, size=2000.0)
    surf = write_ascii_grid(g, tmp_path / "ground.asc")
    fine = example_ground(cell=2.5, x0=300000.0, y0=2500000.0, size=2000.0)
    c = 1000 / 2.5
    k = int(350 / 2.5)
    from geooperate.site import Ground
    det = Ground(fine.x0 + (c - k) * 2.5, fine.y0 + (c - k) * 2.5, 2.5, fine.z[int(c - k):int(c + k) + 1, int(c - k):int(c + k) + 1])
    detail = write_ascii_grid(det, tmp_path / "fine.asc")
    xlsx = tmp_path / "fit.xlsx"
    assert main(["template", "-o", str(xlsx), "--surface", str(surf)]) == 0
    wb = openpyxl.load_workbook(xlsx)
    hdr = [x.value for x in wb["Diggers"][1]]
    e = wb["Diggers"]["A2"].offset(0, hdr.index("E")).value
    assert 300000 < e < 302000
    res = site_from_template(surf, xlsx, detail=detail, crs="EPSG:32600")
    s = res.site
    assert "detail" in s and s["detail"]["cell"] == 2.5 and s["crs"] == "EPSG:32600"
    assert {"EX01", "EX02", "CR01", "WD01", "WS"} <= set(s["network"]["nodes"]) and _routes_ok(s)
    assert any(e["inpit"] for e in s["network"]["edges"].values())
