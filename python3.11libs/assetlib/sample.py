"""
sample.py

Builds a small fake job with published assets, for tests and for trying the
library without a real show:

    python -m assetlib sample /tmp/projects        # -> /tmp/projects/demo

The files follow the launcher's layout (see utils/store.py) but hold no real
geometry: department versions are tiny .usda files with a publish record and
a flat-colour snapshot.
"""

from __future__ import annotations

import json
import struct
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from utils import store
from utils.usdproject import ASSET_UNIT_TYPE, asset_unit_name

# category -> name -> (tags, {department: number of real publishes})
SAMPLE_ASSETS = {
    "character": {
        "hero": (["hero", "human"], {"model": 2, "lookdev": 1, "rig": 1}),
        "crowd_a": (["crowd", "human"], {"model": 1}),
    },
    "prop": {
        "chair": (["wood", "furniture"], {"model": 1, "lookdev": 1}),
        "lamp": (["metal", "furniture", "light"], {}),          # created, never published
    },
    "vehicle": {
        "truck": (["ground", "hero"], {"model": 3, "lookdev": 2}),
        "drone": (["air"], {"model": 1}),
    },
}
COLOURS = {"character": (200, 120, 90), "prop": (110, 160, 90), "vehicle": (90, 120, 200)}


def png_bytes(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """A flat-colour PNG, written without any imaging library."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    row = b"\x00" + bytes(rgb) * width
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height))
            + chunk(b"IEND", b""))


def _usda(text: str) -> str:
    return f'#usda 1.0\n(\n    doc = "{text}"\n)\n'


def make_sample_job(root, name: str = "demo") -> Path:
    """Create <root>/<name> with SAMPLE_ASSETS. Returns the job path."""
    job = Path(root) / name
    usd = job / store.USD_FOLDER / ASSET_UNIT_TYPE
    settings: dict = {"name": name, "fps": 24, "assets": {}, "library": {"tags": []}}
    when = datetime(2026, 12, 1, 10, 0, 0)

    for category, entries in SAMPLE_ASSETS.items():
        type_node = settings["assets"].setdefault(category, {"user_role": "asset_type"})
        for asset_name, (tags, departments) in entries.items():
            type_node[asset_name] = {"user_role": "asset", "leaf": True,
                                     "frange": [1001, 1001], "tags": tags}
            unit = asset_unit_name(category, asset_name)
            unit_dir = usd / unit
            (unit_dir / "asset.usda").mkdir(parents=True, exist_ok=True)
            (unit_dir / "asset.usda" / "asset_v001.usda").write_text(_usda("unit layer"))
            for dept in ("model", "lookdev", "rig"):
                layer_dir = unit_dir / f"{dept}.usda"
                layer_dir.mkdir(exist_ok=True)
                (layer_dir / f"{dept}_v001.usda").write_text(_usda(store.EMPTY_MARKER))
                for v in range(2, departments.get(dept, 0) + 2):
                    when += timedelta(hours=1)
                    version_file = layer_dir / f"{dept}_v{v:03d}.usda"
                    version_file.write_text(_usda(f"{asset_name} {dept} v{v}"))
                    store.write_record(version_file, user="artist", time=when.isoformat(),
                                       comment=f"{dept} pass {v - 1}", task=dept,
                                       source="componentoutput")
                    store.thumbnail_path(version_file).write_bytes(
                        png_bytes(64, 64, COLOURS[category]))
    (job / ".settings.json").write_text(json.dumps(settings, indent=4))
    return job
