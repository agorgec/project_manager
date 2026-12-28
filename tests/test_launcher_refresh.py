"""The launcher's shot panel and tree. PyQt6 cannot share a process with the
PySide6 the other tests load, so this file runs itself in one of its own."""

import os
import subprocess
import sys
from pathlib import Path

LIBS = Path(__file__).resolve().parents[1] / "python3.11libs"


def test_launcher_in_its_own_process(tmp_path):
    import importlib.util

    import pytest
    if importlib.util.find_spec("PyQt6") is None:
        pytest.skip("needs PyQt6")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(LIBS),
           "PROJ_LAUNCHER_USER_SETTINGS": str(tmp_path / "user.json")}
    done = subprocess.run([sys.executable, __file__, str(tmp_path / "projects")],
                          env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def check(root: Path) -> None:
    from PyQt6.QtWidgets import QApplication
    app = QApplication([])  # noqa: F841

    from launcher.launcher import Launcher
    from launcher.shotpanel import TASK_ROLE
    from utils.domain import Asset, Job, Sequence, Shot
    from utils.projcontrol import ProjectController

    root.mkdir()
    pc = ProjectController(root, Job("show", 24))
    pc.create_job()
    pc.create_sequence(Sequence("sq010"))
    pc.create_shot(Shot("sh010", (1, 10)), Sequence("sq010"))
    pc.create_asset(Asset("prop", "chair", (1, 2)))
    pc.create_asset(Asset("prop", "lamp", (1, 2)))
    with pc.sm.locked() as settings:           # named before "leaf" was refused
        prop = settings["assets"]["prop"]
        prop["leaf"] = prop.pop("lamp")

    window = Launcher(root)
    panel = window.shot_panel
    assert window.select_tree_path(["sequences", "sq010", "sh010"])
    for task in panel.tasks():                 # a live refresh keeps the task
        for i in range(panel.table.topLevelItemCount()):
            if panel.table.topLevelItem(i).data(0, TASK_ROLE) == task:
                panel.table.setCurrentItem(panel.table.topLevelItem(i))
        panel.refresh()
        assert panel.current_task() == task, (task, panel.current_task())
    for name in ("chair", "leaf"):
        assert window.select_tree_path(["assets", "prop", name]), name


if __name__ == "__main__":
    check(Path(sys.argv[1]))
