"""Tests for the Component Output thumbnail helpers (no Houdini needed).

Run with:  python -m pytest tests
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from hio import component_thumbnail as ct  # noqa: E402

CAMS = ["/__HoudiniThumbnailCamera__", "/cameras/lookdev_cam", "/cameras/other"]


def test_pick_camera_named():
    assert ct.pick_camera("/cameras/other", CAMS) == "/cameras/other"
    assert ct.pick_camera(" /cameras/other ", CAMS) == "/cameras/other"


def test_pick_camera_named_but_missing():
    assert ct.pick_camera("/cameras/nope", CAMS) is None


def test_pick_camera_first_scene_camera():
    assert ct.pick_camera("", CAMS) == "/cameras/lookdev_cam"
    assert ct.pick_camera("", ["/__HoudiniThumbnailCamera__"]) is None
    assert ct.pick_camera("", []) is None


def test_husk_command():
    cmd = ct.husk_command("husk", "/tmp/s.usdc", "/pub/v003/thumbnail.png", "/cameras/cam",
                          res=(512.0, 512.0), renderer="", frame=1001.0)
    assert cmd[0] == "husk" and cmd[-1] == "/tmp/s.usdc"
    assert cmd[cmd.index("--res") + 1:cmd.index("--res") + 3] == ["512", "512"]
    assert cmd[cmd.index("--renderer") + 1] == ct.RENDERER
    assert cmd[cmd.index("--camera") + 1] == "/cameras/cam"
    assert cmd[cmd.index("--output") + 1] == "/pub/v003/thumbnail.png"
    assert cmd[cmd.index("--frame") + 1] == "1001"
    assert "--frame" not in ct.husk_command("husk", "s", "o", "c")


def test_husk_command_with_settings():
    cmd = ct.husk_command("husk", "s.usda", "o.png", "/cam", settings="/Render/x")
    assert cmd[cmd.index("--settings") + 1] == "/Render/x" and cmd[-1] == "s.usda"
    assert "--settings" not in ct.husk_command("husk", "s", "o", "c")


def test_is_arnold():
    assert ct.is_arnold("HdArnoldRendererPlugin")
    assert not ct.is_arnold("BRAY_HdKarma") and not ct.is_arnold("")


def test_arnold_layer_turns_off_the_licence_abort(tmp_path):
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom, UsdRender
    scene = tmp_path / "scene.usdc"
    base = Usd.Stage.CreateNew(str(scene))
    UsdGeom.Camera.Define(base, "/cams/cam")
    base.GetRootLayer().Save()
    layer = tmp_path / "arnold.usda"
    path = ct.arnold_layer(scene, layer, tmp_path / "thumb.png", "/cams/cam", (512, 256))
    stage = Usd.Stage.Open(str(layer))
    assert stage.GetPrimAtPath("/cams/cam")                       # the scene is under it
    settings = UsdRender.Settings(stage.GetPrimAtPath(path))
    assert settings.GetPrim().GetAttribute("arnold:global:abort_on_license_fail").Get() is False
    assert [str(t) for t in settings.GetCameraRel().GetTargets()] == ["/cams/cam"]
    assert tuple(settings.GetResolutionAttr().Get()) == (512, 256)
    product = UsdRender.Product(stage.GetPrimAtPath(settings.GetProductsRel().GetTargets()[0]))
    assert product.GetProductNameAttr().Get() == str(tmp_path / "thumb.png")
    var = stage.GetPrimAtPath(product.GetOrderedVarsRel().GetTargets()[0])
    assert var.GetAttribute("sourceName").Get() == "color"
    assert var.GetAttribute("driver:parameters:aov:name").Get() == "C"
