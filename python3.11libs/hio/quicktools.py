from PySide6.QtWidgets import QInputDialog, QLineEdit
from PySide6.QtGui import QCursor
from hio.hioman import HIOManager

import hou


def get_comment(hio):
    hio.reload()
    versions = hio.get_nested_dict(hio.target_keys) or {}
    new_version = f"v{hio.get_next_version(versions)}"

    dlg = QInputDialog()
    dlg.setWindowTitle(f"Save as {new_version}")
    dlg.setLabelText("Enter a Comment:")
    dlg.setTextValue("")
    dlg.setTextEchoMode(QLineEdit.Normal)

    dlg.move(QCursor.pos())

    ok = dlg.exec()
    text = dlg.textValue()

    return text if ok else None


def quick_save():
    # A fresh manager per call picks up the current environment and settings
    hio = HIOManager()
    comment = get_comment(hio)
    if comment is None:
        return
    hio.quick_save(comment)


def quick_load():
    HIOManager().quick_load()


def apply_shot_range():
    """Shelf tool: set fps and frame range to the current shot's."""
    if not HIOManager().apply_shot_range():
        hou.ui.displayMessage("No frame range found for this shot.")
