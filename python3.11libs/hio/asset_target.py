"""
asset_target.py  (runs inside Houdini; the value helpers need no hou)

Publish Target of a Component Output: which launcher asset and department
the node publishes to, so one scene can publish several assets.

    Custom Multi Asset  toggle: the asset is named after the Root Prim
                        (/chair -> chair) in the Category field, so a PDG
                        network can drive both with work item attributes
                        (`@name`) and one scene publishes many assets; a
                        missing asset is made at publish time, without
                        dialogs
    Publish Asset       (toggle off) menu of the job's assets ("category/name")
    Category            (toggle on) the Root Prim asset's category
    Department          model, lookdev, rig, ... (templates/asset_template.json)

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
CATEGORY_PARM = "projlauncher_target_category"
MULTI_PARM = "projlauncher_multi_asset"
ROOT_TOKEN = "__rootprim__"      # Publish Asset value of an earlier version: multi asset
STALE_PARMS = ("projlauncher_frame_thumbnail",)  # removed fields, dropped on apply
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
    if not value or value == ROOT_TOKEN or value.count("/") != 1:
        return None
    category, name = value.split("/")
    return (category, name) if category and name else None


def root_name(rootprim: str) -> str:
    """Asset name of a Root Prim: its last path component. "/chair" -> "chair"."""
    return (rootprim or "").strip().rstrip("/").rsplit("/", 1)[-1]


def root_problem(rootprim: str, category: str) -> str | None:
    """Why a From Root Prim target can't publish, or None."""
    from utils.projcontrol import validate_asset_name, validate_item_name
    try:
        validate_item_name((category or "").strip().lower(), "category")
        validate_asset_name(root_name(rootprim), "asset name (from the Root Prim)")
    except ValueError as e:
        return str(e)
    return None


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


def ensure_asset(job, category: str, name: str) -> bool:
    """Create the asset (and its Shot Builder unit) if the job doesn't have
    it, without dialogs. True if it was created."""
    if token(category, name) in {value for value, _ in asset_choices(job)}:
        return False
    try:
        create_asset(job, category, name)
    except FileExistsError:
        return False
    from hio import shotbuilder_sync
    shotbuilder_sync.sync(job, set_context=False)
    logging.info("Created asset %s/%s for a From Root Prim publish", category, name)
    return True


def create_asset(job, category: str, name: str, publish_only: bool = True) -> None:
    """Register an asset for a multi-asset publish: in settings (so the
    Library and Shot Builder know it) without work folders, and hidden from
    the launcher's tree (publish_only). The caller then creates its Shot
    Builder unit (inside Houdini)."""
    from utils.domain import Asset, Job
    from utils.projcontrol import ProjectController
    job = Path(job)
    settings = json.loads((job / ".settings.json").read_text(encoding="utf-8"))
    pc = ProjectController(job.parent, Job(job.name, int(settings.get("fps", 24)),
                                     bool(settings.get("episodic", False))))
    pc.create_asset(Asset(category, name, (1001, 1100)), publish_only=publish_only)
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
    return items


def department_menu() -> list[str]:
    return [x for d in departments() for x in (d, d)]


def node_target(node) -> dict | None:
    """The node's own target, or None when it has no target fields or none
    is picked (asset_publish then falls back to the task)."""
    job = job_path()
    parm = node.parm(TARGET_PARM) if node is not None else None
    if not job or parm is None:
        return None
    department = node.evalParm(DEPARTMENT_PARM) if node.parm(DEPARTMENT_PARM) else ""
    if is_root_mode(node):
        rootprim, category = node.evalParm("rootprim"), _category(node)
        if not department or root_problem(rootprim, category):
            return None
        return target(job, category, root_name(rootprim), department)
    picked = parse_token(parm.evalAsString())
    if picked is None or not department:
        return None
    return target(job, picked[0], picked[1], department)


def is_root_mode(node) -> bool:
    """Custom Multi Asset on (or the earlier From Root Prim menu entry)."""
    if node is None:
        return False
    multi = node.parm(MULTI_PARM)
    if multi is not None and multi.eval():
        return True
    parm = node.parm(TARGET_PARM)
    return parm is not None and parm.evalAsString() == ROOT_TOKEN


def _category(node) -> str:
    parm = node.parm(CATEGORY_PARM)
    return parm.evalAsString().strip().lower() if parm is not None else ""


def root_target_problem(node) -> str | None:
    """Why a From Root Prim node can't publish now, or None."""
    if node.parm(CATEGORY_PARM) is None:
        return "No Category field: turn Custom Multi Asset off and on again."
    return root_problem(node.evalParm("rootprim"), _category(node))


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
        _multi_template(),
        hou.StringParmTemplate(
            TARGET_PARM, "Publish Asset", 1, default_value=(default_target,),
            item_generator_script=TARGET_MENU_SCRIPT,
            item_generator_script_language=hou.scriptLanguage.Python,
            menu_type=hou.menuType.Normal,
            script_callback=CHANGED_SCRIPT,
            script_callback_language=hou.scriptLanguage.Python,
            disable_when=f"{{ {MULTI_PARM} == 1 }}",
            help="The launcher asset this Component Output publishes to."),
        _category_template(task_ctx["type"] if task_ctx else "prop"),
        hou.StringParmTemplate(
            DEPARTMENT_PARM, "Department", 1, default_value=(default_dept,),
            item_generator_script=DEPARTMENT_MENU_SCRIPT,
            item_generator_script_language=hou.scriptLanguage.Python,
            menu_type=hou.menuType.Normal,
            script_callback=CHANGED_SCRIPT,
            script_callback_language=hou.scriptLanguage.Python,
            help="The asset department layer the publish adds a version to."),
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


def _multi_template():
    import hou
    return hou.ToggleParmTemplate(
        MULTI_PARM, "Custom Multi Asset", default_value=False,
        script_callback=CHANGED_SCRIPT,
        script_callback_language=hou.scriptLanguage.Python,
        help="Name the asset after the Root Prim (/chair publishes chair) in the "
             "Category below, instead of Publish Asset. Drive both with PDG work "
             "item attributes to publish many assets from one scene. A missing "
             "asset is created at publish time.")


def _category_template(default: str):
    import hou
    return hou.StringParmTemplate(
        CATEGORY_PARM, "Category", 1, default_value=(default,),
        conditionals={hou.parmCondType.HideWhen: f"{{ {MULTI_PARM} == 0 }}"},
        help="Custom Multi Asset: the asset's category. Like the Root Prim it "
             "can use PDG work item attributes, e.g. `@category`.")


def ensure_multi_parms(node) -> None:
    """Add Custom Multi Asset and Category to nodes made before them; an
    earlier From Root Prim pick turns the toggle on."""
    if node.parm(TARGET_PARM) is None:
        return
    group = node.parmTemplateGroup()
    changed = False
    if group.find(CATEGORY_PARM) is None:
        task_ctx = None
        try:
            from hio import asset_publish
            task_ctx = asset_publish.asset_context()
        except Exception:
            pass
        group.insertAfter(group.find(TARGET_PARM),
                          _category_template(task_ctx["type"] if task_ctx else "prop"))
        changed = True
    else:
        category = group.find(CATEGORY_PARM)
        if MULTI_PARM not in str(category.conditionals()):
            group.replace(CATEGORY_PARM, _category_template(category.defaultValue()[0]))
            changed = True
    if group.find(MULTI_PARM) is None:
        group.insertBefore(group.find(TARGET_PARM), _multi_template())
        target = group.find(TARGET_PARM)
        target.setDisableWhen(f"{{ {MULTI_PARM} == 1 }}")
        target.setHelp("The launcher asset this Component Output publishes to.")
        group.replace(TARGET_PARM, target)
        changed = True
    if changed:
        node.setParmTemplateGroup(group)
    if node.parm(TARGET_PARM).evalAsString() == ROOT_TOKEN:
        node.parm(TARGET_PARM).set("")
        node.parm(MULTI_PARM).set(True)


def on_target_changed(node) -> None:
    """Callback of the target fields: point the node (root prim, Location,
    comment, library fields) at the target."""
    if node.parm(TARGET_PARM) is None or not job_path():
        return
    apply_target(node)


def location(ctx: dict, folder: str = "latest") -> str:
    """Location parm value for a target: under $PROJECT_PATH, so the hip
    moves with the job."""
    return (f"$PROJECT_PATH/publish/assets/{ctx['type']}/{ctx['name']}/{ctx['task']}"
            f"/component/{folder}/{ctx['name']}.usd")


def drop_stale_parms(node) -> None:
    """Remove fields of earlier versions (Frame Asset in Thumbnail Camera:
    the lookdev scene frames the asset itself)."""
    group = node.parmTemplateGroup()
    stale = [name for name in STALE_PARMS if group.find(name) is not None]
    for name in stale:
        group.remove(name)
    if stale:
        node.setParmTemplateGroup(group)


def apply_target(node) -> None:
    try:
        drop_stale_parms(node)
        ensure_multi_parms(node)
    except Exception:
        logging.debug("Could not drop old fields of %s", node.path(), exc_info=True)
    if is_root_mode(node):
        _apply_root_target(node)
        return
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


def _apply_root_target(node) -> None:
    """From Root Prim: the Root Prim is the artist's (it may be an
    expression), so only Location and the comment follow it."""
    department = node.evalParm(DEPARTMENT_PARM)
    ctx = node_target(node)
    if ctx is not None:
        node.parm("lopoutput").set(location(ctx))
        note = f"Publishes to the Root Prim's asset ({ctx['type']}/{ctx['name']}, {department})"
    else:
        node.parm("lopoutput").set(
            f"$PROJECT_PATH/publish/assets/{_category(node) or 'category'}/root_prim"
            f"/{department}/component/latest/root_prim.usd")
        note = f"Publishes to the Root Prim's asset ({department}): {root_target_problem(node)}"
    node.setComment(note)
    node.setGenericFlag(_comment_flag(), True)


def _comment_flag():
    import hou
    return hou.nodeFlag.DisplayComment
