"""
theme.py

Loads the shared Qt stylesheet (ui/theme.qss) used by the launcher, its
dialogs and the HIO tool. Binding-free: it only returns a string, so it
works with PyQt6 and PySide6 alike.

Example:
    from utils.theme import load_stylesheet
    app.setStyleSheet(load_stylesheet())
"""

from functools import lru_cache
from pathlib import Path
import logging

UI_FOLDER = (Path(__file__).parent / ".." / ".." / "ui").resolve()
ICON_FOLDER = UI_FOLDER / "icons"


@lru_cache(maxsize=1)
def load_stylesheet() -> str:
    """Return the theme stylesheet with icon paths resolved."""
    qss_path = UI_FOLDER / "theme.qss"
    try:
        qss = qss_path.read_text(encoding="utf-8")
    except OSError as e:
        logging.error("Could not load theme %s: %s", qss_path, e)
        return ""
    return qss.replace("@ICONS@", ICON_FOLDER.as_posix())


def icon_path(name: str) -> str:
    """Absolute path of an icon in ui/icons, as a string."""
    return str(ICON_FOLDER / name)
