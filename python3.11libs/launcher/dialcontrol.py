"""
dialogs.py

This module defines the dialog system for creating and managing project
entities (Projects, Episodes, Sequences, Shots, and Assets) within the launcher.

Key features:
- BaseDialog: Generic wrapper around `QDialog` for loading .ui files.
- Specialized dialog classes for each entity type (Project, Episode, Sequence, Shot, Asset).
- DialogRunner: A centralized manager for running dialogs, handling user input,
  creating domain objects (`Job`, `Episode`, `Sequence`, `Shot`, `Asset`),
  updating the launcher state, and refreshing the task tree.
- Utility context manager (`block_signals`) to temporarily disable Qt signals
  while programmatically modifying UI widgets.

This module assumes the existence of:
- A `launcher` object that provides UI components (combo boxes, tree views) and
  project control logic (`proj_control`, `tree_setter`).
- Domain classes from `utils.domain` (Job, Episode, Sequence, Shot, Asset).
"""

from contextlib import contextmanager
from PyQt6.QtWidgets import QDialog, QComboBox
from PyQt6.QtGui import QRegularExpressionValidator
from PyQt6 import QtCore, uic
from utils.domain import Job, Episode, Sequence, Shot, Asset


class BaseDialog(QDialog):
    """Base dialog loader class for UI-based dialogs."""

    def __init__(self, parent=None, ui_filename=None):
        """
        Load a dialog from a .ui file.

        Args:
            parent (QWidget): Parent widget, must provide THIS_FOLDER.
            ui_filename (str): The filename of the .ui file to load.
        """
        super().__init__(parent)
        if parent is None:
            raise ValueError("Parent must be provided to locate UI path")
        if not ui_filename:
            raise ValueError("UI filename is required")

        # Construct the absolute path to the .ui file
        ui_path = parent.THIS_FOLDER / ".." / ".." / "ui" / ui_filename
        uic.loadUi(str(ui_path), self)


# --------- Specialized dialog wrappers --------- #


class ProjectDialog(BaseDialog):
    """Dialog for creating/editing a Project (Job)."""

    def __init__(self, parent=None):
        super().__init__(parent, "job_dialog.ui")


class EpisodeDialog(BaseDialog):
    """Dialog for creating/editing an Episode."""

    def __init__(self, parent=None):
        super().__init__(parent, "episode_dialog.ui")


class AssetDialog(BaseDialog):
    """Dialog for creating/editing an Asset."""

    def __init__(self, parent=None):
        super().__init__(parent, "asset_dialog.ui")


class SequenceDialog(BaseDialog):
    """Dialog for creating/editing a Sequence."""

    def __init__(self, parent=None):
        super().__init__(parent, "sequence_dialog.ui")


class ShotDialog(BaseDialog):
    """Dialog for creating/editing a Shot."""

    def __init__(self, parent=None):
        super().__init__(parent, "shot_dialog.ui")


# --------- Utilities --------- #


@contextmanager
def block_signals(obj: QtCore.QObject):
    """
    Context manager to temporarily block signals for a Qt object.

    Usage:
        with block_signals(combo_box):
            combo_box.addItem("Example")
    """
    old_state = obj.blockSignals(True)
    try:
        yield
    finally:
        obj.blockSignals(old_state)


# --------- Dialog Runner --------- #


class DialogRunner:
    """
    Centralized manager for showing dialogs and creating corresponding domain objects.

    Responsibilities:
    - Run dialogs (Project, Episode, Sequence, Shot, Asset).
    - Extract user input and create domain objects (`Job`, `Episode`, etc.).
    - Update launcher state, UI widgets, and refresh task trees.
    """

    def __init__(self, launcher):
        """
        Initialize the DialogRunner.

        Args:
            launcher: The main launcher object (provides project control and UI components).
        """
        self.launcher = launcher

    def run_dialog(self, dialog_cls, name_attr, on_accept):
        """
        Generic runner for dialogs.

        Args:
            dialog_cls (BaseDialog): The dialog class to instantiate.
            name_attr (str): Name of the QLineEdit field to validate.
            on_accept (callable): Function to run if dialog is accepted.
        """
        dialog = dialog_cls(self.launcher)

        # Add name validator to ensure alphanumeric/underscore naming
        getattr(dialog, name_attr).setValidator(DialogRunner.get_name_validator())

        if dialog.exec():  # Run dialog modally
            on_accept(dialog)

    # --------- Project --------- #
    def show_project_dialog(self):
        """Open Project creation dialog and update launcher state."""

        def on_accept(dialog):
            text = dialog.project_name_lnEdit.text()
            fps_val = dialog.fps_val_dspBox.value()
            episodic = dialog.episodic_radBtn.isChecked()
            new_project = Job(text, fps_val, episodic)

            # Save job in project control
            self.launcher.proj_control.set_job(new_project)
            self.launcher.proj_control.create_job()

            # Update project combo box safely (no signals fired)
            with block_signals(self.launcher.project_combo):
                DialogRunner.insert_alphabetically(self.launcher.project_combo, text)
                DialogRunner.set_job_combo_to_current(self.launcher.project_combo, text)

            # Trigger project-changed callbacks
            self.launcher.on_project_changed()
            self.launcher.tree_setter.reload()

        self.run_dialog(ProjectDialog, "project_name_lnEdit", on_accept)

    # --------- Episode --------- #
    def show_episode_dialog(self):
        """Open Episode creation dialog and update launcher state."""

        def on_accept(dialog):
            text = dialog.episode_name_lnEdit.text()
            episode = Episode(text)

            self.launcher.proj_control.create_episode(episode)

            with block_signals(self.launcher.episode_combo):
                DialogRunner.insert_alphabetically(self.launcher.episode_combo, text)
                DialogRunner.set_job_combo_to_current(self.launcher.episode_combo, text)

            self.launcher.on_episode_changed()
            self.launcher.tree_setter.reload()

        self.run_dialog(EpisodeDialog, "episode_name_lnEdit", on_accept)

    # --------- Sequence --------- #
    def show_sequence_dialog(self):
        """Open Sequence creation dialog (requires job & episode if episodic)."""

        def on_accept(dialog):
            text = dialog.sequence_name_lnEdit.text()
            sequence = Sequence(text)

            self.launcher.proj_control.create_sequence(sequence, self.launcher.episode)

            with block_signals(self.launcher.sequence_combo):
                DialogRunner.insert_alphabetically(self.launcher.sequence_combo, text)
                DialogRunner.set_job_combo_to_current(
                    self.launcher.sequence_combo, text
                )

            self.launcher.on_sequence_changed()
            self.launcher.tree_setter.reload()

        # Only allow sequence creation if job exists and episodic rules are met
        if self.launcher.proj_control.job:
            if not self.launcher.is_episodic or self.launcher.episode:
                self.run_dialog(SequenceDialog, "sequence_name_lnEdit", on_accept)

    # --------- Shot --------- #
    def show_shot_dialog(self):
        """Open Shot creation dialog (requires job + sequence)."""

        def on_accept(dialog):
            text = dialog.shot_name_lnEdit.text()
            start = dialog.start_frame_spBox.value()
            end = dialog.end_frame_spBox.value()
            frange = (start, end)

            shot = Shot(text, frange)

            self.launcher.proj_control.create_shot(
                shot, self.launcher.sequence, self.launcher.episode
            )

            self.launcher.tree_setter.reload()

        if self.launcher.proj_control.job and self.launcher.sequence:
            self.run_dialog(ShotDialog, "shot_name_lnEdit", on_accept)

    # --------- Asset --------- #
    def shot_asset_dialog(self):
        """Open Asset creation dialog (requires job)."""

        def on_accept(dialog):
            text = dialog.asset_name_lnEdit.text()
            start = dialog.start_frame_spBox.value()
            end = dialog.end_frame_spBox.value()
            frange = (start, end)

            asset_type = self.launcher.asset_type_combo.currentText()
            asset = Asset(asset_type, text, frange)

            self.launcher.proj_control.create_asset(asset)
            self.launcher.tree_setter.reload()

        if self.launcher.proj_control.job:
            self.run_dialog(AssetDialog, "asset_name_lnEdit", on_accept)

    # --------- UI Utilities --------- #

    @staticmethod
    def insert_alphabetically(combo: QComboBox, text: str) -> None:
        """
        Insert a new item into a QComboBox alphabetically.

        Args:
            combo (QComboBox): Combo box to update.
            text (str): Text to insert.
        """
        count = combo.count()
        for i in range(count):
            if text.lower() < combo.itemText(i).lower():
                combo.insertItem(i, text)
                return
        combo.addItem(text)

    @staticmethod
    def set_job_combo_to_current(combo: QComboBox, text: str) -> None:
        """
        Set the combo box to a specific text value.

        Args:
            combo (QComboBox): Combo box to update.
            text (str): Value to select.
        """
        index = combo.findText(text, QtCore.Qt.MatchFlag.MatchFixedString)
        combo.setCurrentIndex(index)

    @staticmethod
    def get_name_validator():
        """
        Return a validator for entity names.

        Rule: Only allow letters, numbers, and underscores.
        """
        return QRegularExpressionValidator(QtCore.QRegularExpression("[a-zA-Z0-9_]+"))
