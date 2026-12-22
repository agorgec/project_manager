"""
Viewport snapshot saved next to a hip file on save, as <hip name>.png.

The project launcher's shot panel shows the image next to the newest hip
that has one. Taken with the Scene Viewer's flipbook at the current frame;
skipped (returns None) when there is no viewer, e.g. in hython.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path

import hou

MAX_SIDE = 640                          # pixels, longest side of the image
DEFAULT_ASPECT = 16 / 9                 # when the viewport cannot tell its own


def scene_viewers() -> list:
    """
    Scene Viewers to try, best first: the one under the mouse, then the
    ones showing on screen (current tab of their pane), then the rest.
    A viewer in a background tab draws nothing, so its flipbook is empty.
    """
    if not hou.isUIAvailable():
        return []
    try:
        viewers = [t for t in hou.ui.paneTabs() if isinstance(t, hou.SceneViewer)]
        under = hou.ui.paneTabUnderCursor()
    except Exception:
        logging.debug("No Scene Viewer for a thumbnail", exc_info=True)
        return []

    def rank(tab):
        if under is not None and tab == under:
            return 0
        try:
            return 1 if tab.isCurrentTab() else 2
        except Exception:
            return 2
    return sorted(viewers, key=rank)


def scene_viewer():
    """The best Scene Viewer for a thumbnail, else None."""
    viewers = scene_viewers()
    return viewers[0] if viewers else None


def is_blank(path: str | Path) -> bool:
    """True when the image is one flat colour (e.g. fully transparent black:
    the viewer drew nothing), or cannot be read."""
    try:
        from PySide6.QtGui import QImage
    except ImportError:
        return False
    image = QImage(str(path))
    if image.isNull():
        return True
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    data = bytes(image.constBits())[: image.bytesPerLine() * image.height()]
    return data == data[:4] * (len(data) // 4)


def view_aspect(viewport) -> float:
    """
    Width / height of what the viewport shows: the camera's when looking
    through one (LOP or OBJ), else the viewport's own.
    """
    try:
        aspect = float(viewport.settings().viewAspectRatio(True))
    except Exception:
        logging.debug("No aspect ratio from the viewport", exc_info=True)
        return DEFAULT_ASPECT
    return aspect if math.isfinite(aspect) and aspect > 0 else DEFAULT_ASPECT


def image_size(aspect: float) -> tuple[int, int]:
    """Image (width, height) of this aspect ratio, longest side MAX_SIDE."""
    if aspect >= 1:
        return MAX_SIDE, max(1, round(MAX_SIDE / aspect))
    return max(1, round(MAX_SIDE * aspect)), MAX_SIDE


def path_for(hip: str | Path) -> Path:
    """Thumbnail path of a hip file: same folder and name, .png."""
    return Path(hip).with_suffix(".png")


def save_for(hip: str | Path) -> Path | None:
    """Flipbook one frame of the viewport into <hip name>.png (see save_to)."""
    return save_to(path_for(hip))


def save_to(out: str | Path) -> Path | None:
    """
    Flipbook one frame of the viewport into `out` (a .png).

    Tries the viewers from scene_viewers() in turn and keeps the first image
    that is not blank; a blank one is deleted, so the launcher shows its
    placeholder rather than a black box. Returns the image path, or None
    when there is no viewer or nothing usable was drawn. Never raises: a
    missing thumbnail must not break a save or a publish.
    """
    viewers = scene_viewers()
    if not viewers:
        logging.debug("Thumbnail skipped: no Scene Viewer")
        return None
    out = Path(out)
    for viewer in viewers[:3]:
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            frame = hou.frame()
            viewport = viewer.curViewport()
            settings = viewer.flipbookSettings().stash()
            settings.frameRange((frame, frame))
            settings.frameIncrement(1)
            settings.output(str(out))
            settings.outputToMPlay(False)
            settings.useResolution(True)
            # The flipbook stretches the cropped camera area to this size, so
            # it must have the camera's shape
            settings.resolution(image_size(view_aspect(viewport)))
            settings.cropOutMaskOverlay(True)
            settings.beautyPassOnly(True)
            viewer.flipbook(viewport, settings, open_dialog=False)
        except Exception:
            logging.exception("Could not save a thumbnail at %s", out)
            continue
        if not out.is_file():
            logging.debug("Flipbook of %s wrote no image at %s", viewer.name(), out)
            continue
        if is_blank(out):
            logging.debug("Flipbook of %s was blank, trying the next viewer", viewer.name())
            out.unlink(missing_ok=True)
            continue
        logging.debug("Thumbnail saved from %s → %s", viewer.name(), out)
        return out
    logging.debug("No usable thumbnail for %s", out)
    return None


# --------------------------------------------------------------------------- #
# Ctrl+S: refresh the thumbnail of a HIO hip saved in place
# --------------------------------------------------------------------------- #

_state = {"busy": False}


def is_hio_hip(hip: str | Path) -> bool:
    """True for a hip in a HIO task folder (<task>/houdini/<branch>/hip/)."""
    hip = Path(hip)
    return (hip.suffix.lower() in (".hip", ".hiplc", ".hipnc")
            and hip.parent.name == "hip" and hip.parent.parent.parent.name == "houdini")


def _after_save(event_type) -> None:
    if event_type != hou.hipFileEventType.AfterSave or _state["busy"]:
        return
    hip = hou.hipFile.path()
    if not is_hio_hip(hip):
        return
    # After the save has finished drawing its dialogs
    try:
        import hdefereval
        hdefereval.executeDeferred(lambda: save_for(hip))
    except ImportError:
        save_for(hip)


def register() -> None:
    """Refresh <hip>.png whenever a HIO hip is saved (also with Ctrl+S)."""
    if not hou.isUIAvailable():
        return
    if _after_save not in hou.hipFile.eventCallbacks():
        hou.hipFile.addEventCallback(_after_save)
        logging.debug("Thumbnail refresh on save registered")
