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

    def __init__(self) -> None:
        """Initialize the HIO dialog and set up project state."""
        super().__init__()

        # Init project settings + filesystem helpers
        self.sm = SettingsManager(self.PROJECT_PATH)
        self.settings = self.sm.load()
        self.fs = FilesystemManager()

        # Load environment context
        self.branch: str = os.environ.get("BRANCH", "main")
        self.shot: str | None = os.getenv("SHOT")
        self.shot_path: Path = Path(os.getenv("SHOT_PATH", "."))

        # Derived paths
        self.base_path: Path = self.shot_path / "houdini"
        self.branch_path: Path = self.base_path / self.branch

        # Component is assumed to be last folder in shot path
        self.component: str = self.shot_path.parts[-1]
        self.target_keys: list[str] = []

        # Load UI and setup
        self._load_ui()
        self._initial_load()
        self._setup_widgets()
        self._connect_signals()

        # Debug initialization state
        self.logger.debug(
            "HIO initialized with shot=%s, branch=%s, component=%s",
            self.shot,
            self.branch,
            self.component,
        )

    # ─────────────────────────────────────────────────────────────
    # UI Setup
    # ─────────────────────────────────────────────────────────────

    def _load_ui(self) -> None:
        """Load the .ui file and attach it to this dialog."""
        loader = QtUiTools.QUiLoader()
        ui_path = str(self.THIS_FOLDER / ".." / ".." / "ui/hio.ui")
        self.ui = loader.load(ui_path)

        # Assign widgets from UI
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

        # Layout integration
        self.setWindowTitle("Houdini I/O")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setLayout(layout)

        # Setup logger with QTextBrowser output
        self.logger = LoggerSetup(self.log_browser).get_logger()
        self.logger.debug("Logger initialized for log browser.")

        # Add icon to branch button
        self.ui.new_branch_btn.setIcon(
            QIcon(str(self.THIS_FOLDER / ".." / ".." / "ui/icons/network.svg"))
        )
        self.logger.debug("UI loaded from %s", ui_path)

    def _connect_signals(self) -> None:
        """Connect UI signals to internal slots."""
        self.branch_btn.clicked.connect(self._insert_new_branch)
        self.branch_combo.currentIndexChanged.connect(self._on_branch_changed)
        self.component_combo.currentTextChanged.connect(self._on_component_changed)
        self.save_as_btn.clicked.connect(self.save_as)
        self.version_tree.itemChanged.connect(self._on_comment_changed)
        self.task_tree.itemClicked.connect(self._on_task_clicked)
        self.load_latest.clicked.connect(self._load_latest_version)
        self.load_selected.clicked.connect(self._load_selected_version)
        self.debug.clicked.connect(self._on_debug_checked)
        self.logger.debug("Signals connected for branch/component/save actions.")

    def _initial_load(self) -> None:
        """Perform initial data population for the dialog."""
        self._set_shot_label()
        self._set_target_keys()
        self._update_version_label()
        self.logger.debug("Initial load complete with target_keys=%s", self.target_keys)

    def _setup_widgets(self) -> None:
        """Setup initial widget state."""
        self._branches_from_settings()
        self._set_component_combo()
        self._reload_version_tree()
        self._reload_task_tree()
        self.log_browser.setVisible(False)
        self.logger.debug("Branch + component combo boxes initialized")

    # ─────────────────────────────────────────────────────────────
    # Branch / Component Management
    # ─────────────────────────────────────────────────────────────

    def _on_branch_changed(self) -> None:
        """Handle branch change from combo box."""
        self.branch = self.branch_combo.currentText()
        self.branch_path = self.base_path / self.branch
        self._set_target_keys()
        self._update_version_label()
        self._reload_version_tree()
        self.logger.debug("Branch changed to %s", self.branch)

    def _on_component_changed(self) -> None:
        """Handle component change from combo box."""
        self.component = self.component_combo.currentText()

        # Replace last path part with selected component
        parts = list(self.shot_path.parts)
        parts[-1] = self.component
        self.shot_path = Path(*parts)

        # Reset base + branch path since component changed
        self.base_path = self.shot_path / "houdini"
        self.branch = "main"  # reset to main by default when switching component
        self.branch_path = self.base_path / self.branch
        self._set_target_keys()
        self._branches_from_settings()
        self._reload_version_tree()
        self.logger.debug(
            "Component changed to %s, shot_path updated to %s",
            self.component,
            self.shot_path,
        )

    def _insert_new_branch(self) -> None:
        """Prompt user for a new branch name and insert into combo box."""
        dialog = QInputDialog(self)
        dialog.setWindowTitle("New Branch")
        dialog.setLabelText("Enter a New Branch Name :")
        dialog.setTextValue("")

        # Add validation (alphanumeric + underscore)
        line_edit = dialog.findChild(QLineEdit)
        if line_edit:
            validator = QRegularExpressionValidator(
                QtCore.QRegularExpression(r"^[A-Za-z0-9_]+$")
            )
            line_edit.setValidator(validator)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_branch = dialog.textValue()
            if not new_branch:
                self.logger.debug("Branch creation cancelled (empty input)")
                return

            # Collect existing branches from combo
            items = [
                self.branch_combo.itemText(i) for i in range(self.branch_combo.count())
            ]

            if new_branch in items:
                self.logger.debug("Branch '%s' already exists, skipping", new_branch)
                return

            # Insert branch alphabetically (keeping main at top)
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

            # Select new branch
            index = self.branch_combo.findText(
                new_branch, QtCore.Qt.MatchFlag.MatchFixedString
            )
            self.branch_combo.setCurrentIndex(index)
            self.logger.debug("Inserted new branch '%s' into combo box", new_branch)

    def _init_branch_structure(self) -> None:
        """Initialize folder structure and settings for the current branch if not present."""
        if not self.branch_path.exists():
            template_path = (
                self.THIS_FOLDER / ".." / ".." / "templates/houdini_template.json"
            )
            houdini_template = self.sm.load_json(str(template_path))

            # Resolve + create folder structure from template
            paths = self.fs.resolve_paths(self.branch_path, houdini_template)
            self.fs.create_paths(paths)

            self._update_settings(self.settings, self.target_keys)
            self.logger.debug("Initialized branch structure for %s", self.branch_path)

    def _get_next_version(self, versions: dict) -> int:
        """Return next available version number from version keys (v1, v2, ...)."""
        version_numbers = [
            int(k.strip("v")) for k in versions if k.startswith("v") and k[1:].isdigit()
        ]
        next_v = max(version_numbers, default=0) + 1
        self.logger.debug("Next version resolved as v%s", next_v)
        return next_v

    def _get_file_timestamp(self, path: Path) -> tuple[str, str]:
        """Return (date, time) strings for the given file path."""
        stat = path.stat()
        ts = getattr(stat, "st_birthtime", stat.st_ctime)
        dt = datetime.fromtimestamp(ts)
        return dt.strftime("%d-%m-%Y"), dt.strftime("%H:%M:%S")

    def save_as(self):
        """Save current Houdini file with versioning and update settings."""
        self._init_branch_structure()

        # Compute new version key
        versions = self._get_nested_dict(self.target_keys) or {}
        new_version = f"v{str(self._get_next_version(versions))}"
        self.logger.debug("Preparing save for version %s", new_version)

        # Show warning on first version save
        if new_version == "v1":
            warning_ok = self.branch_warning_msg()
            if not warning_ok:
                self.logger.debug("Save cancelled at v1 warning dialog.")
                return

        # Metadata dictionary
        version_dict = {"Comments": "", "Date": "", "User": "", "Time": "", "Hip": ""}

        # Build save path
        hip_path = self.branch_path / "hip"
        filename = "_".join([self.shot, self.branch, self.component, getuser()])
        save_path = hip_path / f"{filename}_{new_version}{self.HIP_EXTENSION}"

        # Perform Houdini save
        self._set_globals()
        hou.hipFile.save(str(save_path))
        self.logger.debug("File saved to %s", save_path)

        # Update metadata with timestamp + user
        date, time = self._get_file_timestamp(save_path)
        version_dict.update(
            {"Date": date, "User": getuser(), "Time": time, "Hip": str(save_path)}
        )

        # Persist metadata into settings
        for k, v in version_dict.items():
            target_items = list(self.target_keys) + [new_version, k]
            self._update_settings(self.settings, target_items, v)

        # Update label + save settings
        self._update_version_label(new_version)
        self.sm.save(self.settings)
        self._reload_version_tree()
        self.logger.debug("Settings saved after version %s", new_version)

    def _load_version(self, version_key: str) -> None:
        """Load a specific version of the hip file."""

        def scene_event_callback(event_type):
            if event_type == hou.hipFileEventType.BeforeLoad:
                hou.setUpdateMode(hou.updateMode.Manual)

        versions = self._get_nested_dict(self.target_keys) or {}
        if not versions:
            return

        # Handle unsaved changes
        if hou.hipFile.hasUnsavedChanges() and not hou.hipFile.isNewFile():
            result = self.unsaved_changes_warning_msg()
            if result == "save":
                hou.hipFile.save()
            elif result is None:
                return

        hip_path = versions[version_key]["Hip"]

        # Temporarily attach callback if mode is checked
        if self.mode.isChecked():
            hou.hipFile.addEventCallback(scene_event_callback)

        hou.hipFile.load(hip_path, suppress_save_prompt=True)

        if scene_event_callback in hou.hipFile.eventCallbacks():
            hou.hipFile.removeEventCallback(scene_event_callback)

    def _load_latest_version(self) -> None:
        versions = self._get_nested_dict(self.target_keys) or {}
        if versions:
            latest = f"v{len(versions)}"
            self._load_version(latest)

    def _load_selected_version(self) -> None:
        versions = self._get_nested_dict(self.target_keys) or {}
        if versions:
            selected = self.version_tree.currentItem().text(0)
            self._load_version(selected)

    # ─────────────────────────────────────────────────────────────
    # Helper Methods
    # ─────────────────────────────────────────────────────────────
    def unsaved_changes_warning_msg(self):
        msg = QMessageBox(self)
        msg.setWindowTitle("Unsaved Changes")
        msg.setText(
            "This File Has Unsaved Changes, Do You Want to Save Before Loading New Scene?"
        )
        msg.setIcon(QMessageBox.Warning)

        # Use standard button combination
        msg.setStandardButtons(
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel
        )

        # Customize button text if needed
        msg.button(QMessageBox.Save).setText("Save and Open")
        msg.button(QMessageBox.Discard).setText("Discard and Open")

        # Set default button (highlighted)
        msg.setDefaultButton(QMessageBox.Save)

        result = msg.exec_()
        if result == QMessageBox.Save:
            return "save"
        if result == QMessageBox.Discard:
            return "discard"
        if result == QMessageBox.Cancel:
            return None

    def _update_version_label(self, version=None):
        """Update version label with next expected version."""
        if not version:
            versions = self._get_nested_dict(self.target_keys) or {}
            next_version = f"v{str(self._get_next_version(versions))}"
        else:
            next_version = f"v{int(version[1:]) + 1}"

        self.version_label.setText(next_version)
        self.logger.debug("Version label updated to %s", next_version)

    def branch_warning_msg(self):
        """Show confirmation dialog when starting version v1."""
        msg = QMessageBox(self)
        msg.setWindowTitle("New Branch Warning")
        msg.setText(f"Starting a New Branch → {self.branch}")
        msg.setIcon(QMessageBox.Warning)

        confirm_btn = msg.addButton("Confirm", QMessageBox.AcceptRole)
        msg.addButton("Cancel", QMessageBox.RejectRole)

        msg.exec_()
        confirmed = msg.clickedButton() == confirm_btn
        self.logger.debug("Branch warning dialog confirmed=%s", confirmed)
        return confirmed

    def _set_shot_label(self) -> None:
        """Set the shot label text."""
        self.shot_label.setText(self.shot)
        self.logger.debug("Shot label set to %s", self.shot)

    def _get_nested_dict(self, target_items: tuple[str, ...]) -> dict | None:
        """
        Traverse settings dict by path parts, return nested dict or None.

        Args:
            target_items (tuple): Path keys to traverse.

        Returns:
            dict | None: Nested dictionary if found, else None.
        """
        tmp_dict = self.settings
        for part in target_items:
            if not isinstance(tmp_dict, dict) or part not in tmp_dict:
                self.logger.debug("Nested dict lookup failed at part '%s'", part)
                return None
            tmp_dict = tmp_dict[part]
        self.logger.debug("Nested dict lookup succeeded for %s", target_items)
        return tmp_dict

    def _branches_from_settings(self) -> None:
        """Populate branch combo box from project settings."""
        branch_list = ["main"]
        target_dict = self._get_nested_dict(self.target_keys[:-1])
        if target_dict is not None:
            from_settings = list(target_dict)
            if "main" in from_settings:
                from_settings.remove("main")
            branch_list.extend(sorted(from_settings))
        self.branch_combo.clear()
        self.branch_combo.addItems(list(branch_list))

        index = self.branch_combo.findText(
            self.branch, QtCore.Qt.MatchFlag.MatchFixedString
        )
        self.branch_combo.setCurrentIndex(index)

        self.logger.debug("Branches loaded into combo box: %s", branch_list)

    def _set_component_combo(self):
        index = self.component_combo.findText(
            self.component, QtCore.Qt.MatchFlag.MatchFixedString
        )
        self.component_combo.setCurrentIndex(index)
        self.logger.debug("Component combo box set to %s", self.component)

    def _set_target_keys(self) -> None:
        """Set the project-relative target keys for branch navigation."""
        self.target_keys = self.branch_path.relative_to(self.PROJECT_PATH).parts
        self.logger.debug("Target keys set to %s", self.target_keys)

    def _update_settings(
        self,
        settings: dict,
        target_items: tuple[str, ...],
        leaf_value: object | None = None,
    ) -> None:
        """
        Update nested dictionary `settings` with target_items path.

        Args:
            settings (dict): The nested dict to update.
            target_items (tuple): Path parts used as nested keys.
            leaf_value (Any, optional): Final value to assign at the leaf.
        """
        if not target_items:
            return

        if leaf_value is None:
            leaf_value = {}

        key = target_items[0]

        if len(target_items) == 1:
            settings[key] = leaf_value
            self.logger.debug(
                "Updated settings at key=%s with value=%s", key, leaf_value
            )
            return

        next_dict = settings.setdefault(key, {})
        self._update_settings(next_dict, target_items[1:], leaf_value)

    def _set_globals(self):
        """Set SHOT_PATH + BRANCH in OS + Houdini environment."""

        os.environ["SHOT_PATH"] = str(self.shot_path)
        hou.putenv("SHOT_PATH", str(self.shot_path))
        hou.hscript(f'set -g SHOT_PATH = "{str(self.shot_path)}"')

        os.environ["BRANCH"] = str(self.branch)
        hou.putenv("BRANCH", str(self.branch))
        hou.hscript(f'set -g BRANCH = "{self.branch}"')

        self.logger.debug(
            "Environment updated: SHOT_PATH=%s, BRANCH=%s", self.shot_path, self.branch
        )

    def _reload_version_tree(self):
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

    def _get_item_hierarchy(self, item: QTreeWidgetItem) -> list[str]:
        """Return list of texts from item up to root parent."""
        hierarchy = []
        if item.childCount() > 0:
            return hierarchy
        while item is not None:
            hierarchy.append(item.text(0))
            item = item.parent()

        hierarchy.reverse()
        return hierarchy

    def _dict_to_tree_items(self, parent_item: QTreeWidgetItem, data: dict):
        if "leaf" in data:
            return
        for key, value in data.items():
            if isinstance(value, dict):
                item = QTreeWidgetItem([str(key)])
                parent_item.addChild(item)
                self._dict_to_tree_items(item, value)

    def _on_task_clicked(self, item: QTreeWidgetItem, _: int):
        path = self._get_item_hierarchy(item)
        if path:
            self.shot_path = self.PROJECT_PATH / Path(*path) / self.component
            self.shot = "_".join(path[1:])
            self._set_shot_label()
            self._on_component_changed()

    def _reload_task_tree(self):
        self.task_tree.setHeaderHidden(True)
        self.task_tree.clear()
        self._dict_to_tree_items(self.task_tree.invisibleRootItem(), self.settings)
        self.task_tree.expandAll()
        self.task_tree.resizeColumnToContents(0)

        # Add some padding (scrollbar, margins, etc.)
        width = self.task_tree.columnWidth(0) + self.task_tree.frameWidth() * 2 + 20
        self.task_tree.setFixedWidth(width)

    def populate_version_tree(self):
        expanded = False
        if self.version_tree.topLevelItemCount() > 0:
            top_item = self.version_tree.topLevelItem(0)
            expanded = top_item.isExpanded()

        self.version_tree.clear()

        versions = self._get_nested_dict(self.target_keys) or {}

        if not versions:
            return

        # Collect only version keys like v1, v2, v3...
        version_keys = [
            k for k in versions.keys() if k.startswith("v") and k[1:].isdigit()
        ]
        # Sort numerically by version number (latest first)
        version_keys.sort(key=lambda x: int(x[1:]), reverse=True)

        all_items = []

        for version in version_keys:
            version_data = versions.get(version, {})

            item = QTreeWidgetItem(
                [
                    version,
                    version_data.get("Comments", ""),
                    version_data.get("Date", ""),
                    version_data.get("User", ""),
                    version_data.get("Time", ""),
                ]
            )

            # Allow selection + editing
            item.setFlags(
                QtCore.Qt.ItemFlag.ItemIsEnabled
                | QtCore.Qt.ItemFlag.ItemIsSelectable
                | QtCore.Qt.ItemFlag.ItemIsEditable
            )

            all_items.append(item)

        if all_items:
            root_item = all_items[0]  # Latest version as root

            # Style it to look like a root
            font = root_item.font(0)
            font.setBold(True)
            font.setItalic(True)
            root_item.setFont(0, font)

            # Add to tree
            self.version_tree.addTopLevelItem(root_item)

            # Add others as children
            if len(all_items) > 1:
                root_item.addChildren(all_items[1:])
                if expanded:
                    root_item.setExpanded(True)

    def _on_comment_changed(self, item, column):
        """Handle when an item is changed."""
        if column == 1:  # Comments column
            version = item.text(0)
            new_comment = item.text(1)
            # Update your settings here
            self._update_version_comment(version, new_comment)

    def _update_version_comment(self, version, comment):
        """Update comment in settings."""

        # Build path to version comment
        comment_path = list(self.target_keys) + [version, "Comments"]
        self._update_settings(self.settings, comment_path, comment)
        self.sm.save(self.settings)

    def _on_debug_checked(self, checked):
        """Toggle debug log visibility and logging level."""
        self.log_browser.setVisible(checked)
        self.log_browser.clear()
        if checked:
            self.logger.setLevel(logging.DEBUG)
            self.logger.debug("Debug mode enabled.")
        else:
            self.logger.info("Debug mode disabled.")
            self.logger.setLevel(logging.INFO)


class SingleColumnEditDelegate(QStyledItemDelegate):
    def __init__(self, editable_column=1, parent=None):
        super().__init__(parent)
        self.editable_column = editable_column

    def createEditor(self, parent, option, index):
        """Only create editor for the specified column."""
        if index.column() == self.editable_column:
            return super().createEditor(parent, option, index)
        return None


def show() -> None:
    """Helper to launch HIO dialog inside Houdini."""
    dialog = HIO()
    dialog.setParent(hou.qt.mainWindow(), QtCore.Qt.Window)
    dialog.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
    dialog.show()
