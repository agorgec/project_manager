"""
Houdini startup hook for the project launcher.

When Houdini is started from the launcher (PROJECT_PATH and
HOUDINI_SHOTBUILDER_PROJECT_PATH are set), create any missing Shot Builder
units from the launcher's settings and open on the launcher's shot, and let
the stage drive the playbar range (Scene Viewer "Match playbar range to stage").
"""
import logging
import os

if os.environ.get("PROJECT_PATH") and os.environ.get("HOUDINI_SHOTBUILDER_PROJECT_PATH"):
    try:
        from hio import shotbuilder_sync
        shotbuilder_sync.sync()
    except Exception:  # never block Houdini startup
        logging.exception("Shot Builder sync failed at startup")

    def _stage_controls_playbar():
        """Turn on the Scene Viewer's "Match playbar range to stage" so the
        playbar follows the Shot Builder unit's frame range."""
        try:
            import hou
            viewers = [t for t in hou.ui.paneTabs() if isinstance(t, hou.SceneViewer)]
            if viewers:
                # Only one viewer can have it; Houdini turns it off on the others
                viewers[0].setStageControlsPlaybar(True)
                logging.debug("Stage controls playbar enabled on %s", viewers[0].name())
        except Exception:
            logging.exception("Could not enable stage controls playbar")

    try:
        import hou
        if hou.isUIAvailable():
            # The desktop (and its viewers) does not exist yet while pythonrc runs
            import hdefereval
            hdefereval.executeDeferred(_stage_controls_playbar)
    except Exception:  # never block Houdini startup
        logging.exception("Could not schedule stage controls playbar")
