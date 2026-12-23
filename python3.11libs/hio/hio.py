"""
HIO Qt Dialog (UI Layer)

This module provides the PySide6 dialog for Houdini I/O (HIO).
Responsibilities:
  - Build and wire the Qt interface.
  - Display versions, branches, and components.
  - Handle user input and delegate operations to HIOManager.
  - Log to the integrated QTextBrowser via LoggerSetup.
"""

import json
import os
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
    QMessageBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTabBar,
    QWidget,
    QSizePolicy,
)
from PySide6 import QtCore, QtUiTools
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QRegularExpressionValidator

from utils.logger import LoggerSetup
from utils.theme import icon_path, load_fonts, load_stylesheet, mono_font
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

    # Version table: comment (column 1) is editable; column 4 keeps the raw
    # time for sorting/tooltips and is hidden
    COLUMNS: list[str] = ["VERSION", "COMMENT", "BY", "SAVED", "TIME"]
    TABS = [("SHOTS", ("episodes", "sequences")), ("ASSETS", ("assets",)), ("SETS", ("sets",))]
    KIND_LABELS = {"shot": "Shot", "sequence": "Sequence", "asset": "Asset", "set": "Set"}
    GROUP_LABELS = {"episodes": "Episodes", "sequences": "Sequences", "assets": "Assets", "sets": "Sets"}
    ROLE_ICONS = {"episode": "folder.svg", "sequence": "sequence.svg", "shot": "shot.svg",
                  "asset_type": "folder.svg", "asset": "asset.svg", "set": "set.svg"}
    HOME_COLOR = "#ff8a1f"
    MUTED_COLOR = "#8a8a90"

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
        load_fonts(QFontDatabase)  # bundled fonts, if any (falls back to system fonts)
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
        self._build_layout()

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
        self.ui.load_crash_btn.clicked.connect(self._load_crash)
        self.ui.version_tree.itemDoubleClicked.connect(self._on_version_double_clicked)
        self.ui.version_tree.itemSelectionChanged.connect(self._update_buttons)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.search.textChanged.connect(self._filter_tree)
        self.home_btn.clicked.connect(self._go_home)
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
        # Kept on self: the view does not own its delegate
        self._comment_delegate = SingleColumnEditDelegate(editable_column=1, parent=self)
        self.ui.version_tree.setItemDelegate(self._comment_delegate)

        # Hide debug browser until enabled
        self.ui.log_browser.setVisible(False)

        # Populate combos and trees. hio.ui's task list is the shot one;
        # assets and sets swap in their own (see _level_tasks)
        self._shot_tasks = [
            self.ui.comp_combo.itemText(i) for i in range(self.ui.comp_combo.count())
        ]
        self._branches_from_settings()
        self._set_component_combo()
        self._reload_version_tree()
        self._reload_task_tree()
        self._select_current()
        self._set_shot_label()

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
        self._set_shot_label()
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
        # Browsing only: the session's variables move with a save or load
        self._set_shot_label()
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
        """
        Save the current Houdini session as a new version and refresh UI.

        Saving into another task than the hip's own asks first; an asset or
        set hip cannot be saved into another kind of task (see
        HIOManager.save_check).
        """
        verdict, message = self.hio.save_check()
        if verdict == "block":
            QMessageBox.warning(self, "Cannot save here", message)
            self.logger.info("Save blocked: %s", message.replace("\n", " "))
            return
        if verdict == "warn":
            answer = QMessageBox.question(
                self, "Save into another task", message,
                QMessageBox.Save | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Save:
                self.logger.debug("Save into another task cancelled")
                return
        comment = self.comment_edit.text().strip()
        self.hio.quick_save(comment)
        self.comment_edit.clear()
        self._reload_task_tree()          # the home task may have moved
        self._set_shot_label()
        self._reload_version_tree()
        self._update_version_label()
        self.logger.debug("Save completed, version tree + label updated")

    def _load_latest_version(self) -> None:
        """Load the latest version (highest numeric vN)."""
        mode_checked = getattr(self.ui, "mode", None)
        mode = bool(mode_checked.isChecked()) if mode_checked else True
        self.hio.quick_load(mode)
        self._after_load()
        self.logger.debug("Requested quick load (latest), mode=%s", mode)

    def _after_load(self) -> None:
        """A load may move the session: re-mark the scene's task in the
        tree and the open version in the table."""
        selected = self.ui.version_tree.currentItem()
        key = selected.data(0, QtCore.Qt.ItemDataRole.UserRole) if selected else None
        self._reload_task_tree()
        self._select_current()
        self._set_shot_label()
        self._reload_version_tree()
        for i in range(self.ui.version_tree.topLevelItemCount()):
            item = self.ui.version_tree.topLevelItem(i)
            if key and item.data(0, QtCore.Qt.ItemDataRole.UserRole) == key:
                self.ui.version_tree.setCurrentItem(item)

    def _load_selected_version(self) -> None:
        """Load whichever version is currently selected in the version tree."""
        current = self.ui.version_tree.currentItem()
        if not current:
            self.logger.debug("No version selected (load_selected)")
            return
        version_key = current.data(0, QtCore.Qt.ItemDataRole.UserRole) or current.text(0).split()[0]
        mode_checked = getattr(self.ui, "mode", None)
        mode = bool(mode_checked.isChecked()) if mode_checked else True
        self.hio.load_version(version_key, mode)
        self._after_load()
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
        """Header: breadcrumb, name and tags of the task HIO shows, and the
        browsing banner when that is not the open scene's own task."""
        try:
            parts = Path(self.hio.shot_path).relative_to(self.hio.PROJECT_PATH).parts
        except ValueError:
            parts = ()
        item_parts = list(parts[:-1])
        if item_parts:
            crumbs = [self.GROUP_LABELS.get(item_parts[0], item_parts[0])] + item_parts[1:-1]
            self.breadcrumb.setText("  ›  ".join(crumbs))
            self.ui.shot_lbl.setText(item_parts[-1])
        else:
            self.breadcrumb.setText("")
            self.ui.shot_lbl.setText(self.hio.shot or "Unknown")
        level = self.hio.task_level or ""
        self.kind_chip.setText(self.KIND_LABELS.get(level, level.title()))
        self.kind_chip.setProperty("tone", level)
        self.kind_chip.style().unpolish(self.kind_chip)
        self.kind_chip.style().polish(self.kind_chip)
        self.kind_chip.setVisible(bool(level))
        self.name_chip.setText(self.hio.shot or "")
        self.name_chip.setToolTip("Hip files are named after this")

        home = self.hio.home_path()
        browsing = home is not None and not self.hio.is_home()
        self.banner.setVisible(browsing)
        if browsing:
            self.banner_lbl.setText(
                f"BROWSING  {self.hio.describe()}   ·   your scene belongs to "
                f"{self.hio.describe(home)}. Saving here asks first.")
        self.setWindowTitle(f"HIO  ·  {self.hio.describe()}")
        self.logger.debug("Header updated: %s", self.hio.describe())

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

        if self.hio.branch and self.hio.branch not in branch_list:
            branch_list.append(self.hio.branch)      # new branch, nothing saved yet

        # Only shows the current branch: without the block, refilling the
        # list would switch HIO to its first entry (main)
        blocked = self.ui.branch_combo.blockSignals(True)
        try:
            self.ui.branch_combo.clear()
            self.ui.branch_combo.addItems(branch_list)
            self.ui.branch_combo.setCurrentIndex(
                branch_list.index(self.hio.branch) if self.hio.branch else 0)
        finally:
            self.ui.branch_combo.blockSignals(blocked)

        self.logger.debug("Branches loaded: %s", branch_list)

    # Task lists that differ from the shot one, by task level
    LEVEL_TEMPLATES = {"asset": "asset_template.json", "set": "set_template.json"}

    def _level_tasks(self, level: str | None) -> list[str]:
        """
        Task names for a task level: assets (model, lookdev, rig...) and sets
        (layout, lighting) from their templates, shots and sequences from
        hio.ui's list.
        """
        name = self.LEVEL_TEMPLATES.get(level or "")
        if name:
            path = Path(__file__).parent / ".." / ".." / "templates" / name
            try:
                return list(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                self.logger.debug("No task list at %s", path)
        return list(getattr(self, "_shot_tasks", []))

    def _fill_task_combo(self) -> None:
        """Show the current task level's tasks in the task combo. If the
        current task is not one of them, the first task is selected."""
        tasks = self._level_tasks(self.hio.task_level)
        current = [self.ui.comp_combo.itemText(i) for i in range(self.ui.comp_combo.count())]
        if not tasks or tasks == current:
            return
        self.ui.comp_combo.blockSignals(True)
        self.ui.comp_combo.clear()
        self.ui.comp_combo.addItems(tasks)
        if self.hio.component in tasks:
            self.ui.comp_combo.setCurrentText(self.hio.component)
        self.ui.comp_combo.blockSignals(False)
        self.logger.debug("Task combo for %s: %s", self.hio.task_level, tasks)

    def _set_component_combo(self) -> None:
        """Set the component combo to the current component if present.
        Asset and set sessions list their own tasks."""
        self._fill_task_combo()
        # Shows HIO's task; as a user's pick it would reset the branch to main
        blocked = self.ui.comp_combo.blockSignals(True)
        idx = self.ui.comp_combo.findText(
            self.hio.component, QtCore.Qt.MatchFlag.MatchFixedString
        )
        if idx < 0 and self.hio.component:
            # Tasks not in hio.ui's list (e.g. an asset's "model") are added
            self.ui.comp_combo.insertItem(0, self.hio.component)
            idx = 0
        if idx >= 0:
            self.ui.comp_combo.setCurrentIndex(idx)
        self.ui.comp_combo.blockSignals(blocked)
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

        # Kept on self: the view does not own its delegate
        self._comment_delegate = SingleColumnEditDelegate(editable_column=1, parent=self)
        self.ui.version_tree.setItemDelegate(self._comment_delegate)

        try:
            self.hio.reload()  # pick up versions saved by other sessions
        except Exception:
            self.logger.exception("Could not reload settings")
        self.populate_version_tree()

        self.ui.version_tree.setRootIsDecorated(False)
        self.ui.version_tree.setColumnHidden(4, True)
        header = self.ui.version_tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.logger.debug("Version tree reloaded")

    def _get_item_hierarchy(self, item: QTreeWidgetItem) -> list[str]:
        """
        Return list of `text(0)` from root → ... → item.
        Returns [] unless the item is a shot, asset, set or sequence
        (sequences have their own multi-shot tasks).
        """
        hierarchy: list[str] = []
        if item.data(0, QtCore.Qt.ItemDataRole.UserRole) not in (
            "shot",
            "asset",
            "sequence",
            "set",
        ):
            return hierarchy
        while item is not None:
            hierarchy.append(item.text(0))
            item = item.parent()
        hierarchy.reverse()
        return hierarchy

    # Top-level settings sections shown in the task tree
    TREE_SECTIONS = ("episodes", "sequences", "sets", "assets")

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
        if data.get("leaf") is True:         # not an item named "leaf"
            return
        for key, value in data.items():
            if not isinstance(value, dict):
                continue
            if top and key not in self.TREE_SECTIONS:
                continue
            if not top and not value.get("user_role"):
                continue
            if isinstance(value, dict):
                item = QTreeWidgetItem([str(key), ""])
                user_role = value.get("user_role") if isinstance(value, dict) else None
                if user_role:
                    item.setData(0, QtCore.Qt.ItemDataRole.UserRole, user_role)
                    icon = self.ROLE_ICONS.get(user_role)
                    if icon:
                        item.setIcon(0, QIcon(icon_path(icon)))
                frange = value.get("frange")
                if user_role == "shot" and isinstance(frange, (list, tuple)) and len(frange) == 2:
                    item.setText(1, f"{frange[0]}-{frange[1]}")
                parent_item.addChild(item)
                self._dict_to_tree_items(item, value, top=False)
                if user_role in ("sequence", "episode", "asset_type") and item.childCount():
                    kind = {"sequence": "shot", "episode": "seq", "asset_type": ""}[user_role]
                    item.setText(1, f"{item.childCount()} {kind}".strip() + ("s" if kind and item.childCount() != 1 else ""))
                item.setFont(1, self._mono_small)
                item.setForeground(1, QColor(self.MUTED_COLOR))

    def _on_task_clicked(self, item: QTreeWidgetItem, _: int) -> None:
        """Handle user clicking on a task in the left tree (sets shot/component)."""
        path = self._get_item_hierarchy(item)
        if path:
            self.hio.shot_path = (
                self.hio.PROJECT_PATH / Path(*path) / self.hio.component
            )
            self.hio.shot = "_".join(path[1:]) if len(path) > 1 else path[0]
            # "sequence" for multi-shot tasks, otherwise "shot"/"asset"/"set"
            self.hio.task_level = item.data(0, QtCore.Qt.ItemDataRole.UserRole)
            if self.hio.task_level == "sequence":
                self.hio.seq = self.hio.shot
            elif self.hio.task_level == "shot":
                self.hio.seq = "_".join(path[1:-1])
            elif self.hio.task_level == "set":
                # Same $SHOT the launcher gives a set task, e.g. set_forest
                self.hio.shot = f"set_{path[-1]}"
            # Assets and sets have their own tasks
            self._fill_task_combo()
            self._set_shot_label()
            self._on_component_changed()
            # Browsing only: the session's variables move with a save or load
            self.logger.debug(
                "Task clicked, shot_path=%s, shot=%s, level=%s",
                self.hio.shot_path,
                self.hio.shot,
                self.hio.task_level,
            )

    def _reload_task_tree(self) -> None:
        """Rebuild the project tree from settings: one tab per group (shots,
        assets, sets), the open scene's own task marked in orange."""
        tree = self.ui.task_tree
        tree.setHeaderHidden(True)
        tree.setColumnCount(2)
        # The root index points into the old items: reset it before clearing
        tree.setRootIndex(QtCore.QModelIndex())
        tree.clear()
        self._dict_to_tree_items(tree.invisibleRootItem(), self.hio.settings)
        tree.expandAll()
        header = tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 84)
        self._mark_home()
        self._apply_tab_root()
        self._filter_tree(self.search.text())
        self.logger.debug("Task tree reloaded")

    # ------------------------------------------------------------------
    # Tree: tabs, search, home task
    # ------------------------------------------------------------------
    def _section_item(self, keys) -> QTreeWidgetItem | None:
        root = self.ui.task_tree.invisibleRootItem()
        for key in keys:
            for i in range(root.childCount()):
                if root.child(i).text(0) == key:
                    return root.child(i)
        return None

    def _item_for(self, key_path) -> QTreeWidgetItem | None:
        """Tree item at a settings key path, e.g. ["episodes", "EP01", "SQ01"]."""
        item = self.ui.task_tree.invisibleRootItem()
        for key in key_path:
            match = None
            for i in range(item.childCount()):
                if item.child(i).text(0) == key:
                    match = item.child(i)
                    break
            if match is None:
                return None
            item = match
        return item

    def _home_key_path(self) -> list[str]:
        home = self.hio.home_path()
        try:
            return list(home.relative_to(self.hio.PROJECT_PATH).parts[:-1]) if home else []
        except ValueError:
            return []

    def _mark_home(self) -> None:
        """Orange, bold name and a tooltip on the open scene's own item."""
        item = self._item_for(self._home_key_path())
        if item is None:
            return
        font = QFont(item.font(0))
        font.setBold(True)
        item.setFont(0, font)
        item.setForeground(0, QColor(self.HOME_COLOR))
        item.setToolTip(0, f"Your scene: {self.hio.describe(self.hio.home_path())}")

    def _apply_tab_root(self) -> None:
        """Show only the current tab's group in the tree."""
        _label, keys = self.TABS[self.tabs.currentIndex()]
        section = self._section_item(keys)
        tree = self.ui.task_tree
        if section is not None:
            tree.setRootIndex(tree.indexFromItem(section))
            self.tree_empty.hide()
            tree.show()
        else:
            tree.hide()
            self.tree_empty.setText(f"No {_label.lower()} in this project yet.")
            self.tree_empty.show()

    def _tab_for(self, key_path) -> int:
        for i, (_label, keys) in enumerate(self.TABS):
            if key_path and key_path[0] in keys:
                return i
        return 0

    def _on_tab_changed(self, _index: int) -> None:
        self._apply_tab_root()
        self._filter_tree(self.search.text())

    def _filter_tree(self, text: str) -> None:
        """Hide rows that neither match the search text nor contain a match."""
        text = (text or "").strip().lower()

        def walk(item, parent_match=False) -> bool:
            match = parent_match or not text or text in item.text(0).lower()
            child_match = False
            for i in range(item.childCount()):
                child_match |= walk(item.child(i), match)
            item.setHidden(not (match or child_match))
            return match or child_match

        root = self.ui.task_tree.invisibleRootItem()
        for i in range(root.childCount()):
            section = root.child(i)
            for j in range(section.childCount()):
                walk(section.child(j))

    def _select_current(self) -> None:
        """Select (and show the tab of) the task HIO is on."""
        try:
            key_path = list(Path(self.hio.shot_path).relative_to(self.hio.PROJECT_PATH).parts[:-1])
        except ValueError:
            return
        tab = self._tab_for(key_path)
        if tab != self.tabs.currentIndex():
            self.tabs.blockSignals(True)
            self.tabs.setCurrentIndex(tab)
            self.tabs.blockSignals(False)
            self._apply_tab_root()
        item = self._item_for(key_path)
        if item is not None:
            self.ui.task_tree.setCurrentItem(item)
            self.ui.task_tree.scrollToItem(item)

    def _go_home(self) -> None:
        """Back to the open scene's own task (from browsing)."""
        home = self.hio.home_path()
        if home is None:
            return
        self.hio.shot_path = home
        self.hio.task_level = os.environ.get("TASK_LEVEL", self.hio.task_level)
        self.hio.shot = os.environ.get("HIO_SHOT") or os.environ.get("SHOT") or self.hio.shot
        self.hio.seq = os.environ.get("HIO_SEQ") or None
        self.hio.component = home.name
        self.hio.branch = os.environ.get("BRANCH", "main")
        self.hio.branch_path = home / "houdini" / self.hio.branch
        self.hio.set_target_keys()
        self._fill_task_combo()
        self._set_component_combo()
        self._branches_from_settings()
        self._select_current()
        self._set_shot_label()
        self._update_version_label()
        self._reload_version_tree()

    # ------------------------------------------------------------------
    # Buttons, crash files
    # ------------------------------------------------------------------
    def _update_buttons(self) -> None:
        has_versions = self.ui.version_tree.topLevelItemCount() > 0
        self.ui.latest_btn.setEnabled(has_versions)
        self.ui.selected_btn.setEnabled(self.ui.version_tree.currentItem() is not None)
        crash = self._crash_file()
        self.ui.load_crash_btn.setEnabled(crash is not None)
        self.ui.load_crash_btn.setToolTip(
            f"Open {crash.name}" if crash else "No crash file for this task")

    def _crash_file(self) -> Path | None:
        """Newest Houdini crash save of this task's hips (in $HOUDINI_TEMP_DIR)."""
        temp = os.environ.get("HOUDINI_TEMP_DIR") or "/tmp/houdini_temp"
        prefix = "_".join([self.hio.shot or "", self.hio.branch, self.hio.component or ""])
        try:
            files = [p for p in Path(temp).glob("crash.*") if prefix and prefix in p.name]
        except OSError:
            return None
        return max(files, key=lambda p: p.stat().st_mtime) if files else None

    def _load_crash(self) -> None:
        crash = self._crash_file()
        if crash is None:
            return
        answer = QMessageBox.question(self, "Load crash file",
                                      f"Open the crash save\n{crash}?\n\nUnsaved changes will be lost.",
                                      QMessageBox.Open | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer == QMessageBox.Open:
            mode_checked = getattr(self.ui, "mode", None)
            self.hio.open_hip(str(crash), bool(mode_checked.isChecked()) if mode_checked else True)
            self._after_load()
            self.logger.info("Loaded crash file %s", crash)

    def _on_version_double_clicked(self, item, column: int) -> None:
        """Double-click a version (outside the comment) to load it."""
        if column == 1:
            return                        # editing the comment
        self.ui.version_tree.setCurrentItem(item)
        self._load_selected_version()

    # ------------------------------------------------------------------
    # Layout (same look as the project launcher)
    # ------------------------------------------------------------------
    @staticmethod
    def _chip(text: str = "") -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "chip")
        return label

    @staticmethod
    def _section(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "section")
        return label

    def _build_layout(self) -> None:
        """
        Re-arrange hio.ui's widgets (names unchanged) into: a header with
        the task's breadcrumb, name, tags and task/branch pickers; a
        browsing banner; the project tree (SHOTS / ASSETS / SETS tabs and
        search) beside the versions card with its comment field, Save and
        Load buttons; and a status bar with Debug and Manual mode.
        """
        ui = self.ui
        self._mono_small = mono_font(QFont, 11)
        ui.setMinimumSize(0, 0)
        self.setMinimumSize(760, 460)
        self.resize(1100, 640)

        old = ui.layout()
        for widget in (ui.comp_combo, ui.branch_combo, ui.branch_btn, ui.shot_lbl, ui.save_as_btn,
                       ui.version_lbl, ui.latest_btn, ui.selected_btn, ui.load_crash_btn,
                       ui.task_tree, ui.version_tree, ui.debug, ui.log_browser, ui.mode):
            widget.setParent(None)
        frame = ui.findChild(QFrame, "frame")
        if frame is not None:
            frame.setParent(None)
        QWidget().setLayout(old)          # drop the .ui layout

        root = QVBoxLayout(ui)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        top = QFrame()
        top.setObjectName("top_bar")
        top_row = QHBoxLayout(top)
        top_row.setContentsMargins(16, 12, 16, 12)
        top_row.setSpacing(10)
        title = QVBoxLayout()
        title.setSpacing(2)
        self.breadcrumb = QLabel()
        self.breadcrumb.setProperty("role", "muted")
        ui.shot_lbl.setObjectName("shot_title")
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.kind_chip = self._chip()
        self.name_chip = self._chip()
        chips.addWidget(self.kind_chip)
        chips.addWidget(self.name_chip)
        chips.addStretch(1)
        name_row = QHBoxLayout()
        name_row.setSpacing(10)
        name_row.addWidget(ui.shot_lbl)
        name_row.addLayout(chips)
        title.addWidget(self.breadcrumb)
        title.addLayout(name_row)
        top_row.addLayout(title, 1)
        for label, widgets in (("TASK", (ui.comp_combo,)), ("BRANCH", (ui.branch_combo, ui.branch_btn))):
            top_row.addWidget(self._section(label))
            for w in widgets:
                top_row.addWidget(w)
        ui.comp_combo.setMinimumWidth(120)
        ui.branch_combo.setMinimumWidth(110)
        ui.branch_btn.setToolTip("New branch")
        ui.branch_btn.setFixedWidth(34)
        root.addWidget(top)

        # Browsing banner
        self.banner = QFrame()
        self.banner.setObjectName("browse_banner")
        banner_row = QHBoxLayout(self.banner)
        banner_row.setContentsMargins(16, 6, 12, 6)
        self.banner_lbl = QLabel()
        self.banner_lbl.setWordWrap(True)
        self.home_btn = QPushButton("Back to my task")
        self.home_btn.setProperty("variant", "ghost")
        banner_row.addWidget(self.banner_lbl, 1)
        banner_row.addWidget(self.home_btn)
        self.banner.hide()
        root.addWidget(self.banner)

        # Body: tree card | versions card
        body = QWidget()
        body_row = QHBoxLayout(body)
        body_row.setContentsMargins(12, 12, 12, 12)
        splitter = QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(10)
        body_row.addWidget(splitter)

        tree_card = QFrame()
        tree_card.setProperty("card", True)
        tree_card.setObjectName("tree_card")
        tree_col = QVBoxLayout(tree_card)
        tree_col.setContentsMargins(10, 8, 10, 10)
        tree_col.setSpacing(8)
        self.tabs = QTabBar()
        self.tabs.setObjectName("tree_tabs")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        for label, _keys in self.TABS:
            self.tabs.addTab(label)
        self.search = QLineEdit()
        self.search.setObjectName("search_lnEdit")
        self.search.setPlaceholderText("Search shots, assets, sets")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(QIcon(icon_path("search.svg")), QLineEdit.LeadingPosition)
        ui.task_tree.setIndentation(14)
        ui.task_tree.setAlternatingRowColors(False)
        ui.task_tree.setUniformRowHeights(True)
        ui.task_tree.setMinimumWidth(0)
        ui.task_tree.setMaximumWidth(16777215)
        ui.task_tree.setToolTip("Click to browse a shot, sequence, asset or set")
        self.tree_empty = QLabel()
        self.tree_empty.setProperty("role", "muted")
        self.tree_empty.hide()
        tree_col.addWidget(self.tabs)
        tree_col.addWidget(self.search)
        tree_col.addWidget(ui.task_tree, 1)
        tree_col.addWidget(self.tree_empty, 1)
        splitter.addWidget(tree_card)

        versions_card = QFrame()
        versions_card.setProperty("card", True)
        versions_card.setObjectName("versions_card")
        ver_col = QVBoxLayout(versions_card)
        ver_col.setContentsMargins(14, 12, 14, 12)
        ver_col.setSpacing(10)
        head = QHBoxLayout()
        self.versions_lbl = self._section("VERSIONS")
        head.addWidget(self.versions_lbl)
        head.addStretch(1)
        for w in (ui.latest_btn, ui.selected_btn, ui.load_crash_btn):
            w.setProperty("variant", "ghost")
            head.addWidget(w)
        ui.latest_btn.setText("Load latest")
        ui.selected_btn.setText("Load selected")
        ui.load_crash_btn.setText("Load crash")
        ver_col.addLayout(head)
        ui.version_tree.setObjectName("version_table")
        ui.version_tree.setAlternatingRowColors(False)
        ui.version_tree.setUniformRowHeights(True)
        ui.version_tree.setAllColumnsShowFocus(True)
        ui.version_tree.setRootIsDecorated(False)
        ui.version_tree.setToolTip("Double-click a version to load it; double-click a comment to edit it")
        self.versions_empty = QLabel("No versions in this task yet. Save to create the first one.")
        self.versions_empty.setProperty("role", "muted")
        self.versions_empty.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        self.versions_empty.hide()
        ver_col.addWidget(ui.version_tree, 1)
        ver_col.addWidget(self.versions_empty, 1)

        save_row = QHBoxLayout()
        save_row.setSpacing(8)
        self.comment_edit = QLineEdit()
        self.comment_edit.setPlaceholderText("Comment for the new version (optional)")
        self.comment_edit.returnPressed.connect(self.save_as)
        ui.version_lbl.setToolTip("Next version")
        ui.save_as_btn.setText("Save")
        ui.save_as_btn.setProperty("variant", "primary")
        ui.save_as_btn.setMinimumWidth(90)
        save_row.addWidget(self.comment_edit, 1)
        save_row.addWidget(ui.version_lbl)
        save_row.addWidget(ui.save_as_btn)
        ver_col.addLayout(save_row)
        splitter.addWidget(versions_card)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 5)
        splitter.setSizes([300, 780])
        root.addWidget(body, 1)
        root.addWidget(ui.log_browser)

        # Status bar
        status = QFrame()
        status.setObjectName("status_bar")
        status_row = QHBoxLayout(status)
        status_row.setContentsMargins(16, 6, 16, 6)
        status_row.setSpacing(16)
        ui.debug.setText("Debug log")
        ui.mode.setText("Manual cook mode on load")
        ui.mode.setToolTip("Load scenes with Houdini's update mode set to Manual")
        hint = QLabel("Saves go to the task shown above")
        hint.setProperty("role", "muted")
        status_row.addWidget(ui.debug)
        status_row.addStretch(1)
        status_row.addWidget(hint)
        status_row.addWidget(ui.mode)
        root.addWidget(status)
        for w in (ui.save_as_btn, ui.latest_btn, ui.selected_btn, ui.load_crash_btn, self.home_btn):
            w.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

    def populate_version_tree(self) -> None:
        """
        Fill the version table from settings (versions under the target
        keys), newest first. The version open in Houdini is marked; the
        comment column is editable.
        """
        from datetime import datetime

        tree = self.ui.version_tree
        tree.blockSignals(True)
        tree.clear()
        versions = self.hio.get_nested_dict(self.hio.target_keys) or {}
        version_keys = [k for k in versions if k.startswith("v") and k[1:].isdigit()]
        version_keys.sort(key=lambda x: int(x[1:]), reverse=True)
        try:
            open_hip = str(Path(hou.hipFile.path()).resolve())
        except Exception:
            open_hip = ""
        mono = mono_font(QFont, 12)
        for version in version_keys:
            data = versions.get(version, {}) or {}
            date, time = data.get("Date", ""), data.get("Time", "")
            try:
                saved = datetime.strptime(f"{date} {time}", "%d-%m-%Y %H:%M:%S").strftime("%d %b %Y  %H:%M")
            except ValueError:
                saved = f"{date} {time}".strip()
            item = QTreeWidgetItem([version, data.get("Comments", ""), data.get("User", ""), saved, time])
            item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
                          | QtCore.Qt.ItemFlag.ItemIsEditable)
            for col in (0, 3):
                item.setFont(col, mono)
            item.setForeground(3, QColor(self.MUTED_COLOR))
            hip = data.get("Hip", "")
            item.setToolTip(0, hip)
            snapshot = Path(hip).with_suffix(".png") if hip else None
            if snapshot and snapshot.is_file():
                import html
                tip = (f'<img src="{html.escape(snapshot.as_uri())}" width="320"><br>'
                       f'{html.escape(version)}  ·  {html.escape(data.get("Comments", "") or "no comment")}')
                for col in (0, 2, 3):
                    item.setToolTip(col, tip)
            if hip and open_hip and str(Path(hip).resolve()) == open_hip:
                item.setText(0, f"{version}  ●")
                item.setData(0, QtCore.Qt.ItemDataRole.UserRole, version)
                item.setForeground(0, QColor(self.HOME_COLOR))
                item.setToolTip(0, item.toolTip(2) if snapshot and snapshot.is_file() else f"Open in Houdini now\n{hip}")
            else:
                item.setData(0, QtCore.Qt.ItemDataRole.UserRole, version)
            if not data.get("Comments"):
                item.setToolTip(1, "Double-click to add a comment")
            tree.addTopLevelItem(item)
        tree.blockSignals(False)
        count = len(version_keys)
        self.versions_lbl.setText(f"VERSIONS  ·  {self.hio.component}  ·  {self.hio.branch}  ·  {count}")
        tree.setVisible(bool(count))
        self.versions_empty.setVisible(not count)
        self._update_buttons()
        self.logger.debug("Version tree populated with %d versions", count)

    # ------------------------------------------------------------------
    # Comment updates
    # ------------------------------------------------------------------
    def _on_comment_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """Persist comment changes when a version row is edited."""
        if column != 1:  # Comments column
            return
        version = item.data(0, QtCore.Qt.ItemDataRole.UserRole) or item.text(0).split()[0]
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
