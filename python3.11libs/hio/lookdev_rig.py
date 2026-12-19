"""
Camera-locked lookdev rig: a Macbeth color chart, an 18% grey ball, a chrome
ball and a glass ball, kept in a corner of the camera's frame.

The rig is authored as children of the camera prim (``<camera>/lookdev_rig``),
so it follows the camera's animation in Houdini and in husk without baking
transforms. Positions come from the camera's focal length and apertures: the
balls' size is a fraction of the frame height and stays the same on screen
whatever the lens or distance. Materials are MaterialX Standard Surface, as
the Material Library LOP writes them, so Karma (CPU and XPU) renders them.

Used by the Lookdev Rig LOP (otls/pipe_lookdev_rig.hda): its Python LOP calls
``build(stage, settings_from_node(node))``. Plain pxr, so it is tested without
Houdini (tests/test_lookdev_rig.py).
"""

from __future__ import annotations

from dataclasses import dataclass

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

RIG_NAME = "lookdev_rig"

# ColorChecker Classic (2005 formulation, D65) in 8-bit sRGB, row by row from
# the top left (dark skin) to the bottom right (black), as published by
# BabelColor. Turned into linear Rec.709 / sRGB primaries below.
MACBETH_SRGB8 = (
    ("dark_skin", (115, 82, 68)), ("light_skin", (194, 150, 130)),
    ("blue_sky", (98, 122, 157)), ("foliage", (87, 108, 67)),
    ("blue_flower", (133, 128, 177)), ("bluish_green", (103, 189, 170)),
    ("orange", (214, 126, 44)), ("purplish_blue", (80, 91, 166)),
    ("moderate_red", (193, 90, 99)), ("purple", (94, 60, 108)),
    ("yellow_green", (157, 188, 64)), ("orange_yellow", (224, 163, 46)),
    ("blue", (56, 61, 150)), ("green", (70, 148, 73)),
    ("red", (175, 54, 60)), ("yellow", (231, 199, 31)),
    ("magenta", (187, 86, 149)), ("cyan", (8, 133, 161)),
    ("white", (243, 243, 242)), ("neutral_8", (200, 200, 200)),
    ("neutral_6_5", (160, 160, 160)), ("neutral_5", (122, 122, 121)),
    ("neutral_3_5", (85, 85, 85)), ("black", (52, 52, 52)),
)
CHART_COLUMNS, CHART_ROWS = 6, 4
PATCH_GAP = 0.18          # gap between patches, as a fraction of a patch
CHART_BORDER = 0.25       # border around the patches, as a fraction of a patch
CHART_FRAME_COLOR = (0.02, 0.02, 0.02)

ANCHORS = ("bottom_right", "bottom_left", "top_right", "top_left", "bottom_center")


def srgb_to_linear(value: float) -> float:
    """sRGB transfer function, decoded: 0..1 display value to linear."""
    if value <= 0.04045:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def macbeth_linear() -> list[tuple[str, tuple[float, float, float]]]:
    """The 24 chart patches as (name, linear RGB), top left first."""
    return [(name, tuple(round(srgb_to_linear(c / 255.0), 5) for c in rgb))
            for name, rgb in MACBETH_SRGB8]


@dataclass
class Settings:
    camera: str = ""                 # camera prim path; empty: first camera on the stage
    distance_m: float = 1.0          # distance from the lens, in meters (pushed past the near clip)
    size: float = 0.12               # ball diameter as a fraction of frame height
    anchor: str = "bottom_right"     # corner of the frame the row sits in
    margin: float = 0.04             # from the frame edges, as a fraction of frame height
    spacing: float = 0.25            # between items, as a fraction of the ball diameter
    chart: bool = True
    grey: bool = True
    chrome: bool = True
    glass: bool = True
    grey_value: float = 0.18         # linear albedo of the grey ball
    glass_ior: float = 1.5
    shadows: bool = False            # let the rig cast shadows on the scene
    chart_scale: float = 1.5         # chart height relative to the ball diameter

    def items(self) -> list[str]:
        """Enabled items, left to right."""
        return [name for name, on in (("chart", self.chart), ("grey", self.grey),
                                      ("chrome", self.chrome), ("glass", self.glass)) if on]


def settings_from_node(node) -> Settings:
    """Read the Lookdev Rig HDA's parameters (node is the HDA itself)."""
    anchor = node.parm("anchor").evalAsString()
    return Settings(
        camera=node.evalParm("camera").strip(),
        distance_m=float(node.evalParm("distance")),
        size=float(node.evalParm("size")),
        anchor=anchor if anchor in ANCHORS else "bottom_right",
        margin=float(node.evalParm("margin")),
        spacing=float(node.evalParm("spacing")),
        chart=bool(node.evalParm("show_chart")),
        grey=bool(node.evalParm("show_grey")),
        chrome=bool(node.evalParm("show_chrome")),
        glass=bool(node.evalParm("show_glass")),
        grey_value=float(node.evalParm("grey_value")),
        glass_ior=float(node.evalParm("glass_ior")),
        chart_scale=float(node.evalParm("chart_scale")),
        shadows=bool(node.evalParm("shadows")),
    )


def find_camera(stage: Usd.Stage, path: str = "") -> Usd.Prim:
    """The camera prim at path, or the first camera on the stage."""
    if path:
        prim = stage.GetPrimAtPath(path)
        if not prim or not prim.IsA(UsdGeom.Camera):
            raise ValueError(f"No camera at {path}")
        return prim
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Camera):
            return prim
    raise ValueError("No camera on the stage: add a Camera LOP above this node "
                     "or set the Camera parameter")


def _times(camera: UsdGeom.Camera) -> list:
    """Time codes to author at: the union of the lens attributes' time samples,
    or just the default time when none is animated."""
    attrs = (camera.GetFocalLengthAttr(), camera.GetHorizontalApertureAttr(),
             camera.GetVerticalApertureAttr(), camera.GetHorizontalApertureOffsetAttr(),
             camera.GetVerticalApertureOffsetAttr())
    samples = sorted({t for a in attrs for t in a.GetTimeSamples()})
    return [Usd.TimeCode(t) for t in samples] if len(samples) > 1 else [Usd.TimeCode.Default()]


def layout(stage: Usd.Stage, camera: UsdGeom.Camera, settings: Settings,
           time=Usd.TimeCode.Default()) -> dict:
    """
    Camera-space centres and sizes of the enabled items at one time.

    The camera looks down -Z; the items sit on the plane z = -distance, in a
    row in the anchor's corner of the frame. Returns {"distance", "diameter",
    "chart_height", "items": {name: Gf.Vec3d centre}}.
    """
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 1.0
    distance = settings.distance_m / mpu
    focal = camera.GetFocalLengthAttr().Get(time) or 50.0
    hap = camera.GetHorizontalApertureAttr().Get(time) or 20.955
    vap = camera.GetVerticalApertureAttr().Get(time) or 15.2908
    hoff = camera.GetHorizontalApertureOffsetAttr().Get(time) or 0.0
    voff = camera.GetVerticalApertureOffsetAttr().Get(time) or 0.0
    near = (camera.GetClippingRangeAttr().Get(time) or Gf.Vec2f(0.1, 1e6))[0]

    # Frame at the rig's distance (focal and apertures share units, so only
    # their ratio matters)
    half_w = 0.5 * hap / focal * distance
    half_h = 0.5 * vap / focal * distance
    centre_x = hoff / focal * distance
    centre_y = voff / focal * distance

    diameter = settings.size * 2.0 * half_h
    # Everything is sized from the frame, so moving the rig back changes
    # nothing on screen: keep the nearest point past the near clipping plane.
    nearest = distance - 0.5 * diameter
    if nearest <= 0:
        raise ValueError("Size is too large: the items would be wider than the frame")
    if nearest < near * 1.05:
        factor = near * 1.05 / nearest
        distance *= factor
        half_w *= factor
        half_h *= factor
        centre_x *= factor
        centre_y *= factor
        diameter *= factor
    chart_h = diameter * settings.chart_scale
    chart_w = chart_h * chart_aspect()
    gap = settings.spacing * diameter
    margin = settings.margin * 2.0 * half_h

    names = settings.items()
    widths = [chart_w if n == "chart" else diameter for n in names]
    total = sum(widths) + gap * max(len(names) - 1, 0)
    row_h = max([chart_h if n == "chart" else diameter for n in names] or [0.0])

    if settings.anchor.endswith("right"):
        left = centre_x + half_w - margin - total
    elif settings.anchor.endswith("left"):
        left = centre_x - half_w + margin
    else:
        left = centre_x - 0.5 * total
    if settings.anchor.startswith("top"):
        y = centre_y + half_h - margin - 0.5 * row_h
    else:
        y = centre_y - half_h + margin + 0.5 * row_h

    items = {}
    x = left
    for name, width in zip(names, widths):
        items[name] = Gf.Vec3d(x + 0.5 * width, y, -distance)
        x += width + gap
    return {"distance": distance, "diameter": diameter, "chart_height": chart_h,
            "items": items}


def chart_aspect() -> float:
    """Width / height of the chart, border included."""
    w = CHART_COLUMNS + (CHART_COLUMNS - 1) * PATCH_GAP + 2 * CHART_BORDER
    h = CHART_ROWS + (CHART_ROWS - 1) * PATCH_GAP + 2 * CHART_BORDER
    return w / h


# -- materials ---------------------------------------------------------------

def _standard_surface(stage: Usd.Stage, path: str, **inputs) -> UsdShade.Material:
    """A MaterialX Standard Surface material, as the Material Library LOP writes it."""
    material = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, f"{path}/standard_surface")
    shader.CreateIdAttr("ND_standard_surface_surfaceshader")
    for name, value in inputs.items():
        if isinstance(value, tuple):
            shader.CreateInput(name, Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*value))
        else:
            shader.CreateInput(name, Sdf.ValueTypeNames.Float).Set(float(value))
    out = shader.CreateOutput("out", Sdf.ValueTypeNames.Token)
    material.CreateSurfaceOutput("mtlx").ConnectToSource(out)
    return material


def _diffuse(stage, path, color):
    return _standard_surface(stage, path, base=1.0, base_color=color,
                             specular=0.0, specular_roughness=0.5)


def _bind(prim: Usd.Prim, material: UsdShade.Material) -> None:
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(material)


# -- geometry ----------------------------------------------------------------

def _quad(stage, path, width, height, centre=(0.0, 0.0, 0.0), color=None):
    """A camera-facing quad (normal +Z) centred on centre, in its parent's space."""
    mesh = UsdGeom.Mesh.Define(stage, path)
    cx, cy, cz = centre
    w, h = 0.5 * width, 0.5 * height
    mesh.CreatePointsAttr([Gf.Vec3f(cx - w, cy - h, cz), Gf.Vec3f(cx + w, cy - h, cz),
                           Gf.Vec3f(cx + w, cy + h, cz), Gf.Vec3f(cx - w, cy + h, cz)])
    mesh.CreateFaceVertexCountsAttr([4])
    mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    mesh.CreateExtentAttr([Gf.Vec3f(cx - w, cy - h, cz), Gf.Vec3f(cx + w, cy + h, cz)])
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    if color is not None:
        mesh.CreateDisplayColorAttr([Gf.Vec3f(*color)])
    return mesh


def _chart(stage, path, materials_path):
    """The 6 x 4 chart, one unit high, centred on its origin, facing +Z."""
    UsdGeom.Xform.Define(stage, path)
    patch = 1.0 / (CHART_ROWS + (CHART_ROWS - 1) * PATCH_GAP + 2 * CHART_BORDER)
    step = patch * (1.0 + PATCH_GAP)
    width = chart_aspect()

    frame = _quad(stage, f"{path}/frame", width, 1.0, (0.0, 0.0, -0.001 * patch),
                  CHART_FRAME_COLOR)
    _bind(frame.GetPrim(), _diffuse(stage, f"{materials_path}/chart_frame", CHART_FRAME_COLOR))

    x0 = -0.5 * width + (CHART_BORDER + 0.5) * patch
    y0 = 0.5 - (CHART_BORDER + 0.5) * patch
    for index, (name, color) in enumerate(macbeth_linear()):
        row, col = divmod(index, CHART_COLUMNS)
        mesh = _quad(stage, f"{path}/patch_{index + 1:02d}_{name}", patch, patch,
                     (x0 + col * step, y0 - row * step, 0.0), color)
        _bind(mesh.GetPrim(), _diffuse(stage, f"{materials_path}/chart_{index + 1:02d}_{name}", color))


def _ball(stage, path, color):
    sphere = UsdGeom.Sphere.Define(stage, path)
    sphere.CreateRadiusAttr(0.5)              # unit diameter, scaled by its xform
    sphere.CreateExtentAttr([Gf.Vec3f(-0.5), Gf.Vec3f(0.5)])
    sphere.CreateDisplayColorAttr([Gf.Vec3f(*color)])
    return sphere


def build(stage: Usd.Stage, settings: Settings) -> Usd.Prim:
    """
    Author the rig under the camera and return its root prim
    (``<camera>/lookdev_rig``). Re-running replaces nothing outside it.
    """
    cam_prim = find_camera(stage, settings.camera)
    camera = UsdGeom.Camera(cam_prim)
    root_path = cam_prim.GetPath().AppendChild(RIG_NAME)
    root = UsdGeom.Xform.Define(stage, root_path)
    mtl = root_path.AppendChild("materials")
    stage.DefinePrim(mtl, "Scope")

    materials = {
        "grey": _diffuse(stage, str(mtl.AppendChild("grey_ball")), (settings.grey_value,) * 3),
        "chrome": _standard_surface(stage, str(mtl.AppendChild("chrome_ball")),
                                    base=1.0, base_color=(1.0, 1.0, 1.0), metalness=1.0,
                                    specular=1.0, specular_roughness=0.0),
        "glass": _standard_surface(stage, str(mtl.AppendChild("glass_ball")),
                                   base=0.0, specular=1.0, specular_roughness=0.0,
                                   specular_IOR=settings.glass_ior, transmission=1.0,
                                   transmission_color=(1.0, 1.0, 1.0)),
    }
    colors = {"grey": (settings.grey_value,) * 3, "chrome": (0.8, 0.8, 0.8),
              "glass": (0.6, 0.75, 0.8)}

    times = _times(camera)
    layouts = [(t, layout(stage, camera, settings, t)) for t in times]

    for name in settings.items():
        path = root_path.AppendChild(name)
        if name == "chart":
            _chart(stage, path, mtl)
            xform_prim = stage.GetPrimAtPath(path)
        else:
            xform_prim = _ball(stage, path, colors[name]).GetPrim()
            _bind(xform_prim, materials[name])
        xformable = UsdGeom.Xformable(xform_prim)
        translate = xformable.AddTranslateOp()
        scale = xformable.AddScaleOp()
        for t, lay in layouts:
            size = lay["chart_height"] if name == "chart" else lay["diameter"]
            translate.Set(lay["items"][name], t)
            scale.Set(Gf.Vec3f(size), t)

    # Lookdev references shouldn't darken the asset: by default they cast no
    # shadows (Karma render visibility, as Render Geometry Settings writes it)
    visibility = "*" if settings.shadows else "-shadow"
    for prim in Usd.PrimRange(root.GetPrim()):
        if prim.IsA(UsdGeom.Gprim):
            UsdGeom.PrimvarsAPI(prim).CreatePrimvar(
                "karma:object:rendervisibility", Sdf.ValueTypeNames.String,
                UsdGeom.Tokens.constant).Set(visibility)
    return root.GetPrim()
