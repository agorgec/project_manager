"""Tests for the viewport thumbnail saved with a hip (Houdini stubbed out).

Run with:  python -m pytest tests
"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "python3.11libs/hio/thumbnail.py"


@pytest.fixture
def thumbnail(monkeypatch):
    monkeypatch.setitem(sys.modules, "hou", types.SimpleNamespace(frame=lambda: 1001.0))
    spec = importlib.util.spec_from_file_location("thumbnail_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeSettings:
    """hou.FlipbookSettings: remembers the last value of every setting."""

    def __init__(self):
        self.values = {}

    def stash(self):
        return self

    def __getattr__(self, name):
        return lambda value: self.values.__setitem__(name, value)


class FakeViewer:
    """A Scene Viewer looking through a camera of this aspect ratio."""

    def __init__(self, aspect):
        self.aspect = aspect
        self.settings = FakeSettings()

    def name(self):
        return "viewer"

    def flipbookSettings(self):
        return self.settings

    def curViewport(self):
        view = types.SimpleNamespace(
            viewAspectRatio=lambda masked: self.aspect if masked else 2.5)
        return types.SimpleNamespace(settings=lambda: view)

    def flipbook(self, viewport, settings, open_dialog):
        Path(settings.values["output"]).write_bytes(b"image")


@pytest.mark.parametrize("aspect, size", [
    (16 / 9, (640, 360)),
    (1.0, (640, 640)),
    (2.39, (640, 268)),
    (9 / 16, (360, 640)),
])
def test_flipbook_has_the_camera_shape(thumbnail, monkeypatch, tmp_path, aspect, size):
    viewer = FakeViewer(aspect)
    monkeypatch.setattr(thumbnail, "scene_viewers", lambda: [viewer])
    monkeypatch.setattr(thumbnail, "is_blank", lambda path: False)
    out = tmp_path / "shot.png"
    assert thumbnail.save_to(out) == out
    assert viewer.settings.values["resolution"] == size
    assert viewer.settings.values["useResolution"] is True


@pytest.mark.parametrize("aspect", [0.0, float("nan"), None])
def test_unusable_aspect_falls_back_to_16_9(thumbnail, aspect):
    viewport = FakeViewer(aspect).curViewport()
    assert thumbnail.image_size(thumbnail.view_aspect(viewport)) == (640, 360)
