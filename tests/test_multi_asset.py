"""Tests for publishing several assets from one scene (no Houdini needed):
Publish Target values, per-node targets with the task fallback, Publish All
checks and thumbnail framing maths.

Run with:  python -m pytest tests
"""

import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from assetlib.sample import make_sample_job  # noqa: E402
from hio import asset_publish as ap  # noqa: E402
from hio import asset_target as at  # noqa: E402
from hio import component_thumbnail as ct  # noqa: E402
from hio import publish_all as pa  # noqa: E402


@pytest.fixture
def job(tmp_path, monkeypatch):
    job = make_sample_job(tmp_path)
    monkeypatch.setenv("PROJECT_PATH", str(job))
    for var in ("TASK_LEVEL", "SHOT_PATH", "ASSET_TYPE", "ASSET_NAME", "ASSET_UNIT"):
        monkeypatch.delenv(var, raising=False)
    return job


class Parm:
    def __init__(self, node, name, value=""):
        self.node, self.name, self.value = node, name, value

    def eval(self):
        return self.value

    evalAsString = eval

    def unexpandedString(self):
        return self.value

    def set(self, value):
        self.value = value


class Node:
    """The bits of a Component Output the publish code touches."""

    def __init__(self, target=None, department=None, location="", path="/stage/out"):
        self._path, self._data = path, {ap.USER_DATA_KEY: "1"}
        self.parms = {"lopoutput": Parm(self, "lopoutput", location),
                      "rootprim": Parm(self, "rootprim", "/x")}
        if target is not None:
            self.parms[at.TARGET_PARM] = Parm(self, at.TARGET_PARM, target)
            self.parms[at.DEPARTMENT_PARM] = Parm(self, at.DEPARTMENT_PARM, department)

    def parm(self, name):
        return self.parms.get(name)

    def evalParm(self, name):
        return self.parms[name].eval()

    def userData(self, key):
        return self._data.get(key)

    def setUserData(self, key, value):
        self._data[key] = value

    def destroyUserData(self, key, must_exist=True):
        self._data.pop(key, None)

    def path(self):
        return self._path

    def type(self):
        class T:
            def name(self_):
                return "componentoutput"
        return T()

    def parent(self):
        return None


# ------------------------------------------------------------ target values
def test_parse_token():
    assert at.parse_token("vehicle/Cruiser") == ("vehicle", "Cruiser")
    assert at.parse_token("") is None
    assert at.parse_token(at.NEW_TOKEN) is None
    assert at.parse_token(at.ROOT_TOKEN) is None
    assert at.parse_token("vehicle") is None
    assert at.parse_token("a/b/c") is None


def test_asset_choices_list_every_asset_by_category(job):
    choices = at.asset_choices(job)
    tokens = [t for t, _label in choices]
    assert "vehicle/truck" in tokens and "prop/chair" in tokens
    assert tokens == sorted(tokens, key=lambda t: (t.split("/")[0], t.split("/")[1].lower()))
    assert dict(choices)["vehicle/truck"] == "vehicle / truck"


def test_departments_come_from_the_asset_template():
    assert at.departments()[:2] == ["model", "lookdev"]


def test_target_paths(job):
    ctx = at.target(str(job), "vehicle", "truck", "lookdev")
    assert ctx["unit"] == "veh_truck"
    assert ctx["export_dir"] == job / "publish/assets/vehicle/truck/lookdev/component"
    assert ctx["layer_dir"] == job / "publish/usd/asset/veh_truck/lookdev.usda"
    assert at.location(ctx, "v003") == \
        "$PROJECT_PATH/publish/assets/vehicle/truck/lookdev/component/v003/truck.usd"


def test_create_asset_like_the_launcher(job):
    at.create_asset(job, "prop", "crate_a")
    settings = json.loads((job / ".settings.json").read_text())
    assert settings["assets"]["prop"]["crate_a"]["user_role"] == "asset"
    assert "prop/crate_a" in dict(at.asset_choices(job))
    with pytest.raises(FileExistsError):
        at.create_asset(job, "prop", "crate_a")


# ------------------------------------------------------- per-node targets
def test_node_target_uses_the_nodes_fields(job, monkeypatch):
    monkeypatch.setenv("TASK_LEVEL", "asset")            # an asset task for truck...
    monkeypatch.setenv("SHOT_PATH", str(job / "assets/vehicle/truck/model"))
    monkeypatch.setenv("ASSET_TYPE", "vehicle")
    monkeypatch.setenv("ASSET_NAME", "truck")
    node = Node("prop/chair", "lookdev")                  # ...publishing the chair
    ctx = ap.node_target(node)
    assert (ctx["unit"], ctx["task"]) == ("prop_chair", "lookdev")
    # no target picked: publishes nothing, not the task's asset
    assert ap.node_target(Node("", "lookdev")) is None


def test_older_nodes_fall_back_to_the_task(job, monkeypatch):
    monkeypatch.setenv("TASK_LEVEL", "asset")
    monkeypatch.setenv("SHOT_PATH", str(job / "assets/vehicle/truck/model"))
    monkeypatch.setenv("ASSET_TYPE", "vehicle")
    monkeypatch.setenv("ASSET_NAME", "truck")
    ctx = ap.node_target(Node())                          # no Publish Target fields
    assert (ctx["unit"], ctx["task"]) == ("veh_truck", "model")


def test_managed_locations():
    assert ap._managed(Node(location="$PROJECT_PATH/publish/assets/prop/chair/model/component/latest/chair.usd"))
    assert ap._managed(Node(location="$ASSET_EXPORT_DIR/latest/chair.usd"))
    assert not ap._managed(Node(location="$HIP/usd/chair.usd"))


def test_pre_export_versions_and_remembers_the_target(job):
    node = Node("prop/chair", "lookdev", location="$PROJECT_PATH/publish/assets/x")
    ap.pre_export(node)
    # chair lookdev has v001 (placeholder) + published versions in the sample job
    layer_next = ap.next_layer_version(job / "publish/usd/asset/prop_chair/lookdev.usda")
    assert node.evalParm("lopoutput").endswith(f"/component/v{layer_next:03d}/chair.usd")
    assert node.evalParm("lopoutput").startswith("$PROJECT_PATH/publish/assets/prop/chair/lookdev/")
    assert node.evalParm("rootprim") == "/chair"
    node.parms[at.TARGET_PARM].set("vehicle/truck")       # changed during the export
    ctx = ap._export_target(node)
    assert (ctx["unit"], ctx["task"]) == ("prop_chair", "lookdev")
    assert isinstance(ctx["export_dir"], Path)


def test_pre_export_skips_nodes_without_a_target(job):
    node = Node("", "lookdev", location="$PROJECT_PATH/publish/assets/x")
    ap.pre_export(node)
    assert ap._export_target(node) is None
    assert node.evalParm("lopoutput") == "$PROJECT_PATH/publish/assets/x"


# ------------------------------------------------------- from root prim
def _root_node(rootprim, category="prop", department="lookdev"):
    node = Node(at.ROOT_TOKEN, department,
                location="$PROJECT_PATH/publish/assets/prop/root_prim/lookdev/x.usd")
    node.parms["rootprim"].set(rootprim)
    node.parms[at.CATEGORY_PARM] = Parm(node, at.CATEGORY_PARM, category)
    return node


@pytest.fixture
def fake_sync(monkeypatch):
    import types
    import hio
    synced = []
    fake = types.ModuleType("hio.shotbuilder_sync")
    fake.sync = lambda job_path, set_context=True: synced.append(set_context)
    monkeypatch.setitem(sys.modules, "hio.shotbuilder_sync", fake)
    monkeypatch.setattr(hio, "shotbuilder_sync", fake, raising=False)
    return synced


def test_root_name_and_problems():
    assert at.root_name("/chair") == "chair"
    assert at.root_name("/set/lamp_01/") == "lamp_01"
    assert at.root_problem("/chair", "prop") is None
    assert "category" in at.root_problem("/chair", "")
    assert "Root Prim" in at.root_problem("/big chair", "prop")


def test_node_target_from_root_prim(job):
    ctx = ap.node_target(_root_node("/chair", "Prop"))
    assert (ctx["type"], ctx["name"], ctx["unit"], ctx["task"]) == \
        ("prop", "chair", "prop_chair", "lookdev")
    assert ap.node_target(_root_node("/big chair")) is None


def test_ensure_asset_creates_only_missing_assets(job, fake_sync):
    assert at.ensure_asset(job, "prop", "chair") is False      # in the sample job
    assert fake_sync == []
    assert at.ensure_asset(job, "prop", "stool") is True
    assert "prop/stool" in dict(at.asset_choices(job)) and fake_sync == [False]
    assert at.ensure_asset(job, "prop", "stool") is False


def test_pre_export_from_root_prim_creates_the_asset_and_keeps_the_root_prim(job, fake_sync):
    node = _root_node("/stool")
    node.parms["rootprim"].set("/`@name`")                     # an artist's expression...
    node.parms["rootprim"].eval = lambda: "/stool"            # ...evaluated by PDG
    ap.pre_export(node)
    assert "prop/stool" in dict(at.asset_choices(job))
    assert node.evalParm("lopoutput").startswith(
        "$PROJECT_PATH/publish/assets/prop/stool/lookdev/component/v")
    assert node.parms["rootprim"].value == "/`@name`"          # not overwritten
    assert ap._export_target(node)["unit"] == "prop_stool"


def test_pre_export_from_root_prim_fails_on_a_bad_name(job, fake_sync):
    with pytest.raises(RuntimeError, match="Root Prim"):
        ap.pre_export(_root_node("/big chair"))
    assert fake_sync == []


# ------------------------------------------------------------ publish all
def _row(unit, task, version="v002"):
    name = unit.split("_", 1)[1]
    return {"ctx": {"type": "prop", "name": name, "unit": unit, "task": task},
            "version": version, "node": None}


def test_duplicates_are_refused():
    rows = [_row("prop_chair", "lookdev"), _row("prop_chair", "model"),
            _row("prop_chair", "lookdev"), _row("prop_lamp", "lookdev")]
    assert pa.duplicates(rows) == ["prop_chair lookdev"]
    assert pa.duplicates(rows[:2]) == []


def test_report():
    text = pa.report([(_row("prop_chair", "lookdev", "v004"), "hpr:x", ""),
                      (_row("prop_lamp", "model"), None, "export failed")])
    assert text.splitlines() == ["OK    prop/chair lookdev  v004",
                                 "FAIL  prop/lamp model: export failed"]


# -------------------------------------------------------------- framing
def test_fit_distance():
    # 90 degree lens on a square image: the sphere touches the frame at r / sin(45)
    assert ct.fit_distance(1.0, 90.0, (512, 512), margin=1.0) == pytest.approx(math.sqrt(2))
    # twice the size, twice the distance
    assert ct.fit_distance(2.0, 40.0) == pytest.approx(2 * ct.fit_distance(1.0, 40.0))
    # a wide image: the narrower vertical field of view decides
    assert ct.fit_distance(1.0, 60.0, (1024, 512)) > ct.fit_distance(1.0, 60.0, (512, 512))


def test_frame_camera_moves_along_its_view_axis(tmp_path):
    pytest.importorskip("pxr")  # usd-core; Houdini has it built in
    from pxr import Gf, Usd, UsdGeom
    path = str(tmp_path / "scene.usda")
    stage = Usd.Stage.CreateNew(path)
    UsdGeom.Xform.Define(stage, "/crate")
    cube = UsdGeom.Cube.Define(stage, "/crate/geo")
    cube.GetSizeAttr().Set(10.0)
    UsdGeom.Xformable(cube).AddTranslateOp().Set(Gf.Vec3d(50, 0, 0))
    rig = UsdGeom.Xform.Define(stage, "/cameras")
    UsdGeom.Xformable(rig).AddTranslateOp().Set(Gf.Vec3d(0, 5, 0))
    cam = UsdGeom.Camera.Define(stage, "/cameras/cam")
    UsdGeom.Xformable(cam).AddTranslateOp().Set(Gf.Vec3d(0, 0, 3))
    UsdGeom.Xformable(cam).AddRotateYOp().Set(30.0)
    stage.GetRootLayer().Save()

    assert ct.frame_camera(path, "/cameras/cam", "/crate", 1001, (512, 512))

    framed = Usd.Stage.Open(path)
    cam = UsdGeom.Camera(framed.GetPrimAtPath("/cameras/cam"))
    t = Usd.TimeCode(1001)
    world = UsdGeom.Xformable(cam.GetPrim()).ComputeLocalToWorldTransform(t)
    to_asset = Gf.Vec3d(50, 0, 0) - world.ExtractTranslation()
    forward = world.TransformDir(Gf.Vec3d(0, 0, -1)).GetNormalized()
    fov = cam.GetCamera(t).GetFieldOfView(Gf.Camera.FOVHorizontal)
    assert Gf.Dot(to_asset.GetNormalized(), forward) == pytest.approx(1.0)   # aimed at it
    assert to_asset.GetLength() == pytest.approx(ct.fit_distance(math.sqrt(3) * 5, fov))
    rotation = Gf.Rotation(world.ExtractRotationQuat()).Decompose(
        Gf.Vec3d.XAxis(), Gf.Vec3d.YAxis(), Gf.Vec3d.ZAxis())
    assert rotation[1] == pytest.approx(30.0)                                 # angle kept
