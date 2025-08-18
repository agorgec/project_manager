import sys
import os
import shutil
import io

import subprocess
from contextlib import contextmanager
from pathlib import Path

from PyQt6 import QtCore, QtWidgets, uic
from PyQt6.QtCore import QRegularExpression, QSize
from PyQt6.QtGui import (
    QIcon,
    QRegularExpressionValidator,
    QStandardItem,
    QStandardItemModel,
)

from Dialogs import (
    AssetDialog,
    EpisodeDialog,
    ProjectDialog,
    SequenceDialog,
    ShotDialog,
)
from utils import ProjectCreator


class Launcher(QtWidgets.QWidget):

    ICON_SIZE = QSize(24, 24)
    DEFAULT_TASKS = ["anim", "cfx", "comp", "fx", "layout", "lighting"]
    SETTINGS_FILE = "settings.json"

    def __init__(self, proj_path):
        super().__init__()

        self.base_path = Path(__file__).parent
        self.current_proj = None
        self.is_episodic = False

        ui_path = self.base_path.parent / "ui/project_creator.ui"
        uic.loadUi(str(ui_path), self)

        self.creator = ProjectCreator(proj_path)

        self.job_template = self.base_path.parent / "templates/job_template.json"
        self.component_template = (
            self.base_path.parent / "templates/component_template.json"
        )

        self._bind_widgets()
        self._setup_widgets()
        self._connect_signals()
        self._refresh_ui()

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._update_usage)
        self.timer.start(5000)

        self._name_validator = QRegularExpressionValidator(
            QRegularExpression("[a-zA-Z0-9_]+")
        )

    # --------------------------
    # UI Setup
    # --------------------------
    def _bind_widgets(self):
        widgets = {
            "proj_combo": "projects_cmbBox",
            "new_proj_btn": "new_project_btn",
            "archive_btn": "archive_btn",
            "ep_lbl": "ep_lbl",
            "ep_combo": "ep_cmbBox",
            "new_ep_btn": "new_ep_btn",
            "seq_combo": "seq_cmbBox",
            "new_sq_btn": "new_seq_btn",
            "new_sh_btn": "new_shot_btn",
            "asset_cmbBox": "asset_cmbBox",
            "new_asset_btn": "new_asset_btn",
            "browser": "browser_treeView",
            "log_browser": "log_txtBrowser",
            "launch": "launch_houdini_btn",
            "usage_bar": "progressBar",
        }
        for attr, name in widgets.items():
            setattr(self, attr, self.findChild(QtWidgets.QWidget, name))

    def _setup_widgets(self):
        self._setup_combos()
        self._setup_launch_button()
        self._setup_browser()
        self._update_usage()

    def _setup_combos(self):
        self.proj_combo.setEditable(True)
        self.proj_combo.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        completer = QtWidgets.QCompleter(self.proj_combo.model(), self.proj_combo)
        self.proj_combo.setCompleter(completer)
        self.proj_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        self.ep_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        self.seq_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents
        )

    def _setup_launch_button(self):
        self.launch.setDisabled(True)
        self.launch.setIcon(QIcon(f"{self.base_path.parent}/ui/icons/houdini_logo.png"))
        self.launch.setIconSize(self.ICON_SIZE)

    def _setup_browser(self):
        self.model = QStandardItemModel()
        self.browser.setModel(self.model)
        self.browser.setStyleSheet(
            f"QTreeView::branch:has-siblings:!adjoins-item {{\n"
            f"border-image: url({self.base_path.parent}/ui/icons/vline.png) 0;\n"
            f"}}\n"
            f"QTreeView::branch:has-siblings:adjoins-item {{\n"
            f"border-image: url({self.base_path.parent}/ui/icons/branch-more.png) 0;\n"
            f"}}\n"
            f"QTreeView::branch:!has-children:!has-siblings:adjoins-item {{\n"
            f"border-image: url({self.base_path.parent}/ui/icons/branch-end.png) 0;\n"
            f"}}\n"
            f"QTreeView::branch:has-children:!has-siblings:closed,\n"
            f"QTreeView::branch:closed:has-children:has-siblings {{\n"
            f"border-image: none;\n"
            f"image: url({self.base_path.parent}/ui/icons/branch-closed.png);\n"
            f"}}\n"
            f"QTreeView::branch:open:has-children:!has-siblings,\n"
            f"QTreeView::branch:open:has-children:has-siblings {{\n"
            f"border-image: none;\n"
            f"image: url({self.base_path.parent}/ui/icons/branch-open.png);\n"
            f"}}\n"
        )

    def _refresh_ui(self):
        self.populate_projects()
        self.set_current_project()
        self.set_tree_view()

    def _connect_signals(self):
        self.new_proj_btn.clicked.connect(self.show_project_dialog)
        self.proj_combo.currentIndexChanged.connect(self._on_project_change)

        self.new_ep_btn.clicked.connect(self.show_episode_dialog)
        self.ep_combo.currentIndexChanged.connect(self.populate_sequences)

        self.new_asset_btn.clicked.connect(self.show_asset_dialog)
        self.new_sq_btn.clicked.connect(self.show_sequence_dialog)

        self.new_sh_btn.clicked.connect(self.show_shot_dialog)

        self.launch.clicked.connect(self.launch_houdini)

        # self.browser.clicked.connect(self.namespace_from_browser)
        self.browser.clicked.connect(self.enable_launch)

    # --------------------------
    # Data helpers
    # --------------------------
    def _build_namespace(self, item):
        names = []
        parent = item.parent()

        if parent is not None:
            names.append(parent.text())
            names.extend(self._build_namespace(parent))

        return names

    def _load_settings(self, project=None):
        """Load settings.json for the given or current project."""
        if not project:
            project = self.current_proj
        if not project:
            return {}
        settings_path = self.creator.root_path / project / self.SETTINGS_FILE
        return self.creator.load_json(settings_path) or {}

    def _on_project_change(self):
        self.set_current_project()
        self.populate_episodes()
        self.populate_sequences()
        self.set_tree_view()

    def dict_to_tree_items(self, parent_item, data):
        """
        Recursively add dictionary data to a QStandardItemModel tree.
        """
        if isinstance(data, dict):
            for key, value in data.items():
                if "leaf" in data.keys():
                    tasks = [QStandardItem(task) for task in self.DEFAULT_TASKS]
                    parent_item.appendRows(tasks)
                    break
                key_item = QStandardItem(str(key))
                parent_item.appendRow(key_item)
                self.dict_to_tree_items(key_item, value)

    def set_tree_view(self):

        if self.creator.job_path:
            tasks = {}
            episodes = self.creator.get_settings().get("episodes", None)
            sequences = self.creator.get_settings().get("sequences", None)
            assets = self.creator.get_settings().get("assets", None)
            if episodes:
                tasks["episodes"] = episodes
            if sequences:
                tasks["sequences"] = sequences
            if assets:
                tasks["assets"] = assets

            self.model.clear()
            self.model.setHorizontalHeaderLabels(["Tasks"])
            root_item = self.model.invisibleRootItem()

            self.dict_to_tree_items(root_item, tasks)

            self.set_item_editable(root_item)
            self.browser.expandAll()
            self.browser.sortByColumn(0, QtCore.Qt.SortOrder.AscendingOrder)

    def set_item_editable(self, item):
        item.setEditable(False)
        # Recurse into children
        for row in range(item.rowCount()):
            child = item.child(row)
            self.set_item_editable(child)

    def namespace_from_browser(self):
        index = self.browser.currentIndex()
        if index.isValid():
            item = self.model.itemFromIndex(index)
            if item.text() in self.DEFAULT_TASKS:
                names = self._build_namespace(item)
                names.reverse()
                shot_path = "/".join(names)
                return shot_path

    def _update_usage(self):
        usage = shutil.disk_usage(self.creator.root_path)
        percentage = int(usage.used / usage.total * 100)

        free_gb = usage.free / (1024**3)
        self.usage_bar.setFormat(f"Free: {free_gb:.1f} GB  (%p%)")
        self.usage_bar.setValue(percentage)

    # --------------------------
    # Populate combos
    # --------------------------
    def populate_projects(self):
        def has_settings_file(path: Path) -> bool:
            try:
                return (path / self.SETTINGS_FILE).is_file()
            except PermissionError:
                return False

        self.proj_combo.clear()
        root = self.creator.root_path
        projects = [x.name for x in sorted(root.iterdir()) if has_settings_file(x)]
        self.proj_combo.addItems(projects)

    def populate_episodes(self):
        self.ep_combo.clear()
        if self.current_proj and self.is_episodic:
            episodes = self._load_settings().get("episodes", {})
            self.ep_combo.addItems(episodes.keys())

    def populate_sequences(self):
        self.seq_combo.clear()
        if not self.current_proj:
            return

        settings = self._load_settings()
        if self.is_episodic and self.ep_combo.count():
            sequences = settings.get("episodes", {}).get(
                self.ep_combo.currentText(), {}
            )
        else:
            sequences = settings.get("sequences", {})

        self.seq_combo.addItems(sequences.keys())

    # --------------------------
    # State handling
    # --------------------------
    def set_episodic_enabled(self):
        enabled = bool(self.is_episodic and self.current_proj)
        self.ep_combo.setEnabled(enabled)
        self.new_ep_btn.setEnabled(enabled)
        self.ep_lbl.setEnabled(enabled)
        if not enabled:
            self.ep_combo.clear()

    def set_current_project(self):
        if self.proj_combo.count() == 0:
            self.current_proj = None
            return

        self.current_proj = self.proj_combo.currentText()
        self.creator.job_path = self.creator.root_path / self.current_proj
        settings = self._load_settings()
        self.is_episodic = settings.get("episodic", False)
        self.set_episodic_enabled()

    def enable_launch(self):
        self.launch.setDisabled(True)
        index = self.browser.currentIndex()
        if index.isValid():
            item = self.model.itemFromIndex(index)
            if item.text() in self.DEFAULT_TASKS:
                self.launch.setDisabled(False)

    # --------------------------
    # Utility
    # --------------------------
    def set_validator(self):
        return self._name_validator

    @contextmanager
    def capture_stdout(self):
        """Temporarily capture all stdout output into a buffer."""
        buffer = io.StringIO()
        original_stdout = sys.stdout
        sys.stdout = buffer
        try:
            yield buffer
        finally:
            sys.stdout = original_stdout

    def run_dialog(self, dialog_cls, name_attr, on_accept):
        """
        Generic dialog runner:
        - Opens a dialog of type dialog_cls
        - Sets a validator on the specified name_attr line edit
        - Captures stdout while dialog runs
        - Runs on_accept callback if accepted
        - Appends captured output to log_browser
        """
        dialog = dialog_cls(self)
        getattr(dialog, name_attr).setValidator(self.set_validator())

        with self.capture_stdout() as buffer:
            if dialog.exec():
                on_accept(dialog)

        self.log_browser.append(buffer.getvalue())

    def launch_houdini(self):
        index = self.browser.currentIndex()

        if index.isValid():
            item = self.model.itemFromIndex(index)
            if item.text() in self.DEFAULT_TASKS:
                project_path = str(self.creator.job_path)
                shot_path = str(self.namespace_from_browser())
                os.environ["PROJECT_PATH"] = project_path
                os.environ["SHOT_PATH"] = f"{project_path}/{shot_path}/{item.text()}"
                os.environ["SHOT"] = "_".join(shot_path.split("/")[1:])
                subprocess.Popen(
                    ["gnome-terminal", "--", "bash", "-c", "houdini; exec bash"]
                )

    # =======================
    # Refactored dialog calls
    # =======================

    def show_project_dialog(self):
        def on_accept(dialog):
            text = dialog.project_name_lnEdit.text()
            self.creator.job_name = text
            self.creator.job_path = self.creator.root_path / text
            fps_val = dialog.fps_val_dspBox.value()
            episodic = dialog.episodic_radBtn.isChecked()

            self.creator.create_job(self.job_template, fps_val, episodic)
            self.populate_projects()
            self.current_proj = text
            index = self.proj_combo.findText(text, QtCore.Qt.MatchFlag.MatchFixedString)
            self.proj_combo.setCurrentIndex(index)
            self.set_episodic_enabled()

        self.run_dialog(ProjectDialog, "project_name_lnEdit", on_accept)

    def show_episode_dialog(self):
        def on_accept(dialog):
            text = dialog.episode_name_lnEdit.text()
            self.creator.create_episode(text)
            self.populate_episodes()
            index = self.ep_combo.findText(text, QtCore.Qt.MatchFlag.MatchFixedString)
            self.ep_combo.setCurrentIndex(index)
            self.set_tree_view()

        self.run_dialog(EpisodeDialog, "episode_name_lnEdit", on_accept)

    def show_asset_dialog(self):
        if not self.current_proj:
            return

        def on_accept(dialog):
            text = dialog.asset_name_lnEdit.text()
            start = dialog.start_frame_spBox.value()
            end = dialog.end_frame_spBox.value()
            frange = (start, end)
            asset_type = self.asset_cmbBox.currentText().lower()
            asset_args = (asset_type, text)

            self.creator.create_asset(asset_args, frange, self.component_template)
            self.set_tree_view()

        self.run_dialog(AssetDialog, "asset_name_lnEdit", on_accept)

    def show_sequence_dialog(self):
        def on_accept(dialog):
            ep_name = None if not self.is_episodic else self.ep_combo.currentText()
            text = dialog.sequence_name_lnEdit.text()
            self.creator.create_sequence(text, ep_name)
            self.populate_sequences()
            index = self.seq_combo.findText(text, QtCore.Qt.MatchFlag.MatchFixedString)
            self.seq_combo.setCurrentIndex(index)
            self.set_tree_view()

        self.run_dialog(SequenceDialog, "sequence_name_lnEdit", on_accept)

    def show_shot_dialog(self):
        def on_accept(dialog):
            ep_name = None if not self.is_episodic else self.ep_combo.currentText()
            seq_name = self.seq_cmbBox.currentText()
            text = dialog.shot_name_lnEdit.text()
            start = dialog.start_frame_spBox.value()
            end = dialog.end_frame_spBox.value()
            frange = (start, end)

            self.creator.create_shot(
                seq_name, text, frange, self.component_template, ep_name
            )
            self.set_tree_view()

        self.run_dialog(ShotDialog, "shot_name_lnEdit", on_accept)
