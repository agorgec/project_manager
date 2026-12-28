"""Multi-shot publishing stays in its own sequence (Houdini stubbed out)."""

import fnmatch
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from hio import publish_guard, render_paths  # noqa: E402
from utils.domain import Job, Sequence, Shot  # noqa: E402
from utils.projcontrol import ProjectController  # noqa: E402

SHOTS = {"sq01": ("sh01", "B_wide"), "sq01_B": ("sh01",), "sq02": ("sh01",)}


def matching(pattern, names):
    """Houdini's name patterns: space separated, ^ takes matches out again."""
    found = set()
    for part in pattern.split():
        hits = set(fnmatch.filter(names, part.lstrip("^")))
        found = found - hits if part.startswith("^") else found | hits
    return sorted(found)


@pytest.fixture
def job(tmp_path, monkeypatch):
    pc = ProjectController(tmp_path, Job("show", 24))
    pc.create_job()
    for seq, shots in SHOTS.items():
        pc.create_sequence(Sequence(seq))
        for shot in shots:
            pc.create_shot(Shot(shot, (1, 10)), Sequence(seq))
    monkeypatch.setenv("PROJECT_PATH", str(pc.job_path))
    monkeypatch.setenv("TASK_LEVEL", "sequence")
    monkeypatch.setenv("SHOT_PATH", str(pc.job_path / "sequences/sq01/lighting"))
    return pc


@pytest.mark.parametrize("seq, shots", [
    ("sq01", ["shot/sq01_B_wide", "shot/sq01_sh01"]),
    ("sq01_B", ["shot/sq01_B_sh01"]),
    ("sq02", ["shot/sq02_sh01"]),
])
def test_pattern_matches_only_the_sequences_shots(job, monkeypatch, seq, shots):
    monkeypatch.setenv("SEQ", seq)
    every = [f"shot/{s}_{name}" for s, names in SHOTS.items() for name in names]
    if seq == "sq01_B":                       # sq01's own "B_wide" also starts with sq01_B_
        every.remove("shot/sq01_B_wide")
    assert matching(render_paths.shot_pattern(), every) == shots


def test_pattern_is_the_plain_one_without_a_similar_sequence(job, monkeypatch):
    monkeypatch.setenv("SEQ", "sq02")
    assert render_paths.shot_pattern() == "shot/sq02_*"
    monkeypatch.delenv("SEQ")
    assert render_paths.shot_pattern() == "shot/*"


def test_guard_warns_about_shots_of_a_similar_sequence(job, monkeypatch):
    parm = types.SimpleNamespace(eval=lambda: 1)
    node = types.SimpleNamespace(parm=lambda _name: parm, inputAncestors=lambda: ())
    monkeypatch.setattr(publish_guard, "target_units", lambda _node: [
        "shot/sq01_sh01", "shot/sq01_B_wide", "shot/sq01_B_sh01", "shot/sq01_B_new"])
    found = publish_guard.problems(node)
    assert [p.split(",")[0] for p in found] == ["publishes into shot/sq01_B_sh01",
                                                "publishes into shot/sq01_B_new"]
