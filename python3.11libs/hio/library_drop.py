"""
library_drop.py  (runs inside Houdini)

Library assets dropped into Houdini: dragging an asset from the Asset Library
panel or the launcher's LIBRARY view onto a viewport or network editor makes
an Asset Reference LOP for it, like the panel's "Reference into stage".

A drag carries the asset's unit layer folder as a file URL
(.../publish/usd/asset/<unit>/asset.usda, see assetlib/browser.AssetModel);
Houdini passes dropped files to scripts/externaldragdrop.py, which calls
`drop` here. Other files go on to Houdini's own handler.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

# .../publish/usd/<unit type>/<unit>/<layer>.usda[/<layer>_vNNN.usda]
UNIT_LAYER_RE = re.compile(
    r"/publish/usd/(?P<type>[^/]+)/(?P<unit>[^/]+)/(?P<layer>[^/]+\.usd[ac]?)(?:/[^/]+)?/?$")


def hpr_of(path: str) -> tuple[str, Path] | None:
    """(hpr: path, layer folder) of a dropped Shot Builder layer, else None."""
    match = UNIT_LAYER_RE.search(Path(path).as_posix())
    if not match:
        return None
    folder = Path(path)
    if folder.name != match.group("layer"):
        folder = folder.parent
    return f"hpr:{match.group('type')}/{match.group('unit')}/{match.group('layer')}", folder


def prim_name(folder: Path, unit: str) -> str:
    """The layer's defaultPrim (the asset's root prim), else the unit name."""
    try:
        from pxr import Sdf
        versions = sorted(p for p in folder.glob("*_v*.usd*") if p.is_file())
        layer = Sdf.Layer.FindOrOpen(str(versions[-1])) if versions else None
        if layer is not None and layer.defaultPrim:
            return layer.defaultPrim
    except Exception:
        logging.debug("No defaultPrim in %s", folder, exc_info=True)
    return unit


def drop(files) -> bool:
    """Reference dropped library assets. True if every file was one (handled)."""
    found = [(p, hpr_of(p)) for p in files]
    assets = [(prim_name(f[1], f[0].split("/")[1]), f[0]) for _p, f in found if f]
    if not assets or len(assets) != len(found):
        return False                    # not (only) ours: Houdini's handler
    from hio import library_panel
    library_panel.reference_paths(assets)
    return True
