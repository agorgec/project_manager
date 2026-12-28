"""Tests for the project controller and settings manager (no Qt needed).

Run with:  python -m pytest tests
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from utils.domain import Job, Episode, Sequence, Shot, Asset  # noqa: E402
from utils.projcontrol import ProjectController, validate_name  # noqa: E402
from utils.setman import SettingsManager, SettingsError  # noqa: E402


def make_job(root, name="show", episodic=False):
    pc = ProjectController(root)
    pc.set_job(Job(name, 24, episodic))
    pc.create_job()
    return pc


# ---------------------------------------------------------------- names
@pytest.mark.parametrize("bad", ["", ".", "..", "_x", "a.b", "a/b", "../x", "a b"])
def test_rejects_unsafe_names(bad):
    with pytest.raises(ValueError):
        validate_name(bad)


@pytest.mark.parametrize("good", ["sq010", "SH_010", "ep1", "0a"])
def test_accepts_safe_names(good):
    assert validate_name(good) == good


def test_dotdot_episode_cannot_be_created(tmp_path):
    pc = make_job(tmp_path, episodic=True)
    with pytest.raises(ValueError):
        pc.create_episode(Episode(".."))


def test_asset_type_traversal_rejected(tmp_path):
    pc = make_job(tmp_path)
    with pytest.raises(ValueError):
        pc.create_asset(Asset("../../x", "chair", (1001, 1100)))


def test_frame_range_checked(tmp_path):
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    with pytest.raises(ValueError):
        pc.create_shot(Shot("sh010", (1100, 1001)), Sequence("sq010"))


def test_names_that_break_the_settings_or_usd_are_refused(tmp_path):
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    with pytest.raises(ValueError, match="digit"):
        pc.create_asset(Asset("prop", "3d_printer", (1, 2)))
    for name in ("leaf", "set", "env", "frange", "user_role", "publish_only"):
        with pytest.raises(ValueError):
            pc.create_asset(Asset("prop", name, (1, 2)))
        with pytest.raises(ValueError):
            pc.create_shot(Shot(name, (1, 2)), Sequence("sq010"))
    pc.create_shot(Shot("010", (1, 2)), Sequence("sq010"))      # digits are fine for shots


def test_existing_items_with_such_names_still_work(tmp_path):
    from utils.usdproject import iter_units
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    for name in ("a", "b"):
        pc.create_shot(Shot(name, (1, 2)), Sequence("sq010"))
        pc.create_asset(Asset("prop", name, (1, 2)))
    with pc.sm.locked() as settings:                             # made before the check
        seq, prop = settings["sequences"]["sq010"], settings["assets"]["prop"]
        seq["set"], seq["env"], prop["leaf"] = seq.pop("a"), seq.pop("b"), prop.pop("a")
    pc = make_job_again(tmp_path)
    assert {u.key for u in iter_units(pc.settings)} >= {"shot/sq010_set", "shot/sq010_env"}
    with pytest.raises(ValueError):
        pc.assign_set(("sequences", "sq010"), None)
    pc.omit(("assets", "prop", "b"))
    assert "leaf" in pc.settings["assets"]["prop"]


def make_job_again(root):
    pc = ProjectController(root)
    pc.set_job(Job("show", 24))
    return pc


# ---------------------------------------------------------------- layout
def test_layout_same_after_restart(tmp_path):
    make_job(tmp_path)
    pc = ProjectController(tmp_path)  # fresh session on existing project
    pc.set_job(Job("show", 24, False))
    pc.create_sequence(Sequence("sq030"))
    assert (tmp_path / "show/sequences/sq030").is_dir()


def test_mode_not_leaked_between_projects(tmp_path):
    pc = make_job(tmp_path, name="epi", episodic=True)
    pc.set_job(Job("flat", 24, False))
    pc.create_job()
    pc.create_sequence(Sequence("sq010"))
    assert (tmp_path / "flat/sequences/sq010").is_dir()
    assert not (tmp_path / "flat/episodes").exists()


def test_shot_folder_matches_launch_path(tmp_path):
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    pc.create_shot(Shot("sh010", (1001, 1100)), Sequence("sq010"))
    # services.launch_houdini sets SHOT_PATH to <job>/sequences/<seq>/<shot>/<task>
    assert (tmp_path / "show/sequences/sq010/sh010/anim").is_dir()


# ---------------------------------------------------------------- duplicates
def test_existing_shot_not_overwritten(tmp_path):
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    pc.create_shot(Shot("sh010", (1001, 1100)), Sequence("sq010"))
    with pc.sm.locked() as s:  # simulate a version saved by HIO
        s["sequences"]["sq010"]["sh010"]["anim"] = {"houdini": {"main": {"v1": {}}}}
    with pytest.raises(FileExistsError):
        pc.create_shot(Shot("sh010", (1, 2)), Sequence("sq010"))
    assert "anim" in pc.sm.load()["sequences"]["sq010"]["sh010"]


# ---------------------------------------------------------------- layout
def test_job_layout_has_no_per_unit_mirrors(tmp_path):
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    pc.create_shot(Shot("sh010", (1001, 1100)), Sequence("sq010"))
    pc.create_asset(Asset("prop", "chair", (1001, 1001)))
    job = tmp_path / "show"
    top = {p.name for p in job.iterdir() if p.is_dir()}
    assert {"_pipeline", "assets", "cache", "editorial", "io", "plates", "publish",
            "ref", "render", "sequences", "sets", "tmp"} <= top
    assert not {"renders", "deliverables", "src", "temp", "_project_files", "scripts"} & top
    assert (job / "io/in").is_dir() and (job / "io/out").is_dir()
    assert (job / "sequences/sq010/sh010/lighting").is_dir()
    assert (job / "sequences/sq010/lighting").is_dir()
    assert (job / "assets/prop/chair/model").is_dir()
    # Caches, renders and publishes are made per unit by the tools that write them
    assert list((job / "cache").iterdir()) == []
    assert not (job / "publish/sq010").exists()
    assert not (job / "publish/assets/prop").exists()


# ---------------------------------------------------------------- omit
def test_omit_targets_exact_path(tmp_path):
    pc = make_job(tmp_path)
    for s in ("sq010", "sq020"):
        pc.create_sequence(Sequence(s))
        pc.create_shot(Shot("sh010", (1001, 1100)), Sequence(s))
    pc.omit(["sequences", "sq020", "sh010"])
    seqs = pc.sm.load()["sequences"]
    assert "sh010" in seqs["sq010"]
    assert "sh010" not in seqs["sq020"]
    assert (tmp_path / "show/sequences/sq010/sh010").is_dir()
    assert not (tmp_path / "show/sequences/sq020/sh010").exists()


def test_omit_archives_instead_of_deleting(tmp_path):
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    pc.create_shot(Shot("sh010", (1001, 1100)), Sequence("sq010"))
    hip = tmp_path / "show/sequences/sq010/sh010/anim/houdini/main/hip/a.hiplc"
    hip.parent.mkdir(parents=True)
    hip.write_text("scene")

    archive = pc.omit(["sequences", "sq010"])

    assert not (tmp_path / "show/sequences/sq010").exists()
    archived = archive / "sequences/sq010/sh010/anim/houdini/main/hip/a.hiplc"
    assert archived.read_text() == "scene"
    assert "sq010" not in pc.sm.load().get("sequences", {})


def test_omit_refuses_paths_outside_job(tmp_path):
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    outside = tmp_path / "precious"
    outside.mkdir()
    with pc.sm.locked() as s:  # tampered settings file
        s["sequences"]["sq010"]["resolved_paths"] = [
            str(outside),
            str(tmp_path / "show"),
            str(tmp_path / "show/cache"),
        ]
    pc.omit(["sequences", "sq010"])
    assert outside.is_dir()
    assert (tmp_path / "show/cache").is_dir()
    assert (tmp_path / "show/.settings.json").is_file()


@pytest.mark.parametrize("new_name", ["show", "renamed"])
def test_omit_archives_after_the_job_moved(tmp_path, new_name):
    pc = make_job(tmp_path / "old")
    pc.subdirs = ["cache", "renders/3d"]        # mirrors of older jobs
    for seq in ("sq010", "sq020"):
        pc.create_sequence(Sequence(seq))
        pc.create_shot(Shot("sh010", (1, 10)), Sequence(seq))
    new = tmp_path / "new" / new_name
    new.parent.mkdir()
    (tmp_path / "old/show").rename(new)

    moved = ProjectController(new.parent, Job(new_name, 24))
    archive = moved.omit(["sequences", "sq010", "sh010"])

    for tree in ("sequences", "cache", "renders/3d"):
        assert (archive / tree / "sq010/sh010/fx").is_dir(), tree
        assert not (new / tree / "sq010/sh010").exists(), tree
        assert (new / tree / "sq020/sh010/fx").is_dir(), tree
    assert "sh010" not in moved.sm.load()["sequences"]["sq010"]


def test_omit_in_a_copied_job_leaves_the_original_alone(tmp_path):
    import shutil
    pc = make_job(tmp_path / "old")
    pc.create_asset(Asset("prop", "chair", (1, 2)))
    shutil.copytree(tmp_path / "old", tmp_path / "new")
    ProjectController(tmp_path / "new", Job("show", 24)).omit(["assets", "prop", "chair"])
    assert (tmp_path / "old/show/assets/prop/chair/model").is_dir()
    assert not (tmp_path / "new/show/assets/prop/chair").exists()


def test_omit_prunes_empty_asset_type(tmp_path):
    pc = make_job(tmp_path)
    pc.create_asset(Asset("Prop", "chair", (1001, 1100)))
    pc.omit(["assets", "prop", "chair"])
    assert "prop" not in pc.sm.load().get("assets", {})


# ---------------------------------------------------------------- settings
def test_corrupt_settings_not_overwritten(tmp_path):
    pc = make_job(tmp_path)
    path = tmp_path / "show/.settings.json"
    path.write_text("{ not json")
    with pytest.raises(SettingsError):
        pc.create_sequence(Sequence("sq010"))
    assert path.read_text() == "{ not json"


def test_changes_from_other_process_kept(tmp_path):
    pc = make_job(tmp_path)
    pc.create_sequence(Sequence("sq010"))
    other = SettingsManager(tmp_path / "show")  # e.g. a Houdini session
    with other.locked() as s:
        s["sequences"]["sq010"]["marker"] = {"from": "houdini"}
    pc.create_sequence(Sequence("sq020"))  # pc's in-memory copy is stale
    data = json.loads((tmp_path / "show/.settings.json").read_text())
    assert data["sequences"]["sq010"]["marker"] == {"from": "houdini"}
    assert "sq020" in data["sequences"]


def test_failed_block_does_not_save(tmp_path):
    sm = SettingsManager(tmp_path)
    with sm.locked() as s:
        s["a"] = 1
    with pytest.raises(RuntimeError):
        with sm.locked() as s:
            s["a"] = 2
            raise RuntimeError("boom")
    assert sm.load() == {"a": 1}
