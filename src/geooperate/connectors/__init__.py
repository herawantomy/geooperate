"""Connectors to the sister packages. Each one imports its package only when it is used:

* :mod:`.geomineplan` - a GeoMinePlan project (topography, pit designs, dumps, block model) -> GeoOperate site.
* :mod:`.minegeo` - survey pickups and dig polygons in; simulated shifts out as MineGeo production movements.
* :mod:`.geotoolkit` - read any surface GeoToolkit reads, run its surface QC, report site checks as GeoToolkit issues.

Install the one you need, e.g. ``pip install "geooperate[geomineplan]"`` (or the package from its own folder).
"""


def need(package: str, extra: str):
    """Import ``package`` or raise an ImportError that says how to install it."""
    import importlib

    try:
        return importlib.import_module(package)
    except ImportError as exc:  # pragma: no cover - message only
        raise ImportError(f"this connector needs the '{package}' package: pip install \"geooperate[{extra}]\"") from exc
