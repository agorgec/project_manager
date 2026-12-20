"""
component_thumbnail.py  (runs inside Houdini)

The asset thumbnail of a Component Output publish, rendered from the scene
wired into its second input (camera, lights, backdrop: a lookdev scene).

asset_publish.on_created sets a new Component Output's Thumbnail tab to

    Mode              Render (Render Delegate: Karma)
    Camera and Scene  Second Input
    Resolution        512 x 512

On export (asset_publish.post_export) the thumbnail is rendered with husk
from Component Output's own thumbnail stage (the asset with the second
input grafted in) through the camera in Second Input > Camera, or the
first camera of that scene when the field is empty. It is written as
thumbnail.png next to the exported component, and becomes the publish
record's snapshot and the asset library's thumbnail.

With Arnold (HdArnoldRendererPlugin) the render goes through a small
render settings layer over the scene that turns off Arnold's
abort_on_license_fail: husk renders are batch renders, which Arnold aborts
without a licence; with this they render with a watermark instead.

Component Output's own Generate Thumbnail button cannot be used for this:
its Render mode always renders the camera /__HoudiniThumbnailCamera__ and
ignores Second Input > Camera. With no second input (or no camera in it)
nothing is rendered and the publish keeps the viewport snapshot.
"""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile
from pathlib import Path

RES = (512, 512)
RENDERER = "BRAY_HdKarma"
FILE_NAME = "thumbnail.png"
TIME_LIMIT = 300                      # seconds; a stuck render must not hang a publish

MODE_RENDER = 2                       # thumbnailmode menu: Existing Image, GL, Render, Viewport
SOURCE_SECOND_INPUT = 1               # thumbnailscenesource menu: Automatic, Second Input
HOUDINI_CAMERA = "/__HoudiniThumbnailCamera__"
SETTINGS_PRIM = "/Render/projlauncher_thumbnail"   # Arnold override layer


# --------------------------------------------------------------------------- #
# Values (no hou needed)
# --------------------------------------------------------------------------- #

def pick_camera(wanted: str, cameras: list[str]) -> str | None:
    """The camera to render: `wanted` when the scene has it, else the first
    camera that is not Component Output's automatic one."""
    wanted = (wanted or "").strip()
    if wanted:
        return wanted if wanted in cameras else None
    return next((c for c in cameras if c != HOUDINI_CAMERA), None)


def husk_command(husk: str, scene: str | Path, output: str | Path, camera: str,
                 res: tuple[int, int] = RES, renderer: str = RENDERER,
                 frame: float | None = None, settings: str | None = None) -> list[str]:
    cmd = [str(husk), "--renderer", renderer or RENDERER,
           "--res", str(int(res[0])), str(int(res[1])),
           "--camera", camera, "--timelimit", str(TIME_LIMIT),
           "--output", str(output), "--make-output-path"]
    if frame is not None:
        cmd += ["--frame", f"{frame:g}", "--frame-count", "1"]
    if settings:
        cmd += ["--settings", settings]
    return cmd + [str(scene)]


def is_arnold(renderer: str) -> bool:
    return "arnold" in (renderer or "").lower()


def arnold_layer(scene: str | Path, layer: str | Path, output: str | Path,
                 camera: str, res: tuple[int, int] = RES) -> str:
    """
    Write `layer`: `scene` as a sublayer plus render settings (camera,
    resolution, one beauty product to `output`) with Arnold's
    abort_on_license_fail off, so an unlicensed Arnold renders with a
    watermark instead of aborting. Returns the settings prim path.
    """
    from pxr import Gf, Sdf, Usd, UsdRender
    stage = Usd.Stage.CreateNew(str(layer))
    stage.GetRootLayer().subLayerPaths.append(str(scene))
    settings = UsdRender.Settings.Define(stage, SETTINGS_PRIM)
    settings.CreateCameraRel().SetTargets([camera])
    settings.CreateResolutionAttr().Set(Gf.Vec2i(int(res[0]), int(res[1])))
    settings.GetPrim().CreateAttribute(
        "arnold:global:abort_on_license_fail", Sdf.ValueTypeNames.Bool).Set(False)
    beauty = UsdRender.Var.Define(stage, f"{SETTINGS_PRIM}/beauty")
    beauty.CreateSourceNameAttr().Set("color")
    beauty.CreateSourceTypeAttr().Set(UsdRender.Tokens.raw)
    beauty.CreateDataTypeAttr().Set("color4f")
    beauty.GetPrim().CreateAttribute(          # husk needs the image plane name
        "driver:parameters:aov:name", Sdf.ValueTypeNames.String).Set("C")
    product = UsdRender.Product.Define(stage, f"{SETTINGS_PRIM}/image")
    product.CreateProductNameAttr().Set(str(output))
    product.CreateOrderedVarsRel().SetTargets([beauty.GetPath()])
    settings.CreateProductsRel().SetTargets([product.GetPath()])
    stage.GetRootLayer().Save()
    return SETTINGS_PRIM


# --------------------------------------------------------------------------- #
# Houdini
# --------------------------------------------------------------------------- #

def setup(node) -> None:
    """Thumbnail tab of a new Component Output: render the second input at 512."""
    values = {
        "thumbnailmode": MODE_RENDER,
        "renderer": RENDERER,
        "thumbnailscenesource": SOURCE_SECOND_INPUT,
        # Component Output's own re-render on export would fail (see above)
        "autothumbnail": False,
    }
    for name, value in values.items():
        parm = node.parm(name)
        if parm is not None:
            parm.set(value)
    res = node.parmTuple("res")
    if res is not None:
        res.set(RES)


def uses_second_input(node) -> bool:
    try:
        return (node.evalParm("thumbnailscenesource") == SOURCE_SECOND_INPUT
                and len(node.inputs()) > 1 and node.inputs()[1] is not None)
    except Exception:
        return False


def render(node, folder: str | Path) -> Path | None:
    """
    Render the thumbnail of Component Output `node` into `folder`/thumbnail.png.
    Returns the image, or None when the node does not render from its second
    input or the render failed (logged; a publish never fails on this).
    """
    if node is None or not uses_second_input(node):
        return None
    import hou
    from pxr import UsdGeom

    thumb = node.node("THUMBNAIL")         # the asset with the second input grafted in
    stage = thumb.stage() if thumb is not None else None
    if stage is None:
        logging.warning("No thumbnail scene in %s", node.path())
        return None
    cameras = [str(p.GetPath()) for p in stage.Traverse() if p.IsA(UsdGeom.Camera)]
    camera = pick_camera(node.evalParm("thumbnailinputcamera"), cameras)
    if camera is None:
        logging.warning("No camera for the thumbnail of %s (Second Input > Camera: %r, "
                        "cameras in the scene: %s)", node.path(),
                        node.evalParm("thumbnailinputcamera"), ", ".join(cameras) or "none")
        return None

    output = Path(folder) / FILE_NAME
    husk = hou.text.expandString("$HFS/bin/husk")
    with tempfile.TemporaryDirectory(prefix="component_thumbnail_") as tmp:
        scene = Path(tmp) / "thumbnail_scene.usdc"
        stage.Flatten().Export(str(scene))
        res, renderer, settings = node.evalParmTuple("res"), node.evalParm("renderer"), None
        if is_arnold(renderer):
            layer = Path(tmp) / "thumbnail_arnold.usda"
            settings = arnold_layer(scene, layer, output, camera, res)
            scene = layer
        cmd = husk_command(husk, scene, output, camera, res=res, renderer=renderer,
                           frame=hou.frame(), settings=settings)
        logging.info("Rendering the asset thumbnail: %s", " ".join(cmd))
        try:
            done = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=TIME_LIMIT + 60, env=os.environ.copy())
        except (OSError, subprocess.TimeoutExpired):
            logging.exception("Thumbnail render of %s failed", node.path())
            return None
    if done.returncode != 0 or not output.is_file():
        logging.warning("Thumbnail render of %s failed (exit %s):\n%s", node.path(),
                        done.returncode, (done.stderr or done.stdout)[-2000:])
        return None
    logging.info("Asset thumbnail -> %s", output)
    return output
