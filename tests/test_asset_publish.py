"""Tests for asset export version numbering (no Houdini needed).

Run with:  python -m pytest tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from hio import asset_publish as ap  # noqa: E402


def _layer(tmp_path, versions):
    layer_dir = tmp_path / "publish/usd/asset/veh_Cruiser/lookdev.usda"
    layer_dir.mkdir(parents=True)
    for v in versions:
        (layer_dir / f"lookdev_v{v:03d}.usda").write_text("#usda 1.0\n")
    (layer_dir / ".records").mkdir()
    return layer_dir


def test_next_layer_version(tmp_path):
    assert ap.next_layer_version(_layer(tmp_path, [1, 2, 3, 4])) == 5
    assert ap.next_layer_version(tmp_path / "missing.usda") == 1
    assert ap.next_layer_version(None) == 1


def test_export_folder_follows_the_department_version(tmp_path):
    # v001 of the layer is the launcher's placeholder: the first export
    # publishes lookdev v002, so it goes to component/v002
    layer_dir = _layer(tmp_path, [1])
    comp = tmp_path / "component"
    comp.mkdir()
    assert ap.next_version_dir(comp, ap.next_layer_version(layer_dir)).name == "v002"
    # older exports numbered from v001 (v001..v003 for lookdev v002..v004)
    for v in (1, 2, 3):
        (comp / f"v{v:03d}").mkdir()
    (layer_dir / "lookdev_v004.usda").write_text("#usda 1.0\n")
    assert ap.next_version_dir(comp, ap.next_layer_version(layer_dir)).name == "v005"
    # a component folder ahead of the layer is never reused
    (comp / "v007").mkdir()
    assert ap.next_version_dir(comp, ap.next_layer_version(layer_dir)).name == "v008"


def test_asset_context_has_the_layer_dir(tmp_path):
    env = {"TASK_LEVEL": "asset", "PROJECT_PATH": str(tmp_path), "SHOT_PATH": "/x/lookdev",
           "ASSET_TYPE": "vehicle", "ASSET_NAME": "Cruiser", "ASSET_UNIT": "veh_Cruiser"}
    ctx = ap.asset_context(env)
    assert ctx["layer_dir"] == tmp_path / "publish/usd/asset/veh_Cruiser/lookdev.usda"
