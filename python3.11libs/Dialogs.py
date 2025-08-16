from PyQt6 import QtWidgets
from PyQt6 import uic


class BaseDialog(QtWidgets.QDialog):
    def __init__(self, parent=None, ui_filename=None):
        super().__init__(parent)
        if parent is None:
            raise ValueError("Parent must be provided to locate UI path")
        if not ui_filename:
            raise ValueError("UI filename is required")

        ui_path = parent.base_path.parent / "ui" / ui_filename
        uic.loadUi(str(ui_path), self)


class ProjectDialog(BaseDialog):
    def __init__(self, parent=None):
        super().__init__(parent, "job_dialog.ui")


class EpisodeDialog(BaseDialog):
    def __init__(self, parent=None):
        super().__init__(parent, "episode_dialog.ui")


class AssetDialog(BaseDialog):
    def __init__(self, parent=None):
        super().__init__(parent, "asset_dialog.ui")


class SequenceDialog(BaseDialog):
    def __init__(self, parent=None):
        super().__init__(parent, "sequence_dialog.ui")


class ShotDialog(BaseDialog):
    def __init__(self, parent=None):
        super().__init__(parent, "shot_dialog.ui")
