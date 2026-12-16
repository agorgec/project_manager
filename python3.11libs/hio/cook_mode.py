"""
Manual cook mode for Houdini sessions started from the project launcher.

Like HIO's load, a launcher session starts in Manual update mode and stays
in it whenever a hip is opened or a new scene is started (a hip given on
the command line is loaded after pythonrc, so this is done from a hip file
event, not only at startup). Switch to Auto Update by hand when wanted; it
is set back to Manual on the next load or File > New.

The mode is never set while Houdini is starting up or inside a hip file
event: in Houdini 22 that leaves the session reporting Auto Update (and its
status bar button showing it) while nothing cooks, not even a forced cook.
Like HIO, it is set before a load (BeforeLoad), and otherwise from the
event loop once the current event has finished (hdefereval).
"""

import logging

import hou

DEFERRED_EVENTS = ("AfterLoad", "AfterClear")


def set_manual() -> None:
    """Put the session in Manual update mode."""
    try:
        if hou.updateModeSetting() != hou.updateMode.Manual:
            hou.setUpdateMode(hou.updateMode.Manual)
            logging.debug("Update mode set to Manual")
    except Exception:
        logging.debug("Could not set Manual update mode", exc_info=True)


def set_manual_later() -> None:
    """set_manual() from the event loop (right away without a UI)."""
    if not hou.isUIAvailable():
        set_manual()
        return
    try:
        import hdefereval
        hdefereval.executeDeferred(set_manual)
    except Exception:
        logging.debug("Could not defer Manual update mode", exc_info=True)


def _on_hip_event(event_type) -> None:
    if event_type == hou.hipFileEventType.BeforeLoad:
        set_manual()
    elif event_type in tuple(getattr(hou.hipFileEventType, e) for e in DEFERRED_EVENTS):
        set_manual_later()


def register() -> None:
    """Manual once Houdini is up, and again after every hip load or new scene."""
    set_manual_later()
    if _on_hip_event not in hou.hipFile.eventCallbacks():
        hou.hipFile.addEventCallback(_on_hip_event)
        logging.debug("Manual update mode kept on hip load")
