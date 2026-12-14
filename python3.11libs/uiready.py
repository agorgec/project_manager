"""
Runs once Houdini's UI is ready (Houdini picks up uiready.py from the
python3.11libs folder on HOUDINI_PATH).

When Houdini was started from the launcher into an empty scene, set the
scene's fps and frame range to the shot's. Scenes opened from a file
(e.g. "Open latest version") keep their own settings.
"""

import logging

import hou

try:
    if hou.hipFile.isNewFile():
        from hio.hioman import HIOManager

        HIOManager().apply_shot_range()
except Exception:  # never block Houdini startup
    logging.exception("Could not apply the shot frame range")
