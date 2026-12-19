"""Tests for library drops into Houdini (no Houdini needed).

Run with:  python -m pytest tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from hio import library_drop as ld  # noqa: E402

ROOT = "/mnt/Projects/USD/publish/usd/asset/veh_Cruiser"


def test_hpr_of_unit_layer_folder():
    assert ld.hpr_of(f"{ROOT}/asset.usda") == ("hpr:asset/veh_Cruiser/asset.usda",
                                               Path(f"{ROOT}/asset.usda"))
    assert ld.hpr_of(f"{ROOT}/asset.usda/")[0] == "hpr:asset/veh_Cruiser/asset.usda"


def test_hpr_of_version_file():
    assert ld.hpr_of(f"{ROOT}/lookdev.usda/lookdev_v004.usda") == (
        "hpr:asset/veh_Cruiser/lookdev.usda", Path(f"{ROOT}/lookdev.usda"))


def test_hpr_of_other_files():
    assert ld.hpr_of("/tmp/chair.usd") is None
    assert ld.hpr_of("/mnt/Projects/USD/publish/assets/vehicle/Cruiser/lookdev/component/v003/Cruiser.usd") is None


def test_drop_leaves_other_files_to_houdini():
    assert ld.drop(["/tmp/chair.usd"]) is False
    assert ld.drop([f"{ROOT}/asset.usda", "/tmp/chair.usd"]) is False


def test_prim_name_falls_back_to_unit(tmp_path):
    assert ld.prim_name(tmp_path, "veh_Cruiser") in ("veh_Cruiser",)
