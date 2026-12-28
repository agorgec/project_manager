"""
render_paths.py  (runs inside Houdini)

Where Shot Output renders go when Houdini was started from the launcher:

    <job>/render/<unit>/<task>/v###/[<render pass>/]<node>.$F4.exr
    e.g. <job>/render/shot/EP01_GAL_sh01/lighting/v012/beauty/shotoutput1.1001.exr

<unit> is Shot Builder's render shot (@rendershot, else @shot), so a
multi-shot render writes each shot to its own folder. v### is the HIO version of the hip that
rendered (sq01_sh01_lighting_agorgec_v12.hiplc -> v012), so every render can
be traced back to its scene; a hip that is not an HIO save renders to v000.
Rendering the same hip version again overwrites that version's frames: save
with HIO first to get a new render version.

A new Shot Output gets these paths from ``setup_shot_output`` (called by
scripts/lop/shotoutput_OnCreated.py through hio.publish_record). Nothing is
forced: a node whose image paths were already changed is left alone.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

HIP_VERSION_RE = re.compile(r"_v(\d+)\.hip(?:lc|nc)?$")
_HELPER = "pythonexprs(\"__import__('hio.render_paths', fromlist=['_']).{}()\")"
# Multi-shot (outputimage) and single-shot (manualoutputimage) image paths
MULTI_SHOT = (f"`{_HELPER.format('root')}`/`{_HELPER.format('shot')}`/`{_HELPER.format('task_version')}`"
              f"/`{_HELPER.format('pass_folder')}`$OS.$F4.exr")
SINGLE_SHOT = (f"`{_HELPER.format('root')}`/`@shot`/`{_HELPER.format('task_version')}`"
               f"/`{_HELPER.format('pass_folder')}`$OS.$F4.exr")


def root() -> str:
    """<job>/render, or $HIP/render when Houdini was not started from the launcher."""
    job = os.environ.get("PROJECT_PATH")
    if job:
        return f"{job}/render"
    import hou
    return f"{hou.text.expandString('$HIP')}/render"


def version() -> str:
    """Render version from the hip's HIO version: v12 -> "v012" ("v000" otherwise)."""
    import hou
    match = HIP_VERSION_RE.search(hou.hipFile.basename())
    return f"v{int(match.group(1)):03d}" if match else "v000"


def shot() -> str:
    """Shot Builder unit being rendered: @rendershot during a multi-shot
    (PDG) render, else the current @shot, e.g. "shot/EP01_GAL_sh01"."""
    import hou
    for name in ("rendershot", "shot"):
        if hou.hasContextOption(name):
            value = str(hou.contextOption(name) or "").strip("/")
            if value:
                return value
    return os.environ.get("SHOT") or "noshot"


def task() -> str:
    """Launcher task of this session (last folder of $SHOT_PATH)."""
    shot_path = os.environ.get("SHOT_PATH", "")
    return Path(shot_path).name if shot_path else "untitled"


def task_version() -> str:
    return f"{task()}/{version()}"


def pass_folder() -> str:
    """"<pass>/" of the render pass being rendered, or "" without passes.

    A multi-shot render sets the renderpassname context option; a
    single-shot Shot Output uses its Render Pass parameter."""
    import hou
    name = ""
    if hou.hasContextOption("renderpassname"):
        name = str(hou.contextOption("renderpassname") or "")
    if not name:
        node = hou.pwd()
        enabled = node.parm("enablerenderpass")
        if enabled is not None and enabled.eval() and node.parm("renderpass") is not None:
            name = node.parm("renderpass").eval().rstrip("/").rsplit("/", 1)[-1]
    return f"{name}/" if name else ""


def setup_shot_output(node) -> bool:
    """Point a Shot Output's image paths into the job's render folder
    (only paths still at Shot Builder's default). True if anything changed."""
    changed = False
    for name, value in (("outputimage", MULTI_SHOT), ("manualoutputimage", SINGLE_SHOT)):
        parm = node.parm(name)
        if parm is None or not parm.isAtDefault():
            continue
        parm.set(value)
        changed = True
    shots = node.parm("shots")
    if shots is not None and shots.isAtDefault():
        # "*" also matches the sequence units the launcher adds (seq/...),
        # which have no shot department layers: the multi-shot publish
        # then fails on them. Only shots, of this task's sequence if known.
        shots.set(shot_pattern())
        changed = True
    if changed:
        logging.debug("Shot Output %s renders to %s/<shot>/%s", node.path(), root(), task_version())
    return changed


def shot_pattern() -> str:
    """Multi-shot pattern: this sequence's shots (shot/<SEQ>_*, without those of
    a sequence whose name starts the same), else every shot."""
    seq = os.environ.get("SEQ")
    if not seq:
        return "shot/*"
    from hio import shot_follow
    from utils.usdproject import iter_units, sequence_shot_pattern
    return sequence_shot_pattern(iter_units(shot_follow._settings()), seq)
