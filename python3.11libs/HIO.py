from pathlib import Path
from getpass import getuser
from PySide2 import QtCore, QtWidgets, QtUiTools
from Utils import ProjectCreator
import os
import hou


class MainUI(QtWidgets.QDialog):
    def __init__(self):
        super().__init__()

        self.base_path = Path(__file__).parent
        self.load_ui()

        self.creator = ProjectCreator(os.getenv("PROJECTS"))
        self.project_path = os.getenv("PROJECT_PATH")
        self.shot_path = os.getenv("SHOT_PATH")
        self.shot = os.getenv("SHOT")

        self.get_data()

        header = self.ui.tableWidget.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)

        self.ui.tableWidget.resizeColumnsToContents()
        self.connect_signals()

    def get_data(self):
        self.component = self.ui.component_cmbBox.currentText()
        self.branch = self.ui.branch_cmbBox.currentText()

    def connect_signals(self):
        self.ui.save_as_btn.clicked.connect(self.save_as)

    def save_as(self):
        self.get_data()

        branch_path = Path(self.shot_path) / "houdini" / self.branch

        if not branch_path.exists():
            houdini_template_path = str(
                self.base_path.parent / "templates" / "houdini_template.json"
            )
            houdini_template = self.creator.load_json(houdini_template_path)

            paths = self.creator.resolve_path(branch_path, houdini_template)
            self.creator.create_paths(paths)

        hip_path = branch_path / "hip"
        filename = Path("_".join([self.shot, self.branch, self.component, getuser()]))
        ext = ".hiplc"

        save_path = str(hip_path / filename) + ext
        hou.hipFile.save(save_path)

        print(hip_path)
        print(filename)

    def load_ui(self):
        loader = QtUiTools.QUiLoader()
        ui_path = str(self.base_path.parent / "ui" / "hio.ui")
        self.ui = loader.load(ui_path)

        # Create a layout and add the loaded UI into it
        self.setWindowTitle("HIO")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.ui)
        self.setLayout(layout)


def show():
    dialog = MainUI()
    # dialog.setParent(hou.qt.floatingPanelWindow(None), QtCore.Qt.Window)
    dialog.setParent(hou.qt.mainWindow(), QtCore.Qt.Window)
    dialog.show()
