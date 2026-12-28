"""
asset_library.py  (runs inside Houdini)

Asset library fields on the Component Output of a launcher asset task, and
what happens to them on publish (see assetlib/library.py).

When asset_publish.on_created sets up a Component Output it also gets:

    Library Category   the asset's launcher type; it publishes into
                       publish/assets/<category>/<category>.db (read only:
                       categories are changed in the launcher, so Shot
                       Builder units are never renamed)
    Tags               space separated; the menu lists the job's tags
    Description        one or two lines about the asset
    Status             wip / review / approved

The fields start with the asset's current values from .settings.json, and the
node remembers those (BASE_KEY). On a successful publish
(asset_publish.post_export) only the fields changed on the node since then are
written to .settings.json, so an older hip never undoes edits made in the
Library. With Custom Multi Asset one node publishes many assets: its changed
fields only fill in what an asset does not have yet. The resulting values go
into the publish record, and the asset's item in its category's .db is
updated. None of this can fail a publish: errors are logged.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

from assetlib import library

CATEGORY_PARM = "projlauncher_category"
TAGS_PARM = "projlauncher_tags"
DESCRIPTION_PARM = "projlauncher_description"
STATUS_PARM = "projlauncher_status"
COMMENT_PARM = "projlauncher_comment"        # publish_record's, ours go after it

BASE_KEY = "projlauncher_library_base"       # node user data: field values as last filled

TAG_MENU_SCRIPT = "from hio import asset_library\nreturn asset_library.tag_menu()"


# --------------------------------------------------------------------------- #
# Values (no hou needed)
# --------------------------------------------------------------------------- #

def parse_tags(text: str) -> list[str]:
    """Tags typed in the field: separated by spaces or commas, normalized."""
    return library.normalize_tags(re.split(r"[\s,]+", text or ""))


def job_path() -> str | None:
    return os.environ.get("PROJECT_PATH") or None


def tag_menu() -> list[str]:
    """Menu items (token, label, ...) for the Tags field: the job's vocabulary."""
    job = job_path()
    if not job:
        return []
    try:
        tags = library.tag_vocabulary(job)
    except Exception:
        logging.debug("No tag vocabulary for %s", job, exc_info=True)
        return []
    return [x for tag in tags for x in (tag, tag)]


def _normalized(tags_text: str, description: str, status: str) -> dict:
    """Field values as the library stores them."""
    return {"tags": parse_tags(tags_text), "description": (description or "").strip(),
            "status": status if status in library.STATUSES else library.DEFAULT_STATUS}


def changes(fields: dict, base: dict | None, stored: dict, fill_only: bool = False) -> dict:
    """
    The fields a publish writes to the asset: those that differ from `base`
    (what the node was filled with). `stored` is the asset's settings entry.
    With `fill_only` (one node, many assets), or without a `base` (nodes made
    before it was kept, so an edit can't be told from an old value), fields
    the asset already has are left alone.
    """
    out = {k: v for k, v in fields.items() if base is None or v != base.get(k)}
    if fill_only or base is None:
        out = {k: v for k, v in out.items() if not stored.get(k)}
    return out


# --------------------------------------------------------------------------- #
# Node setup
# --------------------------------------------------------------------------- #

def add_parms(node, ctx: dict) -> None:
    """Add the library fields to a Component Output, filled from settings."""
    import hou

    if node.parm(TAGS_PARM) is not None:
        return
    category = ctx["type"].lower()
    current = None
    job = job_path()
    if job:
        try:
            current = library.asset(job, category, ctx["name"])
        except Exception:
            logging.debug("Asset %s/%s not in settings yet", category, ctx["name"], exc_info=True)

    templates = [
        hou.LabelParmTemplate(
            CATEGORY_PARM, "Library Category",
            column_labels=(f"{category}    (publishes to {category}.db)",),
            help="The asset's type in the launcher. Change categories there."),
        hou.StringParmTemplate(
            TAGS_PARM, "Tags", 1,
            default_value=(" ".join(current.tags) if current else "",),
            item_generator_script=TAG_MENU_SCRIPT,
            item_generator_script_language=hou.scriptLanguage.Python,
            menu_type=hou.menuType.StringToggle,
            help="Space separated. Saved to the asset library on publish."),
        hou.StringParmTemplate(
            DESCRIPTION_PARM, "Description", 1,
            default_value=(current.description if current else "",),
            help="Shown in the asset library."),
        hou.StringParmTemplate(
            STATUS_PARM, "Status", 1,
            default_value=(current.status if current else library.DEFAULT_STATUS,),
            menu_items=library.STATUSES,
            menu_labels=tuple(s.capitalize() for s in library.STATUSES),
            menu_type=hou.menuType.Normal),
    ]
    group = node.parmTemplateGroup()
    # after the Publish Target fields (hio.asset_target), else the comment
    anchor = group.find("projlauncher_department") or group.find(COMMENT_PARM)
    for template in templates:
        if anchor is not None:
            group.insertAfter(anchor, template)
        else:
            group.insertBefore(group.entries()[0], template)
        anchor = template
    node.setParmTemplateGroup(group)
    _remember(node)


def refresh_parms(node, ctx: dict) -> None:
    """Point the library fields at another asset (Publish Target changed):
    add them if missing, else show the new asset's category and current
    tags, description and status."""
    if node.parm(TAGS_PARM) is None:
        add_parms(node, ctx)
        return
    category = ctx["type"].lower()
    current = None
    job = job_path()
    if job:
        try:
            current = library.asset(job, category, ctx["name"])
        except Exception:
            logging.debug("Asset %s/%s not in settings yet", category, ctx["name"], exc_info=True)
    group = node.parmTemplateGroup()
    label = group.find(CATEGORY_PARM)
    if label is not None:
        label.setColumnLabels((f"{category}    (publishes to {category}.db)",))
        group.replace(CATEGORY_PARM, label)
        node.setParmTemplateGroup(group)
    node.parm(TAGS_PARM).set(" ".join(current.tags) if current else "")
    node.parm(DESCRIPTION_PARM).set(current.description if current else "")
    node.parm(STATUS_PARM).set(current.status if current else library.DEFAULT_STATUS)
    _remember(node)


def _value(node, parm_name: str) -> str:
    parm = node.parm(parm_name)
    return parm.eval().strip() if parm is not None else ""


def _fields(node) -> dict:
    return _normalized(_value(node, TAGS_PARM), _value(node, DESCRIPTION_PARM),
                       _value(node, STATUS_PARM))


def _remember(node) -> None:
    """Keep the fields as they are now, to tell later what was changed."""
    node.setUserData(BASE_KEY, json.dumps(_fields(node)))


def _publish_changes(node, ctx: dict) -> tuple[dict, dict]:
    """(fields this publish changes, the asset's settings entry)."""
    from hio import asset_target
    settings = library._settings(job_path())
    stored = settings.get("assets", {}).get(ctx["type"].lower(), {}).get(ctx["name"], {})
    if node.parm(TAGS_PARM) is None:
        return {}, stored
    try:
        base = json.loads(node.userData(BASE_KEY) or "null")
    except ValueError:
        base = None
    return changes(_fields(node), base, stored, asset_target.is_root_mode(node)), stored


def record_extra(node, ctx: dict) -> dict:
    """Library fields for the publish record's `extra`: the asset's values
    after this publish."""
    if node is None or job_path() is None:
        return {}
    changed, stored = _publish_changes(node, ctx)
    return {"tags": changed.get("tags", stored.get("tags", [])),
            "status": changed.get("status") or stored.get("status") or library.DEFAULT_STATUS}


def component_thumbnail(node, folder: str | Path | None = None) -> Path | None:
    """The image Component Output rendered for this export, if it has one:
    thumbnail.png in the export's version `folder` (hio.component_thumbnail),
    else where Component Output's own thumbnail render writes."""
    if folder is not None:
        path = Path(folder) / "thumbnail.png"
        if path.is_file():
            return path
    try:
        render = node.node("thumbnail_render")
        path = Path(render.evalParm("outputimage")) if render else None
    except Exception:
        return None
    return path if path and path.is_file() else None


def _show(node, asset: library.Asset) -> None:
    """Show the asset's values in the fields that differ from them."""
    now = _fields(node)
    for name, key, value in ((TAGS_PARM, "tags", " ".join(asset.tags)),
                             (DESCRIPTION_PARM, "description", asset.description),
                             (STATUS_PARM, "status", asset.status)):
        if now[key] != getattr(asset, key):
            node.parm(name).set(value)
    _remember(node)


def on_published(node, ctx: dict) -> library.Asset | None:
    """After a publish: save the changed fields and refresh the asset's
    catalog item. The node then shows the asset's values (not with Custom
    Multi Asset, where the fields belong to no single asset). A node without
    the fields (Custom Multi Asset in a shot or set task) changes no values,
    but its asset still goes in the catalog."""
    job = job_path()
    if job is None or node is None:
        return None
    try:
        from hio import asset_target
        changed, _stored = _publish_changes(node, ctx)
        asset = library.set_asset_info(job, ctx["type"].lower(), ctx["name"], **changed)
        if node.parm(TAGS_PARM) is not None and not asset_target.is_root_mode(node):
            _show(node, asset)
    except Exception:
        logging.exception("Could not update the asset library for %s", ctx.get("unit"))
        return None
    logging.info("Asset library: %s (%s) tags %s", asset.key, asset.status,
                 ", ".join(asset.tags) or "-")
    return asset
