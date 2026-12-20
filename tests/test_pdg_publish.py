"""Tests for Split by Name PDG publishing (no Houdini needed): piece to
asset names, the plan's checks, the Blast group and silent asset creation.

Run with:  python -m pytest tests
"""

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from assetlib.sample import make_sample_job  # noqa: E402
from hio import asset_target as at  # noqa: E402
from hio import pdg_publish as pp  # noqa: E402


@pytest.fixture
def job(tmp_path, monkeypatch):
    job = make_sample_job(tmp_path)
    monkeypatch.setenv("PROJECT_PATH", str(job))
    return job


@pytest.mark.parametrize("piece, name", [
    ("chair", "chair"),
    ("/props/chair-01", "chair_01"),
    ("table.2/", "table_2"),
    ("piece_0", "piece_0"),
])
def test_asset_name(piece, name):
    assert pp.asset_name(piece) == name


def test_group_expression_keeps_everything_without_the_option():
    expr = pp.group_expression("name")
    body = "def f():\n" + "".join(f"    {line}\n" for line in expr.splitlines())

    def evaluate(options):
        hou = types.SimpleNamespace(hasContextOption=lambda k: k in options,
                                    contextOption=lambda k: options[k])
        scope = {}
        exec(body.replace("import hou", "pass"), {"hou": hou}, scope)
        return scope["f"]()

    assert evaluate({}) == "*"
    assert evaluate({"PL_PIECE": "/props/chair"}) == "@name=/props/chair"


def test_plan_uses_piece_or_default_category():
    entries = pp.plan({"chair": "", "lamp": "Light", "/a/table": ""}, "prop")
    assert entries == [
        {"piece": "/a/table", "category": "prop", "name": "table"},
        {"piece": "chair", "category": "prop", "name": "chair"},
        {"piece": "lamp", "category": "light", "name": "lamp"},
    ]


@pytest.mark.parametrize("pieces, default, problem", [
    ({"big chair": ""}, "prop", "spaces"),
    ({"chair": ""}, "", "category"),
    ({"/a/chair": "", "/b/chair": ""}, "prop", "both make prop/chair"),
    ({"---": ""}, "prop", "asset name"),
])
def test_plan_refuses(pieces, default, problem):
    with pytest.raises(ValueError, match=problem):
        pp.plan(pieces, default)


def test_missing_assets():
    entries = pp.plan({"chair": "", "lamp": ""}, "prop")
    assert pp.missing_assets(entries, {("prop", "chair")}) == [("prop", "lamp")]


def test_ensure_assets_creates_without_dialog(job, monkeypatch):
    synced = []
    fake = types.ModuleType("hio.shotbuilder_sync")
    fake.sync = lambda job_path, set_context=True: synced.append((job_path, set_context))
    monkeypatch.setitem(sys.modules, "hio.shotbuilder_sync", fake)
    import hio
    monkeypatch.setattr(hio, "shotbuilder_sync", fake, raising=False)

    made = pp.ensure_assets(job, [("prop", "crate_b"), ("prop", "crate_b")])
    assert made == [("prop", "crate_b")]
    assert ("prop/crate_b", "prop / crate_b") in at.asset_choices(job)
    assert synced == [(job, False)]

    synced.clear()
    assert pp.ensure_assets(job, [("prop", "crate_b")]) == []
    assert synced == []


class WorkItem:
    def __init__(self, **attrs):
        self.attrs = attrs

    def stringAttribValue(self, key):
        return self.attrs.get(key)


def test_attr_reads_work_item_strings():
    item = WorkItem(asset="chair")
    assert pp._attr(item, "asset") == "chair"
    with pytest.raises(KeyError):
        pp._attr(item, "piece")
