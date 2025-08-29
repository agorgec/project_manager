import os
from pathlib import Path
from datetime import datetime
from getpass import getuser
from PySide6 import QtCore, QtWidgets, QtUiTools
from PySide6.QtGui import QIcon
from utils.setman import SettingsManager
from utils.fman import FilesystemManager
import hou


class MainUI(QtWidgets.QDialog):
    """
    Main dialog for Houdini I/O (HIO).

    This class manages:
        - Branch and component selection.
        - Houdini file save operations with versioning.
        - Synchronization of environment variables ($SHOT_PATH, $BRANCH).
        - Project settings stored via ProjectCreator.
    """

    HIP_EXTENSION = ".hiplc"
    COLUMNS = ["Versions", "Comments", "Date", "User", "Time"]
    PROJECT_PATH = Path(os.getenv("PROJECT_PATH"))

    def __init__(self):
        super().__init__()

        self.this_file = Path(__file__).parent

        # Init ProjectCreator settings
        self.settings = SettingsManager(self.PROJECT_PATH)
        self.fs = FilesystemManager()

        # Set initial shot + branch info from environment
        self.shot_path = Path(os.getenv("SHOT_PATH"))
        self.shot = os.getenv("SHOT")

        self.component = self.shot_path.parts[-1]
        self.branch = ""
        self.branch_path = None

        # Load Qt UI file
        self.load_ui()

        # UI setup
        self.update_widgets()
        self.init_attribs()
        self.connect_signals()

    # ─────────────────────────────────────────────────────────────
    # UI Setup
    # ─────────────────────────────────────────────────────────────

    def load_ui(self):
        """Load the .ui file and attach it to this dialog."""
        loader = QtUiTools.QUiLoader()
        ui_path = str(self.this_file.parent / "ui" / "hio.ui")
        self.ui = loader.load(ui_path)

        self.setWindowTitle("Houdini I/O")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setLayout(layout)

    def update_widgets(self):
        """Initialize icons and populate UI widgets with data."""
        self.ui.new_branch_btn.setIcon(
            QIcon(f"{self.this_file.parent}/ui/icons/network.svg")
        )
        self.update_component_combo()
        self.populate_branch_combo()
        self.setup_treeview()
        self.update_version_label()
        self.set_shot_label()

    def set_shot_label(self):
        self.ui.shot_name_lbl.setText(self.shot)

    def connect_signals(self):
        """Connect UI signals to their handlers."""
        self.ui.component_cmbBox.currentIndexChanged.connect(self._on_component_change)
        self.ui.new_branch_btn.clicked.connect(self._add_new_branch)
        self.ui.branch_cmbBox.currentIndexChanged.connect(self._on_branch_change)
        self.ui.save_as_btn.clicked.connect(self.save_as)
        self.ui.version_tree.itemChanged.connect(self._on_item_changed)
        self.ui.load_latest_btn.clicked.connect(self._load_latest_version)
        self.ui.load_selected_btn.clicked.connect(self._load_selected_version)

    def init_attribs(self):
        """Initialize internal attributes from UI state."""
        self.get_shot_path()
        self.branch = self.ui.branch_cmbBox.currentText()

    def setup_treeview(self):
        self.ui.version_tree.setColumnCount(5)
        self.ui.version_tree.setHeaderLabels(self.COLUMNS)

        header = self.ui.version_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)

        delegate = SingleColumnEditDelegate(editable_column=1)
        self.ui.version_tree.setItemDelegate(delegate)

        self.populate_version_tree()

        self.ui.version_tree.setRootIsDecorated(True)
        # self.ui.version_tree.expandAll()

    def update_version_label(self):
        self.get_branch_path()
        target_items = self.branch_path.relative_to(self.PROJECT_PATH).parts
        versions = self.get_nested_dict(target_items) or {}
        new_version = f"v{str(self._get_next_version(versions))}"

        self.ui.version_lbl.setText(new_version)

    def branch_warning_msg(self):
        msg = QtWidgets.QMessageBox(self)
        msg.setWindowTitle("New Branch Warning")
        msg.setText(f"Starting a New Branch → {self.branch}")
        msg.setIcon(QtWidgets.QMessageBox.Warning)

        confirm_btn = msg.addButton("Confirm", QtWidgets.QMessageBox.AcceptRole)
        msg.addButton("Cancel", QtWidgets.QMessageBox.RejectRole)

        msg.exec_()

        return msg.clickedButton() == confirm_btn

    def unsaved_changes_warning_msg(self):
        msg = QtWidgets.QMessageBox(self)
        msg.setWindowTitle("Unsaved Changes")
        msg.setText(
            "This File Has Unsaved Changes, Do You Want to Save Before Loading New Scene?"
        )
        msg.setIcon(QtWidgets.QMessageBox.Warning)
        msg.setWindowFlags(QtCore.Qt.Dialog | QtCore.Qt.CustomizeWindowHint)

        cancel_btn = msg.addButton("Cancel", QtWidgets.QMessageBox.DestructiveRole)
        save_btn = msg.addButton("Save and Open", QtWidgets.QMessageBox.AcceptRole)
        discard_btn = msg.addButton(
            "Discard and Open", QtWidgets.QMessageBox.RejectRole
        )

        msg.exec_()

        clicked = msg.clickedButton()

        if clicked == save_btn:
            return "save"
        if clicked == discard_btn:
            return "discard"
        if clicked == cancel_btn:
            return None

    # ─────────────────────────────────────────────────────────────
    # Component + Branch Management
    # ─────────────────────────────────────────────────────────────

    def update_component_combo(self):
        """Sync combo box with the last part of shot_path."""
        if not self.shot_path:
            return
        component = Path(self.shot_path).parts[-1]
        index = self.ui.component_cmbBox.findText(
            component, QtCore.Qt.MatchFlag.MatchFixedString
        )
        if index != -1:
            self.ui.component_cmbBox.setCurrentIndex(index)

    def _on_item_changed(self, item, column):
        """Handle when an item is changed."""
        if column == 1:  # Comments column
            version = item.text(0)
            new_comment = item.text(1)
            print(f"Comment updated for {version}: {new_comment}")
            # Update your settings here
            self._update_version_comment(version, new_comment)

    def _update_version_comment(self, version, comment):
        """Update comment in settings."""
        if not self.branch_path:
            return

        target_items = self.branch_path.relative_to(self.PROJECT_PATH).parts
        settings = self.settings.load()

        # Build path to version comment
        comment_path = list(target_items) + [version, "Comments"]
        self.update_settings(settings, comment_path, comment)
        self.settings.save(settings)

    def _on_component_change(self):
        """Triggered when component combo changes."""
        self.get_shot_path()
        self.populate_branch_combo()
        self.update_version_label()
        self.setup_treeview()

    def _add_new_branch(self):
        """Add a new branch via user input and insert into combo box."""
        new_branch, ok = QtWidgets.QInputDialog.getText(
            self, "New Branch", "Enter a New Branch Name : "
        )
        if ok and new_branch:
            # Gather all branches except "main"
            items = [
                self.ui.branch_cmbBox.itemText(i)
                for i in range(self.ui.branch_cmbBox.count())
                if self.ui.branch_cmbBox.itemText(i) != "main"
            ]

            if new_branch in items:
                return  # already exists

            # Keep "main" on top, others sorted
            items.append(new_branch)
            sorted_items = sorted(items)
            sorted_items.insert(0, "main")

            # Prevent signal spam during repopulation
            self.ui.branch_cmbBox.blockSignals(True)
            self.ui.branch_cmbBox.clear()
            self.ui.branch_cmbBox.addItems(sorted_items)
            self.ui.branch_cmbBox.blockSignals(False)

            # Select new branch
            index = self.ui.branch_cmbBox.findText(
                new_branch, QtCore.Qt.MatchFlag.MatchFixedString
            )
            self.ui.branch_cmbBox.setCurrentIndex(index)

    def _on_branch_change(self):
        """Triggered when branch combo changes."""
        self.branch = self.ui.branch_cmbBox.currentText()
        self.get_branch_path()
        self.update_version_label()
        self.setup_treeview()

    def populate_branch_combo(self):
        """Populate branch combo box with available branches from settings."""
        branches = []
        base_path = self.shot_path / "houdini"
        if base_path.exists():
            target_items = base_path.relative_to(self.PROJECT_PATH).parts
            nested = self.get_nested_dict(target_items)
            if nested:
                branches = list(nested.keys())
                if "main" in branches:
                    branches.remove("main")
                    branches = sorted(branches)

        branches.insert(0, "main")

        self.ui.branch_cmbBox.blockSignals(True)
        self.ui.branch_cmbBox.clear()
        self.ui.branch_cmbBox.addItems(branches)
        self.ui.branch_cmbBox.blockSignals(False)

        self.update_branch_combo()

    def populate_version_tree(self):
        top_item = self.ui.version_tree.topLevelItem(0)
        expanded = self.ui.version_tree.isItemExpanded(top_item) if top_item else False

        self.ui.version_tree.clear()
        self.get_branch_path()
        if not self.branch_path:
            return

        target_items = self.branch_path.relative_to(self.PROJECT_PATH).parts
        versions = self.get_nested_dict(target_items) or {}

        all_items = []
        for version_key in sorted(
            versions.keys(), key=lambda x: int(x[1:]), reverse=True
        ):
            if not version_key.startswith("v"):
                continue
            version_data = versions[version_key]
            if not isinstance(version_data, dict):
                continue

            item = QtWidgets.QTreeWidgetItem(
                [
                    version_key,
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
            self.ui.version_tree.addTopLevelItem(root_item)

            # Add others as children
            if len(all_items) > 1:
                root_item.addChildren(all_items[1:])
                if expanded:
                    root_item.setExpanded(True)

    # ─────────────────────────────────────────────────────────────
    # Environment Management
    # ─────────────────────────────────────────────────────────────

    def set_shot_path(self):
        """Set SHOT_PATH env var in OS + Houdini."""
        path = str(self.shot_path)
        os.environ["SHOT_PATH"] = path
        hou.putenv("SHOT_PATH", path)
        hou.hscript(f'set -g SHOT_PATH = "{path}"')

    def get_shot_path(self):
        """Rebuild shot path with selected component."""
        self.component = self.ui.component_cmbBox.currentText()
        parts = list(Path(self.shot_path).parts)
        if not parts:
            return
        parts[-1] = self.component
        self.shot_path = Path(*parts).resolve()

    def set_branch(self):
        """Set BRANCH env var in OS + Houdini."""
        os.environ["BRANCH"] = str(self.branch)
        hou.putenv("BRANCH", str(self.branch))
        hou.hscript(f'set -g BRANCH = "{self.branch}"')

    def get_branch(self):
        """Return current BRANCH from environment, or None."""
        return os.environ.get("BRANCH")

    def get_branch_path(self):
        self.get_shot_path()
        self.branch = self.ui.branch_cmbBox.currentText()
        self.branch_path = self.shot_path / "houdini" / self.branch

    def update_branch_combo(self):
        """Sync branch combo with environment variable if available."""
        branch = self.get_branch()
        if branch:
            index = self.ui.branch_cmbBox.findText(
                branch, QtCore.Qt.MatchFlag.MatchFixedString
            )
            if index != -1:
                self.ui.branch_cmbBox.setCurrentIndex(index)

    # ─────────────────────────────────────────────────────────────
    # Project / Version Management
    # ─────────────────────────────────────────────────────────────

    def _init_branch_structure(self, branch_path):
        """Initialize folder structure and settings for a branch if not present."""
        if not branch_path.exists():
            template_path = (
                self.this_file.parent / "templates" / "houdini_template.json"
            )
            houdini_template = self.settings.load_json(str(template_path))
            paths = self.fs.resolve_paths(branch_path, houdini_template)
            self.fs.create_paths(paths)

            target_items = branch_path.relative_to(self.PROJECT_PATH).parts
            settings = self.settings.load()
            self.update_settings(settings, target_items)
            self.settings.save(settings)

    def update_settings(self, settings, target_items, leaf_value=None):
        """
        Update nested dictionary `settings` with target_items path.

        Args:
            settings (dict): The nested dict to update.
            target_items (tuple): Path parts used as nested keys.
            leaf_value (any): Final value to assign at the leaf.
        """
        if not target_items:
            return

        if leaf_value is None:
            leaf_value = {}

        key = target_items[0]

        # If last key -> assign leaf value
        if len(target_items) == 1:
            settings[key] = leaf_value
            return

        # Otherwise, go deeper
        next_dict = settings.setdefault(key, {})
        self.update_settings(next_dict, target_items[1:], leaf_value)

    def get_nested_dict(self, target_items):
        """Traverse settings dict by path parts, return nested dict or None."""
        settings = self.settings.load()
        tmp_dict = settings
        for part in target_items:
            if not isinstance(tmp_dict, dict) or part not in tmp_dict:
                return None
            tmp_dict = tmp_dict[part]
        return tmp_dict

    def _get_next_version(self, versions: dict) -> int:
        """Return next available version number from version keys (v1, v2, ...)."""
        version_numbers = [
            int(k.strip("v")) for k in versions if k.startswith("v") and k[1:].isdigit()
        ]
        return max(version_numbers, default=0) + 1

    def _load_latest_version(self, versions: dict) -> None:
        def scene_event_callback(event_type):
            if event_type == hou.hipFileEventType.BeforeLoad:
                hou.setUpdateMode(hou.updateMode.Manual)

        target_items = self.branch_path.relative_to(self.PROJECT_PATH).parts
        versions = self.get_nested_dict(target_items) or {}
        if versions:
            if hou.hipFile.hasUnsavedChanges() and not hou.hipFile.isNewFile():
                result = self.unsaved_changes_warning_msg()
                if result == "save":
                    hou.hipFile.save()
                elif result == None:
                    return

            latest = f"v{len(versions)}"
            hip_path = versions[latest]["Hip"]
            if self.ui.mode_chBox.isChecked():
                hou.hipFile.addEventCallback(scene_event_callback)

            hou.hipFile.load(hip_path, suppress_save_prompt=True)
            if scene_event_callback in hou.hipFile.eventCallbacks():
                print("removing scene_event_callback")
                hou.hipFile.removeEventCallback(scene_event_callback)

    def _load_selected_version(self, versions: dict) -> None:
        def scene_event_callback(event_type):
            if event_type == hou.hipFileEventType.BeforeLoad:
                hou.setUpdateMode(hou.updateMode.Manual)

        target_items = self.branch_path.relative_to(self.PROJECT_PATH).parts
        versions = self.get_nested_dict(target_items) or {}
        if versions:
            if hou.hipFile.hasUnsavedChanges() and not hou.hipFile.isNewFile():
                result = self.unsaved_changes_warning_msg()
                if result == "save":
                    hou.hipFile.save()
                elif result == None:
                    return

            selected = self.ui.version_tree.currentItem().text(0)
            hip_path = versions[selected]["Hip"]
            if self.ui.mode_chBox.isChecked():
                hou.hipFile.addEventCallback(scene_event_callback)

            hou.hipFile.load(hip_path, suppress_save_prompt=True)
            if scene_event_callback in hou.hipFile.eventCallbacks():
                print("removing scene_event_callback")
                hou.hipFile.removeEventCallback(scene_event_callback)

    def _get_file_timestamp(self, path: Path) -> tuple[str, str]:
        """Return (date, time) strings for the given file path."""
        stat = path.stat()
        ts = getattr(stat, "st_birthtime", stat.st_ctime)
        dt = datetime.fromtimestamp(ts)
        return dt.strftime("%d-%m-%Y"), dt.strftime("%H:%M:%S")

    def save_as(self):
        """Save current Houdini file with versioning and update settings."""
        self.get_branch_path()
        self._init_branch_structure(self.branch_path)

        # Build filename and version
        target_items = self.branch_path.relative_to(self.PROJECT_PATH).parts
        versions = self.get_nested_dict(target_items) or {}
        new_version = f"v{str(self._get_next_version(versions))}"

        if new_version == "v1":
            if not self.branch_warning_msg():
                return

        version_dict = {
            "Comments": "",
            "Date": "",
            "User": "",
            "Time": "",
            "Hip": "",
        }

        hip_path = self.branch_path / "hip"
        filename = "_".join([self.shot, self.branch, self.component, getuser()])
        save_path = hip_path / f"{filename}_{new_version}{self.HIP_EXTENSION}"

        # Save file
        self.set_shot_path()
        self.set_branch()
        hou.hipFile.save(str(save_path))

        # Update metadata
        date, time = self._get_file_timestamp(save_path)
        version_dict.update(
            {"Date": date, "User": getuser(), "Time": time, "Hip": str(save_path)}
        )

        # Update project settings
        base_items = Path(*target_items) / new_version
        settings = self.settings.load()

        for k, v in version_dict.items():
            key_items = (base_items / k).parts
            self.update_settings(settings, key_items, v)

        self.settings.save(settings)
        self.update_version_label()
        self.setup_treeview()


def show():
    """Helper to launch dialog inside Houdini."""
    dialog = MainUI()
    dialog.setParent(hou.qt.mainWindow(), QtCore.Qt.Window)
    dialog.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
    dialog.show()


class SingleColumnEditDelegate(QtWidgets.QStyledItemDelegate):
    def __init__(self, editable_column=1, parent=None):
        super().__init__(parent)
        self.editable_column = editable_column

    def createEditor(self, parent, option, index):
        """Only create editor for the specified column."""
        if index.column() == self.editable_column:
            return super().createEditor(parent, option, index)
        return None
