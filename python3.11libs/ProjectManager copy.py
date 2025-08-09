import sys
import io
from pathlib import Path
from Utils import ProjectCreator
from PyQt6.QtWidgets import (
    QWidget,
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QDialogButtonBox,
    QLabel,
    QDoubleSpinBox,
)
from PyQt6.QtGui import QRegularExpressionValidator, QFileSystemModel
from PyQt6.QtCore import QRegularExpression
from PyQt6 import uic


class UI(QWidget):
    def __init__(self, proj_path):
        super().__init__()
        self.base_path = Path(__file__).parent

        ui_path = self.base_path / "ui" / "flow_v01.ui"
        uic.loadUi(str(ui_path), self)

        self.creator = ProjectCreator(proj_path)

        self.populate_jobs()
        self.get_current_job()
        self.populate_sequences()
        self.set_tree_view()

        self.connect_signals()

    def connect_signals(self):
        self.new_job_btn.clicked.connect(self.show_dialog)
        self.new_asset_btn.clicked.connect(self.show_dialog)
        self.new_seq_btn.clicked.connect(self.show_dialog)
        self.new_seq_btn.clicked.connect(self.populate_sequences)
        self.new_shot_btn.clicked.connect(self.show_dialog)
        self.ep_radBtn.toggled.connect(self.episodic_checked)
        self.jobs_cmbBox.currentIndexChanged.connect(self.populate_sequences)
        self.jobs_cmbBox.currentIndexChanged.connect(self.set_tree_view)

    def show_dialog(self):
        sender = self.sender()

        window_title = ""
        if sender.text() == "New Job":
            window_title = "Enter a Job Name"
        if sender.text() == "New Asset":
            window_title = "Enter an Asset Name"
        if sender.text() == "New Sequence":
            window_title = "Enter a Sequence Name"
        if sender.text() == "New Shot":
            window_title = "Enter a Shot Name"

        dialog = QDialog(self)
        dialog.setWindowTitle(window_title)

        line_edit = QLineEdit()
        regex = QRegularExpression("[a-zA-Z0-9_]+")
        validator = QRegularExpressionValidator(regex)
        line_edit.setValidator(validator)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        if sender.text() == "New Job":
            fps_ln = QLabel("FPS:")
            fps_val = QDoubleSpinBox()
            fps_val.setValue(24.0)
            h_layout = QHBoxLayout()
            h_layout.addWidget(fps_ln)
            h_layout.addWidget(fps_val)

        v_layout = QVBoxLayout()
        v_layout.addWidget(line_edit)
        if sender.text() == "New Job":
            v_layout.addLayout(h_layout)
        v_layout.addWidget(buttons)

        dialog.setLayout(v_layout)

        if dialog.exec():  # If OK was clicked
            text = line_edit.text()
            job_temp = self.base_path / "templates" / "job_template.json"
            component_temp = self.base_path / "templates" / "component_template.json"

            buffer = io.StringIO()
            original_stdout = sys.stdout
            sys.stdout = buffer

            try:
                if text and job_temp and sender.text() == "New Job":
                    self.creator.create_job(text, job_temp, fps_val.value())
                    self.populate_jobs()
                    self.set_tree_view()

                if text and sender.text() == "New Sequence":
                    self.creator.create_component(text)
                    self.populate_sequences()
                    self.set_tree_view()

                if text and component_temp and sender.text() == "New Shot":
                    seq_name = self.seq_cmbBox.currentText()
                    self.creator.create_component(seq_name, text, component_temp)
                    self.set_tree_view()

                if text and component_temp and sender.text() == "New Asset":
                    asset_type = self.asset_cmbBox.currentText().lower()
                    self.get_current_job()
                    self.creator.create_asset({asset_type: text}, component_temp)
                    self.set_tree_view()

            finally:
                sys.stdout = original_stdout

            output = buffer.getvalue()
            self.output_txtBrowser.append(output)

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
        self.get_current_job()
        if self.creator.job_path:
            shots_path = self.creator.job_path / "shots"
            seqs = [x.name for x in sorted(shots_path.iterdir())]
            self.seq_cmbBox.addItems(seqs)

    def get_current_job(self):
        self.current_job = self.jobs_cmbBox.currentText()
        self.creator.job_path = self.creator.root_path / self.current_job

    def episodic_checked(self):
        radio = self.sender()

        self.ep_cmbBox.setEnabled(False)
        self.new_ep_btn.setEnabled(False)
        self.omit_ep_btn.setEnabled(False)

        if radio.isChecked():
            self.ep_cmbBox.setEnabled(True)
            self.new_ep_btn.setEnabled(True)
            self.omit_ep_btn.setEnabled(True)

    def set_tree_view(self):
        if self.creator.job_path:
            model = QFileSystemModel()
            model.setRootPath(str(self.creator.job_path))
            self.browser_tView.setModel(model)
            self.browser_tView.setRootIndex(model.index(model.rootPath()))
            self.browser_tView.setHeaderHidden(True)
            self.browser_tView.setColumnHidden(1, True)  # Hide size
            self.browser_tView.setColumnHidden(2, True)  # Hide type
            self.browser_tView.setColumnHidden(3, True)  # Hide date modified
