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
        """
        if not isinstance(data, dict):
            return

        # Handle leaf case once, outside loop
        if "leaf" in data:
            icon_path = self.launcher.UI_FOLDER / "icons/task.svg"
            task_icon = QIcon(str(icon_path))
            tasks = [QStandardItem(task) for task in self.DEFAULT_TASKS]
            for task in tasks:
                task.setIcon(task_icon)
                task.setEditable(False)
            parent_item.appendRows(tasks)
            return

        # Normal dict case
        for key, value in data.items():
            if key in ("episodes", "sequences", "assets"):
                key = key.capitalize()
            key_item = QStandardItem(str(key))
            key_item.setEditable(False)
            parent_item.appendRow(key_item)
            self.dict_to_tree_items(key_item, value)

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

    def on_context_menu(self, pos):
        index = self.launcher.task_tree.indexAt(pos)
        if not index.isValid():
            return  # clicked empty area

        item = self.launcher.task_tree.model().itemFromIndex(index)

        menu = QtWidgets.QMenu(self.launcher)
        go_to = menu.addAction(f"Go to '{item.text()}'")
        omit = menu.addAction(f"Omit '{item.text()}")

        action = menu.exec(self.launcher.task_tree.viewport().mapToGlobal(pos))
        if action == go_to:
            print("Opening:", item.text())
        elif action == omit:
            print("Opening:", item.text())
