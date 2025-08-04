import sys
import os
from pathlib import Path
from Utils import ProjManager
from PyQt6.QtWidgets import QApplication, QWidget, QDialog, QVBoxLayout, QLineEdit, QDialogButtonBox
from PyQt6.QtGui import QRegularExpressionValidator
from PyQt6.QtCore import QRegularExpression
from PyQt6 import uic

class Flow(QWidget):
    def __init__(self, proj_path):
        super().__init__()
        self.base_path = os.path.dirname(__file__)
        self.ui_path = os.path.join(self.base_path, "ui", "flow_v01.ui")
        self.ui = uic.loadUi(self.ui_path, self)

        self.setWindowTitle("Project Manager")
        self.setFixedHeight(171)
        self.setFixedWidth(669)

        self.proj_path = proj_path
        self.projman = ProjManager(self.proj_path)

        self.new_job_btn.clicked.connect(self.show_dialog)
        self.new_asset_btn.clicked.connect(self.show_dialog)

        self.get_jobs()
        

    def show_dialog(self):
        sender = self.sender()
        if sender.text() == "New Job":
            window_title = "Enter a Job Name"
        if sender.text() == "New Asset":
            window_title = "Enter an Asset Name"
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

        layout = QVBoxLayout()
        layout.addWidget(line_edit)
        layout.addWidget(buttons)
        dialog.setLayout(layout)


        if dialog.exec():  # If OK was clicked
            text = line_edit.text()
            job_template = os.path.join(self.base_path, "templates", "job_template.json")
            component_template = os.path.join(self.base_path, "templates", "component_template.json")
            if text and job_template and sender.text() == "New Job":
                self.projman.create_job(text, job_template)
                self.get_jobs()
            if text and component_template and sender.text() == "New Asset":
                asset_type = self.asset_cmbBox.currentText().lower()
                self.get_current_job()
                self.projman.create_asset({asset_type:text}, component_template)

    def get_jobs(self):
        self.ui.jobs_cmbBox.clear()
        jobs = [x for x in sorted(os.listdir(self.proj_path)) if os.path.isfile(os.path.join(self.proj_path, x, "settings.json"))]
        self.ui.jobs_cmbBox.addItems(jobs)

    def get_current_job(self):
        self.current_job = self.ui.jobs_cmbBox.currentText()
        self.projman.job_path = Path(os.path.join(self.proj_path, self.current_job))

app = QApplication(sys.argv)
win = Flow("/mnt/Projects")
win.show()
app.exec()