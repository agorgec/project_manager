"""
UI Setup Utilities for ComboBoxes and TreeViews.

This module provides helper classes to configure common UI widgets:
- `ComboSetup`: Manages QComboBox defaults, editing, and population.
- `TreeSetup`: Builds and styles a QTreeView from nested project settings.

The focus is to simplify repetitive widget setup and maintain
consistency across the application.

Author: Alican Gorgec
"""

import logging
from pathlib import Path

from PyQt6 import QtWidgets, QtCore
from PyQt6.QtGui import QStandardItem, QStandardItemModel, QIcon, QColor
from utils.setman import SettingsManager
from utils.theme import icon_path


class ComboSetup:
    """
    Configure and populate a QComboBox with consistent defaults.
    """

    THIS_FOLDER = Path(__file__).parent
    UI_FOLDER = THIS_FOLDER / ".." / ".." / "ui"

    def __init__(self, combo: QtWidgets.QComboBox):
        """
        Initialize the ComboSetup with the given QComboBox.

        Args:
            combo: The QComboBox instance to manage.
        """
        self.combo = combo
        logging.debug("ComboSetup initialized for combo box: %s", combo)

    def apply_defaults(self):
        """
        Apply default setup:
        - Make editable with completer
        - Adjust size policy to fit contents
        """
        logging.debug("Applying default setup to combo box")
        self.set_editable()
        self.adjust_size_policy()
        self.apply_style()

    def set_editable(self):
        """
        Make the combo box editable with a completer,
        while preventing arbitrary insertion of new items.
        """
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        completer = QtWidgets.QCompleter(self.combo.model(), self.combo)
        self.combo.setCompleter(completer)
        logging.debug("Combo box set to editable with completer")

    def adjust_size_policy(self):
        """
        Adjust size policy so the combo resizes to fit its contents.
        """
        self.combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        logging.debug("Combo box size adjust policy set to AdjustToContents")

    def populate_combo(self, items: list[str], label: str):
        """
        Populate combo with items and log.

        Args:
            items: List of items to insert.
            label: Label used for logging context.
        """
        if items:
            self.combo.addItems(items)
            logging.debug("Loaded %s into combo: %s", label, items)
        else:
            logging.debug("No items provided to populate combo for label: %s", label)

    def apply_style(self):
        """Styling comes from ui/theme.qss; nothing to add per combo."""
        return


# Item data role holding the real settings key of a tree item (the display
# text may be capitalized), used to build an exact key path for Omit.
KEY_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1


class TreeSetup:
    """
    Configure and populate a QTreeView based on project settings.

    Provides recursive building of tree items from a nested dictionary,
    applying styles, roles, and default tasks.
    """

    DEFAULT_TASKS = ["anim", "cfx", "comp", "fx", "layout", "lighting"]

    def __init__(self, launcher):
        """
        Args:
            launcher: The main application launcher with references to UI widgets.
        """
        self.launcher = launcher
        self.model = QStandardItemModel()
        logging.debug("TreeSetup initialized with launcher: %s", launcher)

    def apply_style(self):
        """Tree styling (branch chevrons, selection) comes from ui/theme.qss."""
        self.launcher.task_tree.setHeaderHidden(True)

    GROUP_LABELS = {"episodes": "Episodes", "sequences": "Sequences", "assets": "Assets"}

    def dict_to_tree_items(self, parent_item, data: dict, depth: int = 0):
        """
        Recursively add the project structure to the tree model.

        The tree stops at shots and assets: their tasks are shown in the
        shot panel next to the tree, which keeps the tree short and readable.
        Each row has two columns: the name, and (for shots/assets) the
        frame range.

        Args:
            parent_item: The QStandardItem parent node.
            data: Nested dictionary of project structure.
            depth: 0 for the top-level groups.
        """
        if not isinstance(data, dict) or "leaf" in data:
            return

        # A sequence also holds the versions HIO saved for its own tasks
        # (sq010/lighting/...); those have no user_role and are shown in the
        # shot panel, not in the tree.
        is_sequence = data.get("user_role") == "sequence"

        for key, value in data.items():
            if not isinstance(value, dict) or key in ("resolved_paths", "user_role"):
                continue
            if is_sequence and not value.get("user_role"):
                continue

            name_item = QStandardItem(self.GROUP_LABELS.get(key, key) if depth == 0 else key)
            name_item.setData(key, KEY_ROLE)
            name_item.setEditable(False)
            info_item = QStandardItem("")
            info_item.setEditable(False)
            info_item.setForeground(QColor("#8b8f98"))

            user_role = value.get("user_role")
            if user_role:
                name_item.setData(user_role, QtCore.Qt.ItemDataRole.UserRole)

            if depth == 0:
                font = name_item.font()
                font.setBold(True)
                name_item.setFont(font)
            elif "leaf" in value:
                is_asset = user_role == "asset"
                name_item.setIcon(QIcon(icon_path("asset.svg" if is_asset else "shot.svg")))
                frange = value.get("frange")
                if isinstance(frange, (list, tuple)) and len(frange) == 2:
                    info_item.setText(f"{frange[0]}–{frange[1]}")
            else:
                children = [
                    k for k, v in value.items()
                    if isinstance(v, dict) and k not in ("resolved_paths", "user_role")
                    and (user_role != "sequence" or v.get("user_role"))
                ]
                info_item.setText(str(len(children)) if children else "")
                if user_role == "sequence":
                    n = len(children)
                    info_item.setText(f"{n} shot{'s' if n != 1 else ''}")
                    name_item.setIcon(QIcon(icon_path("sequence.svg")))
                    name_item.setToolTip("Select to see the sequence's own tasks")

            parent_item.appendRow([name_item, info_item])
            self.dict_to_tree_items(name_item, value, depth + 1)

    def reload(self):
        """
        Reload the tree model with updated project settings.
        """
        logging.debug("Reloading task tree model")
        self.model.clear()

        if self.launcher.proj_control.job is not None:
            job_path = self.launcher.proj_control.job_path
            logging.debug("Loading settings from job path: %s", job_path)
            try:
                updated_settings = SettingsManager(job_path).load()
            except Exception:
                logging.exception("Could not read settings for %s", job_path)
                updated_settings = {}
            self.launcher.proj_settings = updated_settings

            tasks = {}
            episodes = self.launcher.proj_settings.get("episodes", None)
            sequences = self.launcher.proj_settings.get("sequences", None)
            assets = self.launcher.proj_settings.get("assets", None)

            if episodes:
                tasks["episodes"] = episodes
                logging.debug("Loaded episodes into tasks")
            if sequences:
                tasks["sequences"] = sequences
                logging.debug("Loaded sequences into tasks")
            if assets:
                tasks["assets"] = assets
                logging.debug("Loaded assets into tasks")

            root_item = self.model.invisibleRootItem()
            self.dict_to_tree_items(root_item, tasks)

            tree = self.launcher.task_tree
            tree.setHeaderHidden(True)
            header = tree.header()
            header.setStretchLastSection(False)
            header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            tree.expandAll()
            self.model.sort(0, QtCore.Qt.SortOrder.AscendingOrder)
            logging.debug("Task tree reload complete")
        after = getattr(self.launcher, "_after_tree_reload", None)
        if after is not None:
            after()

    def init_tree(self):
        """
        Initialize tree with model and apply styling.
        """
        self.launcher.task_tree.setModel(self.model)
        self.apply_style()
        logging.debug("Tree initialized and styled")
