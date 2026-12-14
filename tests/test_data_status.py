"""WP3: actual / plan / assumed status, availability input, plain actual-data CSVs."""
import json

import openpyxl
import pandas as pd
import pytest

from geooperate.calibrate import calibrate_speed, compare_plain, write_actual_templates
from geooperate.cli import main
from geooperate.newsite import example_ground, site_from_template, write_ascii_grid, write_template


def _fill(path, sheet, rows):
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    head = [c.value for c in ws[1]]
    ws.delete_rows(2, ws.max_row)
    for r in rows:
        ws.append([r.get(h) for h in head])
    wb.save(path)


def _patch(path, sheet, row, values):
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet]
    head = [c.value for c in ws[1]]
    for k, v in values.items():
        ws.cell(row=row, column=head.index(k) + 1).value = v          # (value=None in cell() would not clear it)
    wb.save(path)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("ds")
    tpl = write_template(d / "t.xlsx")
    _fill(tpl, "Sources", [{"item": "fleet", "status": "actual", "source": "Dispatch Nov 2026"},
                           {"item": "sequence", "status": "plan", "source": "Weekly plan W01"}])
    _patch(tpl, "TruckClasses", 2, {"mtbf_h": None, "mttr_h": 3, "availability_pct": 90})
    res = site_from_template(example_ground(), tpl)
    return res, d


def test_availability_becomes_mtbf(built):
    res, _ = built
    c = next(iter(res.site["config"]["truckClasses"].values()))
    assert c["mttrH"] == 3 and c["mtbfH"] == pytest.approx(27.0)          # 0.9 = 27 / (27 + 3)


def test_data_status_has_sources_auto_and_assumed(built):
    res, _ = built
    ds = res.site["config"]["dataStatus"]
    items = {i["item"]: i for i in ds["items"]}
    assert items["fleet"]["status"] == "actual" and items["fleet"]["source"] == "Dispatch Nov 2026"
    assert items["sequence"]["status"] == "plan"
    assert items["roads"]["status"] == "assumed" and items["roads"]["by"] == "automatic"
    assert ds["assumed"] and all(isinstance(a, str) for a in ds["assumed"])


def test_availability_and_mtbf_together_is_an_error(tmp_path):
    tpl = write_template(tmp_path / "t.xlsx")
    _patch(tpl, "TruckClasses", 2, {"mtbf_h": 50, "mttr_h": 3, "availability_pct": 90})
    g = write_ascii_grid(example_ground(), tmp_path / "g.asc")
    assert main(["new-site", "--surface", str(g), "--template", str(tpl), "-o", str(tmp_path / "s.json")]) == 2


def _results():
    cfg = {"startClock": 6 * 3600, "plan": {"startDate": "2027-01-04"},
           "materials": {"Ore": {"density": 2.7}, "Waste": {"density": 2.4}},
           "loaders": {"EX01": {"face": "North face"}, "EX02": {"face": "South face"}},
           "dumps": {"CR": {"name": "Crusher", "kind": "crusher"}, "WD": {"name": "Waste Dump"}},
           "routes": {"ore": {"loader": "EX01", "dump": "CR"}, "waste": {"loader": "EX02", "dump": "WD"}}}
    cyc = []
    for i in range(20):
        for route, mat in (("ore", "Ore"), ("waste", "Waste")):
            parts = {"Travel Loaded": 300, "Travel Empty": 200, "Loading": 180, "Spotting": 40}
            cyc.append({"t": 1800 + 900 * i, "truck": "T1", "route": route, "material": mat, "tons": 40.0, "parts": parts,
                        "total": sum(parts.values())})
    return {"config": cfg, "cycles": cyc}


def test_plain_actual_production(tmp_path):
    a, b = write_actual_templates(tmp_path)
    assert list(pd.read_csv(a).columns)[:3] == ["date", "shift", "source"] and b.exists()
    act = pd.DataFrame([{"date": "2027-01-04", "destination": "CR", "material": "Ore", "tonnes": 760},       # id -> name
                        {"date": "2027-01-04", "destination": "Waste Dump", "material": "Waste", "tonnes": 1000}])
    t = compare_plain(_results(), act).set_index("destination")
    assert t.loc["Crusher", "tonnes_dry_sim"] == pytest.approx(800) and t.loc["Crusher", "verdict"] == "within tolerance"
    assert t.loc["Waste Dump", "verdict"] == "outside tolerance"                                         # -20 %
    rp, ap = tmp_path / "r.json", tmp_path / "a.csv"
    rp.write_text(json.dumps(_results())); act.to_csv(ap, index=False)
    assert main(["validate", "--results", str(rp), "--actual", str(ap)]) == 0


def test_observed_cycles_template_with_blank_route():
    obs = pd.DataFrame([{"route": "", "source": "North face", "destination": "Crusher", "cycle_min": 14.0}])
    out = calibrate_speed(_results(), obs)
    assert set(out["routes"].route) == {"ore"}


def test_cli_actual_templates(tmp_path):
    assert main(["actual-templates", "-o", str(tmp_path / "act")]) == 0
    assert (tmp_path / "act" / "README_actual_data.md").exists()
