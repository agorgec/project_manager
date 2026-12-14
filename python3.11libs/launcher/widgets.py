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
from PyQt6.QtGui import QStandardItem, QStandardItemModel, QIcon
from utils.setman import SettingsManager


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
        current = self.combo.styleSheet()
        extra = (
            f"QComboBox::down-arrow {{\n"
            f"image: url({self.UI_FOLDER}/icons/combo.svg); \n"
            f"width: 10px; \n"
            f"height: 10px; \n"
            f"}}\n"
        )

        self.combo.setStyleSheet(current + extra)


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
        """
        Apply custom stylesheet for tree branch icons.
        """
        logging.debug("Applying custom stylesheet to task tree")
        current = self.launcher.task_tree.styleSheet()
        extra = (
            f"QTreeView::branch:has-siblings:!adjoins-item {{\n"
            f"border-image: url({self.launcher.UI_FOLDER}/icons/vline.png) 0;\n"
            f"}}\n"
            f"QTreeView::branch:has-siblings:adjoins-item {{\n"
            f"border-image: url({self.launcher.UI_FOLDER}/icons/branch-more.png) 0;\n"
            f"}}\n"
            f"QTreeView::branch:!has-children:!has-siblings:adjoins-item {{\n"
            f"border-image: url({self.launcher.UI_FOLDER}/icons/branch-end.png) 0;\n"
            f"}}\n"
            f"QTreeView::branch:has-children:!has-siblings:closed,\n"
            f"QTreeView::branch:closed:has-children:has-siblings {{\n"
            f"border-image: none;\n"
            f"image: url({self.launcher.UI_FOLDER}/icons/branch-closed.svg);\n"
            f"}}\n"
            f"QTreeView::branch:open:has-children:!has-siblings,\n"
            f"QTreeView::branch:open:has-children:has-siblings {{\n"
            f"border-image: none;\n"
            f"image: url({self.launcher.UI_FOLDER}/icons/branch-open.svg);\n"
            f"}}\n"
        )
        self.launcher.task_tree.setStyleSheet(current + extra)
        logging.debug("Tree stylesheet applied")

    def dict_to_tree_items(self, parent_item, data: dict):
        """
        Recursively add dictionary data to a QStandardItemModel tree.

        Rules:
            - "leaf" key → create default tasks under parent.
            - "user_role" key → assigns role to the current node.
            - Metadata keys ("resolved_paths", "user_role") are skipped as children.
            - Root folder keys ("episodes", "sequences", "assets") are capitalized.

        Args:
            parent_item: The QStandardItem parent node.
            data: Nested dictionary of project structure.
        """
        if not isinstance(data, dict):
            logging.debug("Skipping non-dict data: %s", data)
            return

        # Handle leaf nodes
        if "leaf" in data:
            logging.debug("Adding leaf tasks under parent: %s", parent_item.text())
            self._add_leaf_tasks(parent_item)
            return

        for key, value in data.items():
            if key in ("resolved_paths", "user_role"):
                logging.debug("Skipping metadata key: %s", key)
                continue  # skip metadata

            display_key = (
                key.capitalize() if key in ("episodes", "sequences", "assets") else key
            )
            key_item = QStandardItem(str(display_key))
            key_item.setData(key, KEY_ROLE)

            # Assign role: prefer child's explicit user_role, else inherit from parent
            user_role = value.get("user_role") if isinstance(value, dict) else None
            if user_role:
                key_item.setData(user_role, QtCore.Qt.ItemDataRole.UserRole)
                logging.debug("Assigned user_role '%s' to key: %s", user_role, key)

            key_item.setEditable(False)
            parent_item.appendRow(key_item)
            logging.debug("Added tree item: %s", display_key)

            # Recurse into children
            self.dict_to_tree_items(key_item, value)

    def _add_leaf_tasks(self, parent_item):
        """
        Helper to add default tasks as children with icons and role.

        Args:
            parent_item: Parent QStandardItem node.
        """
        icon_path = self.launcher.UI_FOLDER / "icons/task.svg"
        task_icon = QIcon(str(icon_path))

        for task_name in self.DEFAULT_TASKS:
            task_item = QStandardItem(task_name)
            task_item.setIcon(task_icon)
            task_item.setEditable(False)
            task_item.setData("task", QtCore.Qt.ItemDataRole.UserRole)
            parent_item.appendRow(task_item)
            logging.debug("Added default task item: %s", task_name)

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

            self.launcher.task_tree.setHeaderHidden(True)
            self.launcher.task_tree.expandAll()
            self.launcher.task_tree.sortByColumn(0, QtCore.Qt.SortOrder.AscendingOrder)
            logging.debug("Task tree reload complete")

    def init_tree(self):
        """
        Initialize tree with model and apply styling.
        """
        self.launcher.task_tree.setModel(self.model)
        self.apply_style()
        logging.debug("Tree initialized and styled")
