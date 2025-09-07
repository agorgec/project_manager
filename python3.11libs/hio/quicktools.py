from PySide6.QtWidgets import QInputDialog, QLineEdit
from PySide6.QtGui import QCursor
from hio.hioman import HIOManager

hio = HIOManager()


def get_comment():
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
    comment = get_comment()
    if comment is None:
        return
    hio.quick_save(comment)


def quick_load():
    hio.quick_load()
