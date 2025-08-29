from getpass import getuser
import logging

from PyQt6 import QtWidgets, QtCore
from PyQt6.QtGui import QStandardItem, QIcon
from PyQt6.QtCore import QObject, pyqtSignal

from utils.setman import SettingsManager


class QTextBrowserHandler(logging.Handler, QObject):
    """Custom logging handler that sends logs to a QTextBrowser safely."""

    log_signal = pyqtSignal(str)

    def __init__(self, browser):
        logging.Handler.__init__(self)
        QObject.__init__(self)
        self.browser = browser
        self.log_signal.connect(self._append_to_browser)

    def emit(self, record):
        msg = self.format(record)
        self.log_signal.emit(msg)

    def _append_to_browser(self, msg: str):
        self.browser.append(msg)


class LoggerSetup:
    """Helper to configure logging for both console and QTextBrowser."""

    def __init__(self, browser=None, level=logging.INFO):
        self.logger = logging.getLogger()  # root logger
        self.logger.setLevel(level)

        # Formatter includes username
        user = getuser()
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] [" + user + "]: %(message)s"
        )

        # QTextBrowser logging
        if browser:
            text_browser_handler = QTextBrowserHandler(browser)
            text_browser_handler.setFormatter(formatter)
            self.logger.addHandler(text_browser_handler)

    def get_logger(self):
        return self.logger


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

    def apply_style(self):
        current = self.launcher.task_tree.styleSheet()
        extra = (
            f"QTreeView::branch:has-siblings:!adjoins-item {{\n"
            f"border-image: url({self.launcher.UI_FOLDER}/icons/vline.svg) 0;\n"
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
        self.launcher.model.clear()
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

            self.launcher.model.setHorizontalHeaderLabels(["Task Tree"])
            root_item = self.launcher.model.invisibleRootItem()

            self.dict_to_tree_items(root_item, tasks)

            self.launcher.task_tree.expandAll()
            self.launcher.task_tree.sortByColumn(0, QtCore.Qt.SortOrder.AscendingOrder)
