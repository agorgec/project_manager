"""
HIO Qt Dialog (UI Layer)

This module provides the PySide6 dialog for Houdini I/O (HIO).
Responsibilities:
  - Build and wire the Qt interface.
  - Display versions, branches, and components.
  - Handle user input and delegate operations to HIOManager.
  - Log to the integrated QTextBrowser via LoggerSetup.
"""

import logging
from pathlib import Path

from PySide6.QtWidgets import (
    QVBoxLayout,
    QDialog,
    QInputDialog,
    QLineEdit,
    QHeaderView,
    QTreeWidgetItem,
    QStyledItemDelegate,
)
from PySide6 import QtCore, QtUiTools
from PySide6.QtGui import QIcon, QRegularExpressionValidator

from utils.logger import LoggerSetup
from utils.theme import load_stylesheet
from hio.hioman import HIOManager

import hou


class HIO(QDialog):
    """
    Houdini I/O main dialog (UI layer).

    This dialog binds Qt widgets to HIOManager logic.
    Focus areas:
      - Version tree display & inline comment editing.
      - Branch and component selection.
      - Debug log visibility toggling.
    """

    COLUMNS: list[str] = ["Versions", "Comments", "Date", "User", "Time"]

    # ------------------------------------------------------------------
    # Initialization
    # ------------------------------------------------------------------
    def __init__(self) -> None:
        """Initialize the dialog and set up widgets/signals."""
        super().__init__()
        self._load_ui()
        self._initial_load()
        self._setup_widgets()
        self._connect_signals()

    # ------------------------------------------------------------------
    # UI Loading / Wiring
    # ------------------------------------------------------------------
    def _load_ui(self) -> None:
        """Load the Qt .ui file, attach widgets, set up logger and manager."""
        loader = QtUiTools.QUiLoader()
        this_folder = Path(__file__).parent
        ui_path = str(this_folder / ".." / ".." / "ui/hio.ui")
        self.ui = loader.load(ui_path)

        self.setWindowTitle("Houdini I/O")
        self.setStyleSheet(load_stylesheet())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setLayout(layout)

        # QTextBrowser logger
        self.logger = LoggerSetup(self.ui.log_browser).get_logger()
        self.logger.debug("UI loaded and logger initialized from %s", ui_path)

        # Core logic
        self.hio = HIOManager()

        # Optional icon for branch button
        try:
            icon_path = this_folder / ".." / ".." / "ui/icons/network.svg"
            self.ui.branch_btn.setIcon(QIcon(str(icon_path)))
        except Exception:
            self.logger.debug("Could not set icon for branch button")

    def _connect_signals(self) -> None:
        """Connect widget signals to handlers."""
        self.ui.branch_btn.clicked.connect(self._insert_new_branch)
        self.ui.branch_combo.currentIndexChanged.connect(self._on_branch_changed)
        self.ui.comp_combo.currentTextChanged.connect(self._on_component_changed)
        self.ui.save_as_btn.clicked.connect(self.save_as)
        self.ui.version_tree.itemChanged.connect(self._on_comment_changed)
        self.ui.task_tree.itemClicked.connect(self._on_task_clicked)
        self.ui.latest_btn.clicked.connect(self._load_latest_version)
        self.ui.selected_btn.clicked.connect(self._load_selected_version)
        self.ui.debug.clicked.connect(self._on_debug_checked)
        self.logger.debug("Signals connected for UI widgets")

    def _initial_load(self) -> None:
        """Populate initial values from environment + settings into the UI."""
        self._set_shot_label()
        self.hio.set_target_keys()
        self._update_version_label()
        self.logger.debug(
            "Initial UI values populated: target_keys=%s", self.hio.target_keys
        )

    def _setup_widgets(self) -> None:
        """Configure headers, delegates, and load initial data into widgets."""
        # Version tree header/columns
        self.ui.version_tree.setColumnCount(len(self.COLUMNS))
        self.ui.version_tree.setHeaderLabels(self.COLUMNS)

        header = self.ui.version_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)

        # Only the Comments column is editable
        delegate = SingleColumnEditDelegate(editable_column=1)
        self.ui.version_tree.setItemDelegate(delegate)

        # Hide debug browser until enabled
        self.ui.log_browser.setVisible(False)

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
        """Handle branch selection change."""
        self.hio.branch = self.ui.branch_combo.currentText()
        self.hio.branch_path = self.hio.shot_path / "houdini" / self.hio.branch
        self.hio.set_target_keys()
        self._update_version_label()
        self._reload_version_tree()
        self.logger.debug(
            "Branch changed: %s - branch_path=%s", self.hio.branch, self.hio.branch_path
        )

    def _on_component_changed(self) -> None:
        """Handle component selection change."""
        self.hio.component = self.ui.comp_combo.currentText()

        # Replace last part of shot_path with the selected component
        parts = list(self.hio.shot_path.parts)
        if parts:
            parts[-1] = self.hio.component
            self.hio.shot_path = Path(*parts)

        # Reset to main branch when switching component
        self.hio.branch = "main"
        self.hio.branch_path = self.hio.shot_path / "houdini" / self.hio.branch

        self.hio.set_target_keys()
        self._branches_from_settings()
        self._reload_version_tree()
        self._update_version_label()
        self.logger.debug(
            "Component changed: %s - shot_path=%s",
            self.hio.component,
            self.hio.shot_path,
        )

    def _insert_new_branch(self) -> None:
        """
        Prompt for a new branch name and insert it into the combo box.

        Input validation: only alphanumeric + underscore.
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

            # Existing items
            items = [
                self.ui.branch_combo.itemText(i)
                for i in range(self.ui.branch_combo.count())
            ]
            if new_branch in items:
                self.logger.debug("Branch '%s' already exists", new_branch)
                return

            # Insert alphabetically (keeping 'main' at index 0)
            self.ui.branch_combo.blockSignals(True)
            inserted = False
            for i in range(1, self.ui.branch_combo.count()):
                if new_branch.lower() < self.ui.branch_combo.itemText(i).lower():
                    self.ui.branch_combo.insertItem(i, new_branch)
                    inserted = True
                    break
            if not inserted:
                self.ui.branch_combo.addItem(new_branch)
            self.ui.branch_combo.blockSignals(False)

            idx = self.ui.branch_combo.findText(
                new_branch, QtCore.Qt.MatchFlag.MatchFixedString
            )
            self.ui.branch_combo.setCurrentIndex(idx)
            self.logger.debug("Inserted new branch '%s' at index %s", new_branch, idx)

    # ------------------------------------------------------------------
    # Version Management
    # ------------------------------------------------------------------
    def save_as(self) -> None:
        """Save the current Houdini session as a new version and refresh UI."""
        self.hio.quick_save()
        self._reload_version_tree()
        self._update_version_label()
        self.logger.debug("Save completed, version tree + label updated")

    def _load_latest_version(self) -> None:
        """Load the latest version (highest numeric vN)."""
        mode_checked = getattr(self.ui, "mode", None)
        mode = bool(mode_checked.isChecked()) if mode_checked else True
        self.hio.quick_load(mode)
        self.logger.debug("Requested quick load (latest), mode=%s", mode)

    def _load_selected_version(self) -> None:
        """Load whichever version is currently selected in the version tree."""
        current = self.ui.version_tree.currentItem()
        if not current:
            self.logger.debug("No version selected (load_selected)")
            return
        version_key = current.text(0)
        mode_checked = getattr(self.ui, "mode", None)
        mode = bool(mode_checked.isChecked()) if mode_checked else True
        self.hio.load_version(version_key, mode)
        self.logger.debug("Requested load for %s, mode=%s", version_key, mode)

    # ------------------------------------------------------------------
    # Labels / Display
    # ------------------------------------------------------------------
    def _update_version_label(self, version: str | None = None) -> None:
        """
        Set the label that shows the *next* version number.

        If `version` is provided (e.g. 'v2') the label will show 'v3'.
        Otherwise it computes from current settings.
        """
        if not version:
            versions = self.hio.get_nested_dict(self.hio.target_keys) or {}
            next_version = f"v{str(self.hio.get_next_version(versions))}"
        else:
            try:
                next_version = f"v{int(version[1:]) + 1}"
            except Exception:
                next_version = version
        self.ui.version_lbl.setText(next_version)
        self.logger.debug("Version label set to %s", next_version)

    def _set_shot_label(self) -> None:
        """Update the shot label widget from manager state."""
        self.ui.shot_lbl.setText(self.hio.shot or "Unknown")
        self.logger.debug("Shot label updated: %s", self.hio.shot)

    # ------------------------------------------------------------------
    # Branch list / Component list builders
    # ------------------------------------------------------------------
    def _branches_from_settings(self) -> None:
        """Populate branch combo box from settings (keeps 'main' first)."""
        branch_list = ["main"]
        target_dict = self.hio.get_nested_dict(self.hio.target_keys[:-1])
        if target_dict is not None:
            from_settings = list(target_dict)
            if "main" in from_settings:
                from_settings.remove("main")
            branch_list.extend(sorted(from_settings))

        self.ui.branch_combo.clear()
        self.ui.branch_combo.addItems(branch_list)

        index = self.ui.branch_combo.findText(
            self.hio.branch, QtCore.Qt.MatchFlag.MatchFixedString
        )
        if index >= 0:
            self.ui.branch_combo.setCurrentIndex(index)

        self.logger.debug("Branches loaded: %s", branch_list)

    def _set_component_combo(self) -> None:
        """Set the component combo to the current component if present."""
        idx = self.ui.comp_combo.findText(
            self.hio.component, QtCore.Qt.MatchFlag.MatchFixedString
        )
        if idx >= 0:
            self.ui.comp_combo.setCurrentIndex(idx)
        self.logger.debug(
            "Component combo set to %s (index=%s)",
            self.hio.component,
            idx if "idx" in locals() else None,
        )

    # ------------------------------------------------------------------
    # Tree helpers: tasks + versions
    # ------------------------------------------------------------------
    def _reload_version_tree(self) -> None:
        """Configure and repopulate the version tree UI."""
        self.ui.version_tree.setColumnCount(5)
        self.ui.version_tree.setHeaderLabels(self.COLUMNS)

        header = self.ui.version_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)

        delegate = SingleColumnEditDelegate(editable_column=1)
        self.ui.version_tree.setItemDelegate(delegate)

        try:
            self.hio.reload()  # pick up versions saved by other sessions
        except Exception:
            self.logger.exception("Could not reload settings")
        self.populate_version_tree()

        self.ui.version_tree.setRootIsDecorated(True)
        self.ui.version_tree.expandAll()
        self.logger.debug("Version tree reloaded")

    def _get_item_hierarchy(self, item: QTreeWidgetItem) -> list[str]:
        """
        Return list of `text(0)` from root → ... → item.
        Returns [] unless the item is a shot, asset or sequence (sequences
        have their own multi-shot tasks).
        """
        hierarchy: list[str] = []
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole) not in (
            "shot",
            "asset",
            "sequence",
        ):
            return hierarchy
        while item is not None:
            hierarchy.append(item.text(0))
            item = item.parent()
        hierarchy.reverse()
        return hierarchy

    # Top-level settings sections shown in the task tree
    TREE_SECTIONS = ("episodes", "sequences", "assets")

    def _dict_to_tree_items(
        self, parent_item: QTreeWidgetItem, data: dict, top: bool = True
    ) -> None:
        """
        Recursively populate a QTreeWidget from a nested dict structure.

        Below the top-level sections only items with a user_role (episode,
        sequence, shot, asset_type, asset) are shown, so the versions HIO saves
        for a sequence task (sq010/lighting/houdini/...) never appear as
        children of the sequence.
        """
        if "leaf" in data:
            return
        for key, value in data.items():
            if not isinstance(value, dict):
                continue
            if top and key not in self.TREE_SECTIONS:
                continue
            if not top and not value.get("user_role"):
                continue
            if isinstance(value, dict):
                item = QTreeWidgetItem([str(key)])
                user_role = value.get("user_role") if isinstance(value, dict) else None
                if user_role:
                    item.setData(0, QtCore.Qt.ItemDataRole.UserRole, user_role)
                parent_item.addChild(item)
                self._dict_to_tree_items(item, value, top=False)

    def _on_task_clicked(self, item: QTreeWidgetItem, _: int) -> None:
        """Handle user clicking on a task in the left tree (sets shot/component)."""
        path = self._get_item_hierarchy(item)
        if path:
            self.hio.shot_path = (
                self.hio.PROJECT_PATH / Path(*path) / self.hio.component
            )
            self.hio.shot = "_".join(path[1:]) if len(path) > 1 else path[0]
            # "sequence" for multi-shot tasks, otherwise "shot"/"asset"
            self.hio.task_level = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
            if self.hio.task_level == "sequence":
                self.hio.seq = self.hio.shot
            elif self.hio.task_level == "shot":
                self.hio.seq = "_".join(path[1:-1])
            self._set_shot_label()
            self._on_component_changed()
            self.hio._set_globals()  # keep $SHOT_PATH/$TASK_LEVEL/$SEQ/$SHOT in step
            self.logger.debug(
                "Task clicked, shot_path=%s, shot=%s, level=%s",
                self.hio.shot_path,
                self.hio.shot,
                self.hio.task_level,
            )

    def _reload_task_tree(self) -> None:
        """Rebuild the tasks tree from settings and adjust width."""
        self.ui.task_tree.setHeaderHidden(True)
        self.ui.task_tree.clear()
        self._dict_to_tree_items(
            self.ui.task_tree.invisibleRootItem(), self.hio.settings
        )
        self.ui.task_tree.expandAll()
        self.ui.task_tree.resizeColumnToContents(0)

        # Resize widget to content width + some padding
        width = (
            self.ui.task_tree.columnWidth(0) + self.ui.task_tree.frameWidth() * 2 + 20
        )
        self.ui.task_tree.setFixedWidth(width)
        self.logger.debug("Task tree reloaded and resized (width=%s)", width)

    def populate_version_tree(self) -> None:
        """
        Populate the version tree from settings (versions under the target keys).

        Creates a single top-level "Versions" node and adds version rows beneath,
        sorted newest → oldest. Comments column is editable via delegate.
        """
        # Preserve expanded state if possible
        expanded = False
        if self.ui.version_tree.topLevelItemCount() > 0:
            top_item = self.ui.version_tree.topLevelItem(0)
            expanded = top_item.isExpanded()

        self.ui.version_tree.clear()

        versions = self.hio.get_nested_dict(self.hio.target_keys) or {}
        if not versions:
            self.logger.debug(
                "No version entries found for target_keys=%s", self.hio.target_keys
            )
            return

        # Gather valid version keys (vN) and sort descending
        version_keys = [
            k for k in versions.keys() if k.startswith("v") and k[1:].isdigit()
        ]
        version_keys.sort(key=lambda x: int(x[1:]), reverse=True)

        all_items: list[QTreeWidgetItem] = []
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

        # Root node to group versions
        root_item = QTreeWidgetItem(["Versions"])
        root_item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)

        # Style root
        font = root_item.font(0)
        font.setBold(True)
        font.setItalic(True)
        root_item.setFont(0, font)

        # Add children (already newest → oldest)
        root_item.addChildren(all_items)
        self.ui.version_tree.addTopLevelItem(root_item)

        if expanded:
            root_item.setExpanded(True)
        else:
            self.ui.version_tree.expandAll()

        # Auto-resize first column; second column stretches
        self.ui.version_tree.resizeColumnToContents(0)
        self.logger.debug("Version tree populated with %d versions", len(all_items))

    # ------------------------------------------------------------------
    # Comment updates
    # ------------------------------------------------------------------
    def _on_comment_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """Persist comment changes when a version row is edited."""
        if column != 1:  # Comments column
            return
        version = item.text(0)
        new_comment = item.text(1)
        self.hio.update_version_comment(version, new_comment)
        self.logger.debug("Comment changed for %s: %s", version, new_comment)

    # ------------------------------------------------------------------
    # Debug toggle
    # ------------------------------------------------------------------
    def _on_debug_checked(self, checked: bool) -> None:
        """Toggle visibility of the log browser and logger level."""
        self.ui.log_browser.setVisible(checked)
        self.ui.log_browser.clear()
        if checked:
            self.logger.setLevel(logging.DEBUG)
            self.logger.debug("Debug mode enabled")
        else:
            self.logger.info("Debug mode disabled")
            self.logger.setLevel(logging.INFO)


class SingleColumnEditDelegate(QStyledItemDelegate):
    """Delegate that only allows editing in a single column (e.g. Comments)."""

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
    # Free the dialog (and its log handler) when it is closed
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True)
    dialog.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
    dialog.show()
