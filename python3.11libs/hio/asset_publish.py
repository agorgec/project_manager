"""
asset_publish.py  (runs inside Houdini)

Publishes SideFX Component Builder output from a launcher asset task into the
asset's Shot Builder unit, so sets and shots that reference
hpr:asset/<unit>/asset.usda pick the new publish up automatically.

How it works:
  - A Component Output LOP created in a launcher task is set up by
    ``on_created``: pre/post-render scripts and the Publish Target fields
    (hio.asset_target: asset, department). In an asset task they start on
    the task's asset, elsewhere empty, so one scene can publish several
    assets, each Component Output to its own. Picking a target sets the root
    prim /<asset name> and a Location under
    $PROJECT_PATH/publish/assets/<type>/<name>/<department>/component/.
    Nothing is forced: change the Location to anything outside the job's
    asset exports and the node is left alone. Component Outputs made before
    the target fields existed keep publishing to their task's asset
    ($ASSET_EXPORT_DIR).
  - Saving to disk exports Component Builder's own files (component .usd,
    payload, geo, mtl, variants...) untouched into the next version folder:
        <job>/publish/assets/<type>/<name>/<department>/component/vNNN/<name>.usd
    Published versions are never overwritten.
  - The asset unit's department layer for the task (e.g. model.usda) then
    gets one new Shot Builder version whose /<name> references that file.
    Older department versions keep pointing at older exports, so Shot
    Builder's versioning (and rolling back) works as for any other layer.

Variants are authored in Component Builder; the reference brings them in
unchanged, so a set or shot picks one with a Set Variant LOP on the asset.
"""

from __future__ import annotations

import getpass
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path

from utils.usdproject import ASSET_UNIT_TYPE, asset_unit_name

PUBLISH_KEY = "projLauncherPublish"          # customLayerData on department layers
USER_DATA_KEY = "projlauncher_asset_publish"  # node user data: "1" = managed node
EXPORT_VAR = "$ASSET_EXPORT_DIR"
TARGET_KEY = "projlauncher_export_target"      # node user data: target of the running export
LAST_PUBLISH_KEY = "projlauncher_last_publish"  # node user data: hpr: path of its last publish
VERSION_RE = re.compile(r"^v(\d{3,})$")


# --------------------------------------------------------------------------- #
# Asset task context (from the launcher's environment variables)
# --------------------------------------------------------------------------- #

def asset_context(env: dict | None = None) -> dict | None:
    """
    The current asset task, or None outside one.

    Returns:
        dict: type, name, unit, task, export_dir (Path).
    """
    env = os.environ if env is None else env
    if env.get("TASK_LEVEL") != "asset":
        return None
    project = env.get("PROJECT_PATH")
    shot_path = Path(env.get("SHOT_PATH", ""))
    asset_type, name = env.get("ASSET_TYPE"), env.get("ASSET_NAME")
    if not (project and asset_type and name and shot_path.name):
        return None
    task = shot_path.name
    unit = env.get("ASSET_UNIT") or asset_unit_name(asset_type, name)
    return {
        "type": asset_type,
        "name": name,
        "unit": unit,
        "task": task,
        "export_dir": export_dir(project, asset_type, name, task),
        "layer_dir": department_layer_dir(project, unit, task),
    }


def export_dir(project: str | Path, asset_type: str, name: str, task: str) -> Path:
    """Where Component Builder exports of an asset task are versioned."""
    return Path(project) / "publish" / "assets" / asset_type / name / task / "component"


def department_layer_dir(project: str | Path, unit: str, task: str) -> Path:
    """The department layer's version folder, e.g.
    publish/usd/asset/veh_Cruiser/lookdev.usda/ (lookdev_v001.usda, ...)."""
    return Path(project) / "publish" / "usd" / ASSET_UNIT_TYPE / unit / f"{task}.usda"


def next_layer_version(layer_dir: Path | None) -> int:
    """The version number the department layer's next publish will get."""
    if layer_dir is None:
        return 1
    pattern = re.compile(rf"^{re.escape(layer_dir.stem)}_v(\d+)\.usd[ac]?$")
    numbers = [int(m.group(1)) for p in layer_dir.glob("*.usd*")
               if (m := pattern.match(p.name))]
    return max(numbers, default=0) + 1


def next_version_dir(folder: Path, at_least: int = 1) -> Path:
    """
    The next free vNNN folder in `folder` (v001 when there is none), and no
    lower than `at_least`: exports are numbered like the department layer
    version they publish (component/v004 -> lookdev v004), whose v001 is the
    launcher's empty placeholder.
    """
    numbers = [int(m.group(1)) for p in folder.glob("v*")
               if p.is_dir() and (m := VERSION_RE.match(p.name))]
    return folder / f"v{max(max(numbers, default=0) + 1, at_least):03d}"


# --------------------------------------------------------------------------- #
# Component Output setup (scripts/lop/componentoutput_OnCreated.py)
# --------------------------------------------------------------------------- #

PRE_RENDER = "from hio import asset_publish; asset_publish.pre_export(hou.pwd())"
POST_RENDER = "from hio import asset_publish; asset_publish.post_export(hou.pwd())"


def on_created(node) -> bool:
    """
    Set up a new Component Output in a launcher task. Returns True if set up.

    It gets the Publish Target fields (hio.asset_target): in an asset task
    they start on the task's asset and department; in any other task they
    start empty and the node publishes nothing until an asset is picked.
    """
    if not os.environ.get("PROJECT_PATH"):
        return False
    task_ctx = asset_context()
    try:
        for script, code in (("prerender", PRE_RENDER), ("postrender", POST_RENDER)):
            node.parm(f"t{script}").set(True)
            node.parm(script).set(code)
            node.parm(f"l{script}").set("python")
        node.setUserData(USER_DATA_KEY, "1")
        try:
            from hio import component_thumbnail
            component_thumbnail.setup(node)
        except Exception:
            logging.exception("Could not set up the thumbnail of %s", node.path())
        from hio import publish_record
        publish_record._add_comment_parm(node)
        from hio import asset_target
        asset_target.add_parms(node, task_ctx)
        asset_target.apply_target(node)        # root prim, Location, library fields
    except Exception:
        logging.exception("Could not set up %s for publishing", node.path())
        return False
    logging.debug("Component Output %s set up (target %s)", node.path(),
                  node.evalParm("projlauncher_target") or "none")
    return True


def node_target(node) -> dict | None:
    """
    Where a Component Output publishes: its Publish Target fields
    (hio.asset_target) when it has them, else the asset task's asset
    (nodes made before the fields existed). None: it publishes nothing.
    """
    from hio import asset_target
    if asset_target.has_target_parms(node):
        return asset_target.node_target(node)
    return asset_context()


def _component_output(node):
    """The Component Output LOP for `node`: pre/post-render scripts run with
    hou.pwd() set to the USD ROP inside it."""
    while node is not None and node.type().name().split("::")[0] != "componentoutput":
        node = node.parent()
    return node


def _location(node, ctx: dict, folder: str) -> str:
    """Location of an export folder, in the variable form the node uses:
    $PROJECT_PATH/... with Publish Target fields, $ASSET_EXPORT_DIR/... for
    older nodes."""
    from hio import asset_target
    if asset_target.has_target_parms(node):
        return asset_target.location(ctx, folder)
    return f"{EXPORT_VAR}/{folder}/{ctx['name']}.usd"


def _managed(node) -> bool:
    """True if the node publishes: set up by on_created and its Location
    still points into the job's asset exports (the user did not redirect it)."""
    if node is None or node.userData(USER_DATA_KEY) != "1":
        return False
    location = node.parm("lopoutput").unexpandedString()
    return location.startswith((EXPORT_VAR, "$PROJECT_PATH/publish/assets/"))


def pre_export(node) -> None:
    """Pre-render: send this export to the next version folder of its target."""
    node = _component_output(node)
    if node is None:
        return
    node.setUserData(LAST_PUBLISH_KEY, "")
    from hio import asset_target
    root_mode = asset_target.is_root_mode(node)
    ctx = node_target(node)
    if root_mode and ctx is None and _managed(node):
        # Fail the export (and its PDG work item) rather than skip it quietly
        raise RuntimeError(f"{node.path()}: {asset_target.root_target_problem(node)}")
    if ctx is None or not _managed(node):
        node.destroyUserData(TARGET_KEY, must_exist=False)
        return
    if root_mode:
        asset_target.ensure_asset(asset_target.job_path(), ctx["type"], ctx["name"])
    _ensure_unit(ctx)
    folder = next_version_dir(ctx["export_dir"], next_layer_version(ctx.get("layer_dir")))
    if not root_mode:
        node.parm("rootprim").set(f"/{ctx['name']}")
    node.parm("lopoutput").set(_location(node, ctx, folder.name))
    node.setUserData("projlauncher_export", str(folder / f"{ctx['name']}.usd"))
    # post_export publishes to the target of this export, even if the
    # fields change meanwhile
    node.setUserData(TARGET_KEY, json.dumps({k: str(v) for k, v in ctx.items()}))
    logging.info("Component export -> %s", folder)


def _ensure_unit(ctx: dict) -> None:
    """Create the target's Shot Builder unit or department layer if missing:
    the asset may have been made in the launcher after Houdini started, and
    the startup sync has not seen it. A failure is only logged here; the
    publish itself reports the missing layer."""
    if next_layer_version(ctx.get("layer_dir")) > 1:
        return
    try:
        from hio import shotbuilder_sync
        shotbuilder_sync.sync(os.environ.get("PROJECT_PATH"), set_context=False,
                              only=f"{ASSET_UNIT_TYPE}/{ctx['unit']}")
    except Exception:
        logging.exception("Could not create the Shot Builder unit of %s", ctx["unit"])


def _export_target(node) -> dict | None:
    raw = node.userData(TARGET_KEY)
    if not raw:
        return None
    try:
        ctx = json.loads(raw)
    except ValueError:
        return None
    for key in ("export_dir", "layer_dir"):
        ctx[key] = Path(ctx[key])
    return ctx


def post_export(node) -> str | None:
    """Post-render: publish the export into the target's asset unit and put
    the Location back on 'latest' for the next export."""
    node = _component_output(node)
    if node is None:
        return None
    ctx = _export_target(node)
    if ctx is None or not _managed(node):
        return None
    node.destroyUserData(TARGET_KEY, must_exist=False)
    exported = node.userData("projlauncher_export")
    node.parm("lopoutput").set(_location(node, ctx, "latest"))
    if not exported or not Path(exported).is_file():
        logging.warning("Component export not found, nothing published: %s", exported)
        return None
    try:
        from hio import component_thumbnail
        component_thumbnail.render(node, Path(exported).parent)
    except Exception:
        logging.exception("Could not render the thumbnail of %s", node.path())
    hip = None
    try:
        import hou
        hip = hou.hipFile.path()
    except Exception:
        pass
    path = publish_department(ctx["unit"], ctx["task"], ctx["name"], exported,
                              export_root=ctx["export_dir"], hip=hip)
    node.setUserData(LAST_PUBLISH_KEY, path)
    _write_record(path, node, exported, ctx)
    try:
        from hio import asset_library
        asset_library.on_published(node, ctx)
    except Exception:
        logging.exception("Could not update the asset library")
    return path


def _write_record(hpr_path: str, node, exported, ctx: dict) -> None:
    """Publish record (utils/store.py) next to the department version just
    saved, so the launcher lists it with user, comment and source hip."""
    try:
        import shotbuilder
        from hio import publish_record
        version_file = shotbuilder.HprUri(hpr_path).resolvedPath()
        extra = {"component_file": str(exported)}
        snapshot = None
        try:
            from hio import asset_library
            extra.update(asset_library.record_extra(node, ctx))
            snapshot = asset_library.component_thumbnail(node, Path(exported).parent)
        except Exception:
            logging.exception("No asset library fields for the record of %s", hpr_path)
        publish_record.write_for(version_file, node, extra=extra, snapshot_from=snapshot)
    except Exception:
        logging.exception("Could not write the publish record of %s", hpr_path)


# --------------------------------------------------------------------------- #
# Department layer versions
# --------------------------------------------------------------------------- #

def publish_department(unit: str, task: str, root_prim: str, component_file: str | Path,
                       export_root: str | Path | None = None, hip: str | None = None) -> str:
    """
    Write the next version of an asset unit's department layer (e.g.
    hpr:asset/prop_chair/model.usda) with /<root_prim> referencing
    `component_file`. Earlier references into `export_root` (older exports
    of the same task) are replaced; anything else in the layer is kept.

    Returns:
        str: The department layer's hpr path.
    """
    import shotbuilder
    from pxr import Sdf

    config = shotbuilder.ProjectConfig()
    sub = f"./{task}.usda"
    if sub not in config.subLayersForType(ASSET_UNIT_TYPE):
        raise ValueError(f"'{task}' is not a department layer of asset units "
                         f"({', '.join(config.subLayersForType(ASSET_UNIT_TYPE))}).")
    folder = config.unitLayerPath(ASSET_UNIT_TYPE, unit).rsplit("/", 1)[0]
    path = f"{folder}/{task}.usda"

    layer = Sdf.Layer.FindOrOpen(path)
    if layer is None:
        raise RuntimeError(f"{path} does not exist yet; launch the asset task from "
                           "the launcher (or run the Shot Builder sync) first.")
    layer.Reload()

    # Absolute: relative paths in an hpr: layer are anchored to its hpr:
    # identifier, not to the version file on disk, and would not resolve
    component_file = Path(component_file).resolve()
    asset_path = component_file.as_posix()
    old_root = Path(export_root).resolve() if export_root else component_file.parent.parent

    spec = layer.GetPrimAtPath(f"/{root_prim}") or Sdf.CreatePrimInLayer(layer, f"/{root_prim}")
    if spec.specifier != Sdf.SpecifierDef:
        spec.specifier = Sdf.SpecifierOver
    def ours(ref) -> bool:
        return os.path.isabs(ref.assetPath) and str(Path(ref.assetPath)).startswith(str(old_root))

    kept = [r for r in spec.referenceList.prependedItems if not ours(r)]
    spec.referenceList.prependedItems = [Sdf.Reference(asset_path)] + kept
    layer.defaultPrim = root_prim
    layer.comment = f"{task} publish: Component Builder export {component_file.parent.name}"
    data = dict(layer.customLayerData)
    data[PUBLISH_KEY] = {
        "file": asset_path,
        "user": getpass.getuser(),
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "hip": hip or "",
    }
    layer.customLayerData = data
    layer.Save(True)              # HPR writes the next version
    logging.info("Published %s -> %s", component_file, path)
    return path
