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

With Frame Asset in Thumbnail Camera on (hio.asset_target, the default),
the camera is first moved along its own view axis so this asset fills the
image, keeping its angle and lens: one lookdev camera serves assets of any
size. Only the render's copy of the scene changes, never the hip.

Component Output's own Generate Thumbnail button cannot be used for this:
its Render mode always renders the camera /__HoudiniThumbnailCamera__ and
ignores Second Input > Camera. With no second input (or no camera in it)
nothing is rendered and the publish keeps the viewport snapshot.
"""

from __future__ import annotations

import logging
import math
import os
import subprocess
import tempfile
from pathlib import Path

RES = (512, 512)
RENDERER = "BRAY_HdKarma"
FILE_NAME = "thumbnail.png"
FRAME_MARGIN = 1.1                    # room around the asset when the camera is framed
TIME_LIMIT = 300                      # seconds; a stuck render must not hang a publish

MODE_RENDER = 2                       # thumbnailmode menu: Existing Image, GL, Render, Viewport
SOURCE_SECOND_INPUT = 1               # thumbnailscenesource menu: Automatic, Second Input
HOUDINI_CAMERA = "/__HoudiniThumbnailCamera__"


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
                 frame: float | None = None) -> list[str]:
    cmd = [str(husk), "--renderer", renderer or RENDERER,
           "--res", str(int(res[0])), str(int(res[1])),
           "--camera", camera, "--timelimit", str(TIME_LIMIT),
           "--output", str(output), "--make-output-path"]
    if frame is not None:
        cmd += ["--frame", f"{frame:g}", "--frame-count", "1"]
    return cmd + [str(scene)]


def fit_distance(radius: float, fov_h_deg: float, res: tuple[int, int] = RES,
                 margin: float = FRAME_MARGIN) -> float:
    """How far from the centre of a bounding sphere of `radius` a camera with
    horizontal field of view `fov_h_deg` must sit for the sphere to fit an
    image of `res` (the narrower field of view decides), with `margin`."""
    half_h = math.radians(fov_h_deg) / 2
    half_v = math.atan(math.tan(half_h) * res[1] / max(1, res[0]))
    return radius * margin / math.sin(min(half_h, half_v))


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
        if _frames_asset(node):
            frame_camera(scene, camera, node.evalParm("rootprim"),
                         hou.frame(), tuple(node.evalParmTuple("res")))
        cmd = husk_command(husk, scene, output, camera,
                           res=node.evalParmTuple("res"),
                           renderer=node.evalParm("renderer"), frame=hou.frame())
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


def _frames_asset(node) -> bool:
    """Frame Asset in Thumbnail Camera (hio.asset_target), on by default for
    nodes that have it; older nodes render the camera as it is."""
    parm = node.parm("projlauncher_frame_thumbnail")
    return bool(parm is not None and parm.eval())


def frame_camera(scene: str | Path, camera: str, root: str, frame: float,
                 res: tuple[int, int] = RES) -> bool:
    """
    In the thumbnail scene file (a flattened copy: the hip is not touched),
    move `camera` along its own view axis so the asset at `root` fits the
    image, keeping its angle and lens. Several Component Outputs can then
    share one lookdev camera whatever the size of their asset. Returns True
    if the camera was moved.
    """
    from pxr import Gf, Usd, UsdGeom
    stage = Usd.Stage.Open(str(scene))
    cam_prim, asset = stage.GetPrimAtPath(camera), stage.GetPrimAtPath(root or "/")
    if not cam_prim or not asset:
        logging.warning("Thumbnail framing: no %s or %s in the thumbnail scene", camera, root)
        return False
    time = Usd.TimeCode(frame)
    box = UsdGeom.BBoxCache(time, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render]) \
        .ComputeWorldBound(asset).ComputeAlignedRange()
    if box.IsEmpty():
        logging.warning("Thumbnail framing: %s has no bounds", root)
        return False
    center = (box.GetMin() + box.GetMax()) / 2
    radius = box.GetSize().GetLength() / 2
    cam = UsdGeom.Camera(cam_prim)
    fov = cam.GetCamera(time).GetFieldOfView(Gf.Camera.FOVHorizontal)
    distance = fit_distance(radius, fov, res)

    world = UsdGeom.Xformable(cam_prim).ComputeLocalToWorldTransform(time)
    forward = world.TransformDir(Gf.Vec3d(0, 0, -1)).GetNormalized()
    placed = Gf.Matrix4d(world)
    placed.SetTranslateOnly(center - forward * distance)
    parent = cam_prim.GetParent()
    parent_world = UsdGeom.Xformable(parent).ComputeLocalToWorldTransform(time) \
        if parent and parent.IsA(UsdGeom.Xformable) else Gf.Matrix4d(1)
    xform = UsdGeom.Xformable(cam_prim)
    xform.ClearXformOpOrder()
    xform.AddTransformOp(opSuffix="thumbnailFrame").Set(placed * parent_world.GetInverse())
    cam.GetClippingRangeAttr().Set(Gf.Vec2f(max(distance - 2 * radius, distance * 0.01),
                                            distance + 2 * radius))
    stage.GetRootLayer().Save()
    logging.info("Thumbnail camera %s framed on %s (distance %.3g)", camera, root, distance)
    return True
