"""Tests for the Component Output thumbnail helpers (no Houdini needed).

Run with:  python -m pytest tests
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python3.11libs"))

from hio import component_thumbnail as ct  # noqa: E402

CAMS = ["/__HoudiniThumbnailCamera__", "/cameras/lookdev_cam", "/cameras/other"]


def test_pick_camera_named():
    assert ct.pick_camera("/cameras/other", CAMS) == "/cameras/other"
    assert ct.pick_camera(" /cameras/other ", CAMS) == "/cameras/other"


def test_pick_camera_named_but_missing():
    assert ct.pick_camera("/cameras/nope", CAMS) is None


def test_pick_camera_first_scene_camera():
    assert ct.pick_camera("", CAMS) == "/cameras/lookdev_cam"
    assert ct.pick_camera("", ["/__HoudiniThumbnailCamera__"]) is None
    assert ct.pick_camera("", []) is None


def test_husk_command():
    cmd = ct.husk_command("husk", "/tmp/s.usdc", "/pub/v003/thumbnail.png", "/cameras/cam",
                          res=(512.0, 512.0), renderer="", frame=1001.0)
    assert cmd[0] == "husk" and cmd[-1] == "/tmp/s.usdc"
    assert cmd[cmd.index("--res") + 1:cmd.index("--res") + 3] == ["512", "512"]
    assert cmd[cmd.index("--renderer") + 1] == ct.RENDERER
    assert cmd[cmd.index("--camera") + 1] == "/cameras/cam"
    assert cmd[cmd.index("--output") + 1] == "/pub/v003/thumbnail.png"
    assert cmd[cmd.index("--frame") + 1] == "1001"
    assert "--frame" not in ct.husk_command("husk", "s", "o", "c")
