"""WP4: mining schedules, polygons and stope lists into the Sequence sheet (synthetic data only)."""
import json

import openpyxl
import pandas as pd
import pytest

from geooperate import sequence_import as SI
from geooperate.cli import main
from geooperate.newsite import example_ground, site_from_template, write_template


def test_planning_package_style_schedule(tmp_path):
    sched = pd.DataFrame({
        "Block Name": ["B-101", "B-102", "W-201", "W-202"],
        "Equipment": ["EX01", "EX01", "EX02", "EX02"],
        "Start Date": ["05/01/2027 06:00", "04/01/2027 06:00", "04/01/2027 18:00", "06/01/2027 06:00"],
        "Finish Date": ["06/01/2027 06:00", "05/01/2027 06:00", "06/01/2027 06:00", "08/01/2027 06:00"],
        "Tonnes (t)": [12000, 9000, 30000, 25000],
        "Material": ["Ore", "Ore", "Waste", "Waste"],
        "Destination": ["CR01", "CR01", "WD01", "WD01"],
        "Grade Au (g/t)": [1.2, 1.5, 0.1, 0.05]})
    imp = SI.import_schedule(sched)
    assert imp.start_date == "2027-01-04"
    ex01 = [r for r in imp.rows if r["digger"] == "EX01"]
    assert [r["block"] for r in ex01] == ["B-102", "B-101"]                      # ordered by start date
    assert ex01[0]["ready_at_h"] == 6 and ex01[0]["due_h"] == 30
    tpl = write_template(tmp_path / "t.xlsx")
    SI.write_into_template(imp, tpl)
    res = site_from_template(example_ground(), tpl)
    seq = res.site["config"]["sequence"]
    assert {s["block"] for s in seq} == {"B-101", "B-102", "W-201", "W-202"}
    assert next(s for s in seq if s["block"] == "B-102")["due"] == 30
    assert res.site["config"]["plan"]["startDate"] == "2027-01-04"


def test_other_names_and_destination_by_material():
    sched = pd.DataFrame({"Cut": ["C1", "C2"], "Excavator": ["EX02", "EX02"], "Rock Type": ["Waste", "Waste"],
                          "Tons": [5000, 7000], "Order": [2, 1]})
    imp = SI.import_schedule(sched, dest_by_material={"Waste": "WD01"})
    assert [r["block"] for r in imp.rows] == ["C2", "C1"] and all(r["dest"] == "WD01" for r in imp.rows)
    assert imp.mapping["digger"] == "Excavator" and imp.mapping["material"] == "Rock Type"


def test_missing_required_column_is_explained():
    with pytest.raises(ValueError, match="no tonnes column"):
        SI.import_schedule(pd.DataFrame({"Block": ["A"], "Weight": [1]}))
    imp = SI.import_schedule(pd.DataFrame({"Block": ["A"], "Weight": [100]}), mapping={"tonnes": "Weight"},
                             digger="EX01", material="Ore", dest_by_material={"Ore": "CR01"})
    assert imp.rows[0]["tonnes"] == 100


def test_underground_stope_list_by_level():
    stopes = pd.DataFrame({"Stope": ["S1", "S2", "S3"], "Level": ["1445L", "1597", "1440"], "Tonnes": [8000, 6000, 5000],
                           "Start": ["2027-02-01", "2027-02-03", "2027-02-10"]})
    imp = SI.import_schedule(stopes, digger_by_level={1445.0: "SA-L1", 1597.0: "SA-L2"}, material="Ore",
                             dest_by_material={"Ore": "ROM"})
    by = {r["block"]: r for r in imp.rows}
    assert by["S1"]["digger"] == "SA-L1" and by["S3"]["digger"] == "SA-L1" and by["S2"]["digger"] == "SA-L2"
    assert by["S1"]["bench_rl"] == 1445 and by["S3"]["seq"] == 2 and by["S3"]["ready_at_h"] == 216


def test_geojson_and_dxf_polygons(tmp_path):
    gj = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"Block": "B1"}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0, 160], [10, 0, 160], [10, 20, 160], [0, 20, 160], [0, 0, 160]]]}}]}
    p = tmp_path / "b.geojson"; p.write_text(json.dumps(gj))
    poly = SI.read_polygons(p)
    assert poly["B1"]["E"] == 5 and poly["B1"]["N"] == 10 and poly["B1"]["RL"] == 160 and poly["B1"]["area_m2"] == 200
    dxf = tmp_path / "b.dxf"
    dxf.write_text("\n".join(["0", "SECTION", "2", "ENTITIES",
                              "0", "LWPOLYLINE", "8", "DIG", "38", "145.0", "70", "1",
                              "10", "100", "20", "200", "10", "140", "20", "200", "10", "140", "20", "230", "10", "100", "20", "230",
                              "0", "TEXT", "8", "LABELS", "10", "120", "20", "215", "1", "B7",
                              "0", "POLYLINE", "8", "OLD", "70", "1", "30", "120.0",
                              "0", "VERTEX", "10", "0", "20", "0", "0", "VERTEX", "10", "4", "20", "0",
                              "0", "VERTEX", "10", "4", "20", "4", "0", "VERTEX", "10", "0", "20", "4", "0", "SEQEND",
                              "0", "ENDSEC", "0", "EOF"]) + "\n")
    d = SI.read_polygons(dxf)
    assert d["B7"]["E"] == 120 and d["B7"]["N"] == 215 and d["B7"]["RL"] == 145
    assert d["OLD"]["E"] == 2 and d["OLD"]["RL"] == 120
    imp = SI.import_schedule(pd.DataFrame({"Block": ["B1", "B9"], "Tonnes": [1, 2]}), digger="EX01", material="Ore",
                             dest_by_material={"Ore": "CR01"})
    SI.attach_polygons(imp, poly)
    assert imp.rows[0]["E"] == 5 and "E" not in imp.rows[1] and "1 without a polygon" in imp.notes[-1]


def test_cli_import_sequence(tmp_path):
    tpl = write_template(tmp_path / "t.xlsx")
    csv = tmp_path / "plan.csv"
    pd.DataFrame({"Block": ["P1", "P2"], "Loader": ["EX01", "EX02"], "Material": ["Ore", "Waste"], "Tonnes": [1000, 2000],
                  "Start": ["2027-03-01", "2027-03-02"]}).to_csv(csv, index=False)
    assert main(["import-sequence", str(csv), "--template", str(tpl), "--dest", "Ore=CR01", "--dest", "Waste=WD01",
                 "-o", str(tmp_path / "seq.csv")]) == 0
    ws = openpyxl.load_workbook(tpl)["Sequence"]
    assert ws.max_row == 3 and pd.read_csv(tmp_path / "seq.csv").shape[0] == 2
    pl = openpyxl.load_workbook(tpl)["Plan"]
    assert str(pl["A2"].value).startswith("2027-01-04") or str(pl["A2"].value).startswith("2027-03-01")
    assert main(["import-sequence", str(csv), "--template", str(tpl)]) == 2            # no destination -> explained error
