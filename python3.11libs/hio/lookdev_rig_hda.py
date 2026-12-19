"""
Build the Lookdev Rig LOP HDA (otls/pipe_lookdev_rig.hda) from code.

The HDA is a subnet with one Python LOP that calls hio.lookdev_rig.build();
all the logic lives in that module, so the .hda only changes when its
parameters do. Rebuild it after changing them:

    hython -c "from hio import lookdev_rig_hda; lookdev_rig_hda.create()"

(with this repo's python3.11libs on PYTHONPATH, or from a launcher session).
"""

from __future__ import annotations

from pathlib import Path

import hou

TYPE_NAME = "pipe::lookdev_rig::1.0"
LABEL = "Lookdev Rig"
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "otls" / "pipe_lookdev_rig.hda"

PYTHON_LOP_CODE = '''\
# Lookdev Rig: everything is in hio/lookdev_rig.py (project launcher repo)
from hio import lookdev_rig

node = hou.pwd()
try:
    lookdev_rig.build(node.editableStage(), lookdev_rig.settings_from_node(node.parent()))
except ValueError as error:
    raise hou.NodeError(str(error))
'''

CAMERA_MENU = '''\
from pxr import UsdGeom
items = []
inputs = kwargs["node"].inputs()
stage = inputs[0].stage() if inputs and inputs[0] is not None else None
if stage is not None:
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Camera):
            items += [str(prim.GetPath())] * 2
return items
'''

HELP = '''\
= Lookdev Rig =

#icon: OBJ/camera

"""A Macbeth chart, a grey ball, a chrome ball and a glass ball locked to the camera."""

The rig is authored under the camera prim (`<camera>/lookdev_rig`), so it
follows the camera's animation in the viewport and in husk. Sizes are a
fraction of the frame height: the row looks the same whatever the lens.

The balls use MaterialX Standard Surface: 18% grey diffuse, mirror chrome and
clear glass (IOR 1.5). The chart patches are the ColorChecker Classic values
in linear Rec.709. By default the rig casts no shadows on the scene.

@parameters

Camera:
    Camera prim to lock the rig to. Empty uses the first camera on the stage.
Distance:
    Distance from the lens, in meters. It is pushed past the camera's near
    clipping plane when needed; the size on screen doesn't change.
Size:
    Ball diameter as a fraction of the frame height.
'''


def _parm_templates() -> list:
    t = []
    camera = hou.StringParmTemplate(
        "camera", "Camera", 1, default_value=("",),
        item_generator_script=CAMERA_MENU,
        item_generator_script_language=hou.scriptLanguage.Python,
        menu_type=hou.menuType.StringReplace,
        help="Camera prim to lock the rig to. Empty: the first camera on the stage.")
    t.append(camera)

    t.append(hou.FloatParmTemplate(
        "distance", "Distance (m)", 1, default_value=(1.0,), min=0.01, max=10.0,
        help="Distance from the lens in meters; pushed past the near clipping plane."))
    t.append(hou.FloatParmTemplate(
        "size", "Ball Size", 1, default_value=(0.12,), min=0.02, max=0.5,
        min_is_strict=True, help="Ball diameter as a fraction of the frame height."))
    t.append(hou.FloatParmTemplate(
        "chart_scale", "Chart Height", 1, default_value=(1.5,), min=0.5, max=4.0,
        help="Chart height relative to the ball diameter."))
    t.append(hou.MenuParmTemplate(
        "anchor", "Corner",
        ("bottom_right", "bottom_left", "top_right", "top_left", "bottom_center"),
        ("Bottom Right", "Bottom Left", "Top Right", "Top Left", "Bottom Center"),
        default_value=0))
    t.append(hou.FloatParmTemplate(
        "margin", "Margin", 1, default_value=(0.04,), min=0.0, max=0.3,
        help="Space from the frame edges, as a fraction of the frame height."))
    t.append(hou.FloatParmTemplate(
        "spacing", "Spacing", 1, default_value=(0.25,), min=0.0, max=2.0,
        help="Space between items, as a fraction of the ball diameter."))

    t.append(hou.SeparatorParmTemplate("sep_items"))
    for name, label in (("show_chart", "Macbeth Chart"), ("show_grey", "Grey Ball"),
                        ("show_chrome", "Chrome Ball"), ("show_glass", "Glass Ball")):
        t.append(hou.ToggleParmTemplate(name, label, default_value=True))

    shading = hou.FolderParmTemplate("shading", "Shading",
                                     folder_type=hou.folderType.Collapsible)
    shading.addParmTemplate(hou.FloatParmTemplate(
        "grey_value", "Grey Albedo", 1, default_value=(0.18,), min=0.0, max=1.0,
        help="Linear albedo of the grey ball (0.18 = 18% grey)."))
    shading.addParmTemplate(hou.FloatParmTemplate(
        "glass_ior", "Glass IOR", 1, default_value=(1.5,), min=1.0, max=2.5))
    shading.addParmTemplate(hou.ToggleParmTemplate(
        "shadows", "Cast Shadows", default_value=False,
        help="Off: the rig casts no shadows on the scene (Karma render visibility -shadow)."))
    t.append(shading)
    return t


def create(path: str | Path = DEFAULT_PATH) -> hou.HDADefinition:
    """Write the HDA to path, install it, and return its definition. The
    temporary node it is made from is removed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stage = hou.node("/stage")
    subnet = stage.createNode("subnet", "lookdev_rig_build")
    node_path = subnet.path()   # the HDA instance takes this path once created
    try:
        for child in subnet.children():
            if child.type().name() != "output":
                child.destroy()
        output = next(c for c in subnet.children() if c.type().name() == "output")
        python = subnet.createNode("pythonscript", "build_rig")
        python.parm("python").set(PYTHON_LOP_CODE)
        python.setInput(0, subnet.indirectInputs()[0])
        output.setInput(0, python)
        python.setDisplayFlag(True)
        subnet.layoutChildren()

        hda = subnet.createDigitalAsset(
            name=TYPE_NAME, hda_file_name=str(path), description=LABEL,
            min_num_inputs=1, max_num_inputs=1, ignore_external_references=True)
        definition = hda.type().definition()
        group = definition.parmTemplateGroup()
        for template in _parm_templates():
            group.append(template)
        definition.setParmTemplateGroup(group)
        definition.addSection("Help", HELP)
        tools = definition.sections().get("Tools.shelf")
        if tools is not None:
            tools.setContents(tools.contents().replace(
                "<toolSubmenu>Digital Assets</toolSubmenu>",
                "<toolSubmenu>Pipeline</toolSubmenu>"))
        definition.setIcon("OBJ_camera")
        definition.save(str(path), hda)
        return definition
    finally:
        node = hou.node(node_path)
        if node is not None:
            node.destroy()
