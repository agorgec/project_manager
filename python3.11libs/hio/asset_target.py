"""
asset_target.py  (runs inside Houdini; the value helpers need no hou)

Publish Target of a Component Output: which launcher asset and department
the node publishes to, so one scene can publish several assets.

    Publish Asset       menu of the job's assets ("category/name"), plus
                        "New asset..." which creates one the way the
                        launcher does (folders, settings, Shot Builder unit)
    Department          model, lookdev, rig, ... (templates/asset_template.json)
    Frame Asset in      move the second input's camera to fit this asset
    Thumbnail Camera    before the thumbnail render (hio.component_thumbnail)

In an asset task a new Component Output starts on the task's asset and
department, so one-asset scenes work as before. In any other launcher task
it starts with no target and publishes nothing until one is picked.
Component Outputs made before these fields existed keep publishing to their
task (hio.asset_publish.node_target).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

TARGET_PARM = "projlauncher_target"
DEPARTMENT_PARM = "projlauncher_department"
FRAME_PARM = "projlauncher_frame_thumbnail"
NEW_TOKEN = "__new__"
DEFAULT_DEPARTMENTS = ["model", "lookdev", "rig", "fx", "cfx"]
TEMPLATES = Path(__file__).resolve().parents[2] / "templates"

TARGET_MENU_SCRIPT = "from hio import asset_target\nreturn asset_target.target_menu()"
DEPARTMENT_MENU_SCRIPT = "from hio import asset_target\nreturn asset_target.department_menu()"
CHANGED_SCRIPT = "from hio import asset_target; asset_target.on_target_changed(kwargs['node'])"


# --------------------------------------------------------------------------- #
# Values (no hou needed)
# --------------------------------------------------------------------------- #

def job_path() -> str | None:
    return os.environ.get("PROJECT_PATH") or None


def token(category: str, name: str) -> str:
    return f"{category}/{name}"


def parse_token(value: str) -> tuple[str, str] | None:
    """("vehicle", "Cruiser") from "vehicle/Cruiser"; None when unset."""
    value = (value or "").strip()
    if not value or value == NEW_TOKEN or value.count("/") != 1:
        return None
    category, name = value.split("/")
    return (category, name) if category and name else None


def asset_choices(job) -> list[tuple[str, str]]:
    """(token, label) of every asset in the job's .settings.json, by category."""
    from assetlib import library
    try:
        settings = library._settings(job)
    except Exception:
        logging.debug("No settings for %s", job, exc_info=True)
        return []
    out = []
    for category, type_node in sorted(library._asset_types(settings).items()):
        for name in sorted(library._asset_nodes(type_node), key=str.lower):
            out.append((token(category, name), f"{category} / {name}"))
    return out


def departments() -> list[str]:
    """Asset departments: the asset task template's tasks."""
    try:
        data = json.loads((TEMPLATES / "asset_template.json").read_text(encoding="utf-8"))
        names = [k for k in data if isinstance(k, str)]
        return names or list(DEFAULT_DEPARTMENTS)
    except (OSError, ValueError):
        return list(DEFAULT_DEPARTMENTS)


def target(job, category: str, name: str, department: str) -> dict:
    """The publish context of an asset department, the same keys as
    asset_publish.asset_context()."""
    from hio import asset_publish
    from utils.usdproject import asset_unit_name
    unit = asset_unit_name(category, name)
    return {
        "type": category,
        "name": name,
        "unit": unit,
        "task": department,
        "export_dir": asset_publish.export_dir(job, category, name, department),
        "layer_dir": asset_publish.department_layer_dir(job, unit, department),
    }


def same_target(a: dict, b: dict) -> bool:
    return (a["unit"], a["task"]) == (b["unit"], b["task"])


def create_asset(job, category: str, name: str) -> None:
    """Create an asset like the launcher's New Asset (folders and settings);
    the caller then creates its Shot Builder unit (inside Houdini)."""
    from utils.domain import Asset, Job
    from utils.projcontrol import ProjectController
    job = Path(job)
    settings = json.loads((job / ".settings.json").read_text(encoding="utf-8"))
    pc = ProjectController(job.parent, Job(job.name, int(settings.get("fps", 24)),
                                     bool(settings.get("episodic", False))))
    pc.create_asset(Asset(category, name, (1001, 1100)))
    try:
        # Every asset type is a library category with its own catalog .db
        from assetlib import library
        library.add_category(job, category)
    except Exception:
        logging.exception("Could not create the library catalog for %s", category)


# --------------------------------------------------------------------------- #
# Houdini
# --------------------------------------------------------------------------- #

def target_menu() -> list[str]:
    job = job_path()
    items = []
    for value, label in asset_choices(job) if job else []:
        items += [value, label]
    return items + [NEW_TOKEN, "New asset..."]


def department_menu() -> list[str]:
    return [x for d in departments() for x in (d, d)]


def node_target(node) -> dict | None:
    """The node's own target, or None when it has no target fields or none
    is picked (asset_publish then falls back to the task)."""
    job = job_path()
    parm = node.parm(TARGET_PARM) if node is not None else None
    if not job or parm is None:
        return None
    picked = parse_token(parm.evalAsString())
    department = node.evalParm(DEPARTMENT_PARM) if node.parm(DEPARTMENT_PARM) else ""
    if picked is None or not department:
        return None
    return target(job, picked[0], picked[1], department)


def has_target_parms(node) -> bool:
    return node is not None and node.parm(TARGET_PARM) is not None


def add_parms(node, task_ctx: dict | None) -> None:
    """Add the Publish Target fields, after the publish comment."""
    import hou
    from hio.asset_library import COMMENT_PARM
    if has_target_parms(node):
        return
    depts = departments()
    default_target = token(task_ctx["type"], task_ctx["name"]) if task_ctx else ""
    default_dept = task_ctx["task"] if task_ctx and task_ctx["task"] in depts else \
        ("lookdev" if "lookdev" in depts else depts[0])
    templates = [
        hou.StringParmTemplate(
            TARGET_PARM, "Publish Asset", 1, default_value=(default_target,),
            item_generator_script=TARGET_MENU_SCRIPT,
            item_generator_script_language=hou.scriptLanguage.Python,
            menu_type=hou.menuType.Normal,
            script_callback=CHANGED_SCRIPT,
            script_callback_language=hou.scriptLanguage.Python,
            help="The launcher asset this Component Output publishes to. "
                 "New asset... creates one."),
        hou.StringParmTemplate(
            DEPARTMENT_PARM, "Department", 1, default_value=(default_dept,),
            item_generator_script=DEPARTMENT_MENU_SCRIPT,
            item_generator_script_language=hou.scriptLanguage.Python,
            menu_type=hou.menuType.Normal,
            script_callback=CHANGED_SCRIPT,
            script_callback_language=hou.scriptLanguage.Python,
            help="The asset department layer the publish adds a version to."),
        hou.ToggleParmTemplate(
            FRAME_PARM, "Frame Asset in Thumbnail Camera", default_value=True,
            help="Move the second input's camera (keeping its angle and lens) so "
                 "this asset fills the thumbnail. Off: render the camera as it is."),
    ]
    group = node.parmTemplateGroup()
    anchor = group.find(COMMENT_PARM)
    for template in templates:
        if anchor is not None:
            group.insertAfter(anchor, template)
        else:
            group.insertBefore(group.entries()[0], template)
        anchor = template
    node.setParmTemplateGroup(group)


def on_target_changed(node) -> None:
    """Callback of the target fields: create a new asset if asked, then point
    the node (root prim, Location, comment, library fields) at the target."""
    import hou
    job = job_path()
    parm = node.parm(TARGET_PARM)
    if parm is None or not job:
        return
    if parm.evalAsString() == NEW_TOKEN:
        made = new_asset_dialog(job)
        parm.set(token(*made) if made else "")
    apply_target(node)


def new_asset_dialog(job) -> tuple[str, str] | None:
    """Ask for a category and name and create the asset. None if cancelled."""
    import hou
    from assetlib import library
    categories = library.categories(job)
    while True:
        button, (category, name) = hou.ui.readMultiInput(
            "New asset\n\nCategories: " + (", ".join(categories) or "none yet"),
            ("Category", "Name"), buttons=("Create", "Cancel"),
            default_choice=0, close_choice=1, title="New asset",
            initial_contents=(categories[0] if categories else "", ""))
        if button != 0:
            return None
        category, name = category.strip().lower(), name.strip()
        try:
            create_asset(job, category, name)
        except FileExistsError:
            hou.ui.displayMessage(f"{category}/{name} already exists: picked it.",
                                  severity=hou.severityType.Message)
            return category, name
        except Exception as e:
            hou.ui.displayMessage(f"Could not create {category}/{name}:\n{e}",
                                  severity=hou.severityType.Error)
            continue
        try:
            from hio import shotbuilder_sync
            shotbuilder_sync.sync(job, set_context=False)
        except Exception:
            logging.exception("Shot Builder unit for %s/%s not created", category, name)
        logging.info("Created asset %s/%s from Houdini", category, name)
        return category, name


def location(ctx: dict, folder: str = "latest") -> str:
    """Location parm value for a target: under $PROJECT_PATH, so the hip
    moves with the job."""
    return (f"$PROJECT_PATH/publish/assets/{ctx['type']}/{ctx['name']}/{ctx['task']}"
            f"/component/{folder}/{ctx['name']}.usd")


def apply_target(node) -> None:
    ctx = node_target(node)
    if ctx is None:
        node.setComment("Pick a Publish Asset to publish")
        node.setGenericFlag(_comment_flag(), True)
        return
    node.parm("rootprim").set(f"/{ctx['name']}")
    node.parm("lopoutput").set(location(ctx))
    node.setComment(f"Publishes to asset/{ctx['unit']} ({ctx['task']})")
    node.setGenericFlag(_comment_flag(), True)
    try:
        from hio import asset_library
        asset_library.refresh_parms(node, ctx)
    except Exception:
        logging.exception("Could not refresh the library fields of %s", node.path())


def _comment_flag():
    import hou
    return hou.nodeFlag.DisplayComment
