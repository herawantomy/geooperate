import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

# sister packages: use the installed ones, else their source folders next to this repository (development layout)
_ROOT = Path(__file__).resolve().parents[2]
for repo in ("minegeo", "geomineplan", "geoscience-toolkit-v2", "geotoolkit"):
    src = _ROOT / repo / "src"
    if src.is_dir() and str(src) not in sys.path:
        sys.path.append(str(src))


@pytest.fixture
def gmp_project(tmp_path):
    """A small GeoMinePlan project from GeoMinePlan's own synthetic demo: topography, blocks, pit design, one dump."""
    pytest.importorskip("geomineplan")
    from geomineplan.project import design_to_dict
    from geomineplan.synthetic import demo_blocks, demo_design, demo_topography

    topo = demo_topography()
    gx, gy = np.meshgrid(topo.x0 + topo.cell * np.arange(topo.z.shape[1]), topo.y0 + topo.cell * np.arange(topo.z.shape[0]))
    pd.DataFrame({"x": gx.ravel(), "y": gy.ravel(), "z": topo.z.ravel()}).to_csv(tmp_path / "topography.csv", index=False)
    demo_blocks().to_csv(tmp_path / "blocks.csv", index=False)
    proj = {"name": "Demo pit", "inputs": {"topography": "topography.csv", "blocks": "blocks.csv"},
            "design": design_to_dict(demo_design()),
            "landforms": [{"name": "North dump", "kind": "dump", "footprint": [[150, 950], [450, 950], [450, 1150], [150, 1150]],
                           "lift_height": 10, "slope": 37, "berm": 8, "top_rl": None}],
            "geooperate": {"trucks_per_route": {"ore": 1, "waste": 2}}}
    p = tmp_path / "project.yaml"
    p.write_text(yaml.safe_dump(proj, sort_keys=False), encoding="utf-8")
    return p
