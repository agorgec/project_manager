"""
shot_follow.py  (runs inside Houdini)

Keeps the launcher's shot variables in step with Shot Builder: when you
pick another shot in Shot Builder (its "shot" context option changes),
$SHOT, $SEQ, $FSTART and $FEND follow it, and so does the playbar range.
Publish records (hio.publish_record) and the Shot Output render paths
(hio.render_paths) then use the shot you are on.

What does not change: the task you launched. $SHOT_PATH, $TASK_LEVEL and
$BRANCH stay, and HIO keeps saving the hip into the launched task under the
launched shot's name ($HIO_SHOT / $HIO_SEQ, see hio.hioman). One lighting
hip can so work on many shots, as Shot Builder intends.

- Shot units: SHOT, SEQ and the shot's frame range.
- Sequence units: SEQ and a frame range spanning the sequence's shots.
- Asset and set units, "*" or several shots, unknown names: nothing changes.
- If a Scene Viewer has "Match playbar range to stage" on, Houdini already
  sets the playbar from the stage, so the playbar is left to it.

Registered by pythonrc.py in sessions started from the launcher.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from utils.usdproject import iter_units

_state = {"last": None, "busy": False, "callback": None}


def _putenv(name: str, value) -> None:
    import hou
    os.environ[name] = str(value)
    hou.putenv(name, str(value))
    hou.hscript(f'set -g {name} = "{value}"')


def _settings() -> dict:
    job = os.environ.get("PROJECT_PATH")
    if not job:
        return {}
    try:
        return json.loads((Path(job) / ".settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logging.warning("Shot follow: cannot read %s/.settings.json", job)
        return {}


def shot_values(unit_key: str, settings: dict | None = None) -> dict[str, str] | None:
    """
    Variables for a Shot Builder unit, e.g. "shot/sq01_sh02" ->
    {"SHOT": "sq01_sh02", "SEQ": "sq01", "FSTART": "1001", "FEND": "1050"}.
    None when nothing should change (asset/set units, "*", unknown units).
    """
    unit_key = (unit_key or "").strip().strip("/")
    if not unit_key or any(c in unit_key for c in "*? "):
        return None
    units = {u.key: u for u in iter_units(_settings() if settings is None else settings)}
    unit = units.get(unit_key)
    if unit is None or unit.unit_type not in ("shot", "seq"):
        return None
    values: dict[str, str] = {}
    if unit.unit_type == "shot":
        values["SHOT"] = unit.name
        if unit.links.get("seq"):
            values["SEQ"] = unit.links["seq"]
        frange = unit.frame_range
    else:
        values["SEQ"] = unit.name
        ranges = [u.frame_range for u in units.values()
                  if u.unit_type == "shot" and u.links.get("seq") == unit.name and u.frame_range]
        frange = (min(r[0] for r in ranges), max(r[1] for r in ranges)) if ranges else None
    if frange:
        values["FSTART"], values["FEND"] = str(frange[0]), str(frange[1])
    return values


def _stage_drives_playbar() -> bool:
    """True if a Scene Viewer has "Match playbar range to stage" on."""
    import hou
    if not hou.isUIAvailable():
        return False
    for tab in hou.ui.paneTabs():
        if isinstance(tab, hou.SceneViewer):
            try:
                if tab.stageControlsPlaybar():
                    return True
            except Exception:
                continue
    return False


def apply(unit_key: str) -> dict[str, str] | None:
    """Set the variables (and playbar) for a unit; returns what was set."""
    import hou
    values = shot_values(unit_key)
    if values is None:
        logging.debug("Shot follow: nothing to change for %r", unit_key)
        return None
    for name, value in values.items():
        _putenv(name, value)
    if "FSTART" in values and not _stage_drives_playbar():
        start, end = int(values["FSTART"]), int(values["FEND"])
        hou.playbar.setFrameRange(start, end)
        hou.playbar.setPlaybackRange(start, end)
        if not start <= hou.frame() <= end:
            hou.setFrame(start)
    logging.info("Shot follow: %s -> %s", unit_key,
                 " ".join(f"{k}={v}" for k, v in values.items()))
    return values


def _option_name() -> str:
    try:
        import shotbuilder
        return shotbuilder.ProjectConfig().unitContextOption() or "shot"
    except Exception:
        return "shot"


def _on_option_changed(name, *args) -> None:
    import hou
    if _state["busy"] or name != _state.get("option", "shot"):
        return
    value = str(hou.contextOption(name) or "") if hou.hasContextOption(name) else ""
    if value == _state["last"]:
        return
    _state["busy"] = True
    try:
        _state["last"] = value
        apply(value)
    except Exception:
        logging.exception("Shot follow failed for %r", value)
    finally:
        _state["busy"] = False


def register() -> bool:
    """Follow Shot Builder's shot in this session (launcher sessions only)."""
    import hou
    if not os.environ.get("PROJECT_PATH") or _state["callback"] is not None:
        return False
    # HIO names its saves after the launched task's shot, whatever Shot Builder is on
    if "HIO_SHOT" not in os.environ:
        level = os.environ.get("TASK_LEVEL")
        launched = os.environ.get("SEQ") if level == "sequence" else os.environ.get("SHOT")
        if launched:
            _putenv("HIO_SHOT", launched)
        # Set even when empty (asset and set tasks have no sequence), so
        # HIO never takes a sequence picked in Shot Builder for its own
        _putenv("HIO_SEQ", os.environ.get("SEQ", ""))
    _state["option"] = _option_name()
    if hou.hasContextOption(_state["option"]):
        _state["last"] = str(hou.contextOption(_state["option"]) or "")
    _state["callback"] = _on_option_changed
    hou.addContextOptionChangeCallback(_on_option_changed)
    logging.debug("Shot follow on (context option %r)", _state["option"])
    return True
