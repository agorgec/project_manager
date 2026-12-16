"""
Manual cook mode for Houdini sessions started from the project launcher.

Like HIO's load, a launcher session starts in Manual update mode and stays
in it whenever a hip is opened or a new scene is started (a hip given on
the command line is loaded after pythonrc, so this is done from a hip file
event, not only at startup). Switch to Auto Update by hand when wanted; it
is set back to Manual on the next load or File > New.
"""

import logging

import hou

EVENTS = ("AfterLoad", "AfterClear")


def set_manual() -> None:
    """Put the session in Manual update mode."""
    try:
        if hou.updateModeSetting() != hou.updateMode.Manual:
            hou.setUpdateMode(hou.updateMode.Manual)
            logging.debug("Update mode set to Manual")
    except Exception:
        logging.debug("Could not set Manual update mode", exc_info=True)


def _on_hip_event(event_type) -> None:
    if event_type in tuple(getattr(hou.hipFileEventType, e) for e in EVENTS):
        set_manual()


def register() -> None:
    """Manual now, and again after every hip load or new scene."""
    set_manual()
    if _on_hip_event not in hou.hipFile.eventCallbacks():
        hou.hipFile.addEventCallback(_on_hip_event)
        logging.debug("Manual update mode kept on hip load")
