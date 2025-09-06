import os
import logging
from pathlib import Path
from datetime import datetime
from getpass import getuser

from PySide6.QtWidgets import (
    QLabel,
    QVBoxLayout,
    QDialog,
    QComboBox,
    QInputDialog,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QMessageBox,
    QHeaderView,
    QTreeWidget,
    QTreeWidgetItem,
    QStyledItemDelegate,
    QCheckBox,
)
from PySide6 import QtCore, QtUiTools
from PySide6.QtGui import QIcon, QRegularExpressionValidator

from utils.setman import SettingsManager
from utils.fman import FilesystemManager
from utils.logger import LoggerSetup

import hou


class HIO(QDialog):
    """
    Main dialog for Houdini I/O (HIO).

    Responsibilities:
    -----------------
    - Manage branch and component selection.
    - Handle Houdini file save operations with versioning.
    - Sync environment variables ($SHOT_PATH, $BRANCH).
    - Store and update project settings.
    """

    HIP_EXTENSION: str = ".hiplc"
    COLUMNS: list[str] = ["Versions", "Comments", "Date", "User", "Time"]
    PROJECT_PATH: Path = Path(os.getenv("PROJECT_PATH", "."))
    THIS_FOLDER: Path = Path(__file__).parent

    # ------------------------------------------------------------------
    # Initialization
    # ------------------------------------------------------------------
    def __init__(self) -> None:
        """Initialize the HIO dialog and prepare internal state."""
        super().__init__()

        # Settings + helpers
        self.sm = SettingsManager(self.PROJECT_PATH)
        self.settings = self.sm.load()
        self.fs = FilesystemManager()

        # Environment / context
        self.branch: str = os.environ.get("BRANCH", "main")
        self.shot: str | None = os.getenv("SHOT")
        self.shot_path: Path = Path(os.getenv("SHOT_PATH", "."))

        # Derived paths
        self.base_path: Path = self.shot_path / "houdini"
        self.branch_path: Path = self.base_path / self.branch

        # Component is assumed to be last folder in shot path
        self.component: str = (
            self.shot_path.parts[-1] if len(self.shot_path.parts) > 0 else ""
        )
        self.target_keys: list[str] = []

        # Build UI and wire up
        self._load_ui()
        self._initial_load()
        self._setup_widgets()
        self._connect_signals()

        self.logger.debug(
            "HIO initialized with shot=%s, branch=%s, component=%s",
            self.shot,
            self.branch,
            self.component,
        )

    # ------------------------------------------------------------------
    # UI Loading / Wiring
    # ------------------------------------------------------------------
    def _load_ui(self) -> None:
        """Load the Qt .ui file and attach widgets.

        This method also initializes the module logger so other methods
        can safely call `self.logger.debug()`.
        """
        loader = QtUiTools.QUiLoader()
        ui_path = str(self.THIS_FOLDER / ".." / ".." / "ui/hio.ui")
        self.ui = loader.load(ui_path)

        # Map UI widgets to attributes (typed for clarity)
        self.shot_label: QLabel = self.ui.findChild(QLabel, "shot_name_lbl")
        self.version_label: QLabel = self.ui.findChild(QLabel, "version_lbl")

        self.version_tree: QTreeWidget = self.ui.findChild(QTreeWidget, "version_tree")
        self.task_tree: QTreeWidget = self.ui.findChild(QTreeWidget, "task_tree")

        self.branch_combo: QComboBox = self.ui.findChild(QComboBox, "branch_cmbBox")
        self.component_combo: QComboBox = self.ui.findChild(QComboBox, "comp_cmbBox")

        self.branch_btn: QPushButton = self.ui.findChild(QPushButton, "new_branch_btn")
        self.save_as_btn: QPushButton = self.ui.findChild(QPushButton, "save_as_btn")
        self.load_latest: QPushButton = self.ui.findChild(QPushButton, "latest_btn")
        self.load_selected: QPushButton = self.ui.findChild(QPushButton, "selected_btn")

        self.mode: QCheckBox = self.ui.findChild(QCheckBox, "mode_chBox")
        self.debug: QCheckBox = self.ui.findChild(QCheckBox, "debug_chBox")

        self.log_browser: QTextBrowser = self.ui.findChild(QTextBrowser, "log_browser")

        # Place .ui inside this dialog
        self.setWindowTitle("Houdini I/O")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setLayout(layout)

        # Logger that writes to QTextBrowser (provided by utils.logger)
        self.logger = LoggerSetup(self.log_browser).get_logger()
        self.logger.debug("UI loaded and logger initialized from %s", ui_path)

        # Add icon to the branch button (visual affordance)
        try:
            icon_path = self.THIS_FOLDER / ".." / ".." / "ui/icons/network.svg"
            self.ui.new_branch_btn.setIcon(QIcon(str(icon_path)))
        except Exception:
            self.logger.debug("Could not set icon for new_branch_btn")

    def _connect_signals(self) -> None:
        """Connect widget signals to local handler methods."""
        self.branch_btn.clicked.connect(self._insert_new_branch)
        self.branch_combo.currentIndexChanged.connect(self._on_branch_changed)
        self.component_combo.currentTextChanged.connect(self._on_component_changed)
        self.save_as_btn.clicked.connect(self.save_as)
        self.version_tree.itemChanged.connect(self._on_comment_changed)
        self.task_tree.itemClicked.connect(self._on_task_clicked)
        self.load_latest.clicked.connect(self._load_latest_version)
        self.load_selected.clicked.connect(self._load_selected_version)
        self.debug.clicked.connect(self._on_debug_checked)
        self.logger.debug("Signals connected for UI widgets")

    def _initial_load(self) -> None:
        """Populate initial values from environment + settings into the UI."""
        self._set_shot_label()
        self._set_target_keys()
        self._update_version_label()
        self.logger.debug(
            "Initial UI values populated: target_keys=%s", self.target_keys
        )

    def _setup_widgets(self) -> None:
        """Tweak widget properties (headers, delegates, sizes)."""
        # Configure version tree columns
        self.version_tree.setColumnCount(len(self.COLUMNS))
        self.version_tree.setHeaderLabels(self.COLUMNS)

        header = self.version_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)

        # Delegate that only allows editing for column 1 (comments)
        delegate = SingleColumnEditDelegate(editable_column=1)
        self.version_tree.setItemDelegate(delegate)

        # Initially hide debug log
        self.log_browser.setVisible(False)

        # Populate combos and trees
        self._branches_from_settings()
        self._set_component_combo()
        self._reload_version_tree()
        self._reload_task_tree()

        self.logger.debug("Widgets set up and initial data loaded")

    # ------------------------------------------------------------------
    # Branch / Component Management
    # ------------------------------------------------------------------
    def _on_branch_changed(self) -> None:
        """Called when the branch combo selection changes."""
        self.branch = self.branch_combo.currentText()
        self.branch_path = self.base_path / self.branch
        self._set_target_keys()
        self._update_version_label()
        self._reload_version_tree()
        self.logger.debug(
            "Branch changed: %s - branch_path=%s", self.branch, self.branch_path
        )

    def _on_component_changed(self) -> None:
        """Called when the component selection changes."""
        self.component = self.component_combo.currentText()

        # Replace last part of shot_path with selected component
        parts = list(self.shot_path.parts)
        if parts:
            parts[-1] = self.component
            self.shot_path = Path(*parts)

        # Reset branch to main when switching component
        self.base_path = self.shot_path / "houdini"
        self.branch = "main"
        self.branch_path = self.base_path / self.branch

        self._set_target_keys()
        self._branches_from_settings()
        self._reload_version_tree()
        self.logger.debug(
            "Component changed: %s - shot_path=%s", self.component, self.shot_path
        )

    def _insert_new_branch(self) -> None:
        """Prompt for a new branch name and insert it into the combo box.

        The input accepts only alphanumeric and underscore characters.
        """
        dialog = QInputDialog(self)
        dialog.setWindowTitle("New Branch")
        dialog.setLabelText("Enter a New Branch Name :")
        dialog.setTextValue("")

        line_edit = dialog.findChild(QLineEdit)
        if line_edit:
            validator = QRegularExpressionValidator(
                QtCore.QRegularExpression(r"^[A-Za-z0-9_]+$")
            )
            line_edit.setValidator(validator)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_branch = dialog.textValue()
            if not new_branch:
                self.logger.debug("Branch creation cancelled (empty)")
                return

            items = [
                self.branch_combo.itemText(i) for i in range(self.branch_combo.count())
            ]
            if new_branch in items:
                self.logger.debug("Branch '%s' already exists", new_branch)
                return

            # Insert alphabetically but keep 'main' at index 0
            self.branch_combo.blockSignals(True)
            inserted = False
            for i in range(1, self.branch_combo.count()):
                if new_branch.lower() < self.branch_combo.itemText(i).lower():
                    self.branch_combo.insertItem(i, new_branch)
                    inserted = True
                    break
            if not inserted:
                self.branch_combo.addItem(new_branch)
            self.branch_combo.blockSignals(False)

            idx = self.branch_combo.findText(
                new_branch, QtCore.Qt.MatchFlag.MatchFixedString
            )
            self.branch_combo.setCurrentIndex(idx)
            self.logger.debug("Inserted new branch '%s' at index %s", new_branch, idx)

    def _init_branch_structure(self) -> None:
        """Create filesystem layout for a branch from template if it doesn't exist."""
        if not self.branch_path.exists():
            template_path = (
                self.THIS_FOLDER / ".." / ".." / "templates/houdini_template.json"
            )
            houdini_template = self.sm.load_json(str(template_path))

            paths = self.fs.resolve_paths(self.branch_path, houdini_template)
            self.fs.create_paths(paths)

            self._update_settings(self.settings, self.target_keys)
            self.logger.debug("Branch structure initialized at %s", self.branch_path)

    # ------------------------------------------------------------------
    # Version Management
    # ------------------------------------------------------------------
    def _get_next_version(self, versions: dict) -> int:
        """Compute next version number from a versions mapping.

        Expects keys like 'v1', 'v2', ...
        """
        version_numbers = [
            int(k.lstrip("v"))
            for k in versions
            if k.startswith("v") and k[1:].isdigit()
        ]
        next_v = max(version_numbers, default=0) + 1
        self.logger.debug("Computed next version: v%s", next_v)
        return next_v

    def _get_file_timestamp(self, path: Path) -> tuple[str, str]:
        """Return (date, time) for given file path based on creation or ctime."""
        stat = path.stat()
        ts = getattr(stat, "st_birthtime", stat.st_ctime)
        dt = datetime.fromtimestamp(ts)
        return dt.strftime("%d-%m-%Y"), dt.strftime("%H:%M:%S")

    def save_as(self):
        """Save the current Houdini session to a new version file and update metadata."""
        self._init_branch_structure()

        versions = self._get_nested_dict(self.target_keys) or {}
        new_version = f"v{str(self._get_next_version(versions))}"
        self.logger.debug("Preparing to save new version: %s", new_version)

        if new_version == "v1":
            if not self.branch_warning_msg():
                self.logger.debug("User cancelled first save to v1")
                return

        # Prepare metadata
        version_dict = {"Comments": "", "Date": "", "User": "", "Time": "", "Hip": ""}

        hip_path = self.branch_path / "hip"
        filename = "_".join(
            [self.shot or "unknown", self.branch, self.component or "comp", getuser()]
        )
        save_path = hip_path / f"{filename}_{new_version}{self.HIP_EXTENSION}"

        # Ensure directory exists
        os.makedirs(hip_path, exist_ok=True)

        # Save the hip file
        self._set_globals()
        hou.hipFile.save(str(save_path))
        self.logger.debug("Saved hip file to %s", save_path)

        date, time = self._get_file_timestamp(save_path)
        version_dict.update(
            {"Date": date, "User": getuser(), "Time": time, "Hip": str(save_path)}
        )

        # Persist into settings
        for k, v in version_dict.items():
            target_items = list(self.target_keys) + [new_version, k]
            self._update_settings(self.settings, target_items, v)

        # Refresh UI + persist settings
        self._update_version_label(new_version)
        self.sm.save(self.settings)
        self._reload_version_tree()
        self.logger.debug("New version %s saved and settings updated", new_version)

    def _load_version(self, version_key: str) -> None:
        """Load a specific version from disk (by version key like 'v2')."""

        def scene_event_callback(event_type):
            if event_type == hou.hipFileEventType.BeforeLoad:
                hou.setUpdateMode(hou.updateMode.Manual)

        versions = self._get_nested_dict(self.target_keys) or {}
        if not versions:
            self.logger.debug("No versions available to load")
            return

        # Check unsaved changes
        if hou.hipFile.hasUnsavedChanges() and not hou.hipFile.isNewFile():
            result = self.unsaved_changes_warning_msg()
            if result == "save":
                hou.hipFile.save()
            elif result is None:
                self.logger.debug("Load cancelled due to unsaved changes")
                return

        hip_path = versions.get(version_key, {}).get("Hip")
        if not hip_path:
            self.logger.debug(
                "Requested version key %s not found in settings", version_key
            )
            return

        # Optionally attach callback to change update mode before load
        if self.mode.isChecked():
            hou.hipFile.addEventCallback(scene_event_callback)

        hou.hipFile.load(hip_path, suppress_save_prompt=True)
        self.logger.debug("Loaded version %s from %s", version_key, hip_path)

        if scene_event_callback in hou.hipFile.eventCallbacks():
            hou.hipFile.removeEventCallback(scene_event_callback)

    def _load_latest_version(self) -> None:
        """Load the latest version (highest numeric vN)."""
        versions = self._get_nested_dict(self.target_keys) or {}
        if not versions:
            self.logger.debug("No versions to load (latest)")
            return
        latest = (
            f"v{len([k for k in versions if k.startswith('v') and k[1:].isdigit()])}"
        )
        self._load_version(latest)

    def _load_selected_version(self) -> None:
        """Load whichever version is currently selected in the tree."""
        current = self.version_tree.currentItem()
        if not current:
            self.logger.debug("No version selected (load_selected)")
            return
        version_key = current.text(0)
        self._load_version(version_key)

    # ------------------------------------------------------------------
    # Dialogs / Messages
    # ------------------------------------------------------------------
    def unsaved_changes_warning_msg(self):
        """Prompt the user when unsaved changes exist before loading a scene.

        Returns:
            'save' | 'discard' | None
        """
        msg = QMessageBox(self)
        msg.setWindowTitle("Unsaved Changes")
        msg.setText(
            "This File Has Unsaved Changes, Do You Want to Save Before Loading New Scene?"
        )
        msg.setIcon(QMessageBox.Warning)
        msg.setStandardButtons(
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel
        )

        msg.button(QMessageBox.Save).setText("Save and Open")
        msg.button(QMessageBox.Discard).setText("Discard and Open")
        msg.setDefaultButton(QMessageBox.Save)

        result = msg.exec_()
        if result == QMessageBox.Save:
            self.logger.debug("Unsaved changes dialog: save")
            return "save"
        if result == QMessageBox.Discard:
            self.logger.debug("Unsaved changes dialog: discard")
            return "discard"
        self.logger.debug("Unsaved changes dialog: cancel")
        return None

    def _update_version_label(self, version=None):
        """Set the label that shows the next version number.

        If `version` is provided (e.g. 'v2') the label will show the next one (v3).
        """
        if not version:
            versions = self._get_nested_dict(self.target_keys) or {}
            next_version = f"v{str(self._get_next_version(versions))}"
        else:
            try:
                next_version = f"v{int(version[1:]) + 1}"
            except Exception:
                next_version = version
        self.version_label.setText(next_version)
        self.logger.debug("Version label set to %s", next_version)

    def branch_warning_msg(self):
        """Show a warning when creating the first version in a branch.

        Returns True if the user confirmed, False otherwise.
        """
        msg = QMessageBox(self)
        msg.setWindowTitle("New Branch Warning")
        msg.setText(f"Starting a New Branch → {self.branch}")
        msg.setIcon(QMessageBox.Warning)

        confirm_btn = msg.addButton("Confirm", QMessageBox.AcceptRole)
        msg.addButton("Cancel", QMessageBox.RejectRole)

        msg.exec_()
        confirmed = msg.clickedButton() == confirm_btn
        self.logger.debug("Branch warning confirmed=%s", confirmed)
        return confirmed

    # ------------------------------------------------------------------
    # Helpers: settings tree traversal / updates
    # ------------------------------------------------------------------
    def _set_shot_label(self) -> None:
        """Update the shot label widget from internal shot state."""
        self.shot_label.setText(self.shot or "Unknown")
        self.logger.debug("Shot label updated: %s", self.shot)

    def _get_nested_dict(self, target_items: tuple[str, ...]) -> dict | None:
        """Traverse the loaded settings using the provided path (tuple of keys).

        Returns nested dict if present, otherwise None.
        """
        tmp_dict = self.settings
        for part in target_items:
            if not isinstance(tmp_dict, dict) or part not in tmp_dict:
                self.logger.debug("Nested dict lookup failed at '%s'", part)
                return None
            tmp_dict = tmp_dict[part]
        self.logger.debug("Nested dict lookup succeeded for %s", target_items)
        return tmp_dict

    def _branches_from_settings(self) -> None:
        """Populate branch combo box from settings (keeps 'main' first)."""
        branch_list = ["main"]
        target_dict = self._get_nested_dict(self.target_keys[:-1])
        if target_dict is not None:
            from_settings = list(target_dict)
            if "main" in from_settings:
                from_settings.remove("main")
            branch_list.extend(sorted(from_settings))
        self.branch_combo.clear()
        self.branch_combo.addItems(branch_list)

        index = self.branch_combo.findText(
            self.branch, QtCore.Qt.MatchFlag.MatchFixedString
        )
        if index >= 0:
            self.branch_combo.setCurrentIndex(index)
        self.logger.debug("Branches loaded: %s", branch_list)

    def _set_component_combo(self) -> None:
        """Set the component combo to current component if present."""
        idx = self.component_combo.findText(
            self.component, QtCore.Qt.MatchFlag.MatchFixedString
        )
        if idx >= 0:
            self.component_combo.setCurrentIndex(idx)
        self.logger.debug(
            "Component combo set to %s (index=%s)",
            self.component,
            idx if "idx" in locals() else None,
        )

    def _set_target_keys(self) -> None:
        """Set the target_keys path parts used to locate versions in settings."""
        try:
            self.target_keys = self.branch_path.relative_to(self.PROJECT_PATH).parts
        except Exception:
            self.target_keys = tuple()
        self.logger.debug("Target keys set to %s", self.target_keys)

    def _update_settings(
        self,
        settings: dict,
        target_items: tuple[str, ...],
        leaf_value: object | None = None,
    ) -> None:
        """Write a value into the nested settings dict, creating intermediate dicts as needed."""
        if not target_items:
            return
        if leaf_value is None:
            leaf_value = {}

        key = target_items[0]
        if len(target_items) == 1:
            settings[key] = leaf_value
            self.logger.debug("Settings updated: %s = %s", key, leaf_value)
            return

        next_dict = settings.setdefault(key, {})
        self._update_settings(next_dict, target_items[1:], leaf_value)

    def _set_globals(self) -> None:
        """Propagate shot + branch into OS and Houdini environment."""
        os.environ["SHOT_PATH"] = str(self.shot_path)
        hou.putenv("SHOT_PATH", str(self.shot_path))
        hou.hscript(f'set -g SHOT_PATH = "{str(self.shot_path)}"')

        os.environ["BRANCH"] = str(self.branch)
        hou.putenv("BRANCH", str(self.branch))
        hou.hscript(f'set -g BRANCH = "{self.branch}"')

        self.logger.debug(
            "Environment set: SHOT_PATH=%s BRANCH=%s", self.shot_path, self.branch
        )

    # ------------------------------------------------------------------
    # Tree helpers: tasks + versions
    # ------------------------------------------------------------------
    def _reload_version_tree(self) -> None:
        """Configure and repopulate the version tree UI."""
        self.version_tree.setColumnCount(5)
        self.version_tree.setHeaderLabels(self.COLUMNS)

        header = self.version_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)

        delegate = SingleColumnEditDelegate(editable_column=1)
        self.version_tree.setItemDelegate(delegate)
        self.populate_version_tree()

        self.version_tree.setRootIsDecorated(True)
        self.version_tree.expandAll()
        self.logger.debug("Version tree reloaded")

    def _get_item_hierarchy(self, item: QTreeWidgetItem) -> list[str]:
        """Return list of `text(0)` from root -> ... -> item.

        Returns an empty list if the item has children (we only want leaf selections).
        """
        hierarchy = []
        # don't accept clicks on non-leaf items
        if item.childCount() > 0:
            return hierarchy
        while item is not None:
            hierarchy.append(item.text(0))
            item = item.parent()
        hierarchy.reverse()
        return hierarchy

    def _dict_to_tree_items(self, parent_item: QTreeWidgetItem, data: dict) -> None:
        """Recursively populate a QTreeWidget from a nested dict structure."""
        if "leaf" in data:
            return
        for key, value in data.items():
            if isinstance(value, dict):
                item = QTreeWidgetItem([str(key)])
                parent_item.addChild(item)
                self._dict_to_tree_items(item, value)

    def _on_task_clicked(self, item: QTreeWidgetItem, _: int) -> None:
        """Handle user clicking on a task in the left tree (sets shot/component)."""
        path = self._get_item_hierarchy(item)
        if path:
            self.shot_path = self.PROJECT_PATH / Path(*path) / self.component
            self.shot = "_".join(path[1:]) if len(path) > 1 else path[0]
            self._set_shot_label()
            self._on_component_changed()
            self.logger.debug(
                "Task clicked, shot_path=%s, shot=%s", self.shot_path, self.shot
            )

    def _reload_task_tree(self) -> None:
        """Rebuild the tasks tree from self.settings and adjust width."""
        self.task_tree.setHeaderHidden(True)
        self.task_tree.clear()
        self._dict_to_tree_items(self.task_tree.invisibleRootItem(), self.settings)
        self.task_tree.expandAll()
        self.task_tree.resizeColumnToContents(0)

        # Resize widget to content width + padding
        width = self.task_tree.columnWidth(0) + self.task_tree.frameWidth() * 2 + 20
        self.task_tree.setFixedWidth(width)
        self.logger.debug("Task tree reloaded and resized (width=%s)", width)

    def populate_version_tree(self) -> None:
        """Populate the version tree from settings (versions under the target keys).

        This function creates a single top-level "Versions" node and adds
        version entries as children, sorted newest -> oldest.
        """
        expanded = False
        if self.version_tree.topLevelItemCount() > 0:
            top_item = self.version_tree.topLevelItem(0)
            expanded = top_item.isExpanded()

        self.version_tree.clear()

        versions = self._get_nested_dict(self.target_keys) or {}
        if not versions:
            self.logger.debug(
                "No version entries found for target_keys=%s", self.target_keys
            )
            return

        # collect and sort valid version keys (vN)
        version_keys = [
            k for k in versions.keys() if k.startswith("v") and k[1:].isdigit()
        ]
        version_keys.sort(key=lambda x: int(x[1:]), reverse=True)

        # build list of QTreeWidgetItem instances for versions
        all_items = []
        for version in version_keys:
            version_data = versions.get(version, {}) or {}
            item = QTreeWidgetItem(
                [
                    version,
                    version_data.get("Comments", ""),
                    version_data.get("Date", ""),
                    version_data.get("User", ""),
                    version_data.get("Time", ""),
                ]
            )
            item.setFlags(
                QtCore.Qt.ItemFlag.ItemIsEnabled
                | QtCore.Qt.ItemFlag.ItemIsSelectable
                | QtCore.Qt.ItemFlag.ItemIsEditable
            )
            all_items.append(item)

        if not all_items:
            self.logger.debug("No version items to add to tree")
            return

        # Latest version shown as first child under a 'Versions' root
        root_item = QTreeWidgetItem(["Versions"])
        root_item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)

        # Add all version items as children under the root
        root_item.addChildren(all_items)

        # style root to stand out
        font = root_item.font(0)
        font.setBold(True)
        font.setItalic(True)
        root_item.setFont(0, font)

        self.version_tree.addTopLevelItem(root_item)

        if expanded:
            root_item.setExpanded(True)
        else:
            self.version_tree.expandAll()

        # Auto-resize comment column to take remaining space
        self.version_tree.resizeColumnToContents(0)
        self.logger.debug("Version tree populated with %d versions", len(all_items))

    # ------------------------------------------------------------------
    # Comment updates
    # ------------------------------------------------------------------
    def _on_comment_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """Called when a tree item is edited; persist comment changes."""
        if column != 1:  # comments column
            return
        version = item.text(0)
        new_comment = item.text(1)
        self._update_version_comment(version, new_comment)
        self.logger.debug("Comment changed for %s: %s", version, new_comment)

    def _update_version_comment(self, version, comment) -> None:
        """Persist the comment text for a version into settings and save."""
        comment_path = list(self.target_keys) + [version, "Comments"]
        self._update_settings(self.settings, comment_path, comment)
        self.sm.save(self.settings)
        self.logger.debug("Saved comment for %s to settings", version)

    # ------------------------------------------------------------------
    # Debug toggle
    # ------------------------------------------------------------------
    def _on_debug_checked(self, checked: bool) -> None:
        """Toggle visibility of the log browser and logger level."""
        self.log_browser.setVisible(checked)
        self.log_browser.clear()
        if checked:
            self.logger.setLevel(logging.DEBUG)
            self.logger.debug("Debug mode enabled")
        else:
            self.logger.info("Debug mode disabled")
            self.logger.setLevel(logging.INFO)


class SingleColumnEditDelegate(QStyledItemDelegate):
    """Delegate that only allows editing in a single column (comments column)."""

    def __init__(self, editable_column=1, parent=None):
        super().__init__(parent)
        self.editable_column = editable_column

    def createEditor(self, parent, option, index):
        """Only create an editor for the configured column."""
        if index.column() == self.editable_column:
            return super().createEditor(parent, option, index)
        return None


def show() -> None:
    """Show the HIO dialog inside Houdini's Qt main window."""
    dialog = HIO()
    dialog.setParent(hou.qt.mainWindow(), QtCore.Qt.Window)
    dialog.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
    dialog.show()
