"""
Publish guard for launcher sessions: before a Shot Output publishes, check
that it writes where the launched task lives.

- Targets: the Shot Builder units the publish writes (the current shot
  context, or every unit of the Multi-Shot pattern) must be the task's own
  unit. A sequence task may also publish into its sequence's shots, and a
  shot task's Multi-Shot may cover the shots of its sequence.
- Department: the Shot Layer Edit target layers (fx.usda...) must match the
  task (fx) when the layer is a department layer.

Anything outside asks Publish / Cancel (UI sessions only; never blocks
sessions not started from the launcher, or work items without a UI).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

DEPARTMENTS = {"anim", "cfx", "fx", "layout", "lighting", "comp",
               "model", "lookdev", "rig", "groom", "surfacing"}


class PublishCancelled(Exception):
    """The artist chose Cancel in the guard's dialog."""


def launched_task() -> dict | None:
    """The task this session saves into: unit, sequence and department."""
    from utils.usdproject import unit_for_key_path
    job, shot_path = os.environ.get("PROJECT_PATH"), os.environ.get("SHOT_PATH")
    if not job or not shot_path:
        return None
    try:
        parts = Path(shot_path).relative_to(job).parts
    except ValueError:
        return None
    key_path, task = list(parts[:-1]), parts[-1]
    level = os.environ.get("TASK_LEVEL", "")
    unit = unit_for_key_path(key_path, level if level in ("shot", "sequence") else None)
    if unit is None:
        return None
    seq = None
    if unit[0] == "seq":
        seq = unit[1]
    elif unit[0] == "shot":
        parent = unit_for_key_path(key_path[:-1], "sequence")
        seq = parent[1] if parent else None
    return {"unit": f"{unit[0]}/{unit[1]}", "seq": seq, "task": task}


def target_units(node) -> list[str]:
    """Units the Shot Output writes: its Multi-Shot pattern, else the
    current shot context option."""
    import hou
    multi = node.parm("multishot")
    if multi is not None and multi.eval():
        try:
            import shotbuilder
            return [u.strip("/") for u in shotbuilder.ProjectConfig().units(node.parm("shots").evalAsString())]
        except Exception:
            logging.debug("Could not expand the Multi-Shot pattern", exc_info=True)
            return []
    try:
        return [str(hou.contextOption("shot")).strip("/")] if "shot" in hou.contextOptionNames() else []
    except Exception:
        return []


def target_layers(node) -> list[str]:
    """Department names of the Shot Layer Edit target layers feeding it."""
    layers = []
    for up in node.inputAncestors():
        parm = up.parm("targetlayer")
        if parm is None or not up.type().name().split("::")[0].startswith("shotlayeredit"):
            continue
        try:
            value = parm.evalAsString()
        except Exception:
            continue
        name = value.rstrip("/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if name and name not in layers:
            layers.append(name)
    return layers


def _in_sequence(units: list[str], seq: str | None) -> set[str]:
    """Those of `units` that are shots of the sequence `seq`."""
    if not seq:
        return set()
    from hio import shot_follow
    from utils.usdproject import iter_units, shot_sequence
    known = iter_units(shot_follow._settings())
    shots = {u for u in units if u.startswith(f"shot/{seq}_")}
    if not known:                            # settings unreadable: the name must do
        return shots
    return {u for u in shots if shot_sequence(known, u.split("/", 1)[1]) == seq}


def problems(node, task: dict | None = None) -> list[str]:
    """What looks wrong about publishing this node from the launched task."""
    task = task or launched_task()
    if task is None:
        return []
    allowed = {task["unit"]}
    seq = task.get("seq")
    out = []
    multi = node.parm("multishot") is not None and node.parm("multishot").eval()
    units = target_units(node)
    own_shots = _in_sequence(units, seq)
    for unit in units:
        if unit in allowed:
            continue
        if unit in own_shots and (task["unit"].startswith("seq/") or multi):
            continue                         # a sequence's own shots
        out.append(f"publishes into {unit}, but this scene belongs to {task['unit']} {task['task']}")
    for layer in target_layers(node):
        if layer in DEPARTMENTS and layer != task["task"]:
            out.append(f"writes the {layer} layer from the {task['task']} task")
    return out


def confirm(node) -> bool:
    """Ask Publish / Cancel when something looks wrong. True to publish."""
    import hou
    if not hou.isUIAvailable():
        return True
    found = problems(node)
    if not found:
        return True
    message = ("This publish looks like it goes to the wrong place:\n\n• "
               + "\n• ".join(found) + "\n\nPublish anyway?")
    choice = ask(message)
    logging.info("Publish guard on %s: %s → %s", node.path(), "; ".join(found),
                 "publish" if choice else "cancel")
    return choice


def ask(message: str) -> bool:
    """The dialog (separate so tests can answer it)."""
    import hou
    return hou.ui.displayMessage(message, buttons=("Publish", "Cancel"), default_choice=1,
                                 close_choice=1, severity=hou.severityType.Warning,
                                 title="Check publish target") == 0
