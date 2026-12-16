"""
publish_record.py  (runs inside Houdini)

Writes a publish record (see utils/store.py) next to every Shot Builder
layer version published from a launcher task, so the launcher can show who
published what, when, from which hip and with which comment.

Shot Output:
  A Shot Output LOP created in a launcher task ($PROJECT_PATH set) is set up
  by ``on_created`` (scripts/lop/shotoutput_OnCreated.py): it gets a
  "Publish Comment" field and pre/post-render scripts. Nothing is forced:
  clear the scripts and the node publishes as before, just without records.
  Pre-render notes which version files exist; post-render writes a record
  for each new one.

Component Output:
  hio/asset_publish.py calls ``write_for`` after it saved the department
  layer version, with the same fields.

Renders: the same hook points a new Shot Output's image paths into
<job>/render (see hio/render_paths.py).

Comment: type it in the node's "Publish Comment" field before pressing
Save to Disk. Without one, the comment of the hip's latest HIO save is used.
"""

from __future__ import annotations

import getpass
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

from utils import store

COMMENT_PARM = "projlauncher_comment"
USER_DATA_KEY = "projlauncher_publish_record"   # node user data: "1" = managed
HIP_VERSION_RE = re.compile(r"_(v\d+)\.hip(?:lc|nc)?$")

PRE_RENDER = "from hio import publish_record; publish_record.pre_publish(hou.pwd())"
POST_RENDER = "from hio import publish_record; publish_record.post_publish(hou.pwd())"

# Version files seen by pre_publish, per publishing node path
_BEFORE: dict[str, tuple[float, set[str]]] = {}


# --------------------------------------------------------------------------- #
# Context
# --------------------------------------------------------------------------- #

def job_path() -> str | None:
    return os.environ.get("PROJECT_PATH") or None


def task_name(env: dict | None = None) -> str:
    """Launcher task of this session (last folder of $SHOT_PATH)."""
    env = os.environ if env is None else env
    shot_path = env.get("SHOT_PATH", "")
    return Path(shot_path).name if shot_path else ""


def _hio_comment(hip: str) -> str:
    """Comment of the HIO save that wrote `hip`, if the launcher knows it."""
    job = job_path()
    if not job or not hip:
        return ""
    try:
        import json
        settings = json.loads((Path(job) / ".settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    target = os.path.realpath(hip)
    stack = [settings]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        if isinstance(node.get("Hip"), str) and os.path.realpath(node["Hip"]) == target:
            return str(node.get("Comments") or "")
        stack.extend(v for v in node.values() if isinstance(v, dict))
    return ""


def gather(node=None, comment: str | None = None) -> dict:
    """Record fields for a publish from this session (and `node`)."""
    fields = {
        "user": getpass.getuser(),
        "time": datetime.now().isoformat(timespec="seconds"),
        "task": task_name(),
    }
    try:
        import hou
        hip = hou.hipFile.path()
        fields["houdini"] = hou.applicationVersionString()
        fields["hip"] = hip
        match = HIP_VERSION_RE.search(hip)
        fields["hip_version"] = match.group(1) if match else ""
        if node is not None:
            fields["node"] = node.path()
            fields["source"] = node.type().name().split("::")[0]
            if comment is None and node.parm(COMMENT_PARM) is not None:
                comment = node.parm(COMMENT_PARM).eval().strip()
    except Exception:
        logging.debug("No Houdini session details for the publish record", exc_info=True)
    fstart, fend = os.environ.get("FSTART"), os.environ.get("FEND")
    if fstart and fend and fstart.lstrip("-").isdigit() and fend.lstrip("-").isdigit():
        fields["frame_range"] = [int(fstart), int(fend)]
    fields["comment"] = comment if comment else _hio_comment(fields.get("hip", ""))
    return fields


def write_for(version_file, node=None, comment: str | None = None,
              snapshot_from=None, **extra_fields):
    """
    Write the record of one published version file, and a viewport
    snapshot beside it (.records/<name>.png). `snapshot_from` is an image
    already taken for this publish (copied instead of a new flipbook).
    """
    fields = gather(node, comment)
    fields.update({k: v for k, v in extra_fields.items() if v is not None})
    record = store.write_record(version_file, **fields)
    if record is not None:
        save_snapshot(version_file, snapshot_from)
    return record


def save_snapshot(version_file, copy_from=None):
    """Snapshot of a publish; never raises. Returns the image path or None."""
    dest = store.thumbnail_path(version_file)
    try:
        if copy_from and Path(copy_from).is_file():
            import shutil
            shutil.copyfile(copy_from, dest)
            return dest
        from hio import thumbnail
        return thumbnail.save_to(dest)
    except Exception:
        logging.exception("No snapshot for %s", version_file)
        return None


# --------------------------------------------------------------------------- #
# Shot Output setup (scripts/lop/shotoutput_OnCreated.py)
# --------------------------------------------------------------------------- #

def _add_comment_parm(node) -> None:
    import hou
    if node.parm(COMMENT_PARM) is not None:
        return
    group = node.parmTemplateGroup()
    template = hou.StringParmTemplate(
        COMMENT_PARM, "Publish Comment", 1,
        help="Saved with the published layer versions; shown in the project launcher.")
    template.setTags({"editor": "1", "editorlines": "2-4"})
    group.insertBefore(group.entries()[0], template)
    node.setParmTemplateGroup(group)


def on_created(node) -> bool:
    """Add records to a new Shot Output in a launcher task. True if set up."""
    if job_path() is None:
        return False
    try:
        _add_comment_parm(node)
        for script, code in (("prerender", PRE_RENDER), ("postrender", POST_RENDER)):
            if node.parm(script).unexpandedString().strip():
                continue                      # keep a script the user already set
            node.parm(f"t{script}").set(True)
            node.parm(script).set(code)
            node.parm(f"l{script}").set("python")
        node.setUserData(USER_DATA_KEY, "1")
        from hio import render_paths
        render_paths.setup_shot_output(node)   # renders into <job>/render
    except Exception:
        logging.exception("Could not set up %s for publish records", node.path())
        return False
    logging.debug("Shot Output %s writes publish records", node.path())
    return True


def _publishing_node(node):
    """The Shot Output the pre/post-render script belongs to (the scripts
    run with hou.pwd() set to the USD Render ROP inside it)."""
    while node is not None and node.type().name().split("::")[0] != "shotoutput":
        node = node.parent()
    return node


def pre_publish(node) -> None:
    """Pre-render: check the target (publish_guard), then remember which
    version files exist."""
    node = _publishing_node(node)
    job = job_path()
    if node is None or job is None:
        return
    from hio import publish_guard
    try:
        go = publish_guard.confirm(node)
    except Exception:
        logging.exception("Publish guard failed; publishing anyway")
        go = True
    if not go:
        import hou
        raise hou.Error("Publish cancelled: the target does not match this scene's task")
    _BEFORE[node.path()] = (time.time(), store.snapshot(job))


def post_publish(node) -> list[str]:
    """Post-render: write a record for every version this publish made."""
    node = _publishing_node(node)
    job = job_path()
    if node is None or job is None:
        return []
    started, before = _BEFORE.pop(node.path(), (None, None))
    if before is not None:
        new = store.new_versions(job, before)
    else:
        # Pre-render ran in another process: anything new without a record
        new = []
        cutoff = time.time() - 600
        for f in store.snapshot(job):
            path = Path(f)
            try:
                if path.stat().st_mtime >= cutoff and not store.record_path(path).exists():
                    new.append(path)
            except OSError:
                continue
    written = []
    snapshot = None                  # one flipbook per publish, copied to each layer
    for version_file in new:
        if write_for(version_file, node, snapshot_from=snapshot):
            written.append(str(version_file))
            snapshot = snapshot or store.thumbnail_of(version_file)
    if written:
        logging.info("Publish records written: %s", ", ".join(Path(w).name for w in written))
    return written
