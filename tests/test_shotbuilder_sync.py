"""Shot Builder sync with Houdini and shotbuilder stubbed out (needs pxr)."""

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))
pytest.importorskip("pxr")

from utils.domain import Asset, Job, Sequence, Shot  # noqa: E402
from utils.projcontrol import ProjectController  # noqa: E402


@pytest.fixture
def pc(tmp_path):
    pc = ProjectController(tmp_path, Job("show", 24))
    pc.create_job()
    pc.create_asset(Asset("prop", "printer", (1, 2)))
    pc.create_sequence(Sequence("sq010"))
    pc.create_shot(Shot("sh010", (1, 10)), Sequence("sq010"))
    return pc


@pytest.fixture
def shotbuilder_sync(tmp_path, monkeypatch):
    usd, made = tmp_path / "usd", []

    class Config:
        def isValid(self): return True
        def unitTypes(self): return ["asset", "set", "seq", "shot"]
        def units(self, _pattern): return [p.parent.relative_to(usd).as_posix()
                                           for p in made if p.is_file()]
        def subLayersForType(self, _type): return ["./layout.usda"]
        def placeholdersForType(self, unit_type): return ["seq"] if unit_type == "shot" else []
        def unitContextOption(self): return "shot"

        def unitLayerPath(self, unit_type, name=None):
            if name is None:
                unit_type, name = unit_type.strip("/").split("/")
            path = usd / unit_type / name / f"{unit_type}.usda"
            path.parent.mkdir(parents=True, exist_ok=True)
            made.append(path)
            return str(path)

    Config.projectChangedCallback = staticmethod(lambda _change: None)
    fake = types.ModuleType("shotbuilder")
    fake.ProjectConfig = Config
    fake.ProjectChangedType = types.SimpleNamespace(ContentChanged=0)
    fake.isUnitDeprecated = lambda _unit: False
    monkeypatch.setitem(sys.modules, "shotbuilder", fake)
    monkeypatch.setitem(sys.modules, "hou", types.ModuleType("hou"))
    monkeypatch.delitem(sys.modules, "hio.shotbuilder_sync", raising=False)
    from hio import shotbuilder_sync

    yield shotbuilder_sync
    sys.modules.pop("hio.shotbuilder_sync", None)


def test_one_bad_unit_does_not_stop_the_others(pc, shotbuilder_sync):
    with pc.sm.locked() as settings:          # made before such names were refused
        prop = settings["assets"]["prop"]
        prop["3d_printer"] = prop.pop("printer")
    summary = shotbuilder_sync.sync(pc.job_path, set_context=False)
    assert summary["failed"] == ["asset/prop_3d_printer"]
    assert set(summary["created"]) == {"seq/sq010", "shot/sq010_sh010"}


def test_only_one_unit(pc, shotbuilder_sync, tmp_path):
    pc.create_asset(Asset("prop", "chair", (1, 2)))
    shotbuilder_sync.sync(pc.job_path, set_context=False)
    pc.create_asset(Asset("prop", "bench", (1, 2)))
    pc.omit(["assets", "prop", "chair"])
    pc.create_shot(Shot("sh020", (1, 10)), Sequence("sq010"))
    summary = shotbuilder_sync.sync(pc.job_path, set_context=False, only="asset/prop_bench")
    assert summary["created"] == ["asset/prop_bench"]
    assert summary["layers"] == [str(tmp_path / "usd/asset/prop_bench/layout.usda")]
    assert summary["deprecated"] == [] and not (tmp_path / "usd/shot/sq010_sh020").exists()
