import sys
import io
from pathlib import Path
from Utils import ProjectCreator
from PyQt6.QtWidgets import QWidget, QDialog
from PyQt6.QtGui import QRegularExpressionValidator, QFileSystemModel
from PyQt6.QtCore import QRegularExpression
from PyQt6 import uic


class UI(QWidget):
    def __init__(self, proj_path):
        super().__init__()
        self.base_path = Path(__file__).parent
        self.current_job = None

        self.job_template = self.base_path.parent / "templates" / "job_template.json"
        self.component_template = (
            self.base_path / "templates" / "component_template.json"
        )

        ui_path = self.base_path.parent / "ui" / "project_creator.ui"
        uic.loadUi(str(ui_path), self)

        self.creator = ProjectCreator(proj_path)

        self.connect_signals()
        self.refresh_ui()

    def refresh_ui(self):
        self.populate_jobs()
        self.set_current_job()

    def connect_signals(self):
        self.new_job_btn.clicked.connect(self.show_job_dialog)
        self.jobs_cmbBox.currentIndexChanged.connect(self.set_current_job)
        self.jobs_cmbBox.currentIndexChanged.connect(self.populate_sequences)
        self.new_seq_btn.clicked.connect(self.show_sequence_dialog)
        self.new_shot_btn.clicked.connect(self.show_shot_dialog)
        self.new_asset_btn.clicked.connect(self.show_shot_dialog)

    def populate_jobs(self):
        def has_settings_file(path: Path) -> bool:
            try:
                return (path / "settings.json").is_file()
            except PermissionError:
                return False

        self.jobs_cmbBox.clear()
        root = self.creator.root_path
        jobs = [x.name for x in sorted(root.iterdir()) if has_settings_file(x)]
        self.jobs_cmbBox.addItems(jobs)

    def populate_sequences(self):
        self.seq_cmbBox.clear()
        shots_path = self.creator.root_path / self.current_job / "shots"
        if shots_path.exists() and shots_path.is_dir():
            seqs = [x.name for x in sorted(shots_path.iterdir())]
            self.seq_cmbBox.addItems(seqs)

    def set_current_job(self):
        if self.jobs_cmbBox.currentText:
            self.current_job = self.jobs_cmbBox.currentText()
            self.creator.job_path = self.creator.root_path / self.current_job

    def set_validator(self):
        regex = QRegularExpression("[a-zA-Z0-9_]+")
        validator = QRegularExpressionValidator(regex)
        return validator

    def show_job_dialog(self):
        dialog = JobDialog(self)
        dialog.project_name_lnEdit.setValidator(self.set_validator())

        buffer = io.StringIO()
        original_stdout = sys.stdout
        sys.stdout = buffer

        try:
            if dialog.exec():
                text = dialog.project_name_lnEdit.text()
                fps_val = dialog.fps_val_dspBox.value()
                episodic = dialog.episodic_radBtn.isChecked()
                self.creator.create_job(text, self.job_template, fps_val, episodic)
                self.populate_jobs()
                self.set_current_job()
        finally:
            sys.stdout = original_stdout

        output = buffer.getvalue()
        self.output_txtBrowser.append(output)

    def show_sequence_dialog(self):
        dialog = SequenceDialog(self)
        dialog.sequence_name_lnEdit.setValidator(self.set_validator())

        buffer = io.StringIO()
        original_stdout = sys.stdout
        sys.stdout = buffer

        try:
            if dialog.exec():
                text = dialog.sequence_name_lnEdit.text()
                self.creator.create_component(text)
                self.populate_sequences()
        finally:
            sys.stout = original_stdout

        output = buffer.getvalue()
        self.output_txtBrowser.append(output)

    def show_shot_dialog(self):
        sender = self.sender()
        dialog = ShotDialog(self)
        dialog.shot_name_lnEdit.setValidator(self.set_validator())
        if sender.objectName() == "new_asset_btn":
            dialog.setWindowTitle("Enter an Asset Name")
            dialog.shot_name_lbl.setText("Asset Name:")

        buffer = io.StringIO()
        original_stdout = sys.stdout
        sys.stdout = buffer

        try:
            if dialog.exec():
                sequence_name = self.seq_cmbBox.currentText()
                text = dialog.shot_name_lnEdit.text()
                start = dialog.start_frame_spBox.value()
                end = dialog.end_frame_spBox.value()
                frange = (start, end)
                if sender.objectName() == "new_shot_btn":
                    self.creator.create_component(
                        sequence_name, text, frange, self.component_template
                    )
                else:
                    asset_type = self.asset_cmbBox.currentText().lower()
                    self.creator.create_asset(
                        (asset_type, text), frange, self.component_template
                    )
        finally:
            sys.stdout = original_stdout

        output = buffer.getvalue()
        self.output_txtBrowser.append(output)


class JobDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        ui_path = Path(__file__).parent / "ui" / "job_dialog.ui"
        uic.loadUi(str(ui_path), self)


class SequenceDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        ui_path = Path(__file__).parent / "ui" / "sequence_dialog.ui"
        uic.loadUi(str(ui_path), self)


class ShotDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        ui_path = Path(__file__).parent / "ui" / "shot_dialog.ui"
        uic.loadUi(str(ui_path), self)
