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
FONT_FOLDER = UI_FOLDER / "fonts"

# Font families the stylesheet asks for, in order of preference. The first
# of each list is bundled in ui/fonts (when present); the others are
# common system fallbacks.
UI_FONTS = ["Space Grotesk", "Inter", "Noto Sans", "DejaVu Sans"]
MONO_FONTS = ["Space Mono", "JetBrains Mono", "DejaVu Sans Mono"]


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


def load_fonts(font_database) -> list[str]:
    """
    Register the fonts bundled in ui/fonts with Qt.

    Binding-free: pass the QFontDatabase class of the binding in use
    (PyQt6 in the launcher, PySide6 in Houdini). Call it after the
    QApplication exists. Missing fonts are not an error: the stylesheet
    falls back to the next family in its list.

    Returns:
        list[str]: The font families that were registered.
    """
    families: list[str] = []
    if not FONT_FOLDER.is_dir():
        logging.debug("No bundled fonts in %s, using system fonts", FONT_FOLDER)
        return families
    for path in sorted(FONT_FOLDER.glob("*.[ot]tf")):
        font_id = font_database.addApplicationFont(str(path))
        if font_id < 0:
            logging.warning("Could not load font %s", path)
            continue
        families.extend(font_database.applicationFontFamilies(font_id))
    logging.debug("Registered fonts: %s", sorted(set(families)))
    return sorted(set(families))


def mono_font(font_class, size_px: int = 12):
    """
    A monospaced font for numbers (frame ranges, versions, dates).

    Args:
        font_class: The QFont class of the binding in use.
        size_px (int): Pixel size.
    """
    font = font_class()
    font.setFamilies(MONO_FONTS)
    font.setPixelSize(size_px)
    return font


def icon_path(name: str) -> str:
    """Absolute path of an icon in ui/icons, as a string."""
    return str(ICON_FOLDER / name)
