"""The demo sites build from scratch and run (synthetic data)."""
import json

from geooperate import runner as R
from geooperate.cli import main


def test_demo_command_builds_both_sites(tmp_path):
    assert main(["demo", "--inputs", str(tmp_path)]) == 0
    op = json.loads((tmp_path / "open_pit" / "demo_open_pit.json").read_text())
    ug = json.loads((tmp_path / "underground" / "demo_underground.json").read_text())
    assert ug["underground"] is True and {"LHD1", "LHD2", "ROM"} <= set(ug["network"]["nodes"])
    assert op["config"]["sequence"] and op["config"]["dataStatus"]["items"]
    assert all(i["status"] == "assumed" for i in ug["config"]["dataStatus"]["items"] if i["by"] == "Sources sheet")
    for f in ("ground.asc", "as_built_survey.dxf", "underground_template.xlsx"):
        assert (tmp_path / "underground" / f).exists()
    if R.available_backends():
        for s in (op, ug):
            assert R.run(s, hours=3)["kpis"]["tons"] > 0


def test_packaged_demos_copy_and_run(tmp_path):
    for kind, f in (("open-pit", "demo_open_pit.json"), ("underground", "demo_underground.json")):
        assert main(["demo", kind, "--copy", str(tmp_path)]) == 0
        s = json.loads((tmp_path / f).read_text())
        assert s["config"]["sequence"] and s["network"]["nodes"]
        if R.available_backends():
            assert R.run(s, hours=2)["kpis"]["tons"] > 0
