"""
Houdini startup hook for the project launcher.

When Houdini is started from the launcher (PROJECT_PATH and
HOUDINI_SHOTBUILDER_PROJECT_PATH are set), create any missing Shot Builder
units from the launcher's settings and open on the launcher's shot, keep
$SHOT/$SEQ/$FSTART/$FEND following the shot picked in Shot Builder
(hio/shot_follow.py), and let the stage drive the playbar range (Scene
Viewer "Match playbar range to stage"). The session starts, and stays
after each hip load, in Manual update mode (hio/cook_mode.py).
"""
import logging
import os

if os.environ.get("PROJECT_PATH") and os.environ.get("HOUDINI_SHOTBUILDER_PROJECT_PATH"):
    try:
        from hio import shotbuilder_sync
        shotbuilder_sync.sync()
    except Exception:  # never block Houdini startup
        logging.exception("Shot Builder sync failed at startup")

    try:
        # $SHOT/$SEQ/$FSTART/$FEND and the playbar follow the shot picked in Shot Builder
        from hio import shot_follow
        shot_follow.register()
    except Exception:  # never block Houdini startup
        logging.exception("Could not follow Shot Builder's shot")

    try:
        # Manual cook mode by default (also after opening a hip), like HIO's load
        from hio import cook_mode
        cook_mode.register()
    except Exception:  # never block Houdini startup
        logging.exception("Could not set Manual update mode")

    try:
        # <hip>.png also refreshed on a plain Ctrl+S of a HIO hip
        from hio import thumbnail
        thumbnail.register()
    except Exception:  # never block Houdini startup
        logging.exception("Could not register thumbnail refresh")

    try:
        # Asset Catalog and Paint Instances show every category .db of the job
        # (hio/library_panel.py); ASSETLIB_LAYOUT_SOURCE=0 keeps Houdini's own
        import hou
        if hou.isUIAvailable():
            from hio import library_panel
            library_panel.startup()
    except Exception:  # never block Houdini startup
        logging.exception("Could not set the asset library as layout source")

    def _lop_viewer():
        """First Scene Viewer that shows a LOP network (None if none does)."""
        import hou
        for tab in hou.ui.paneTabs():
            if isinstance(tab, hou.SceneViewer):
                try:
                    if tab.pwd().childTypeCategory() == hou.lopNodeTypeCategory():
                        return tab
                except hou.Error:
                    continue
        return None

    def _stage_controls_playbar():
        """
        Turn on the Scene Viewer's "Match playbar range to stage" so the
        playbar follows the Shot Builder unit's frame range.

        Houdini only allows it on a viewer showing a LOP network ("Specified
        view is not a scene graph view" otherwise), and at startup the viewer
        is usually still in /obj. So this waits, from the event loop, until a
        viewer shows LOPs, sets it once and stops.
        """
        import time
        import hou

        state = {"next": 0.0}

        def check():
            now = time.monotonic()
            if now < state["next"]:
                return
            state["next"] = now + 0.5  # cheap, but no need to look every frame
            viewer = _lop_viewer()
            if viewer is None:
                return
            hou.ui.removeEventLoopCallback(check)
            try:
                # Only one viewer can have it; Houdini turns it off on the others
                viewer.setStageControlsPlaybar(True)
                logging.debug("Stage controls playbar enabled on %s", viewer.name())
            except Exception:
                logging.exception("Could not enable stage controls playbar")

        hou.ui.addEventLoopCallback(check)

    try:
        import hou
        if hou.isUIAvailable():
            # The desktop (and its viewers) does not exist yet while pythonrc runs
            import hdefereval
            hdefereval.executeDeferred(_stage_controls_playbar)
    except Exception:  # never block Houdini startup
        logging.exception("Could not schedule stage controls playbar")
