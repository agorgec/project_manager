"""Tests for the camera-locked lookdev rig (hio/lookdev_rig.py); needs pxr (usd-core)."""

import sys
from pathlib import Path

import pytest

pxr = pytest.importorskip("pxr")
from pxr import Gf, Usd, UsdGeom, UsdShade  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))
from hio import lookdev_rig as rig  # noqa: E402


def make_stage(mpu=1.0, near=0.1):
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, mpu)
    cam = UsdGeom.Camera.Define(stage, "/cameras/shotcam")
    cam.CreateFocalLengthAttr(50.0)
    cam.CreateHorizontalApertureAttr(36.0)
    cam.CreateVerticalApertureAttr(20.25)          # 16:9
    cam.CreateClippingRangeAttr(Gf.Vec2f(near, 10000.0))
    cam.AddTranslateOp().Set(Gf.Vec3d(1, 2, 10))
    return stage, cam


def project(cam, point):
    """Camera-space point to NDC (-1..1) on the film."""
    focal = cam.GetFocalLengthAttr().Get()
    x = point[0] / -point[2] * focal / (0.5 * cam.GetHorizontalApertureAttr().Get())
    y = point[1] / -point[2] * focal / (0.5 * cam.GetVerticalApertureAttr().Get())
    return x, y


def test_macbeth_values():
    patches = rig.macbeth_linear()
    assert len(patches) == 24
    assert patches[0][0] == "dark_skin" and patches[-1][0] == "black"
    # neutral 5 is close to 18% grey in linear
    neutral5 = dict(patches)["neutral_5"]
    assert 0.17 < neutral5[0] < 0.21


def test_rig_is_under_camera():
    stage, cam = make_stage()
    root = rig.build(stage, rig.Settings())
    assert root.GetPath() == "/cameras/shotcam/lookdev_rig"
    names = [p.GetName() for p in root.GetChildren()]
    assert names == ["materials", "chart", "grey", "chrome", "glass"]
    chart = stage.GetPrimAtPath(root.GetPath().AppendChild("chart"))
    assert len([p for p in chart.GetChildren() if p.GetName().startswith("patch_")]) == 24


def test_materials_are_materialx():
    stage, _ = make_stage()
    rig.build(stage, rig.Settings(glass_ior=1.33))
    chrome = stage.GetPrimAtPath("/cameras/shotcam/lookdev_rig/chrome")
    material = UsdShade.MaterialBindingAPI(chrome).ComputeBoundMaterial()[0]
    assert material.GetPath().name == "chrome_ball"
    shader = material.ComputeSurfaceSource("mtlx")[0]
    assert shader.GetIdAttr().Get() == "ND_standard_surface_surfaceshader"
    assert shader.GetInput("metalness").Get() == 1.0
    glass = UsdShade.Shader.Get(stage, "/cameras/shotcam/lookdev_rig/materials/glass_ball/standard_surface")
    assert glass.GetInput("transmission").Get() == 1.0
    assert glass.GetInput("specular_IOR").Get() == pytest.approx(1.33)


@pytest.mark.parametrize("anchor", rig.ANCHORS)
def test_items_inside_frame(anchor):
    stage, cam = make_stage()
    settings = rig.Settings(anchor=anchor)
    lay = rig.layout(stage, cam, settings)
    for name, centre in lay["items"].items():
        x, y = project(cam, centre)
        assert -1 < x < 1 and -1 < y < 1, (name, x, y)
        if anchor.startswith("bottom"):
            assert y < 0
        if anchor.endswith("right"):
            assert x > 0
        if anchor.endswith("left"):
            assert x < 0


def test_size_is_fraction_of_frame_height():
    stage, cam = make_stage()
    for focal in (18.0, 50.0, 135.0):
        cam.GetFocalLengthAttr().Set(focal)
        lay = rig.layout(stage, cam, rig.Settings(size=0.1))
        frame_h = cam.GetVerticalApertureAttr().Get() / focal * lay["distance"]
        assert lay["diameter"] / frame_h == pytest.approx(0.1)


def test_pushed_past_near_clip_and_units():
    stage, cam = make_stage(mpu=0.01, near=500.0)   # centimetres, near at 5 m
    lay = rig.layout(stage, cam, rig.Settings(distance_m=1.0))
    assert lay["distance"] - 0.5 * lay["diameter"] >= 500.0
    stage, cam = make_stage(mpu=0.01, near=1.0)
    assert rig.layout(stage, cam, rig.Settings(distance_m=1.0))["distance"] == pytest.approx(100.0)


def test_animated_focal_authors_time_samples():
    stage, cam = make_stage()
    cam.GetFocalLengthAttr().Set(35.0, 1)
    cam.GetFocalLengthAttr().Set(85.0, 24)
    rig.build(stage, rig.Settings())
    grey = UsdGeom.Xformable(stage.GetPrimAtPath("/cameras/shotcam/lookdev_rig/grey"))
    translate = grey.GetOrderedXformOps()[0]
    assert translate.GetAttr().GetTimeSamples() == [1.0, 24.0]


def test_toggles_and_shadows():
    stage, _ = make_stage()
    rig.build(stage, rig.Settings(chart=False, glass=False))
    root = stage.GetPrimAtPath("/cameras/shotcam/lookdev_rig")
    assert [p.GetName() for p in root.GetChildren()] == ["materials", "grey", "chrome"]
    grey = stage.GetPrimAtPath("/cameras/shotcam/lookdev_rig/grey")
    vis = UsdGeom.PrimvarsAPI(grey).GetPrimvar("karma:object:rendervisibility").Get()
    assert vis == "-shadow"


def test_missing_camera():
    stage = Usd.Stage.CreateInMemory()
    with pytest.raises(ValueError, match="No camera"):
        rig.build(stage, rig.Settings())
    stage, _ = make_stage()
    with pytest.raises(ValueError, match="No camera at /nope"):
        rig.build(stage, rig.Settings(camera="/nope"))
