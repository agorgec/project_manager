"""Tests for publishing several assets from one scene (no Houdini needed):
Publish Target values, per-node targets with the task fallback, Publish All
checks.

Run with:  python -m pytest tests
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from assetlib.sample import make_sample_job  # noqa: E402
from hio import asset_publish as ap  # noqa: E402
from hio import asset_target as at  # noqa: E402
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


def test_create_asset_is_publish_only(job):
    at.create_asset(job, "prop", "crate_a")
    settings = json.loads((job / ".settings.json").read_text())
    node = settings["assets"]["prop"]["crate_a"]
    assert node["user_role"] == "asset" and node["publish_only"] is True
    assert node["resolved_paths"] == [] and not (job / "assets/prop/crate_a").exists()
    assert "prop/crate_a" in dict(at.asset_choices(job))         # the Library knows it
    with pytest.raises(FileExistsError):
        at.create_asset(job, "prop", "crate_a")


def test_publish_only_assets_are_hidden_from_the_launcher_tree(job):
    from utils.projcontrol import is_publish_only
    at.create_asset(job, "rock", "boulder")
    settings = json.loads((job / ".settings.json").read_text())
    assert is_publish_only(settings["assets"]["rock"]["boulder"])
    assert is_publish_only(settings["assets"]["rock"])           # only publish-only assets
    assert not is_publish_only(settings["assets"]["prop"])        # has launcher assets
    assert not is_publish_only(settings["assets"]["prop"]["chair"])
    assert not is_publish_only({"user_role": "asset_type"})       # an empty type stays


def test_launcher_new_asset_promotes_a_publish_only_asset(job):
    from utils.domain import Asset, Job
    from utils.projcontrol import ProjectController
    at.create_asset(job, "prop", "crate_c")
    settings = json.loads((job / ".settings.json").read_text())
    pc = ProjectController(job.parent, Job(job.name, int(settings.get("fps", 24)),
                                           bool(settings.get("episodic", False))))
    pc.create_asset(Asset("prop", "crate_c", (1001, 1100)))
    node = json.loads((job / ".settings.json").read_text())["assets"]["prop"]["crate_c"]
    assert "publish_only" not in node and node["resolved_paths"]
    assert (job / "assets/prop/crate_c").is_dir()
    with pytest.raises(FileExistsError):
        pc.create_asset(Asset("prop", "crate_c", (1001, 1100)))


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
    node = Node("prop/chair", department,         # Publish Asset is ignored...
                location="$PROJECT_PATH/publish/assets/prop/root_prim/lookdev/x.usd")
    node.parms["rootprim"].set(rootprim)
    node.parms[at.CATEGORY_PARM] = Parm(node, at.CATEGORY_PARM, category)
    node.parms[at.MULTI_PARM] = Parm(node, at.MULTI_PARM, 1)   # ...with Custom Multi Asset on
    return node


def test_multi_asset_toggle_and_the_earlier_menu_entry():
    assert at.is_root_mode(_root_node("/chair"))
    off = _root_node("/chair")
    off.parms[at.MULTI_PARM].set(0)
    assert not at.is_root_mode(off)
    assert at.is_root_mode(Node(at.ROOT_TOKEN, "lookdev"))  # From Root Prim, before the toggle
    assert at.target_menu() == [] or at.ROOT_TOKEN not in at.target_menu()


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


# ------------------------------------------------------ library fields
def _with_fields(node, tags, description, status):
    from hio import asset_library as al
    for name, value in ((al.TAGS_PARM, tags), (al.DESCRIPTION_PARM, description),
                        (al.STATUS_PARM, status)):
        node.parms[name] = Parm(node, name, value)
    al._remember(node)
    return node


def test_multi_asset_publish_keeps_each_assets_library_values(job):
    from assetlib import library
    from hio import asset_library as al
    library.set_asset_info(job, "prop", "chair", tags=["hero"], description="Oak chair",
                           status="approved")
    node = _with_fields(_root_node("/chair"), "truck_only", "The truck", "wip")
    node.parms[al.TAGS_PARM].set("batch")               # even when edited on the node
    ctx = ap.node_target(node)
    assert al.record_extra(node, ctx) == {"tags": ["hero"], "status": "approved"}
    asset = al.on_published(node, ctx)
    assert (asset.tags, asset.description, asset.status) == (["hero"], "Oak chair", "approved")

    at.create_asset(job, "prop", "stool")               # a new asset gets the edited field only
    node.parms["rootprim"].set("/stool")
    asset = al.on_published(node, ap.node_target(node))
    assert (asset.tags, asset.description, asset.status) == (["batch"], "", "wip")


def test_publish_from_an_older_hip_keeps_library_edits(job):
    from assetlib import library
    from hio import asset_library as al
    node = _with_fields(Node("prop/chair", "lookdev"), "wood", "Chair", "wip")
    library.set_asset_info(job, "prop", "chair", tags=["hero"], description="Oak chair",
                           status="approved")
    node.parms[al.DESCRIPTION_PARM].set("Oak chair, v2")
    asset = al.on_published(node, ap.node_target(node))
    assert (asset.tags, asset.description, asset.status) == (["hero"], "Oak chair, v2", "approved")
    assert node.evalParm(al.TAGS_PARM) == "hero"         # the node shows the result
    assert node.evalParm(al.STATUS_PARM) == "approved"


def test_root_prim_names_usd_refuses(job):
    assert "digit" in at.root_problem("/3d_printer", "prop")
    assert at.root_problem("/leaf", "prop")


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


# --------------------------------------------- assets made while Houdini runs
def test_export_creates_a_missing_unit_first(job, monkeypatch):
    import types
    import hio
    calls = []
    fake = types.ModuleType("hio.shotbuilder_sync")
    fake.sync = lambda job_path, set_context=True, only=None: calls.append((set_context, only))
    monkeypatch.setitem(sys.modules, "hio.shotbuilder_sync", fake)
    monkeypatch.setattr(hio, "shotbuilder_sync", fake, raising=False)

    location = "$PROJECT_PATH/publish/assets/x"
    ap.pre_export(Node("prop/chair", "lookdev", location))
    assert calls == []                                  # has its layers: nothing to do
    at.create_asset(job, "prop", "bench", publish_only=False)      # from the launcher
    ap.pre_export(Node("prop/bench", "lookdev", location))
    assert calls == [(False, "asset/prop_bench")]


def test_publish_without_library_fields_still_updates_the_catalog(job):
    from assetlib import library
    from assetlib.catalog import Catalog
    from hio import asset_library as al
    library.set_asset_info(job, "prop", "chair", tags=["hero"], description="Oak chair",
                           status="approved", sync_catalog=False)
    node = _root_node("/chair")                         # a shot task: no fields
    ctx = ap.node_target(node)
    assert al.record_extra(node, ctx) == {"tags": ["hero"], "status": "approved"}
    asset = al.on_published(node, ctx)
    assert (asset.tags, asset.description, asset.status) == (["hero"], "Oak chair", "approved")
    items = Catalog(library.catalog_path(job, "prop")).items()
    assert [i.label for i in items] == ["chair"]
