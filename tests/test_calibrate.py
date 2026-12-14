"""Calibration and validation on a hand-made results file (no simulation needed)."""
import json

import pandas as pd
import pytest

from geooperate.calibrate import calibrate_speed, compare_with_actual, simulated_cycles
from geooperate.cli import main


def _results(n=20):
    cfg = {"startClock": 6 * 3600, "calib": {"speedFactor": 1.0},
           "materials": {"Ore": {"density": 2.7}, "Waste": {"density": 2.4}},
           "loaders": {"EX01": {"face": "North"}, "EX02": {"face": "South"}},
           "dumps": {"CR": {"name": "Crusher", "kind": "crusher"}, "WD": {"name": "Waste Dump"}},
           "routes": {"ore": {"loader": "EX01", "dump": "CR"}, "waste": {"loader": "EX02", "dump": "WD"}},
           "fleet": [{"id": "T1", "fleet": "A"}, {"id": "T2", "fleet": "B"}]}
    cycles = []
    for i in range(n):
        for route, truck, mat, travel in (("ore", "T1", "Ore", 8.0), ("waste", "T2", "Waste", 6.0)):
            parts = {"Travel Loaded": travel * 0.6 * 60, "Travel Empty": travel * 0.4 * 60, "Loading": 180, "Spotting": 40,
                     "Spotting Dump": 30, "Dumping": 40, "Queue Load": 30}
            cycles.append({"t": 1800 + i * 1200, "truck": truck, "route": route, "material": mat, "tons": 90.0,
                           "parts": parts, "total": sum(parts.values())})
    return {"config": cfg, "cycles": cycles}


def test_speed_factor_matches_slower_site():
    res = _results()
    sim = simulated_cycles(res).groupby("route").mean(numeric_only=True)
    # site travel is 25 % slower than simulated, everything else the same
    obs = pd.DataFrame([{"route": r, "cycle_min": s.cycle_min + 0.25 * (s.travel_loaded_min + s.travel_empty_min)} for r, s in sim.iterrows()])
    out = calibrate_speed(res, obs)
    assert out["speedFactor"] == pytest.approx(1 / 1.25, rel=1e-6)
    assert set(out["routes"].route) == {"ore", "waste"}


def test_observed_by_source_destination_and_part_notes():
    res = _results()
    obs = pd.DataFrame([{"source": "North", "destination": "Crusher", "cycle_min": 14.0, "travel_loaded_min": 4.8,
                         "travel_empty_min": 3.2, "load_min": 6.0}])
    out = calibrate_speed(res, obs)
    assert out["speedFactor"] == pytest.approx(1.0)
    assert any("load" in n for n in out["notes"])               # 3 min simulated vs 6 min observed loading


def test_unmatched_route_is_an_error():
    with pytest.raises(ValueError):
        calibrate_speed(_results(), pd.DataFrame([{"source": "Nowhere", "destination": "Crusher", "cycle_min": 10}]))


def test_validation_against_actual(tmp_path):
    res = _results()
    act = pd.DataFrame([
        {"date": "2027-01-04", "shift": "Day", "destination_type": "Crusher", "material_class": "HG", "loads": 20, "tonnes_dry": 1700},
        {"date": "2027-01-04", "shift": "Day", "destination_type": "Waste dump", "material_class": "Waste", "loads": 20, "tonnes_dry": 2500},
    ])
    t = compare_with_actual(res, act, "2027-01-04")
    row = t.set_index("destination_type").loc["Crusher"]
    assert row.tonnes_dry_sim == pytest.approx(1800) and row.verdict == "within tolerance"     # +5.9 %
    assert t.set_index("destination_type").loc["Waste dump"].verdict == "outside tolerance"     # -28 %
    # CLI end to end
    rp, ap, md = tmp_path / "r.json", tmp_path / "a.csv", tmp_path / "v.md"
    rp.write_text(json.dumps(res)); act.to_csv(ap, index=False)
    assert main(["validate", "--results", str(rp), "--actual", str(ap), "--date", "2027-01-04", "--markdown", str(md)]) == 0
    assert "outside tolerance" in md.read_text()


def test_report_workbook(tmp_path):
    res = _results()
    st = {s: 60.0 for s in ("Travel Empty", "Loading", "Standby", "Down")}
    res["kpis"] = {"hours": 11.5, "tons": 3600, "bcm": 1400, "trips": 40, "tPerH": 313, "bcmPerH": 122, "truckFuelL": 900, "litresPerT": 0.25,
                   "truckAvailability": 0.97, "repairs": 1, "refuels": 2, "costs": {"total": 5000, "perT": 1.39, "perBcm": 3.57},
                   "byTruck": {"T1": {"id": "T1", "trips": 20, "tons": 1800, "stateS": st}, "T2": {"id": "T2", "trips": 20, "tons": 1800, "stateS": st}},
                   "byLoader": {"EX01": {"id": "EX01", "loads": 20}}, "byDump": {"CR": {"id": "CR", "tons": 1800}},
                   "sequence": [{"digger": "EX01", "block": "B1", "tonnes": 1000, "minedT": 1000, "startH": 0.5, "endH": 6.0, "dueH": 5.0}]}
    out = tmp_path / "rep.xlsx"
    rp = tmp_path / "r.json"; rp.write_text(json.dumps(res))
    assert main(["report", str(rp), "-o", str(out)]) == 0
    xl = pd.ExcelFile(out)
    assert {"Summary", "Trucks", "Diggers", "Dumps", "Routes", "Hourly", "Cycles", "Sequence"} <= set(xl.sheet_names)
    assert pd.read_excel(out, "Sequence").late_h.iloc[0] == pytest.approx(1.0)
    assert pd.read_excel(out, "Routes").set_index("route").loads.sum() == 40


def test_calibrate_cli_writes_site(tmp_path):
    res = _results()
    rp, op, sp, out = tmp_path / "r.json", tmp_path / "o.csv", tmp_path / "s.json", tmp_path / "s2.json"
    rp.write_text(json.dumps(res)); sp.write_text(json.dumps({"config": res["config"]}))
    pd.DataFrame([{"route": "ore", "cycle_min": 20.0}, {"route": "waste", "cycle_min": 15.0}]).to_csv(op, index=False)
    assert main(["calibrate", "--results", str(rp), "--observed", str(op), "--site", str(sp), "-o", str(out)]) == 0
    f = json.loads(out.read_text())["config"]["calib"]["speedFactor"]
    assert 0.3 <= f < 1.0
