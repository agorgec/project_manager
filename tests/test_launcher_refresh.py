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

    check_live_tree(root, app, window)


def check_live_tree(root, app, window) -> None:
    """Items made outside the launcher (a Houdini publish, another
    workstation) show up in the tree, which otherwise stays as it was."""
    import json

    from PyQt6.QtWidgets import QMenu
    from utils.domain import Asset, Job, Sequence, Shot
    from utils.projcontrol import ProjectController

    other = ProjectController(root, Job("show", 24))
    tree, panel = window.task_tree, window.shot_panel
    chair = ["assets", "prop", "chair"]
    listed = lambda path: window._tree_item(path) is not None  # noqa: E731

    # made after the project was loaded, before the first check
    other.create_asset(Asset("prop", "early", (1, 2)))
    assert not listed(["assets", "prop", "early"])
    window.show()
    app.processEvents()
    window.check_for_changes()                 # (showing the window may have checked)
    assert listed(["assets", "prop", "early"])
    assert not window.check_for_changes()

    # a new asset and asset type: the selection, task and folded rows stay
    other.create_asset(Asset("vehicle", "truck", (1, 2)))
    window.check_for_changes()
    assert window.select_tree_path(chair)
    panel.table.setCurrentItem(panel.table.topLevelItem(1))
    task = panel.current_task()
    tree.collapse(window._tree_item(["assets", "vehicle"]).index())
    other.create_asset(Asset("vehicle", "bus", (1, 2)))
    other.create_asset(Asset("plant", "fern", (1, 2)))
    assert window.check_for_changes()
    assert listed(["assets", "vehicle", "bus"]) and listed(["assets", "plant", "fern"])
    assert window._selected_key_path()[0] == chair
    assert panel.key_path == chair and panel.current_task() == task
    assert not tree.isExpanded(window._tree_item(["assets", "vehicle"]).index())
    assert tree.isExpanded(window._tree_item(["assets", "plant"]).index())

    # a multi-asset export: listed with its publishes, without tasks
    other.create_asset(Asset("rock", "boulder", (1, 2)), publish_only=True)
    assert window.check_for_changes()
    assert window.select_tree_path(["assets", "rock", "boulder"])
    assert panel.tasks() == [] and panel.current_task() is None
    assert panel.table.isHidden() and panel.open_latest_btn.isHidden()
    assert panel.lower_tabs.currentIndex() == 1
    assert panel.services.folder_for(panel.key_path) == root / "show/publish/assets/rock/boulder"
    panel.refresh()
    assert not (root / "show/assets/rock").exists()              # no work folders
    # New Asset on the same name turns it into a normal asset
    other.create_asset(Asset("rock", "boulder", (1, 2)))
    assert window.check_for_changes() and panel.tasks() and not panel.table.isHidden()
    assert window.select_tree_path(chair) and not panel.table.isHidden()

    # the search keeps filtering
    window.search_bar.setText("fern")
    other.create_asset(Asset("prop", "vase", (1, 2)))
    window.check_for_changes()
    vase = window._tree_item(["assets", "prop", "vase"]).index()
    assert tree.isRowHidden(vase.row(), vase.parent())
    window.search_bar.setText("")

    # an open menu holds a tree row: wait until it closes
    menu = QMenu(window)
    menu.addAction("x")
    menu.popup(window.pos())
    other.create_asset(Asset("prop", "cup", (1, 2)))
    assert not window.check_for_changes() and not listed(["assets", "prop", "cup"])
    menu.close()
    assert window.check_for_changes() and listed(["assets", "prop", "cup"])

    # the shown item itself changed: a sequence got a shot
    assert window.select_tree_path(["sequences", "sq010"])
    other.create_shot(Shot("sh020", (1, 50)), Sequence("sq010"))
    assert window.check_for_changes() and panel.shot_table.topLevelItemCount() == 2
    assert panel.range_chip.text() == "1 – 50"
    assert window.select_tree_path(chair)

    # an HIO save changes the settings but not the tree
    row = window._tree_item(chair)
    with other.sm.locked() as settings:
        settings["assets"]["prop"]["chair"]["model"] = {"houdini": {"main": {"v001": {}}}}
    assert window.check_for_changes() and window._tree_item(chair) is row
    assert panel.services.latest_versions(chair, "model")

    # settings out of reach (network share): the view stays
    file = root / "show" / ".settings.json"
    file.rename(file.with_suffix(".away"))
    assert not window.check_for_changes() and listed(chair)
    file.with_suffix(".away").rename(file)

    # omitted elsewhere
    other.omit(chair)
    assert window.check_for_changes() and not listed(chair) and panel.key_path is None

    # the refresh button also finds new projects
    (root / "film").mkdir()
    (root / "film" / ".settings.json").write_text(json.dumps({"fps": 24}))
    window.refresh_btn.click()
    assert window.project_combo.findText("film") >= 0
    assert window.project_combo.currentText() == "show" and listed(["assets", "prop", "cup"])

    check_live_episodes(root, app)


def check_live_episodes(root, app) -> None:
    """An episode made elsewhere is a target for '+ New', not only a row."""
    from launcher.launcher import Launcher
    from utils.domain import Episode, Job, Sequence
    from utils.projcontrol import ProjectController

    root = root / "episodic"
    root.mkdir()
    pc = ProjectController(root, Job("tv", 24, True))
    pc.create_job()
    pc.create_episode(Episode("ep01"))
    window = Launcher(root)
    window.show()
    app.processEvents()
    pc.create_episode(Episode("ep02"))
    pc.create_sequence(Sequence("sq020"), Episode("ep02"))
    window.check_for_changes()
    assert window.episode.name == "ep01"
    assert window.select_tree_path(["episodes", "ep02", "sq020"])
    assert window.episode.name == "ep02" and window.sequence.name == "sq020"


if __name__ == "__main__":
    check(Path(sys.argv[1]))
