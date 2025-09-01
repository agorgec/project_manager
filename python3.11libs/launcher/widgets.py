import logging

from PyQt6 import QtWidgets, QtCore
from PyQt6.QtGui import QStandardItem, QStandardItemModel, QIcon

from utils.setman import SettingsManager


class ComboSetup:
    def __init__(self, combo: QtWidgets.QComboBox):
        self.combo = combo

    def apply_defaults(self):
        self.set_editable()
        self.adjust_size_policy()

    def set_editable(self):
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        completer = QtWidgets.QCompleter(self.combo.model(), self.combo)
        self.combo.setCompleter(completer)

    def adjust_size_policy(self):
        self.combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents
        )

    def populate_combo(self, items: list[str], label: str):
        if items:
            self.combo.addItems(items)
            logging.info("Loaded %s", label)


class TreeSetup:
    DEFAULT_TASKS = ["anim", "cfx", "comp", "fx", "layout", "lighting"]

    def __init__(self, launcher):
        self.launcher = launcher
        self.model = QStandardItemModel()

    def apply_style(self):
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

    def dict_to_tree_items(self, parent_item, data: dict):
        """
        Recursively add dictionary data to a QStandardItemModel tree.

        Rules:
            - "leaf" key → create default tasks under parent.
            - "user_role" key → assigns role to the current node.
            - Metadata keys ("resolved_paths", "user_role") are skipped as children.
            - Root folder keys ("episodes", "sequences", "assets") are capitalized.
        """
        if not isinstance(data, dict):
            return

        # Handle leaf nodes
        if "leaf" in data:
            self._add_leaf_tasks(parent_item)
            return

        for key, value in data.items():
            if key in ("resolved_paths", "user_role"):
                continue  # skip metadata

            display_key = (
                key.capitalize() if key in ("episodes", "sequences", "assets") else key
            )
            key_item = QStandardItem(str(display_key))

            # Assign role: prefer child's explicit user_role, else inherit from parent
            user_role = value.get("user_role") if isinstance(value, dict) else None
            if user_role:
                key_item.setData(user_role, QtCore.Qt.ItemDataRole.UserRole)

            key_item.setEditable(False)
            parent_item.appendRow(key_item)

            self.dict_to_tree_items(key_item, value)

    def _add_leaf_tasks(self, parent_item):
        """Helper to add default tasks as children with icons and role."""
        icon_path = self.launcher.UI_FOLDER / "icons/task.svg"
        task_icon = QIcon(str(icon_path))

        for task_name in self.DEFAULT_TASKS:
            task_item = QStandardItem(task_name)
            task_item.setIcon(task_icon)
            task_item.setEditable(False)
            task_item.setData("task", QtCore.Qt.ItemDataRole.UserRole)
            parent_item.appendRow(task_item)

    def reload(self):
        self.model.clear()
        if hasattr(self.launcher.proj_control, "job"):
            job_path = self.launcher.proj_control.job_path
            updated_settings = SettingsManager(job_path).load()
            self.launcher.proj_settings = updated_settings

            tasks = {}
            episodes = self.launcher.proj_settings.get("episodes", None)
            sequences = self.launcher.proj_settings.get("sequences", None)
            assets = self.launcher.proj_settings.get("assets", None)

            if episodes:
                tasks["episodes"] = episodes
            if sequences:
                tasks["sequences"] = sequences
            if assets:
                tasks["assets"] = assets

            # self.model.setHorizontalHeaderLabels(["Task Tree"])
            root_item = self.model.invisibleRootItem()

            self.dict_to_tree_items(root_item, tasks)

            self.launcher.task_tree.setHeaderHidden(True)
            self.launcher.task_tree.expandAll()
            self.launcher.task_tree.sortByColumn(0, QtCore.Qt.SortOrder.AscendingOrder)

    def init_tree(self):
        self.launcher.task_tree.setModel(self.model)
        self.apply_style()
