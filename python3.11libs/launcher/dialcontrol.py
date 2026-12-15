"""
dialcontrol.py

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

import logging
from contextlib import contextmanager
from PyQt6.QtWidgets import QDialog, QComboBox, QMessageBox, QDialogButtonBox
from PyQt6.QtGui import QRegularExpressionValidator
from PyQt6 import QtCore, uic
from utils.domain import Job, Episode, Sequence, Shot, Asset
from utils.projcontrol import NAME_PATTERN


class BaseDialog(QDialog):
    """
    Generic base class for all entity creation dialogs.

    Loads a `.ui` file into a QDialog, providing a reusable way to
    connect entity‑specific dialogs (Project, Episode, etc.).
    """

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

        # Build the UI path relative to the launcher's THIS_FOLDER
        ui_path = parent.THIS_FOLDER / ".." / ".." / "ui" / ui_filename
        logging.debug("Loading UI file: %s", ui_path)

        # Load the .ui file into this dialog
        uic.loadUi(str(ui_path), self)

        # Highlight the OK button (styling from ui/theme.qss)
        box = self.findChild(QDialogButtonBox)
        if box is not None:
            ok = box.button(QDialogButtonBox.StandardButton.Ok)
            if ok is not None:
                ok.setProperty("variant", "primary")
                ok.setText("Create")
                ok.setDefault(True)
                ok.style().unpolish(ok)  # re-apply styles for the new property
                ok.style().polish(ok)
        layout = self.layout()
        if layout is not None:
            layout.setContentsMargins(20, 20, 20, 16)
            layout.setSpacing(12)
        # The .ui files pin a small fixed size; let the dialog fit the theme
        self.setMaximumSize(16777215, 16777215)
        self.setMinimumSize(380, 0)
        self.adjustSize()


# --------- Specialized dialog wrappers --------- #


class ProjectDialog(BaseDialog):
    """Dialog for creating or editing a Project (Job)."""

    def __init__(self, parent=None):
        logging.debug("Initializing ProjectDialog")
        super().__init__(parent, "job_dialog.ui")


class EpisodeDialog(BaseDialog):
    """Dialog for creating or editing an Episode."""

    def __init__(self, parent=None):
        logging.debug("Initializing EpisodeDialog")
        super().__init__(parent, "episode_dialog.ui")


class AssetDialog(BaseDialog):
    """Dialog for creating or editing an Asset."""

    def __init__(self, parent=None):
        logging.debug("Initializing AssetDialog")
        super().__init__(parent, "asset_dialog.ui")


class SequenceDialog(BaseDialog):
    """Dialog for creating or editing a Sequence."""

    def __init__(self, parent=None):
        logging.debug("Initializing SequenceDialog")
        super().__init__(parent, "sequence_dialog.ui")


class ShotDialog(BaseDialog):
    """Dialog for creating or editing a Shot."""

    def __init__(self, parent=None):
        logging.debug("Initializing ShotDialog")
        super().__init__(parent, "shot_dialog.ui")


# --------- Utilities --------- #


@contextmanager
def block_signals(obj: QtCore.QObject):
    """
    Context manager to temporarily block signals for a Qt object.

    Useful when programmatically updating a widget (e.g., adding
    items to a combo box) without triggering its `signal` slots.

    Args:
        obj (QObject): A Qt widget or object whose signals should be blocked.
    """
    logging.debug("Blocking signals for %s", obj)
    old_state = obj.blockSignals(True)
    try:
        yield
    finally:
        obj.blockSignals(old_state)
        logging.debug("Restored signals for %s", obj)


# --------- Dialog Runner --------- #


class DialogRunner:
    """
    Centralized manager for showing dialogs and creating corresponding domain objects.

    Responsibilities:
    - Run entity creation dialogs.
    - Collect user input from the dialog widgets.
    - Create the corresponding domain object (`Job`, `Episode`, etc.).
    - Update the launcher's state (combos, tree views, current selections).
    """

    def __init__(self, launcher):
        """
        Args:
            launcher: The main launcher object, expected to provide:
                - UI widgets (combos, tree_setter)
                - Project control logic (`proj_control`)
        """
        self.launcher = launcher
        logging.debug("DialogRunner initialized with launcher: %s", launcher)

    def run_dialog(self, dialog_cls, name_attr, on_accept):
        """
        Generic runner for showing a dialog and processing the result.

        Args:
            dialog_cls (class): The dialog class to instantiate.
            name_attr (str): The attribute name of the QLineEdit used for name input.
            on_accept (Callable): Function to run when the dialog is accepted.
        """
        logging.debug("Running dialog: %s", dialog_cls.__name__)

        # Create dialog and attach a name validator
        dialog = dialog_cls(self.launcher)
        getattr(dialog, name_attr).setValidator(DialogRunner.get_name_validator())

        # Run the dialog event loop
        if not dialog.exec():
            logging.debug("Dialog cancelled: %s", dialog_cls.__name__)
            return

        logging.debug("Dialog accepted: %s", dialog_cls.__name__)
        name = getattr(dialog, name_attr).text().strip()
        if not name:
            self._show_error("Please enter a name.")
            return
        try:
            on_accept(dialog)
        except Exception as e:  # show the problem instead of crashing the app
            logging.exception("Failed in %s", dialog_cls.__name__)
            self._show_error(str(e))

    def _show_error(self, text: str) -> None:
        QMessageBox.critical(self.launcher, "Could not create", text)

    # --------- Project --------- #
    def show_project_dialog(self):
        """Show a dialog for creating a new Project (Job)."""
        logging.debug("Opening Project dialog")

        def on_accept(dialog):
            # Collect inputs
            text = dialog.project_name_lnEdit.text()
            fps_val = dialog.fps_val_dspBox.value()
            episodic = dialog.episodic_chBox.isChecked()
            up_axis = dialog.up_axis_cmbBox.currentText()
            meters_per_unit = dialog.meters_per_unit_dspBox.value()
            logging.debug(
                "Creating Job: name=%s, fps=%s, episodic=%s, up_axis=%s, "
                "meters_per_unit=%s",
                text,
                fps_val,
                episodic,
                up_axis,
                meters_per_unit,
            )

            # Create Job domain object
            new_project = Job(
                text,
                fps_val,
                episodic,
                up_axis=up_axis,
                meters_per_unit=meters_per_unit,
            )
            try:
                self.launcher.proj_control.set_job(new_project)
                self.launcher.proj_control.create_job()
            except Exception:
                # Point the controller back at the project shown in the combo
                self.launcher.on_project_changed()
                raise

            # Update combo box without emitting signals
            with block_signals(self.launcher.project_combo):
                DialogRunner.insert_alphabetically(self.launcher.project_combo, text)
                DialogRunner.set_job_combo_to_current(self.launcher.project_combo, text)

            logging.debug("Project created and launcher state updated")
            self.launcher.on_project_changed()
            self.launcher.tree_setter.reload()

        self.run_dialog(ProjectDialog, "project_name_lnEdit", on_accept)

    # --------- Episode --------- #
    def show_episode_dialog(self):
        """Show a dialog for creating a new Episode."""
        logging.debug("Opening Episode dialog")

        def on_accept(dialog):
            text = dialog.episode_name_lnEdit.text()
            logging.debug("Creating Episode: %s", text)
            episode = Episode(text)

            # Create and register the episode
            self.launcher.proj_control.create_episode(episode)

            with block_signals(self.launcher.episode_combo):
                DialogRunner.insert_alphabetically(self.launcher.episode_combo, text)
                DialogRunner.set_job_combo_to_current(self.launcher.episode_combo, text)

            logging.debug("Episode created and launcher state updated")
            self.launcher.on_episode_changed()
            self.launcher.tree_setter.reload()

        self.run_dialog(EpisodeDialog, "episode_name_lnEdit", on_accept)

    # --------- Sequence --------- #
    def show_sequence_dialog(self):
        """Show a dialog for creating a new Sequence."""
        logging.debug("Opening Sequence dialog")

        def on_accept(dialog):
            text = dialog.sequence_name_lnEdit.text()
            logging.debug("Creating Sequence: %s", text)
            sequence = Sequence(text)

            # Attach sequence to current episode if episodic
            self.launcher.proj_control.create_sequence(sequence, self.launcher.episode)

            with block_signals(self.launcher.sequence_combo):
                DialogRunner.insert_alphabetically(self.launcher.sequence_combo, text)
                DialogRunner.set_job_combo_to_current(
                    self.launcher.sequence_combo, text
                )

            logging.debug("Sequence created and launcher state updated")
            self.launcher.on_sequence_changed()
            self.launcher.tree_setter.reload()

        # Ensure a project is loaded and episodic requirements are met
        if self.launcher.proj_control.job:
            if not self.launcher.is_episodic or self.launcher.episode:
                self.run_dialog(SequenceDialog, "sequence_name_lnEdit", on_accept)
            else:
                logging.debug(
                    "Sequence creation skipped: episodic mode requires episode"
                )
        else:
            logging.debug("Sequence creation skipped: no project loaded")

    # --------- Shot --------- #
    def show_shot_dialog(self):
        """Show a dialog for creating a new Shot."""
        logging.debug("Opening Shot dialog")

        def on_accept(dialog):
            # Collect inputs
            text = dialog.shot_name_lnEdit.text()
            start = dialog.start_frame_spBox.value()
            end = dialog.end_frame_spBox.value()
            frange = (start, end)
            logging.debug("Creating Shot: name=%s, range=%s-%s", text, start, end)

            # Create Shot domain object
            shot = Shot(text, frange)  # frange is validated by the controller
            self.launcher.proj_control.create_shot(
                shot, self.launcher.sequence, self.launcher.episode
            )

            logging.debug("Shot created and launcher state updated")
            self.launcher.tree_setter.reload()

        if self.launcher.proj_control.job and self.launcher.sequence:
            self.run_dialog(ShotDialog, "shot_name_lnEdit", on_accept)
        else:
            logging.debug("Shot creation skipped: missing project or sequence")

    # --------- Asset --------- #
    def shot_asset_dialog(self):
        """Show a dialog for creating a new Asset."""
        logging.debug("Opening Asset dialog")

        def on_accept(dialog):
            # Collect inputs
            text = dialog.asset_name_lnEdit.text()
            start = dialog.start_frame_spBox.value()
            end = dialog.end_frame_spBox.value()
            frange = (start, end)
            asset_type = self.launcher.asset_type_combo.currentText()
            logging.debug(
                "Creating Asset: type=%s, name=%s, range=%s-%s",
                asset_type,
                text,
                start,
                end,
            )

            # Create Asset domain object
            asset = Asset(asset_type, text, frange)
            self.launcher.proj_control.create_asset(asset)

            logging.debug("Asset created and launcher state updated")
            self.launcher.tree_setter.reload()

        if self.launcher.proj_control.job:
            self.run_dialog(AssetDialog, "asset_name_lnEdit", on_accept)
        else:
            logging.debug("Asset creation skipped: no project loaded")

    # --------- UI Utilities --------- #

    @staticmethod
    def insert_alphabetically(combo: QComboBox, text: str) -> None:
        """
        Insert a string into a combo box while maintaining alphabetical order.

        Args:
            combo (QComboBox): The combo box to update.
            text (str): The new entry to insert.
        """
        logging.debug("Inserting '%s' into combo box %s alphabetically", text, combo)
        count = combo.count()
        for i in range(count):
            if text.lower() < combo.itemText(i).lower():
                combo.insertItem(i, text)
                logging.debug("Inserted at position %d", i)
                return
        combo.addItem(text)
        logging.debug("Appended at end")

    @staticmethod
    def set_job_combo_to_current(combo: QComboBox, text: str) -> None:
        """
        Set the current selection of a combo box to the provided text.

        Args:
            combo (QComboBox): The combo box to update.
            text (str): The value to set as the current item.
        """
        index = combo.findText(text, QtCore.Qt.MatchFlag.MatchFixedString)
        combo.setCurrentIndex(index)
        logging.debug("Set combo box %s to index %d (%s)", combo, index, text)

    @staticmethod
    def get_name_validator():
        """
        Return a validator ensuring that names only contain letters, digits
        and underscores, and start with a letter or digit (so "." and ".."
        cannot be entered).

        Returns:
            QRegularExpressionValidator: The validator for line edits.
        """
        logging.debug("Creating name validator for alphanumeric + underscore")
        return QRegularExpressionValidator(QtCore.QRegularExpression(NAME_PATTERN))
