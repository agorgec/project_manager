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
    QListView,
)
from PyQt6 import QtCore, uic

from launcher.widgets import ComboSetup, TreeSetup
from launcher.dialcontrol import DialogRunner
from launcher.services import Services

from utils.setman import SettingsManager
from utils.domain import Job, Episode, Sequence
from utils.projcontrol import ProjectController
from utils.logger import LoggerSetup


class Launcher(QWidget):
    THIS_FOLDER = Path(__file__).parent
    UI_FOLDER = THIS_FOLDER / ".." / ".." / "ui"

    def __init__(self, root_path):
        super().__init__()
        self.root_path = Path(root_path)

        self.proj_settings: dict = {}
        self.episode: Episode | None = None
        self.sequence: Sequence | None = None

        self.proj_control = ProjectController(self.root_path)
        self.runner = DialogRunner(self)
        self.tree_setter = TreeSetup(self)
        self.services = Services(self)

        self._load_ui()
        self._setup_widgets()
        self._initial_load()
        self._connect_signals()
        self._setup_timer()

    # ------------------------------------------
    # Initialization Methods
    # ------------------------------------------
    def _load_ui(self):
        """Load the UI file."""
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

        self.search_bar: QLineEdit = self.findChild(QLineEdit, "search_lnEdit")

        self.task_tree: QTreeView = self.findChild(QTreeView, "task_tree")

        self.debug: QCheckBox = self.findChild(QCheckBox, "debug_chBox")
        self.log_browser: QTextBrowser = self.findChild(QTextBrowser, "log_browser")

        self.proj_size_label: QLabel = self.findChild(QLabel, "proj_size_label")

        self.usage_label: QLabel = self.findChild(QLabel, "usage_label")
        self.episode_label: QLabel = self.findChild(QLabel, "ep_lbl")

        self.usage_bar: QProgressBar = self.findChild(QProgressBar, "progressBar")

    def _setup_widgets(self):
        self.logger = LoggerSetup(self.log_browser).get_logger()

        for combo in (
            self.project_combo,
            self.episode_combo,
            self.sequence_combo,
            self.asset_type_combo,
        ):
            ComboSetup(combo).apply_defaults()

        self.tree_setter.init_tree()
        self.task_tree.setContextMenuPolicy(
            QtCore.Qt.ContextMenuPolicy.CustomContextMenu
        )

        self.usage_label.setText(f"Disk Usage @ {self.root_path}: ")
        self.log_browser.setVisible(False)

    def _initial_load(self):
        self._populate_projects()
        self.services.update_usage()

        self._update_episodic_ui()
        self._populate_episodes()
        self._populate_sequences()

    def _connect_signals(self):
        self.project_combo.currentIndexChanged.connect(self.on_project_changed)
        self.episode_combo.currentIndexChanged.connect(self.on_episode_changed)
        self.sequence_combo.currentIndexChanged.connect(self.on_sequence_changed)

        self.project_btn.clicked.connect(self.runner.show_project_dialog)
        self.episode_btn.clicked.connect(self.runner.show_episode_dialog)
        self.sequence_btn.clicked.connect(self.runner.show_sequence_dialog)
        self.shot_btn.clicked.connect(self.runner.show_shot_dialog)
        self.asset_btn.clicked.connect(self.runner.shot_asset_dialog)

        self.task_tree.doubleClicked.connect(self.services.launch_houdini)
        self.task_tree.customContextMenuRequested.connect(
            self.tree_setter.on_context_menu
        )

        self.debug.toggled.connect(self._on_debug_checked)

        self.search_bar.textChanged.connect(self._filter_items)

    def _setup_timer(self):
        """Setup timer for usage updates."""
        timer = QtCore.QTimer(self)
        timer.timeout.connect(self.services.update_usage)
        timer.start(60000)

    # ----------------------------
    # SIGNAL HANDLERS
    # ----------------------------
    def _populate_projects(self) -> None:
        """Populate projects combo box."""
        valid_projects = self.proj_control.get_valid_projects()
        if valid_projects:
            label = f"projects: {str(valid_projects)}"
            ComboSetup(self.project_combo).populate_combo(valid_projects, label)

        self._set_job()
        self.tree_setter.reload()

    def _populate_episodes(self) -> None:
        self.episode_combo.clear()
        if self.is_episodic:
            episodes = list(self.proj_settings.get("episodes", {}).keys())
            if episodes:
                label = f"episodes: {str(episodes)} for the project: {self.proj_control.job.name}"
                ComboSetup(self.episode_combo).populate_combo(episodes, label)
                self._set_episode()

    def _populate_sequences(self) -> None:
        self.sequence_combo.clear()
        if self.episode:
            sequences = list(
                self.proj_settings.get("episodes", {}).get(self.episode.name, {}).keys()
            )
        else:
            sequences = list(self.proj_settings.get("sequences", {}).keys())
        if sequences:
            if self.is_episodic:
                label = f"sequences: {str(sequences)} for the episode: {self.episode}"
            else:
                label = f"sequences: {str(sequences)} for the project: {self.proj_control.job.name}"
            ComboSetup(self.sequence_combo).populate_combo(sequences, label)
            self._set_sequence()

    def on_project_changed(self):
        self._set_job()
        self._update_episodic_ui()
        self._populate_episodes()
        self._populate_sequences()
        self.tree_setter.reload()

    def on_episode_changed(self):
        self._set_episode()
        self._populate_sequences()

    def on_sequence_changed(self):
        self._set_sequence()

    # ------------------------------------------
    # Helper Methods
    # ------------------------------------------
    def _set_job(self) -> Job | None:
        project_name = self.project_combo.currentText()
        if not project_name:
            logging.debug("No project selected in project_combo.")
            return None

        job_path = Path(self.root_path) / project_name
        logging.debug("Setting job for project: %s (path: %s)", project_name, job_path)

        try:
            settings = SettingsManager(job_path).load()
            logging.debug("Loaded settings: %s", settings)

            fps = settings.get("fps")
            episodic = settings.get("episodic")
            logging.debug("Parsed settings -> fps: %s, episodic: %s", fps, episodic)

            job = Job(project_name, fps, episodic)
            logging.debug("Created Job instance: %s", job)

            self.proj_settings = settings
            self.proj_control.set_job(job)
            logging.debug("Job successfully set in proj_control.")

            return job

        except Exception as e:
            logging.exception("Failed to set job for project '%s': %s", project_name, e)
            return None

    def _set_episode(self):
        if self.is_episodic and self.episode_combo.count():
            episode = self.episode_combo.currentText()
            self.episode = Episode(episode)
        else:
            self.episode = None

    def _set_sequence(self):
        if self.sequence_combo.count():
            sequence = self.sequence_combo.currentText()
            self.sequence = Sequence(sequence)
        else:
            self.sequence = None

    def _update_episodic_ui(self):
        self.episode_combo.setEnabled(self.is_episodic)
        self.episode_btn.setEnabled(self.is_episodic)
        self.episode_label.setEnabled(self.is_episodic)

    def _on_debug_checked(self, checked):
        self.log_browser.setVisible(checked)
        if checked:
            self.logger.setLevel(logging.DEBUG)
        else:
            self.logger.setLevel(logging.INFO)

    def _filter_items(self, text):
        text = text.strip().lower()
        model = self.task_tree.model()
        root = model.invisibleRootItem()
        tree = self.task_tree

        def filter_item(item, parent_matched=False):
            # Check if current item matches
            matched = text in item.text().lower() if text else True

            # If parent matched, this item should be visible regardless of its own match
            # If current item matches, all its children should be visible
            show_all_children = parent_matched or matched

            child_match = False
            for i in range(item.rowCount()):
                child = item.child(i)
                # Pass down whether this item (parent) matched
                if filter_item(child, show_all_children):
                    child_match = True

            index = item.index()
            parent_index = index.parent()
            row = item.row()

            # Show item if:
            # - Parent matched (parent_matched = True), OR
            # - Current item matches, OR
            # - Any child matches
            should_show = parent_matched or matched or child_match
            tree.setRowHidden(row, parent_index, not should_show)

            return should_show

        for i in range(root.rowCount()):
            filter_item(root.child(i))

    @property
    def is_episodic(self) -> bool:
        return bool(self.proj_settings.get("episodic", False))
