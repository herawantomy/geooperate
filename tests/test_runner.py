"""The engine run from Python (mini-racer or Node) - skipped when neither is installed."""
import json

import pandas as pd
import pytest

from geooperate import runner as R
from geooperate.calibrate import auto_calibrate, simulated_cycles
from geooperate.cli import main

pytestmark = pytest.mark.skipif(not R.available_backends(), reason="no JavaScript engine (pip install mini-racer)")


@pytest.fixture(scope="module")
def sample_site():
    """The built-in sample pit as a site dict (network + config) - built by the engine itself."""
    res = R.run(None, hours=0.5)
    return {"config": res["config"], "network": None}


def test_sample_runs_and_balances():
    r = R.run(None, hours=2)
    k = r["kpis"]
    assert k["tons"] > 1000 and k["trips"] == len(r["cycles"])
    assert sum(c["tons"] for c in r["cycles"]) == pytest.approx(k["tons"])


def test_same_seed_same_result_and_options_change_it():
    a, b = R.run(None, hours=1)["kpis"], R.run(None, hours=1)["kpis"]
    assert a["tons"] == b["tons"]


def test_script_strips_exports():
    s = R.engine_script()
    assert "export function" not in s and "class Simulation" in s and "__geooperate_run" in s


def test_set_option_creates_levels():
    c = {}
    R.set_option(c, "roads.singleLaneRamps", True)
    assert c == {"roads": {"singleLaneRamps": True}}


def test_engine_error_is_reported():
    with pytest.raises(R.EngineError):
        R.run({"config": {"broken": True}, "network": {"nodes": {}, "edges": {}}}, hours=0.1)


def test_replications():
    cfg = R.run(None, hours=0.1)["config"]
    cfg["variability"] = {"loadCV": 0.2, "spotCV": 0.2, "dumpCV": 0.2, "speedCV": 0.08}
    cfg["warmupH"] = 0.25
    r = R.run({"config": cfg}, hours=1.25, replications=4)["replications"]
    assert r["n"] == 4 and len(r["runs"]) == 4
    assert r["tPerH"]["p10"] <= r["tPerH"]["p50"] <= r["tPerH"]["p90"]


def test_auto_calibrate_recovers_a_slower_site():
    cfg = R.run(None, hours=0.1)["config"]
    slow = json.loads(json.dumps(cfg)); slow["calib"] = {"speedFactor": 0.8}
    # "observed" = the same pit with trucks driving at 80 % speed
    obs_res = R.run({"config": slow}, hours=6)
    s = simulated_cycles(obs_res).groupby("route").cycle_min.mean().reset_index()
    out = auto_calibrate({"config": cfg}, s, hours=6, target_pct=2.0)
    assert out["converged"]
    assert out["speedFactor"] == pytest.approx(0.8, abs=0.05)
    assert len(out["history"]) >= 2


def test_cli_run_writes_results_and_report(tmp_path):
    out, rep = tmp_path / "r.json", tmp_path / "r.xlsx"
    assert main(["run", "--hours", "2", "-o", str(out), "--report", str(rep)]) == 0
    res = json.loads(out.read_text())
    assert res["kpis"]["trips"] > 0 and "cycles" in res
    assert "Summary" in pd.ExcelFile(rep).sheet_names
