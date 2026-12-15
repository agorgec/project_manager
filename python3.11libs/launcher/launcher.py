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
import logging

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
    QFrame,
    QScrollArea,
    QSplitter,
)
from PyQt6 import QtCore, uic
from PyQt6.QtGui import QIcon, QAction

from launcher.widgets import ComboSetup, TreeSetup, KEY_ROLE
from launcher.dialcontrol import DialogRunner
from launcher.services import Services
from launcher.shotpanel import ShotPanel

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

    def _make_sidebar_scrollable(self):
        """
        Put the sidebar in a scroll area, so on short screens (or with large
        display scaling) it scrolls instead of squashing and cropping.
        """
        sidebar = self.findChild(QFrame, "sidebar")
        root = self.layout()
        if sidebar is None or root is None:
            return
        index = root.indexOf(sidebar)
        root.removeWidget(sidebar)

        scroll = QScrollArea(self)
        scroll.setObjectName("sidebar_scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setWidget(sidebar)
        scroll.setFixedWidth(sidebar.minimumWidth() + 24)
        root.insertWidget(index, scroll)

    def _build_shot_panel(self):
        """
        Put the project tree and the shot panel side by side: the tree lists
        episodes, sequences, shots and assets; the panel shows the selected
        shot's tasks and versions.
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
        splitter.setHandleWidth(14)
        splitter.addWidget(tree_card)
        splitter.addWidget(self.shot_panel)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        tree_card.setMinimumWidth(240)
        self.shot_panel.setMinimumWidth(380)
        main_layout.insertWidget(index, splitter, 1)

        tree_lbl = self.findChild(QLabel, "tree_lbl")
        if tree_lbl:
            tree_lbl.setText("PROJECT")
        tree_hint = self.findChild(QLabel, "tree_hint")
        if tree_hint:
            tree_hint.setText("Select a sequence, shot or asset")

    def _on_tree_selection(self, *_):
        """Show the selected shot or asset in the shot panel."""
        index = self.task_tree.currentIndex()
        if not index.isValid():
            self.shot_panel.show_empty()
            return
        item = self.tree_setter.model.itemFromIndex(index.siblingAtColumn(0))
        role = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if role in ("shot", "sequence", "asset"):
            self.shot_panel.show_shot(self._key_path(item))
            return
        count = item.rowCount()
        if count:
            kind = {"episode": "sequences", "asset_type": "assets"}.get(role, "items")
            self.shot_panel.show_empty(
                item.text(), f"{count} {kind} — select one to see its tasks."
            )
        else:
            self.shot_panel.show_empty(item.text(), "Nothing here yet.")

    def select_tree_path(self, key_path) -> bool:
        """Select the tree row at a settings key path. Returns False if missing."""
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
        key_path = getattr(self, "shot_panel", None) and self.shot_panel.key_path
        if not key_path or not self.select_tree_path(key_path):
            if hasattr(self, "shot_panel"):
                self.shot_panel.show_empty()

    def _setup_widgets(self):
        """Initialize logger, combos, tree, and UI elements."""
        self._make_sidebar_scrollable()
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
        self._build_shot_panel()
        logging.debug("Task tree initialized with context menu support.")

        self.usage_label.setToolTip(str(self.root_path))
        self.log_browser.setVisible(False)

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

        self.task_tree.selectionModel().currentChanged.connect(self._on_tree_selection)
        self.task_tree.customContextMenuRequested.connect(self._on_context_menu)

        self.debug.toggled.connect(self._on_debug_checked)
        self.search_bar.textChanged.connect(self._filter_items)

    def _setup_timer(self):
        """Setup recurring timer for usage updates."""
        timer = QtCore.QTimer(self)
        timer.timeout.connect(self.services.update_usage)
        timer.start(60000)
        logging.debug("Disk usage update timer started (interval: 60s).")

    # ----------------------------
    # SIGNAL HANDLERS
    # ----------------------------
    def _populate_projects(self) -> None:
        """Populate projects combo box from available project folders."""
        logging.debug("Populating project combo box.")
        valid_projects = self.proj_control.get_valid_projects()
        if valid_projects:
            label = f"projects: {str(valid_projects)}"
            ComboSetup(self.project_combo).populate_combo(valid_projects, label)
            logging.debug("Projects populated: %s", valid_projects)

        self._set_job()
        self.tree_setter.reload()
        logging.debug("Project tree reloaded.")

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
        self._set_job()
        self._update_header()
        self._update_episodic_ui()
        self._populate_episodes()
        self._populate_sequences()
        self.tree_setter.reload()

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

    def _on_debug_checked(self, checked):
        """Toggle debug log visibility and logging level."""
        self.log_browser.setVisible(checked)
        if checked:
            self.logger.setLevel(logging.DEBUG)
            logging.debug("Debug mode enabled.")
        else:
            self.logger.setLevel(logging.INFO)
            logging.info("Debug mode disabled.")

    def _filter_items(self, text):
        """Filter items in task tree based on search text."""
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

        go_to = menu.addAction(QIcon(icon_path("folder-open.svg")), "Open folder")

        omit = None
        if item.data(QtCore.Qt.ItemDataRole.UserRole) in (
            "episode",
            "sequence",
            "shot",
            "asset",
        ):
            menu.addSeparator()
            omit = menu.addAction(f"Omit '{item.text()}'")

        action = menu.exec(self.task_tree.viewport().mapToGlobal(pos))
        if action == go_to:
            self.services.open_in_file_manager(
                self.services.folder_for(self._key_path(item))
            )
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
