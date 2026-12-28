"""
Launcher module for managing project-based UI workflows in PyQt6.

This module defines the `Launcher` class, which serves as the main interface
for interacting with projects, episodes, sequences, assets, and shots. It
integrates services such as:
    - ProjectController: Handles project structure and settings
    - Services: Provides utilities such as disk usage monitoring
    - TreeSetup: Builds the task tree
    - DialogRunner: Manages creation dialogs for project elements
    - LoggerSetup: Centralized logging with optional debug visibility

The launcher UI is loaded from a `.ui` file and enhanced with dynamic signals,
context menus, and filters. This class is designed as the main widget for
launching production tasks within a studio pipeline.
"""

from pathlib import Path
import getpass
import logging
import socket

from PyQt6.QtWidgets import (
    QWidget,
    QLabel,
    QLineEdit,
    QComboBox,
    QPushButton,
    QTextBrowser,
    QProgressBar,
    QTreeView,
    QCheckBox,
    QMenu,
    QMessageBox,
    QInputDialog,
    QFrame,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QHBoxLayout,
    QVBoxLayout,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QHeaderView,
    QApplication,
)
from PyQt6 import QtCore, uic
from PyQt6.QtGui import QIcon, QAction, QColor, QKeySequence, QShortcut

from launcher.widgets import ComboSetup, TreeSetup, KEY_ROLE, fit_tree_columns, settings_shape
from launcher.dialcontrol import DialogRunner
from launcher.services import Services
from launcher.shotpanel import ShotPanel, PUBLISH_ROLE, ago, layer_label, publish_menu, run_publish_action, image_tip, publish_image, version_text

from utils import store, userprefs
from utils.usdproject import linked_set, unit_key_paths
from utils.domain import Job, Episode, Sequence
from utils.projcontrol import ProjectController
from utils.logger import LoggerSetup
from utils.theme import icon_path


class Launcher(QWidget):
    """
    Main UI class for launching and managing production projects.

    This class loads the UI, initializes supporting services, and manages
    user interactions with projects, episodes, sequences, and assets. It also
    integrates logging, filtering, and disk usage monitoring.
    """

    THIS_FOLDER = Path(__file__).parent
    UI_FOLDER = THIS_FOLDER / ".." / ".." / "ui"

    def __init__(self, root_path):
        """
        Initialize the launcher.

        Args:
            root_path (str | Path): Root directory for projects.
        """
        super().__init__()
        self.root_path = Path(root_path)

        self.episode: Episode | None = None
        self.sequence: Sequence | None = None
        self._restoring_tree = False    # a live update is rebuilding the tree

        # Core controllers and helpers
        self.proj_control = ProjectController(self.root_path)
        self.runner = DialogRunner(self)
        self.tree_setter = TreeSetup(self)
        self.services = Services(self)

        self._load_ui()
        self._setup_widgets()
        self._initial_load()
        self._connect_signals()
        self._setup_timer()

        logging.debug("Launcher initialized with root path: %s", self.root_path)

    # ------------------------------------------
    # Initialization Methods
    # ------------------------------------------
    def _load_ui(self):
        """Load the UI file and reference widgets."""
        logging.debug("Loading UI file: %s", self.UI_FOLDER / "project_creator.ui")
        uic.loadUi(str(self.UI_FOLDER / "project_creator.ui"), self)

        # Store widgets for convenience
        self.project_combo: QComboBox = self.findChild(QComboBox, "project_combo")
        self.episode_combo: QComboBox = self.findChild(QComboBox, "episode_combo")
        self.sequence_combo: QComboBox = self.findChild(QComboBox, "sequence_combo")
        self.asset_type_combo: QComboBox = self.findChild(QComboBox, "asset_type_combo")

        self.project_btn: QPushButton = self.findChild(QPushButton, "project_btn")
        self.episode_btn: QPushButton = self.findChild(QPushButton, "episode_btn")
        self.sequence_btn: QPushButton = self.findChild(QPushButton, "sequence_btn")
        self.shot_btn: QPushButton = self.findChild(QPushButton, "shot_btn")
        self.asset_btn: QPushButton = self.findChild(QPushButton, "asset_btn")
        self.set_btn: QPushButton = self.findChild(QPushButton, "set_btn")

        self.proj_size_label: QLabel = self.findChild(QLabel, "proj_size_label")
        self.usage_label: QLabel = self.findChild(QLabel, "usage_label")
        self.episode_label: QLabel = self.findChild(QLabel, "ep_lbl")
        self.page_title: QLabel | None = self.findChild(QLabel, "page_title")
        self.page_subtitle: QLabel | None = self.findChild(QLabel, "page_subtitle")

        self.search_bar: QLineEdit = self.findChild(QLineEdit, "search_lnEdit")
        self.task_tree: QTreeView = self.findChild(QTreeView, "task_tree")
        self.debug: QCheckBox = self.findChild(QCheckBox, "debug_chBox")
        self.log_browser: QTextBrowser = self.findChild(QTextBrowser, "log_browser")
        self.usage_bar: QProgressBar = self.findChild(QProgressBar, "progressBar")

        logging.debug("UI widgets successfully linked to attributes.")

    # Tabs over the project tree: (label, settings group keys shown)
    TABS = [
        ("SHOTS", ("episodes", "sequences")),
        ("ASSETS", ("assets",)),
        ("SETS", ("sets",)),
        ("ACTIVITY", ()),           # newest USD publishes across the job
    ]
    ACTIVITY_LIMIT = 200
    TAB_EMPTY = {
        "SHOTS": ("Select a sequence or shot", "Its tasks, versions and frame range appear here."),
        "ASSETS": ("Select an asset", "Its model, lookdev, rig, fx and cfx tasks appear here."),
        "SETS": ("Select a set", "Its layout and lighting tasks appear here."),
        "ACTIVITY": ("Select a publish", "Newest Shot Builder publishes across the job. "
                     "Select one to see its shot, asset or set; double-click to go there."),
    }

    def _build_layout(self):
        """
        Arrange the window: a top bar (title, project, episode, search,
        user), the project tree in SHOTS / ASSETS / SETS tabs next to the
        detail panel, and a status bar with the log and storage at the
        bottom. Widgets come from project_creator.ui; the old sidebar of
        create forms is hidden (its combos still hold the launcher state).
        """
        root = self.layout()
        sidebar = self.findChild(QFrame, "sidebar")
        main_area = self.findChild(QFrame, "main_area")
        root.removeWidget(sidebar)
        root.removeWidget(main_area)
        sidebar.hide()

        shell = QWidget(self)
        shell.setObjectName("shell")
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        shell_layout.addWidget(self._build_top_bar())
        shell_layout.addWidget(main_area, 1)
        shell_layout.addWidget(self._build_status_bar())
        root.addWidget(shell)

        main_area.layout().setContentsMargins(16, 12, 16, 12)
        main_area.layout().setSpacing(12)
        # The old page header (title + search) moved to the top bar
        for i in range(main_area.layout().count()):
            item = main_area.layout().itemAt(i)
            if item.layout() is not None and item.layout().objectName() == "header_layout":
                main_area.layout().takeAt(i)
                break
        self.log_browser.setMaximumHeight(180)
        self._build_tree_card()
        self._build_shot_panel()

    def _build_top_bar(self) -> QFrame:
        """Title, project and episode pickers, search, user and machine."""
        bar = QFrame(self)
        bar.setObjectName("top_bar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(8)

        brand = QVBoxLayout()
        brand.setSpacing(0)
        for name in ("app_title", "app_subtitle"):
            label = self.findChild(QLabel, name)
            if label is not None:
                brand.addWidget(label)
        row.addLayout(brand)
        row.addSpacing(16)

        # PROJECTS (tree and tasks) or LIBRARY (the job's asset library)
        self.view_tabs = QTabBar(bar)
        self.view_tabs.setObjectName("tree_tabs")
        self.view_tabs.setExpanding(False)
        self.view_tabs.setDrawBase(False)
        self.view_tabs.setUsesScrollButtons(False)     # both tabs always readable
        self.view_tabs.setElideMode(QtCore.Qt.TextElideMode.ElideNone)
        self.view_tabs.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        for label, tip in (("PROJECTS", "Shots, assets and sets with their tasks"),
                           ("LIBRARY", "Published assets: browse, tag, open in usdview")):
            self.view_tabs.setTabToolTip(self.view_tabs.addTab(label), tip)
        self.view_tabs.currentChanged.connect(self._on_view_changed)
        row.addWidget(self.view_tabs)
        row.addSpacing(16)

        def field(text: str) -> QLabel:
            label = QLabel(text)
            label.setProperty("role", "section")
            label.setObjectName("bar_label")
            return label

        row.addWidget(field("PROJECT"))
        self.project_combo.setMinimumWidth(180)
        row.addWidget(self.project_combo)
        # Star: make the shown project a favourite (favourites list first)
        self.fav_btn = QPushButton("☆", bar)
        self.fav_btn.setObjectName("fav_btn")
        self.fav_btn.setCheckable(True)
        self.fav_btn.setFixedSize(30, 30)
        self.fav_btn.clicked.connect(self._toggle_current_favourite)
        row.addWidget(self.fav_btn)
        self.project_btn.setText("+")
        self.project_btn.setToolTip("New project")
        self.project_btn.setFixedWidth(30)
        row.addWidget(self.project_btn)
        # Everything updates by itself; this is for a slow network share
        self.refresh_btn = QPushButton("⟳", bar)
        self.refresh_btn.setObjectName("refresh_btn")
        self.refresh_btn.setToolTip("Read the project from disk again (F5)")
        self.refresh_btn.setFixedSize(30, 30)
        self.refresh_btn.clicked.connect(self.refresh_now)
        row.addWidget(self.refresh_btn)

        # Episode picker: shown for episodic jobs only
        self._episode_box = QWidget(bar)
        ep_row = QHBoxLayout(self._episode_box)
        ep_row.setContentsMargins(12, 0, 0, 0)
        ep_row.setSpacing(8)
        ep_row.addWidget(field("EPISODE"))
        self.episode_combo.setMinimumWidth(120)
        ep_row.addWidget(self.episode_combo)
        self.episode_btn.setText("+")
        self.episode_btn.setToolTip("New episode")
        self.episode_btn.setFixedWidth(30)
        ep_row.addWidget(self.episode_btn)
        row.addWidget(self._episode_box)

        if self.page_title is not None:
            self.page_title.hide()
        if self.page_subtitle is not None:
            row.addSpacing(8)
            # Gives way first when the bar is narrow (tabs and pickers stay whole)
            self.page_subtitle.setMinimumWidth(0)
            self.page_subtitle.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            row.addWidget(self.page_subtitle, 1)
        row.addStretch(1)

        self.search_bar.setMinimumWidth(180)
        self.search_bar.setMaximumWidth(360)
        row.addWidget(self.search_bar)
        row.addSpacing(8)

        who = QLabel(f"{getpass.getuser()}  ·  {socket.gethostname()}")
        who.setObjectName("user_lbl")
        who.setToolTip("User and workstation")
        row.addWidget(who)
        return bar

    def _build_status_bar(self) -> QFrame:
        """Log toggle with the last log line, storage, and the debug switch."""
        bar = QFrame(self)
        bar.setObjectName("status_bar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 6, 16, 6)
        row.setSpacing(10)

        self.log_toggle = QPushButton("LOG")
        self.log_toggle.setObjectName("log_toggle")
        self.log_toggle.setCheckable(True)
        self.log_toggle.setToolTip("Show or hide the log")
        self.log_toggle.toggled.connect(self._on_log_toggled)
        row.addWidget(self.log_toggle)

        self.last_log = QLabel("")
        self.last_log.setObjectName("last_log")
        self.last_log.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.last_log, 1)

        storage = QLabel("STORAGE")
        storage.setProperty("role", "section")
        storage.setObjectName("bar_label")
        row.addWidget(storage)
        row.addWidget(self.usage_label)
        self.usage_bar.setFixedWidth(120)
        row.addWidget(self.usage_bar)
        row.addWidget(self.proj_size_label)
        row.addSpacing(8)
        self.debug.setText("Debug")
        self.debug.setToolTip("Log debug messages too")
        row.addWidget(self.debug)
        return bar

    def _build_tree_card(self) -> None:
        """Tabs and the '+ New' menu above the project tree."""
        tree_card = self.findChild(QFrame, "tree_card")
        tree_layout = tree_card.layout()
        for name in ("tree_lbl", "tree_hint"):
            label = self.findChild(QLabel, name)
            if label is not None:
                label.hide()

        self.tabs = QTabBar(tree_card)
        self.tabs.setObjectName("tree_tabs")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(False)      # all four tabs always visible
        for label, _groups in self.TABS:
            self.tabs.addTab(label)

        # Compact "+" so SHOTS | ASSETS | SETS | ACTIVITY fit at the panel's
        # minimum width
        self.new_btn = QPushButton("+")
        self.new_btn.setToolTip("New shot, sequence, asset or set")
        self.new_btn.setFixedSize(30, 28)
        self.new_btn.setObjectName("new_btn")
        self.new_btn.setProperty("variant", "primary")
        self.new_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.new_menu = QMenu(self.new_btn)
        self.new_menu.aboutToShow.connect(self._fill_new_menu)
        self.new_btn.setMenu(self.new_menu)

        header = QHBoxLayout()
        header.setSpacing(8)
        header.addWidget(self.tabs)
        header.addStretch(1)
        header.addWidget(self.new_btn)
        tree_layout.insertLayout(0, header)

        # ACTIVITY tab: newest publishes across the job, in place of the tree
        self.activity = QTreeWidget(tree_card)
        self.activity.setObjectName("activity_list")
        self.activity.setColumnCount(4)
        self.activity.setHeaderLabels(["PUBLISH", "VER", "BY", "WHEN"])
        self.activity.setRootIsDecorated(False)
        self.activity.setUniformRowHeights(True)
        self.activity.setAllColumnsShowFocus(True)
        self.activity.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        activity_header = self.activity.header()
        activity_header.setStretchLastSection(False)
        activity_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            activity_header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.activity.hide()
        self.activity_empty = QLabel("No publishes yet. Publish from Shot Output or Component Output in a task.")
        self.activity_empty.setProperty("role", "muted")
        self.activity_empty.setWordWrap(True)
        self.activity_empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
        self.activity_empty.hide()
        tree_layout.addWidget(self.activity, 1)
        tree_layout.addWidget(self.activity_empty, 1)
        self.activity.currentItemChanged.connect(self._on_activity_selected)
        self.activity.itemDoubleClicked.connect(self._go_to_publish)
        self.activity.customContextMenuRequested.connect(self._on_activity_menu)

    def _build_shot_panel(self):
        """
        Put the project tree and the shot panel side by side: the tree lists
        episodes, sequences, shots, assets and sets (one tab each); the panel
        shows the selected item's tasks and versions.
        """
        self.shot_panel = ShotPanel(self)
        tree_card = self.findChild(QFrame, "tree_card")
        main_layout = tree_card.parentWidget().layout() if tree_card else None
        if tree_card is None or main_layout is None:
            return
        index = main_layout.indexOf(tree_card)
        main_layout.removeWidget(tree_card)

        splitter = QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setObjectName("content_splitter")
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(12)
        splitter.addWidget(tree_card)
        splitter.addWidget(self.shot_panel)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 5)
        splitter.setSizes([340, 860])
        tree_card.setMinimumWidth(300)
        self.shot_panel.setMinimumWidth(420)
        # PROJECTS view; the LIBRARY view is added on first use
        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(splitter)
        # The LIBRARY view has an F5 of its own
        refresh = QShortcut(QKeySequence("F5"), splitter)
        refresh.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        refresh.activated.connect(self.refresh_now)
        self.library_view = None
        main_layout.insertWidget(index, self.view_stack, 1)

    # ------------------------------------------
    # PROJECTS / LIBRARY views
    # ------------------------------------------
    def _library_shown(self) -> bool:
        return self.library_view is not None and self.view_stack.currentWidget() is self.library_view

    def _on_view_changed(self, index: int) -> None:
        if not hasattr(self, "view_stack"):
            return
        library = index == 1
        if library and self.library_view is None:
            from launcher.library_view import LibraryView
            self.library_view = LibraryView(self)
            self.view_stack.addWidget(self.library_view)
        self.view_stack.setCurrentIndex(1 if library else 0)
        self.search_bar.setVisible(not library)       # the library has its own search
        if library:
            self.library_view.sync_job()

    def show_projects_view(self) -> None:
        self.view_tabs.setCurrentIndex(0)

    def show_library_view(self) -> None:
        self.view_tabs.setCurrentIndex(1)

    # ------------------------------------------
    # Tabs, '+ New' and selection context
    # ------------------------------------------
    def _group_item(self, keys):
        """Top-level tree item of the first settings group in `keys` that exists."""
        root = self.tree_setter.model.invisibleRootItem()
        for key in keys:
            for row in range(root.rowCount()):
                child = root.child(row)
                if child.data(KEY_ROLE) == key:
                    return child
        return None

    def _apply_tab_root(self) -> None:
        """Show only the current tab's group in the tree."""
        _label, groups = self.TABS[self.tabs.currentIndex()]
        group = self._group_item(groups)
        if group is not None:
            self.task_tree.setRootIndex(group.index())
        else:
            # Nothing of this kind yet: an empty group keeps the tree empty
            self.task_tree.setRootIndex(QtCore.QModelIndex())
            for row in range(self.tree_setter.model.rowCount()):
                self.task_tree.setRowHidden(row, QtCore.QModelIndex(), True)
        fit_tree_columns(self.task_tree)

    def _activity_tab(self) -> bool:
        return hasattr(self, "tabs") and self.TABS[self.tabs.currentIndex()][0] == "ACTIVITY"

    def _on_tab_changed(self, _index: int) -> None:
        activity = self._activity_tab()
        self.task_tree.setVisible(not activity)
        if activity:
            self.fill_activity()
        else:
            self.activity.hide()
            self.activity_empty.hide()
        self._apply_tab_root()
        self.task_tree.setCurrentIndex(QtCore.QModelIndex())
        self.task_tree.clearSelection()
        self._filter_items(self.search_bar.text())
        title, text = self.TAB_EMPTY[self.TABS[self.tabs.currentIndex()][0]]
        self.shot_panel.show_empty(title, text)

    # ------------------------------------------
    # Activity: newest USD publishes
    # ------------------------------------------
    def fill_activity(self) -> None:
        """List the job's newest publishes (filtered by the search text)."""
        self.activity.clear()
        job = self.proj_control.job_path if self.proj_control.job else None
        records = store.recent_publishes(job, self.ACTIVITY_LIMIT) if job else []
        self._unit_paths = unit_key_paths(self.proj_control.settings) if job else {}
        text = self.search_bar.text().strip().lower()
        mono = self.shot_panel._mono
        for rec in records:
            what = f"{rec.unit}  ›  {layer_label(rec)}"
            if text and text not in f"{what} {rec.user} {rec.comment} {rec.task}".lower():
                continue
            item = QTreeWidgetItem([what, version_text(rec, short=True), rec.user, ago(rec)])
            item.setData(0, PUBLISH_ROLE, rec)
            item.setFont(1, mono)
            item.setFont(3, mono)
            tip = image_tip(
                [f"{rec.hpr}  ({version_text(rec)})"]
                + ([store.FIRST_PUBLISH_NOTE] if store.is_first_publish(rec) else [])
                + [rec.comment or "No comment",
                 f"{rec.user}, {rec.time.replace('T', ' ')}" + (f", task {rec.task}" if rec.task else "")],
                publish_image(rec))
            warning = store.mismatch(rec, job, self._unit_paths)
            if warning:
                tip = (f"⚠ Possibly published to the wrong place: {warning}\n" + tip
                       if not tip.startswith("<img") else
                       tip.replace("<br>", f"<br><b>⚠ Possibly published to the wrong place:</b> {warning}<br>", 1))
                item.setText(0, f"⚠ {what}")
            for col in range(4):
                item.setToolTip(col, tip)
                if str(rec.file) in getattr(self, "_fresh_files", ()):
                    item.setForeground(col, QColor("#ff8a1f"))
                elif warning:
                    item.setForeground(col, QColor("#ffc14d"))
            self.activity.addTopLevelItem(item)
        shown = self.activity.topLevelItemCount()
        self.activity.setVisible(bool(shown))
        self.activity_empty.setText(
            "No publishes match the search." if records and not shown else
            "No publishes yet. Publish from a Shot Output or Component Output "
            "in a task, and they appear here.")
        self.activity_empty.setVisible(not shown)
        logging.debug("Activity: %d publishes listed", shown)

    def _activity_key_path(self, rec):
        return getattr(self, "_unit_paths", {}).get(f"{rec.unit_type}/{rec.unit}")

    def _on_activity_selected(self, item, *_):
        """Show the publish's shot, asset or set with its PUBLISHES tab."""
        rec = item.data(0, PUBLISH_ROLE) if item else None
        if rec is None:
            return
        key_path = self._activity_key_path(rec)
        if key_path is None:
            self.shot_panel.show_empty(f"{rec.unit_type}/{rec.unit}",
                                       "This unit is not in the launcher's project tree.")
            return
        self.shot_panel.show_shot(key_path)
        self.shot_panel.show_publishes(rec.layer, rec.version)

    def _go_to_publish(self, item, *_):
        """Double-click: open the publish's item in its tree tab."""
        rec = item.data(0, PUBLISH_ROLE) if item else None
        key_path = self._activity_key_path(rec) if rec else None
        if key_path and self.select_tree_path(key_path):
            self.shot_panel.show_publishes(rec.layer, rec.version)

    def _on_activity_menu(self, pos) -> None:
        item = self.activity.itemAt(pos)
        rec = item.data(0, PUBLISH_ROLE) if item else None
        if rec is None:
            return
        menu, actions = publish_menu(self, rec, self.services)
        menu.addSeparator()
        go = menu.addAction("Go to " + "/".join(self._activity_key_path(rec) or []) if self._activity_key_path(rec) else "Not in the project tree")
        go.setEnabled(bool(self._activity_key_path(rec)))
        action = menu.exec(self.activity.viewport().mapToGlobal(pos))
        if action in actions:
            run_publish_action(actions[action], rec, self.services, self)
        elif action == go:
            self._go_to_publish(item)

    def _tab_for_group(self, group_key: str) -> int:
        for i, (_label, groups) in enumerate(self.TABS):
            if group_key in groups:
                return i
        return 0

    def _selected_key_path(self) -> tuple[list[str], str | None]:
        """Key path and user_role of the selected tree row ([] if none)."""
        index = self.task_tree.currentIndex()
        if not index.isValid():
            return [], None
        item = self.tree_setter.model.itemFromIndex(index.siblingAtColumn(0))
        return self._key_path(item), item.data(QtCore.Qt.ItemDataRole.UserRole)

    def _sync_context(self, key_path: list[str], role: str | None) -> None:
        """
        Make the selected row the context for '+ New': its episode and
        sequence (for new sequences and shots) and its asset type.
        """
        if not key_path:
            return
        if key_path[0] == "episodes" and len(key_path) >= 2:
            if self.episode_combo.currentText() != key_path[1]:
                index = self.episode_combo.findText(key_path[1])
                if index >= 0:
                    self.episode_combo.setCurrentIndex(index)  # updates self.episode
        if key_path[0] in ("sequences", "episodes"):
            seq = None
            if role == "sequence":
                seq = key_path[-1]
            elif role == "shot":
                seq = key_path[-2]
            if seq:
                self.sequence = Sequence(seq)
        if key_path[0] == "assets" and len(key_path) >= 2:
            self.asset_type_hint = key_path[1]

    def _fill_new_menu(self) -> None:
        """'+ New' entries for the current tab and selection."""
        menu = self.new_menu
        menu.clear()
        has_job = self.proj_control.job is not None
        label = self.TABS[self.tabs.currentIndex()][0]
        key_path, role = self._selected_key_path()
        if label == "SHOTS":
            if self.is_episodic:
                menu.addAction("New episode…", self.runner.show_episode_dialog).setEnabled(has_job)
            act = menu.addAction("New sequence…", self._new_sequence)
            act.setEnabled(has_job)
            seq = self._selected_sequence(key_path, role)
            act = menu.addAction(f"New shot in {seq}…" if seq else "New shot…", self._new_shot)
            act.setEnabled(has_job and bool(seq))
            if not seq:
                act.setToolTip("Select a sequence or one of its shots first")
                menu.setToolTipsVisible(True)
        elif label == "ASSETS":
            menu.addAction("New asset…", self._new_asset).setEnabled(has_job)
        elif label == "SETS":
            menu.addAction("New set…", self.runner.show_set_dialog).setEnabled(has_job)
        menu.addSeparator()
        menu.addAction("New project…", self.runner.show_project_dialog)

    @staticmethod
    def _selected_sequence(key_path, role) -> str | None:
        if role == "sequence":
            return key_path[-1]
        if role == "shot":
            return key_path[-2]
        return None

    def _new_sequence(self) -> None:
        """New sequence (in the selected or picked episode for episodic jobs)."""
        key_path, role = self._selected_key_path()
        self._sync_context(key_path, role)
        if self.is_episodic and self.episode is None:
            QMessageBox.information(self, "No episode", "Create or pick an episode first.")
            return
        self.runner.show_sequence_dialog()

    def _new_shot(self) -> None:
        """New shot in the selected sequence (or the sequence of the selected shot)."""
        key_path, role = self._selected_key_path()
        seq = self._selected_sequence(key_path, role)
        if not seq:
            QMessageBox.information(
                self, "No sequence", "Select a sequence (or a shot in it) first."
            )
            return
        self._sync_context(key_path, role)
        self.sequence = Sequence(seq)
        self.runner.show_shot_dialog()

    def _new_asset(self) -> None:
        """New asset; the type selected in the tree is preselected."""
        key_path, role = self._selected_key_path()
        self.asset_type_hint = None
        self._sync_context(key_path, role)
        self.runner.shot_asset_dialog()

    def _on_log_toggled(self, shown: bool) -> None:
        self.log_browser.setVisible(shown)
        self.log_toggle.setText("LOG  ▾" if shown else "LOG  ▸")

    def _on_log_changed(self) -> None:
        """Show the newest log line in the status bar."""
        text = self.log_browser.toPlainText().rstrip().rsplit("\n", 1)[-1]
        self.last_log.setText(text)
        self.last_log.setToolTip(text)

    def _on_tree_selection(self, *_):
        """Show the selected shot or asset in the shot panel."""
        index = self.task_tree.currentIndex()
        if not index.isValid():
            self.shot_panel.show_empty()
            return
        item = self.tree_setter.model.itemFromIndex(index.siblingAtColumn(0))
        role = item.data(QtCore.Qt.ItemDataRole.UserRole)
        self._sync_context(self._key_path(item), role)
        if self._restoring_tree:
            return                      # the panel already shows this item
        if role in ("shot", "sequence", "asset", "set"):
            self.shot_panel.show_shot(self._key_path(item))
            return
        count = item.rowCount()
        if count:
            kind = {"episode": "sequence", "asset_type": "asset"}.get(role, "item")
            self.shot_panel.show_empty(
                item.text(),
                f"{count} {kind}{'s' if count != 1 else ''} — select one to see its tasks.",
            )
        else:
            self.shot_panel.show_empty(item.text(), "Nothing here yet.")

    def select_tree_path(self, key_path) -> bool:
        """Select the tree row at a settings key path. Returns False if missing."""
        if key_path and hasattr(self, "tabs"):
            tab = self._tab_for_group(key_path[0])
            if tab != self.tabs.currentIndex():
                with QtCore.QSignalBlocker(self.tabs):
                    self.tabs.setCurrentIndex(tab)
                self._apply_tab_root()
                self.task_tree.show()
                self.activity.hide()
                self.activity_empty.hide()
        item = self.tree_setter.model.invisibleRootItem()
        for key in key_path:
            match = None
            for row in range(item.rowCount()):
                child = item.child(row)
                if child.data(KEY_ROLE) == key:
                    match = child
                    break
            if match is None:
                return False
            item = match
        self.task_tree.setCurrentIndex(item.index())
        self.task_tree.scrollTo(item.index())
        return True

    def _after_tree_reload(self):
        """Re-select the shot that was shown before the tree was rebuilt."""
        if hasattr(self, "tabs"):
            self._apply_tab_root()
            if self._activity_tab():
                self.fill_activity()
                return
        key_path = getattr(self, "shot_panel", None) and self.shot_panel.key_path
        if not key_path or not self.select_tree_path(key_path):
            if hasattr(self, "shot_panel"):
                title, text = self.TAB_EMPTY[self.TABS[self.tabs.currentIndex()][0]]
                self.shot_panel.show_empty(title, text)

    def _setup_widgets(self):
        """Initialize logger, combos, tree, and UI elements."""
        self._build_layout()
        self.logger = LoggerSetup(self.log_browser).get_logger()
        logging.debug("Logger initialized for log browser.")

        # Apply default setup to all combo boxes
        for combo in (
            self.project_combo,
            self.episode_combo,
            self.sequence_combo,
            self.asset_type_combo,
        ):
            ComboSetup(combo).apply_defaults()
        logging.debug("Default settings applied to combo boxes.")

        self.tree_setter.init_tree()
        self.task_tree.setContextMenuPolicy(
            QtCore.Qt.ContextMenuPolicy.CustomContextMenu
        )
        logging.debug("Task tree initialized with context menu support.")

        self.usage_label.setToolTip(str(self.root_path))
        self.log_browser.setVisible(False)
        self._on_log_toggled(False)

        # Setup search bar action
        search_action = QAction(QIcon(icon_path("search.svg")), "Search", self.search_bar)
        self.search_bar.addAction(
            search_action, QLineEdit.ActionPosition.LeadingPosition
        )

    def _initial_load(self):
        """Run initial project and usage setup after UI load."""
        logging.debug("Performing initial load of projects and services.")
        self._populate_projects()
        self.services.update_usage()

        self._update_episodic_ui()
        self._populate_episodes()
        self._populate_sequences()
        self._update_header()

    def _connect_signals(self):
        """Connect signals to their respective handlers."""
        logging.debug("Connecting signals to handlers.")
        self.project_combo.currentIndexChanged.connect(self.on_project_changed)
        self.episode_combo.currentIndexChanged.connect(self.on_episode_changed)
        self.sequence_combo.currentIndexChanged.connect(self.on_sequence_changed)

        self.project_btn.clicked.connect(self.runner.show_project_dialog)
        self.episode_btn.clicked.connect(self.runner.show_episode_dialog)
        self.sequence_btn.clicked.connect(self.runner.show_sequence_dialog)
        self.shot_btn.clicked.connect(self.runner.show_shot_dialog)
        self.asset_btn.clicked.connect(self.runner.shot_asset_dialog)
        if self.set_btn is not None:
            self.set_btn.clicked.connect(self.runner.show_set_dialog)

        self.task_tree.selectionModel().currentChanged.connect(self._on_tree_selection)
        self.task_tree.customContextMenuRequested.connect(self._on_context_menu)

        self.debug.toggled.connect(self._on_debug_checked)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.log_browser.textChanged.connect(self._on_log_changed)
        self.search_bar.textChanged.connect(self._filter_items)

    def _setup_timer(self):
        """Setup recurring timer for usage updates."""
        timer = QtCore.QTimer(self)
        timer.timeout.connect(self.services.update_usage)
        timer.start(60000)
        logging.debug("Disk usage update timer started (interval: 60s).")

        # Live update: publishes, HIO saves and items made elsewhere (Houdini,
        # another launcher) show up without a restart. Checked every few
        # seconds while the window is active, less often while it is only
        # visible, and when it becomes active again (polling also sees saves from other machines
        # on a network share, which a file watcher can miss).
        self._live_state = None
        self._fresh_files: set[str] = set()
        self._live_timer = QtCore.QTimer(self)
        self._live_timer.timeout.connect(self._on_live_timer)
        self._ticks_in_background = 0
        self._live_timer.start(self.LIVE_INTERVAL_MS)
        QtWidgets_app = QtCore.QCoreApplication.instance()
        if QtWidgets_app is not None and hasattr(QtWidgets_app, "applicationStateChanged"):
            QtWidgets_app.applicationStateChanged.connect(self._on_app_state)

    LIVE_INTERVAL_MS = 5000
    BACKGROUND_TICKS = 3                  # in the background: every 3rd check
    FRESH_MS = 8000                       # how long new Activity rows stay lit

    def _live_signature(self):
        """(job, version files, record files, settings mtime) of the open job."""
        pc = self.proj_control
        if not pc.job:
            return None
        job = Path(pc.job_path)
        files = frozenset(store.snapshot(job))
        records = frozenset(str(r) for r in store.usd_root(job).glob("*/*/*/.records/*.json"))
        try:
            settings = (job / ".settings.json").stat().st_mtime
        except OSError:
            settings = 0
        return str(job), files, records, settings

    @staticmethod
    def _version_of_record(record) -> str | None:
        """Version file a .records/<name>.json belongs to."""
        record = Path(record)
        for f in record.parent.parent.glob(record.stem + ".*"):
            if f.is_file():
                return str(f)
        return None

    def _on_app_state(self, state) -> None:
        if state == QtCore.Qt.ApplicationState.ApplicationActive:
            self.check_for_changes()

    def _on_live_timer(self) -> None:
        """Check now, or every BACKGROUND_TICKS-th time while another window
        (Houdini, next to the launcher) is the active one."""
        if not self.isActiveWindow():
            self._ticks_in_background += 1
            if self._ticks_in_background < self.BACKGROUND_TICKS:
                return
        self._ticks_in_background = 0
        self.check_for_changes()

    def check_for_changes(self, force: bool = False) -> bool:
        """
        Redraw what is on screen when a publish, a publish record, an HIO
        save or a new, changed or omitted item appeared since the last check.
        Skipped while the window can't be seen, and while a menu or dialog is
        open (it may hold the tree row it was opened on); the change is then
        picked up by a later check. `force` checks anyway. True when something
        changed.
        """
        if not force and (
                not self.isVisible() or self.isMinimized()
                or QApplication.activePopupWidget() or QApplication.activeModalWidget()):
            return False
        try:
            state = self._live_signature()
        except Exception:
            logging.exception("Live update check failed")
            return False
        if state is not None and not state[3]:
            return False                # the settings are out of reach: keep the view
        previous, self._live_state = self._live_state, state
        if state is None or state == previous:
            return False
        same_job = previous is not None and previous[0] == state[0]
        tree_changed = False
        if not same_job or state[3] != previous[3]:
            if self.services.refresh_settings():
                # Compared with what the tree lists, so an item made between
                # loading the project and the first check is not missed
                tree_changed = settings_shape(self.proj_control.settings) != self.tree_setter.shape
            else:
                self._live_state = (*state[:3], None)       # read them next time
        if tree_changed:
            self._reload_tree_in_place()
        if not same_job:
            # First look at this job: its publishes are on screen already
            return tree_changed
        new_files = set(state[1] - previous[1])
        new_files |= {v for v in map(self._version_of_record, state[2] - previous[2]) if v}
        if new_files:
            self._fresh_files |= new_files
            self._announce(sorted(new_files))
            QtCore.QTimer.singleShot(self.FRESH_MS, self._clear_fresh)
        if self._activity_tab():
            self.fill_activity()
        if getattr(self.shot_panel, "key_path", None):
            self.shot_panel.refresh()
        if self._library_shown():
            self.library_view.browser.refresh()
        logging.debug("Live update: %d new or recorded versions", len(new_files))
        return True

    def refresh_now(self) -> None:
        """⟳ or F5: read the project list and the open project again,
        changed or not."""
        self.fill_project_combo()
        if self.proj_control.job is None:
            self.on_project_changed()
            return
        self.check_for_changes()                  # announces new publishes
        self.services.refresh_settings()
        self._reload_tree_in_place()
        if self._activity_tab():
            self.fill_activity()
        if getattr(self.shot_panel, "key_path", None):
            self.shot_panel.refresh()
        if self._library_shown():
            self.library_view.browser.refresh()
        logging.info("Refreshed %s", self.proj_control.job.name)

    def _tree_items(self, parent=None):
        """Every (first column) item of the project tree."""
        parent = parent or self.tree_setter.model.invisibleRootItem()
        for row in range(parent.rowCount()):
            item = parent.child(row)
            yield item
            yield from self._tree_items(item)

    def _tree_item(self, key_path):
        for item in self._tree_items():
            if self._key_path(item) == key_path:
                return item
        return None

    def _reload_tree_in_place(self) -> None:
        """Rebuild the project tree, keeping the selection, folded rows,
        scroll position, search and the shot panel as they are."""
        tree = self.task_tree
        selected, _role = self._selected_key_path()
        folded = [self._key_path(i) for i in self._tree_items()
                  if i.hasChildren() and not tree.isExpanded(i.index())]
        scroll = tree.verticalScrollBar().value()
        self._refresh_episode_combo()
        self.tree_setter.reload(notify=False)
        self._apply_tab_root()
        for item in list(self._tree_items()):
            if self._key_path(item) in folded:
                tree.collapse(item.index())
        if self.search_bar.text().strip():
            self._filter_items(self.search_bar.text())
        item = self._tree_item(selected) if selected else None
        if item is not None:
            self._restoring_tree = True
            try:
                tree.setCurrentIndex(item.index())
            finally:
                self._restoring_tree = False
        tree.verticalScrollBar().setValue(scroll)
        shown = self.shot_panel.key_path
        if (shown and not self.services.node(shown)) or (selected and item is None):
            title, text = self.TAB_EMPTY[self.TABS[self.tabs.currentIndex()][0]]
            self.shot_panel.show_empty(title, text)      # omitted elsewhere

    def _refresh_episode_combo(self) -> None:
        """List episodes made or omitted elsewhere, keeping the picked one:
        '+ New' puts sequences and shots in it."""
        combo = self.episode_combo
        names = [k for k, v in self.proj_control.settings.get("episodes", {}).items()
                 if isinstance(v, dict)]
        if not self.is_episodic or sorted(names) == sorted(
                combo.itemText(i) for i in range(combo.count())):
            return
        current = combo.currentText()
        with QtCore.QSignalBlocker(combo):
            combo.clear()
            combo.addItems(names)
            combo.setCurrentIndex(max(combo.findText(current), 0) if names else -1)
        if combo.currentText() != current:
            self.on_episode_changed()

    def _announce(self, files) -> None:
        """'New publish: sq01_sh01 anim v004 by agorgec' in the status bar."""
        # Only real publishes: not the empty layers and unit layer the
        # launcher creates for a new shot, asset or set
        recs = [r for r in map(store.read_version, files) if r and not (r.empty or r.structural)]
        notes = [f"{r.unit} {layer_label(r)} {r.label}"
                 + (" (first publish)" if store.is_first_publish(r) else "")
                 + (f" by {r.user}" if r.user else "")
                 for r in recs[:3]]
        if notes:
            more = f"  (+{len(recs) - 3} more)" if len(recs) > 3 else ""
            text = "New publish: " + ", ".join(notes) + more
            logging.info(text)
            self.last_log.setText(text)          # without the log line's prefix

    def _clear_fresh(self) -> None:
        self._fresh_files.clear()
        if self._activity_tab():
            self.fill_activity()

    # ----------------------------
    # SIGNAL HANDLERS
    # ----------------------------
    def _populate_projects(self) -> None:
        """Populate projects combo box from available project folders."""
        logging.debug("Populating project combo box.")
        self.fill_project_combo()
        self._setup_project_combo_extras()

        self._set_job()
        self.tree_setter.reload()
        logging.debug("Project tree reloaded.")

    # ------------------------------------------
    # Favourite projects
    # ------------------------------------------
    def _project_folder(self, name: str) -> Path:
        return Path(self.root_path) / name

    def fill_project_combo(self, select: str | None = None) -> None:
        """
        (Re)fill the PROJECT picker: favourites first (★, by name), a
        separator, then every other project by name. Keeps the shown project
        (or selects `select`) without emitting a project change.
        """
        combo = self.project_combo
        current = select or combo.currentText()
        projects = self.proj_control.get_valid_projects()
        favs = set(userprefs.favourite_projects())
        fav_names = sorted((p for p in projects if str(self._project_folder(p).resolve()) in favs),
                           key=str.lower)
        others = [p for p in projects if p not in fav_names]
        star = QIcon(icon_path("star.svg"))
        old = combo.blockSignals(True)
        try:
            combo.clear()
            for name in fav_names:
                combo.addItem(star, name)
                combo.setItemData(combo.count() - 1, "Favourite · right-click to remove",
                                  QtCore.Qt.ItemDataRole.ToolTipRole)
            if fav_names and others:
                combo.insertSeparator(combo.count())
            for name in others:
                combo.addItem(name)
            index = combo.findText(current, QtCore.Qt.MatchFlag.MatchFixedString) if current else -1
            combo.setCurrentIndex(index if index >= 0 else (0 if combo.count() else -1))
        finally:
            combo.blockSignals(old)
        logging.debug("Projects populated: favourites %s, others %s", fav_names, others)
        self._update_fav_button()

    def _setup_project_combo_extras(self) -> None:
        """Type-to-filter (any part of the name) and right-click favourites
        in the dropdown. Runs once."""
        if getattr(self, "_project_extras_done", False):
            return
        self._project_extras_done = True
        completer = self.project_combo.completer()
        if completer is not None:
            completer.setFilterMode(QtCore.Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)
            completer.setCompletionMode(completer.CompletionMode.PopupCompletion)
        view = self.project_combo.view()
        view.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(self._on_project_list_menu)

    def _on_project_list_menu(self, pos) -> None:
        """Right-click on a project in the dropdown: add/remove favourite."""
        view = self.project_combo.view()
        index = view.indexAt(pos)
        name = index.data() if index.isValid() else None
        if not name:
            return
        fav = userprefs.is_favourite(self._project_folder(name))
        menu = QMenu(view)
        action = menu.addAction("Remove from favourites" if fav else "Add to favourites")
        if menu.exec(view.viewport().mapToGlobal(pos)) == action:
            self.set_project_favourite(name, not fav)
            self.project_combo.showPopup()

    def set_project_favourite(self, name: str, on: bool) -> None:
        """Add or remove a project from the favourites and refill the picker."""
        try:
            userprefs.set_favourite(self._project_folder(name), on)
        except OSError as e:
            logging.error("Cannot save favourites: %s", e)
            return
        self.fill_project_combo()
        logging.info("%s %s favourites", name, "added to" if on else "removed from")

    def _toggle_current_favourite(self) -> None:
        name = self.project_combo.currentText()
        if name and self.project_combo.findText(name, QtCore.Qt.MatchFlag.MatchFixedString) >= 0:
            self.set_project_favourite(name, not userprefs.is_favourite(self._project_folder(name)))
        else:
            self._update_fav_button()

    def _update_fav_button(self) -> None:
        """Filled star when the shown project is a favourite."""
        btn = getattr(self, "fav_btn", None)
        if btn is None:
            return
        name = self.project_combo.currentText()
        on = bool(name) and userprefs.is_favourite(self._project_folder(name))
        btn.setChecked(on)
        btn.setText("★" if on else "☆")
        btn.setToolTip(f"Remove {name} from favourites" if on else
                       f"Add {name} to favourites (listed first)" if name else "Favourite project")

    def _populate_combo(self, section: str, combo, parent: str | None = None) -> None:
        """
        Populate a QComboBox with items from project settings.

        Args:
            section (str): Section to fetch (e.g., "episodes", "sequences").
            combo (QComboBox): ComboBox to populate.
            parent (str, optional): Parent key (e.g., episode name).
        """
        logging.debug("Populating combo '%s' with parent: %s", section, parent)
        combo.clear()

        # Select source dict depending on parent
        if parent:
            items = list(
                self.proj_control.settings.get("episodes", {}).get(parent, {}).keys()
            )
        else:
            items = list(self.proj_control.settings.get(section, {}).keys())

        # Filter out internal keys
        items = [item for item in items if item not in ("resolved_paths", "user_role")]
        if not items:
            logging.debug("No items found for section '%s'", section)
            return

        # Build label
        if section == "episodes":
            label = f"episodes: {items} for project: {self.proj_control.job.name}"
        elif section == "sequences" and self.is_episodic and parent:
            label = f"sequences: {items} for episode: {parent}"
        else:
            label = f"sequences: {items} for project: {self.proj_control.job.name}"

        ComboSetup(combo).populate_combo(items, label)
        logging.debug("Populated combo '%s' with items: %s", section, items)

        if section == "episodes":
            self._set_episode()
        else:
            self._set_sequence()

    def _populate_episodes(self) -> None:
        """Populate episodes if project is episodic."""
        if self.is_episodic:
            logging.debug("Populating episodes for episodic project.")
            self._populate_combo("episodes", self.episode_combo)

    def _populate_sequences(self) -> None:
        """Populate sequences depending on whether episode is set."""
        if self.proj_control.job is not None:
            parent = self.episode.name if self.episode else None
            logging.debug("Populating sequences (parent episode: %s)", parent)
            self._populate_combo("sequences", self.sequence_combo, parent=parent)

    def _update_header(self) -> None:
        """Show the current project's name and details above the tree."""
        if self.page_title is None:
            return
        job = self.proj_control.job
        if job is None:
            self.page_title.setText("No project")
            self.page_subtitle.setText("Create or pick a project to get started")
            return
        details = ["Episodic" if self.is_episodic else "Sequences"]
        fps = self.proj_control.settings.get("fps")
        if fps:
            details.append(f"{fps:g} fps")
        self.page_title.setText(job.name)
        self.page_subtitle.setText("  ·  ".join(details))

    def on_project_changed(self):
        """Handle project change event."""
        logging.debug("Project changed.")
        self._update_fav_button()
        self._set_job()
        self._update_header()
        self._update_episodic_ui()
        self._populate_episodes()
        self._populate_sequences()
        self.tree_setter.reload()
        if self._library_shown():
            self.library_view.sync_job()

    def on_episode_changed(self):
        """Handle episode change event."""
        logging.debug("Episode changed.")
        self._set_episode()
        self._populate_sequences()

    def on_sequence_changed(self):
        """Handle sequence change event."""
        logging.debug("Sequence changed.")
        self._set_sequence()

    # ------------------------------------------
    # Helper Methods
    # ------------------------------------------
    def _set_job(self) -> Job | None:
        """Set and load the active project job."""
        project_name = self.project_combo.currentText()
        if not project_name:
            logging.debug("No project selected in project_combo.")
            return None

        job_path = Path(self.root_path) / project_name
        logging.debug("Setting job for project: %s (path: %s)", project_name, job_path)

        try:
            # set_job loads the settings; read fps/episodic/units from them after.
            # Jobs made before up_axis/meters_per_unit existed default to Y / 1.0
            self.proj_control.set_job(Job(project_name, None, False))
            settings = self.proj_control.settings
            job = self.proj_control.job
            job.fps = settings.get("fps")
            job.episodic = bool(settings.get("episodic", False))
            job.up_axis = settings.get("up_axis", "Y")
            job.meters_per_unit = settings.get("meters_per_unit", 1.0)
            logging.debug("Job set: %s", job)
            return job

        except Exception as e:
            logging.exception("Failed to set job for project '%s': %s", project_name, e)
            self.proj_control.job = None
            self.proj_control.job_path = None
            self.proj_control.settings = {}
            QMessageBox.warning(
                self, "Cannot open project", f"Project '{project_name}': {e}"
            )
            return None

    def _set_episode(self):
        """Set current episode based on episode combo selection."""
        if self.is_episodic and self.episode_combo.count():
            episode = self.episode_combo.currentText()
            self.episode = Episode(episode)
            logging.debug("Episode set: %s", episode)
        else:
            self.episode = None

    def _set_sequence(self):
        """Set current sequence based on sequence combo selection."""
        if self.sequence_combo.count():
            sequence = self.sequence_combo.currentText()
            self.sequence = Sequence(sequence)
            logging.debug("Sequence set: %s", sequence)
        else:
            self.sequence = None

    def _update_episodic_ui(self):
        """Enable/disable episode controls based on episodic setting."""
        logging.debug(
            "Updating episodic UI elements (is_episodic=%s)", self.is_episodic
        )
        self.episode_combo.clear()
        self.episode_combo.setEnabled(self.is_episodic)
        self.episode_btn.setEnabled(self.is_episodic)
        self.episode_label.setEnabled(self.is_episodic)
        if hasattr(self, "_episode_box"):
            self._episode_box.setVisible(self.is_episodic)

    def _on_debug_checked(self, checked):
        """Switch debug logging on or off (and open the log when switching on)."""
        if checked:
            self.log_toggle.setChecked(True)
            self.logger.setLevel(logging.DEBUG)
            logging.debug("Debug mode enabled.")
        else:
            self.logger.setLevel(logging.INFO)
            logging.info("Debug mode disabled.")

    def _filter_items(self, text):
        """Filter items in task tree (or the activity list) based on search text."""
        if self._activity_tab() and hasattr(self, "activity"):
            self.fill_activity()
        logging.debug("Filtering items with text: '%s'", text)
        text = text.strip().lower()
        model = self.task_tree.model()
        root = model.invisibleRootItem()
        tree = self.task_tree

        def filter_item(item, parent_matched=False):
            matched = text in item.text().lower() if text else True
            show_all_children = parent_matched or matched

            child_match = False
            for i in range(item.rowCount()):
                child = item.child(i)
                if filter_item(child, show_all_children):
                    child_match = True

            index = item.index()
            parent_index = index.parent()
            row = item.row()

            should_show = parent_matched or matched or child_match
            tree.setRowHidden(row, parent_index, not should_show)

            return should_show

        for i in range(root.rowCount()):
            filter_item(root.child(i))

    def _on_context_menu(self, pos):
        """Show context menu on task tree item."""
        index = self.task_tree.indexAt(pos)
        if not index.isValid():
            return  # clicked empty area

        item = self.task_tree.model().itemFromIndex(index.siblingAtColumn(0))
        menu = QMenu(self)

        logging.debug("Context menu opened on item: %s", item.text())

        role = item.data(QtCore.Qt.ItemDataRole.UserRole)
        key_path = self._key_path(item)
        # Same entries as '+ New', for the clicked row
        new_actions = {}
        if role in ("sequence", "shot"):
            seq = self._selected_sequence(key_path, role)
            new_actions[menu.addAction(f"New shot in {seq}…")] = self._new_shot
        elif role == "episode" or key_path in (["sequences"], ["episodes"]):
            new_actions[menu.addAction("New sequence…")] = self._new_sequence
        elif key_path and key_path[0] == "assets":
            new_actions[menu.addAction("New asset…")] = self._new_asset
        elif key_path and key_path[0] == "sets":
            new_actions[menu.addAction("New set…")] = self.runner.show_set_dialog
        if new_actions:
            menu.addSeparator()

        go_to = menu.addAction(QIcon(icon_path("folder-open.svg")), "Open folder")

        assign_set = None
        if item.data(QtCore.Qt.ItemDataRole.UserRole) in ("sequence", "shot"):
            assign_set = menu.addAction("Assign set…")

        omit = None
        if item.data(QtCore.Qt.ItemDataRole.UserRole) in (
            "episode",
            "sequence",
            "shot",
            "asset",
            "set",
        ):
            menu.addSeparator()
            omit = menu.addAction(f"Omit '{item.text()}'")

        # Right-click selects the row, so '+ New' entries use it as context
        self.task_tree.setCurrentIndex(index.siblingAtColumn(0))
        action = menu.exec(self.task_tree.viewport().mapToGlobal(pos))
        if action in new_actions:
            new_actions[action]()
        elif action == go_to:
            self.services.open_in_file_manager(
                self.services.folder_for(self._key_path(item))
            )
        elif assign_set and action == assign_set:
            self._assign_set(item)
        elif omit and action == omit:
            logging.debug("Omit selected for item: %s", item.text())
            msg = QMessageBox(self)
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setWindowTitle("Confirm Task Omission")
            msg.setText("Are you sure you want to omit the selected component?")
            msg.setInformativeText(
                "Its folders will be moved to the project's _archive folder."
            )
            msg.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            msg.setDefaultButton(QMessageBox.StandardButton.No)
            result = msg.exec()
            if result == QMessageBox.StandardButton.Yes:
                key_path = self._key_path(item)
                try:
                    archive = self.proj_control.omit(key_path)
                except Exception as e:
                    logging.exception("Omit failed for %s", key_path)
                    QMessageBox.critical(self, "Omit failed", str(e))
                else:
                    logging.info(
                        "Omitted %s; folders archived to %s",
                        "/".join(key_path),
                        archive,
                    )
                self._update_episodic_ui()
                self._populate_episodes()
                self._populate_sequences()
                self.tree_setter.reload()
            else:
                logging.debug("Omit cancelled for item: %s", item.text())

    def _assign_set(self, item) -> None:
        """Pick the set (Shot Builder set unit) of a sequence or shot."""
        key_path = self._key_path(item)
        is_sequence = item.data(QtCore.Qt.ItemDataRole.UserRole) == "sequence"
        set_names = self.proj_control.sets()
        if not set_names:
            QMessageBox.information(
                self,
                "No sets",
                "Create a set first (SETS tab › + New).",
            )
            return

        node = self.proj_control.settings
        for key in key_path:
            node = node.get(key, {}) if isinstance(node, dict) else {}
        current = linked_set(node) if isinstance(node, dict) else None
        first = "None" if is_sequence else "From sequence"
        options = [first] + set_names
        choice, ok = QInputDialog.getItem(
            self,
            "Assign set",
            f"Set for '{item.text()}':"
            + ("" if is_sequence else "\n(layered on top of its sequence's)"),
            options,
            options.index(current) if current in set_names else 0,
            False,
        )
        if not ok:
            return
        set_name = None if choice == first else choice
        try:
            self.proj_control.assign_set(key_path, set_name)
        except Exception as e:
            logging.exception("Could not assign a set to %s", key_path)
            QMessageBox.critical(self, "Could not assign set", str(e))
            return
        logging.info(
            "Set of %s is now %s (Shot Builder updates on next Houdini launch)",
            "/".join(key_path),
            set_name,
        )
        self.tree_setter.reload()

    @staticmethod
    def _key_path(item) -> list[str]:
        """Full settings key path of a tree item, root first."""
        keys = []
        while item is not None:
            keys.append(item.data(KEY_ROLE) or item.text())
            item = item.parent()
        keys.reverse()
        return keys

    # ------------------------------------------
    # Properties
    # ------------------------------------------
    @property
    def is_episodic(self) -> bool:
        """Return True if project settings indicate episodic structure."""
        return bool(self.proj_control.settings.get("episodic", False))
