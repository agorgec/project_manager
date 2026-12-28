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

from PyQt6 import QtWidgets, QtCore, QtGui
from PyQt6.QtGui import QStandardItem, QStandardItemModel, QIcon, QColor, QFont
from utils.usdproject import linked_set
from utils.setman import SettingsManager
from utils.projcontrol import is_publish_only
from utils.theme import icon_path, mono_font


def fit_tree_columns(tree) -> None:
    """
    Name column fills the width, the count / frame-range column is as wide
    as its text. Call again after setRootIndex: a root without children has
    no columns, and the header forgets these modes when it drops to zero
    sections (then names were squeezed into a 100px column).
    """
    header = tree.header()
    header.setStretchLastSection(False)
    if header.count() >= 2:
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)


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


class FractionalScaleRepaint(QtCore.QObject):
    """
    Work around redraw trails with fractional display scaling (e.g. 120% on
    KDE Wayland). Qt repaints only the hovered row or button, but at a
    non-integer scale its 1px borders and highlight land on half pixels, so
    slivers of the old state are left on the neighbouring rows and widgets
    while the mouse moves. This filter repaints a little more: the whole
    viewport of a list or tree when the mouse moves in it, and the area
    around a widget when the mouse enters or leaves it.

    Install it on the QApplication; it does nothing at integer scales.
    """

    VIEW_EVENTS = {
        QtCore.QEvent.Type.MouseMove,
        QtCore.QEvent.Type.HoverMove,
        QtCore.QEvent.Type.Leave,
        QtCore.QEvent.Type.Wheel,
        QtCore.QEvent.Type.MouseButtonRelease,
    }
    EDGE_EVENTS = {QtCore.QEvent.Type.Enter, QtCore.QEvent.Type.Leave}

    @staticmethod
    def needed(app) -> bool:
        """True when any screen has a fractional device pixel ratio."""
        return any(
            abs(screen.devicePixelRatio() - round(screen.devicePixelRatio())) > 1e-3
            for screen in app.screens()
        )

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype in self.VIEW_EVENTS and isinstance(obj, QtWidgets.QWidget):
            view = obj.parentWidget()
            if isinstance(view, QtWidgets.QAbstractItemView) and view.viewport() is obj:
                obj.update()
        if etype in self.EDGE_EVENTS and isinstance(obj, QtWidgets.QWidget):
            parent = obj.parentWidget()
            if parent is not None and obj.isVisible():
                parent.update(obj.geometry().adjusted(-2, -2, 2, 2))
        return False


class OpaquePopups(QtCore.QObject):
    """
    Keep popup windows (combo box lists, menus, tooltips) opaque.

    Qt turns a popup into a translucent window when its style has rounded
    corners or see-through colours; on Wayland a translucent popup ghosts
    (trails under the mouse). Before a popup is shown this switches the
    translucency off and has it paint its own solid background.

    Install it on the QApplication.
    """

    POPUP_COLOR = "#1f1f22"  # ui/theme.qss: raised

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Type.Show and isinstance(obj, QtWidgets.QWidget):
            flags = obj.windowFlags()
            if obj.isWindow() and (
                flags & QtCore.Qt.WindowType.Popup == QtCore.Qt.WindowType.Popup
                or flags & QtCore.Qt.WindowType.ToolTip == QtCore.Qt.WindowType.ToolTip
            ):
                if obj.testAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground):
                    obj.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, False)
                # Fill with the theme's popup colour (the default palette is light)
                palette = obj.palette()
                for role in (QtGui.QPalette.ColorRole.Window, QtGui.QPalette.ColorRole.Base):
                    palette.setColor(role, QColor(self.POPUP_COLOR))
                obj.setPalette(palette)
                obj.setAutoFillBackground(True)
        return False


# Item data role holding the real settings key of a tree item (the display
# text may be capitalized), used to build an exact key path for Omit.
KEY_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1


# Settings groups the tree lists
TREE_GROUPS = ("episodes", "sequences", "sets", "assets")


def tree_shape(data):
    """
    What the tree shows of a settings node, as a comparable value: names,
    roles, frame ranges and set links, but not the versions HIO saves (those
    change the settings without changing the tree).
    """
    if not isinstance(data, dict):
        return None
    own = (data.get("user_role"), str(data.get("frange")), linked_set(data),
           bool(data.get("publish_only")))
    if data.get("leaf") is True:
        return own
    is_sequence = data.get("user_role") == "sequence"
    return own + tuple(
        (key, tree_shape(value)) for key, value in sorted(data.items())
        if isinstance(value, dict) and key != "resolved_paths"
        and (value.get("user_role") or not is_sequence))


def settings_shape(settings: dict) -> tuple:
    """tree_shape of every group the tree lists."""
    return tuple(tree_shape(settings.get(group) or {}) for group in TREE_GROUPS)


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
        self.shape = None       # settings_shape of the listed project
        logging.debug("TreeSetup initialized with launcher: %s", launcher)

    def apply_style(self):
        """Tree styling (branch chevrons, selection) comes from ui/theme.qss."""
        self.launcher.task_tree.setHeaderHidden(True)

    GROUP_LABELS = {
        "episodes": "Episodes",
        "sequences": "Sequences",
        "sets": "Sets",
        "assets": "Assets",
    }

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
        if not isinstance(data, dict) or data.get("leaf") is True:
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
            name_item.setToolTip(name_item.text())      # full name when elided
            info_item = QStandardItem("")
            info_item.setEditable(False)
            info_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            info_item.setForeground(QColor("#8a8a90"))
            info_item.setFont(mono_font(QFont, 11))

            user_role = value.get("user_role")
            if user_role:
                name_item.setData(user_role, QtCore.Qt.ItemDataRole.UserRole)

            if depth == 0:
                font = name_item.font()
                font.setBold(True)
                name_item.setFont(font)
            elif value.get("leaf") is True:
                icon = {"asset": "asset.svg", "set": "set.svg"}.get(user_role, "shot.svg")
                name_item.setIcon(QIcon(icon_path(icon)))
                frange = value.get("frange")
                if isinstance(frange, (list, tuple)) and len(frange) == 2:
                    info_item.setText(f"{frange[0]}–{frange[1]}")
                if is_publish_only(value):
                    # Made by a Houdini multi-asset export: nothing to work on
                    info_item.setText("published")
                    name_item.setForeground(QColor("#8a8a90"))
                    name_item.setToolTip(f"{key}: published from a multi-asset scene, no tasks")
                if user_role == "shot" and linked_set(value):
                    info_item.setText(f"{info_item.text()}  ⌂ {linked_set(value)}".strip())
            else:
                children = [
                    k for k, v in value.items()
                    if isinstance(v, dict) and k not in ("resolved_paths", "user_role")
                    and (user_role != "sequence" or v.get("user_role"))
                ]
                info_item.setText(str(len(children)) if children else "")
                if user_role == "sequence":
                    n = len(children)
                    info_item.setText(f"{n} shot{'s' if n != 1 else ''}"
                                      + (f"  ⌂ {linked_set(value)}" if linked_set(value) else ""))
                    name_item.setIcon(QIcon(icon_path("sequence.svg")))
                    name_item.setToolTip("Select to see the sequence's own tasks")

            parent_item.appendRow([name_item, info_item])
            self.dict_to_tree_items(name_item, value, depth + 1)

    def reload(self, notify: bool = True):
        """
        Reload the tree model with updated project settings.

        Args:
            notify: Tell the launcher, which selects the shown item again. The
                live update restores the whole view itself instead.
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
            self.shape = settings_shape(updated_settings)

            tasks = {}
            episodes = self.launcher.proj_settings.get("episodes", None)
            sequences = self.launcher.proj_settings.get("sequences", None)
            assets = self.launcher.proj_settings.get("assets", None)
            set_items = self.launcher.proj_settings.get("sets", None)

            if episodes:
                tasks["episodes"] = episodes
                logging.debug("Loaded episodes into tasks")
            if sequences:
                tasks["sequences"] = sequences
                logging.debug("Loaded sequences into tasks")
            if set_items:
                tasks["sets"] = set_items
                logging.debug("Loaded sets into tasks")
            if assets:
                tasks["assets"] = assets
                logging.debug("Loaded assets into tasks")

            # Every tab of the launcher needs its group, even while empty
            if "episodes" not in tasks and "sequences" not in tasks:
                episodic = self.launcher.proj_settings.get("episodic", False)
                tasks["episodes" if episodic else "sequences"] = {}
            tasks.setdefault("sets", {})
            tasks.setdefault("assets", {})

            root_item = self.model.invisibleRootItem()
            self.dict_to_tree_items(root_item, tasks)

            tree = self.launcher.task_tree
            tree.setHeaderHidden(True)
            fit_tree_columns(tree)
            tree.expandAll()
            self.model.sort(0, QtCore.Qt.SortOrder.AscendingOrder)
            logging.debug("Task tree reload complete")
        after = getattr(self.launcher, "_after_tree_reload", None)
        if notify and after is not None:
            after()

    def init_tree(self):
        """
        Initialize tree with model and apply styling.
        """
        self.launcher.task_tree.setModel(self.model)
        self.apply_style()
        logging.debug("Tree initialized and styled")
