"""Tests for HIOManager's shot frame range (Houdini is stubbed out)."""

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))


class FakeHou(types.ModuleType):
    def __init__(self):
        super().__init__("hou")
        self.calls = []
        fake = self

        class Playbar:
            def setFrameRange(self, s, e):
                fake.calls.append(("frameRange", s, e))

            def setPlaybackRange(self, s, e):
                fake.calls.append(("playbackRange", s, e))

        self.playbar = Playbar()

    def setFps(self, fps):
        self.calls.append(("fps", fps))

    def setFrame(self, f):
        self.calls.append(("frame", f))

    def hscript(self, cmd):
        self.calls.append(("hscript", cmd))


@pytest.fixture
def hio_env(tmp_path, monkeypatch):
    fake = FakeHou()
    monkeypatch.setitem(sys.modules, "hou", fake)
    if "PySide6" not in sys.modules:
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError:
            qtw = types.ModuleType("PySide6.QtWidgets")
            qtw.QMessageBox = object
            monkeypatch.setitem(sys.modules, "PySide6", types.ModuleType("PySide6"))
            monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", qtw)
    sys.modules.pop("hio.hioman", None)

    job = tmp_path / "show"
    job.mkdir()
    settings = {
        "fps": 25,
        "sequences": {"sq010": {"sh010": {"frange": [1001, 1080], "leaf": True}}},
    }
    (job / ".settings.json").write_text(json.dumps(settings))
    monkeypatch.setenv("PROJECT_PATH", str(job))
    monkeypatch.setenv("SHOT_PATH", str(job / "sequences/sq010/sh010/anim"))
    for var in ("FSTART", "FEND", "FPS", "BRANCH"):
        monkeypatch.delenv(var, raising=False)

    from hio.hioman import HIOManager

    return HIOManager, fake, monkeypatch


def test_range_from_environment(hio_env):
    HIOManager, fake, mp = hio_env
    mp.setenv("FSTART", "1001")
    mp.setenv("FEND", "1100")
    mp.setenv("FPS", "24")
    assert HIOManager().shot_range() == (1001, 1100, 24.0)


def test_range_falls_back_to_settings(hio_env):
    HIOManager, fake, _ = hio_env
    assert HIOManager().shot_range() == (1001, 1080, 25.0)


def test_apply_sets_fps_before_range(hio_env):
    HIOManager, fake, _ = hio_env
    assert HIOManager().apply_shot_range() is True
    assert fake.calls[0] == ("fps", 25.0)
    assert ("frameRange", 1001, 1080) in fake.calls
    assert ("playbackRange", 1001, 1080) in fake.calls
    assert ("frame", 1001) in fake.calls


def test_no_range_does_nothing(hio_env):
    HIOManager, fake, mp = hio_env
    mp.setenv("SHOT_PATH", "/elsewhere/anim")
    assert HIOManager().apply_shot_range() is False
    assert fake.calls == []
