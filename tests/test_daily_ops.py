"""What-if scenarios, today's fleet, the shift brief, run history and block grades."""
import json
from pathlib import Path

import pandas as pd
import pytest

from geooperate import history as H
from geooperate import runner as R
from geooperate.cli import main, parse_whatif

DEMO = Path(__file__).resolve().parents[1] / "src" / "geooperate" / "examples" / "demo_open_pit.json"
needs_engine = pytest.mark.skipif(not R.available_backends(), reason="no JavaScript engine")


def test_parse_whatif():
    assert parse_whatif("digger-down:EX01:4:2") == {"kind": "digger-down", "id": "EX01", "hours": 4.0, "atH": 2.0}
    assert parse_whatif("trucks:EX01 haul:-2") == {"kind": "trucks", "route": "EX01 haul", "delta": -2}
    assert parse_whatif("road-closed:e1,e2")["edges"] == ["e1", "e2"]
    assert parse_whatif("fleet-status:HT01,HT02:EX02") == {"kind": "fleet-status", "trucks": ["HT01", "HT02"], "loaders": ["EX02"]}
    with pytest.raises(ValueError):
        parse_whatif("meteor:EX01")


@needs_engine
def test_whatif_scenarios_change_the_result():
    site = json.loads(DEMO.read_text(encoding="utf-8"))
    edge = next(iter(site["network"]["edges"]))
    w = R.run(site, hours=6, whatif=[{"kind": "digger-down", "id": "EX01", "hours": 4},
                                     {"kind": "fleet-status", "trucks": ["HT01", "HT02"], "loaders": []},
                                     {"kind": "wet-roads", "speedPct": 30},
                                     {"kind": "road-closed", "edges": [edge]}])["whatif"]
    base = w["base"]["summary"]["tons"]
    down, fleet, wet, road = w["runs"]
    assert down["summary"]["tons"] < base and fleet["summary"]["tons"] < base
    assert wet["summary"]["cycleMin"] > w["base"]["summary"]["cycleMin"]
    assert road["summary"]["noRoad"] or road["summary"]["tons"] <= base


@needs_engine
def test_brief_and_whatif_commands(tmp_path):
    fs = tmp_path / "fleet.csv"
    fs.write_text("id,available\nHT01,N\nEX02,Y\n", encoding="utf-8")
    out = tmp_path / "brief.html"
    assert main(["brief", str(DEMO), "--hours", "4", "--fleet-status", str(fs), "--scenario", "wet-roads", "-o", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert "Shift brief" in html and "HT01" in html and "Bottleneck" in html and "What-if" in html
    md = tmp_path / "w.md"
    assert main(["whatif", str(DEMO), "--hours", "4", "--scenario", "digger-down:EX01:2", "--markdown", str(md)]) == 0
    assert "EX01 down 2" in md.read_text(encoding="utf-8")


@needs_engine
def test_block_grades_reach_the_crusher():
    site = json.loads(DEMO.read_text(encoding="utf-8"))
    assert any(r.get("grades") for r in site["config"]["sequence"])
    k = R.run(site, hours=24 * 12)["kpis"]
    crusher = next(d for d in k["byDump"].values() if d["id"] == "CR01")
    assert crusher["tons"] > 0 and crusher["grades"]["Au_gpt"] > 0.3
    waste = next(d for d in k["byDump"].values() if d["id"] == "WD01")
    assert waste["grades"]["Au_gpt"] < crusher["grades"]["Au_gpt"]


@needs_engine
def test_history_adds_replaces_and_reports(tmp_path):
    site = json.loads(DEMO.read_text(encoding="utf-8"))
    res = R.run(site, hours=48)
    act = pd.DataFrame({"date": ["2027-01-04", "2027-01-05"], "tonnes": [50000, 52000], "loads": [800, 830]})
    f = tmp_path / "history.csv"
    h = H.add(f, res, None, act, "first")
    assert len(h) == 2 and h.actual_tonnes.notna().all()
    h = H.add(f, res, None, act, "again")
    assert len(h) == 2 and set(h.note) == {"again"}            # same dates replaced, not added twice
    md = H.report(f, plot=tmp_path / "trend.png")
    assert "Mean absolute difference" in md and (tmp_path / "trend.png").exists()
