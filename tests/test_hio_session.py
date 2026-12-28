"""HIO saving and loading: which task and branch the session is on (Houdini is
stubbed out; needs PySide6, runs offscreen)."""

import os
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from utils.domain import Job, Sequence, Shot  # noqa: E402
from utils.projcontrol import ProjectController  # noqa: E402


class LoadWarning(Exception):
    pass


class Net:
    def __init__(self, name, *children, type_name=""):
        self._name, self._children, self._type = name, children, type_name

    def name(self): return self._name
    def children(self): return self._children
    def type(self): return types.SimpleNamespace(name=lambda: self._type)


class HipFile:
    def __init__(self):
        self.hip, self.unsaved, self.new, self.warn = "untitled.hip", False, False, False
        self.loaded = []

    def path(self): return self.hip
    def hasUnsavedChanges(self): return self.unsaved
    def isNewFile(self): return self.new
    def eventCallbacks(self): return ()
    def addEventCallback(self, _cb): pass

    def save(self, path=None):
        self.hip = path or self.hip
        Path(self.hip).write_text("hip")

    def load(self, path, suppress_save_prompt=False):
        self.hip = path
        self.loaded.append(Path(path).name)
        if self.warn:
            raise LoadWarning("missing asset definition")


@pytest.fixture
def s(tmp_path, monkeypatch):
    """Session on sq010/sh010 fx with saves on main and wind; sh020 has one on main."""
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    hou = types.ModuleType("hou")
    hou.hipFile, hou.LoadWarning = HipFile(), LoadWarning
    hou.root = Net("/", Net("obj"), Net("tasks", Net("topnet1", Net("s", type_name="localscheduler"))))
    hou.node = lambda _path: hou.root
    hou.isUIAvailable = lambda: False
    for name in ("putenv", "unsetenv", "hscript", "setContextOption", "setFps", "setFrame"):
        setattr(hou, name, lambda *a: None)
    hou.playbar = types.SimpleNamespace(setFrameRange=lambda *a: None,
                                        setPlaybackRange=lambda *a: None)
    monkeypatch.setitem(sys.modules, "hou", hou)
    for name in ("hio.hioman", "hio.hio", "hio.thumbnail", "hio.shot_follow"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    pc = ProjectController(tmp_path, Job("show", 24))
    pc.create_job()
    pc.create_sequence(Sequence("sq010"))
    for shot in ("sh010", "sh020"):
        pc.create_shot(Shot(shot, (1, 10)), Sequence("sq010"))

    monkeypatch.setattr(os, "environ", os.environ.copy())     # HIO writes to it

    def session(shot, branch):
        name = f"sq010_{shot}"
        os.environ.update(
            PROJECT_PATH=str(pc.job_path), SHOT_PATH=str(pc.job_path / "sequences/sq010" / shot / "fx"),
            SHOT=name, HIO_SHOT=name, SEQ="sq010", HIO_SEQ="sq010", TASK_LEVEL="shot",
            BRANCH=branch, FSTART="1", FEND="10", FPS="24")

    from hio.hioman import HIOManager
    monkeypatch.setattr(HIOManager, "_branch_warning_msg", lambda self: True)
    warnings, answers = [], []
    monkeypatch.setattr(HIOManager, "_load_warning_msg", lambda self, hip, text: warnings.append(text))
    monkeypatch.setattr(HIOManager, "_unsaved_changes_warning_msg", lambda self: answers.pop(0))
    for shot, branch in (("sh010", "main"), ("sh010", "wind"), ("sh020", "main")):
        session(shot, branch)
        HIOManager().quick_save("x")
    session("sh010", "main")

    def manager(shot="sh010", branch="main"):
        m = HIOManager()
        m.shot, m.branch = f"sq010_{shot}", branch
        m.shot_path = pc.job_path / "sequences/sq010" / shot / "fx"
        m.branch_path = m.shot_path / "houdini" / branch
        m.set_target_keys()
        return m

    yield types.SimpleNamespace(hou=hou, hip=hou.hipFile, session=session, manager=manager,
                                HIOManager=HIOManager, warnings=warnings, answers=answers)
    for name in ("hio.hioman", "hio.hio", "hio.thumbnail", "hio.shot_follow"):
        sys.modules.pop(name, None)


def new_scene(s):
    s.hip.new = s.hip.unsaved = True
    s.hou.root = Net("/", Net("obj", Net("geo1")))


def test_new_scene_is_not_discarded_without_asking(s):
    new_scene(s)
    s.answers.append(None)                                   # Cancel
    s.manager("sh020").quick_load()
    assert s.hip.loaded == [] and s.answers == []


def test_new_scene_is_saved_into_its_own_task_before_loading_another(s):
    new_scene(s)
    s.answers.append("save")
    s.manager("sh020").quick_load()
    versions = s.manager().get_nested_dict(s.manager().target_keys)
    assert set(versions) == {"v1", "v2"}
    assert s.hip.loaded[0].startswith("sq010_sh020_main_fx_")


def test_cancelled_save_cancels_the_load(s, monkeypatch):
    new_scene(s)
    s.answers.append("save")
    monkeypatch.setattr(s.HIOManager, "quick_save", lambda self, comment="": False)
    s.manager("sh020").quick_load()
    assert s.hip.loaded == []


def test_untouched_new_scene_loads_without_asking(s):
    s.hip.new = s.hip.unsaved = True                          # only Houdini's own nodes
    s.manager().quick_load()
    assert len(s.hip.loaded) == 1


def test_session_follows_a_hip_that_loads_with_warnings(s):
    s.hip.warn = True
    s.manager("sh020").quick_load()
    assert s.warnings == ["missing asset definition"]
    assert os.environ["SHOT_PATH"].endswith("sh020/fx")
    s.HIOManager().quick_save()
    assert Path(s.hip.hip).name.startswith("sq010_sh020_main_fx_")


def test_quick_save_stays_on_the_loaded_branch(s):
    s.manager(branch="wind").quick_load()
    assert os.environ["BRANCH"] == "wind"
    s.HIOManager().quick_save()
    assert Path(s.hip.hip).name.startswith("sq010_sh010_wind_fx_")


@pytest.mark.parametrize("task", ["fx", "anim"])
def test_back_to_my_task_keeps_the_branch(s, task):
    s.session("sh010", "wind")
    from hio.hio import HIO
    dialog = HIO()
    dialog._on_task_clicked(dialog._item_for(["sequences", "sq010", "sh020"]), 0)
    dialog.ui.comp_combo.setCurrentText(task)                 # maybe another task too
    assert dialog.hio.branch == "main"
    dialog._go_home()
    assert (dialog.hio.branch, dialog.hio.component) == ("wind", "fx")
    assert dialog.ui.branch_combo.currentText() == "wind"
    assert dialog.hio.branch_path.name == "wind"
    dialog.deleteLater()


def test_save_never_replaces_a_hip_the_settings_do_not_know(s):
    m = s.manager()
    first = Path(m.get_nested_dict(m.target_keys)["v1"]["Hip"])
    first.write_text("precious")
    other = first.with_name("sq010_sh010_main_fx_someone_v4.hipnc")   # another user's
    other.write_text("theirs")
    first.with_name("sq010_sh010_wind_fx_someone_v9.hiplc").write_text("another branch")
    with m.sm.locked() as settings:                  # omitted, then made again
        settings["sequences"]["sq010"]["sh010"]["fx"]["houdini"].pop("main")

    assert s.HIOManager().quick_save("again")
    m = s.manager()
    assert set(m.get_nested_dict(m.target_keys)) == {"v5"}
    assert first.read_text() == "precious"
