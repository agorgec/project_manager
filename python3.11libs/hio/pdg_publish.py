"""
pdg_publish.py  (runs inside Houdini; the value helpers need no hou)

Split by Name: one Component Builder publishes many assets, one per value
of a geometry attribute, through a TOP network.

    Set Up PDG Split (shelf tool, toolbar/projlauncher.shelf), with a
    Component Output selected:

    1. Adds a Blast before each output (default, proxy, simproxy) of the
       Component Geometry feeding it. The Blast keeps only the piece named
       by the context option PL_PIECE; with no option set it keeps
       everything, so the scene looks as before.
    2. Adds the Split fields to the Component Output:
           Asset Name Attribute   "name": one asset per value
           Category Attribute     "category": per-piece category (optional)
           Default Category       for pieces without a category value
    3. Builds /tasks/<output>_split: a Python Processor makes one work item
       per piece (creating missing launcher assets, without dialogs), then a
       Python Script publishes each piece out of process, from the saved
       .hip: it sets PL_PIECE, points the Component Output at the piece's
       asset and saves it to disk, so every asset gets its own component
       version, thumbnail and department layer version
       (hio.asset_publish), in parallel.

The department is the Component Output's Department field, the same for
every piece. To preview a piece in the viewport, set the PL_PIECE context
option by hand (Edit > Context Options).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

OPTION = "PL_PIECE"
NAME_ATTRIB_PARM = "projlauncher_split_attrib"
CATEGORY_ATTRIB_PARM = "projlauncher_split_category_attrib"
CATEGORY_PARM = "projlauncher_split_category"
BLAST_PREFIX = "projlauncher_split_"
OUTPUTS = ("default", "proxy", "simproxy")
SAFE_RE = re.compile(r"[^A-Za-z0-9_]")


# --------------------------------------------------------------------------- #
# Values (no hou needed)
# --------------------------------------------------------------------------- #

def asset_name(piece: str) -> str:
    """Launcher asset name of a piece value: its last path component, with
    anything but letters, digits and underscores made "_".
    "/props/chair-01" -> "chair_01"."""
    leaf = piece.strip().rstrip("/").rsplit("/", 1)[-1]
    name = SAFE_RE.sub("_", leaf).strip("_")
    return name


def group_expression(attrib: str) -> str:
    """Blast group (a Python expression): the piece named by PL_PIECE,
    everything when unset. Python, because in SOPs an HScript @PL_PIECE is
    read as a local variable."""
    return ("import hou\n"
            f'if hou.hasContextOption("{OPTION}"):\n'
            f'    return "@{attrib}=" + hou.contextOption("{OPTION}")\n'
            'return "*"')


def plan(pieces: dict[str, str], default_category: str) -> list[dict]:
    """
    One entry per piece: {"piece", "category", "name"}.

    Args:
        pieces: piece value -> its category value ("" for none).
        default_category: category of pieces without one.

    Raises:
        ValueError: a piece value with spaces, a piece without a category,
            or two pieces that make the same asset.
    """
    from utils.projcontrol import validate_name
    out, seen, problems = [], {}, []
    for piece in sorted(pieces):
        if not piece or any(c.isspace() for c in piece):
            problems.append(f"{piece!r}: piece names can't be empty or have spaces")
            continue
        category = (pieces[piece] or default_category or "").strip().lower()
        name = asset_name(piece)
        try:
            validate_name(category, "category")
            validate_name(name, "asset name")
        except ValueError as e:
            problems.append(f"{piece}: {e}")
            continue
        key = (category, name)
        if key in seen:
            problems.append(f"{piece} and {seen[key]} both make {category}/{name}")
            continue
        seen[key] = piece
        out.append({"piece": piece, "category": category, "name": name})
    if problems:
        raise ValueError("Can't split into assets:\n  " + "\n  ".join(problems))
    return out


def missing_assets(entries: list[dict], existing: set[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(e["category"], e["name"]) for e in entries
            if (e["category"], e["name"]) not in existing]


# --------------------------------------------------------------------------- #
# Houdini: set up
# --------------------------------------------------------------------------- #

def component_geometry(output_node):
    """The Component Geometry LOP upstream of a Component Output."""
    seen, todo = set(), [output_node]
    while todo:
        node = todo.pop(0)
        if node is None or node.path() in seen:
            continue
        seen.add(node.path())
        if node.type().name().split("::")[0] == "componentgeometry":
            return node
        todo += [i for i in node.inputs() if i is not None]
    return None


def _geo_net(cg):
    return cg.node("sopnet/geo")


def source_node(output_node):
    """The SOP holding every piece: the input of the default output's Blast
    (or of the default output, before set up)."""
    cg = component_geometry(output_node)
    geo = _geo_net(cg) if cg else None
    if geo is None:
        return None
    blast = geo.node(BLAST_PREFIX + "default")
    out = blast if blast is not None else geo.node("default")
    if out is None or not out.inputs() or out.inputs()[0] is None:
        return None
    return out.inputs()[0]


def add_parms(node) -> None:
    import hou
    if node.parm(NAME_ATTRIB_PARM) is not None:
        return
    folder = hou.FolderParmTemplate(
        "projlauncher_split_folder", "Split into Assets (PDG)",
        folder_type=hou.folderType.Simple)
    folder.addParmTemplate(hou.StringParmTemplate(
        NAME_ATTRIB_PARM, "Asset Name Attribute", 1, default_value=("name",),
        help="One asset per value of this primitive (or point) attribute of the "
             "Component Geometry. The asset is named after the value's last path "
             "component."))
    folder.addParmTemplate(hou.StringParmTemplate(
        CATEGORY_ATTRIB_PARM, "Category Attribute", 1, default_value=("category",),
        help="Optional string attribute with each piece's asset category."))
    folder.addParmTemplate(hou.StringParmTemplate(
        CATEGORY_PARM, "Default Category", 1, default_value=("prop",),
        help="Category of pieces with no Category Attribute value."))
    group = node.parmTemplateGroup()
    group.append(folder)
    node.setParmTemplateGroup(group)


def add_blasts(output_node, attrib: str, attrib_class: str = "prims") -> list:
    """Put a split Blast before each Component Geometry output (once)."""
    import hou
    cg = component_geometry(output_node)
    if cg is None:
        raise RuntimeError(f"No Component Geometry feeds {output_node.path()}.")
    geo = _geo_net(cg)
    made = []
    for out_name in OUTPUTS:
        out = geo.node(out_name)
        if out is None:
            continue
        blast = geo.node(BLAST_PREFIX + out_name)
        if blast is None:
            blast = geo.createNode("blast", BLAST_PREFIX + out_name)
            upstream = out.inputs()[0] if out.inputs() else None
            if upstream is not None:
                blast.setInput(0, upstream)
            out.setInput(0, blast)
            blast.moveToGoodPosition()
            blast.setComment(f"Keeps the piece in the {OPTION} context option "
                             "(hio.pdg_publish)")
            blast.setGenericFlag(_comment_flag(), True)
            made.append(blast)
        blast.parm("group").setExpression(group_expression(attrib),
                                          hou.exprLanguage.Python)
        blast.parm("grouptype").set(attrib_class)
        blast.parm("negate").set(True)
    return made


def attrib_class(geometry, attrib: str) -> str:
    """"prims" or "points": where the piece attribute lives."""
    if geometry.findPrimAttrib(attrib) is not None:
        return "prims"
    if geometry.findPointAttrib(attrib) is not None:
        return "points"
    raise ValueError(f"The Component Geometry has no '{attrib}' primitive or point "
                     "attribute.")


def pieces(output_node) -> dict[str, str]:
    """piece value -> category value, from the Component Geometry's full geometry."""
    import hou
    sop = source_node(output_node)
    if sop is None:
        raise RuntimeError("The Component Geometry's default output has no input.")
    geometry = _cooked_geometry(sop)
    attrib = output_node.evalParm(NAME_ATTRIB_PARM).strip() or "name"
    cat_attrib = output_node.evalParm(CATEGORY_ATTRIB_PARM).strip()
    on_prims = attrib_class(geometry, attrib) == "prims"
    find = geometry.findPrimAttrib if on_prims else geometry.findPointAttrib
    elements = geometry.prims() if on_prims else geometry.points()
    name_attrib = find(attrib)
    cat = find(cat_attrib) if cat_attrib else None
    if cat is not None and cat.dataType() != hou.attribData.String:
        cat = None
    out: dict[str, str] = {}
    for element in elements:
        value = element.attribValue(name_attrib)
        value = value if isinstance(value, str) else str(value)
        if value not in out or not out[value]:
            out[value] = element.attribValue(cat) if cat is not None else ""
    return out


def _cooked_geometry(sop):
    """The SOP's geometry, cooked even when Houdini is on Manual update
    (where it would be empty)."""
    import hou
    mode = hou.updateModeSetting()
    if mode != hou.updateMode.Manual:
        return sop.geometry()
    hou.setUpdateMode(hou.updateMode.AutoUpdate)
    try:
        sop.cook(force=True)
        return sop.geometry().freeze()
    finally:
        hou.setUpdateMode(mode)


def topnet_name(output_node) -> str:
    return f"{output_node.name()}_split"


GENERATE_SCRIPT = """from hio import pdg_publish
pdg_publish.generate(item_holder, "{path}")
"""

PUBLISH_SCRIPT = """from hio import pdg_publish
pdg_publish.cook(work_item)
"""


def build_network(output_node):
    """/tasks/<output>_split: generate one item per piece, publish each."""
    import hou
    parent = hou.node("/tasks") or hou.node("/obj")
    name = topnet_name(output_node)
    topnet = parent.node(name)
    if topnet is None:
        topnet = parent.createNode("topnet", name)
        topnet.moveToGoodPosition()
    gen = topnet.node("pieces") or topnet.createNode("pythonprocessor", "pieces")
    gen.parm("generate").set(GENERATE_SCRIPT.format(path=output_node.path()))
    gen.setComment(f"One work item per piece of {output_node.path()}")
    gen.setGenericFlag(_comment_flag(), True)
    pub = topnet.node("publish") or topnet.createNode("pythonscript", "publish")
    pub.setInput(0, gen)
    pub.parm("script").set(PUBLISH_SCRIPT)
    _set(pub, "pdg_cooktype", 2)      # Cook (Out-of-Process)
    _set(pub, "inprocess", 0)
    _set(pub, "pythonbin", 0)         # Hython
    _set(pub, "usescenefile", True)
    _set(pub, "scenefile", "$HIPFILE")
    _set(pub, "pdg_workitemlabel", 1)  # Inherit from Upstream Item
    pub.setComment("Saves each piece to disk as its asset (out of process, "
                   "from the saved .hip)")
    pub.setGenericFlag(_comment_flag(), True)
    topnet.layoutChildren()
    pub.setDisplayFlag(True)
    return topnet


def _set(node, parm_name: str, value) -> None:
    parm = node.parm(parm_name)
    if parm is not None:
        parm.set(value)


def setup(output_node):
    """Blasts, Split fields, Publish Target fields and the TOP network."""
    from hio import asset_target
    add_parms(output_node)
    if not asset_target.has_target_parms(output_node):
        asset_target.add_parms(output_node, None)
    attrib = output_node.evalParm(NAME_ATTRIB_PARM).strip() or "name"
    sop = source_node(output_node)
    if sop is None:
        raise RuntimeError("The Component Geometry's default output has no input.")
    add_blasts(output_node, attrib, attrib_class(_cooked_geometry(sop), attrib))
    return build_network(output_node)


def setup_ui() -> None:
    """The shelf tool."""
    import hou
    picked = [n for n in hou.selectedNodes()
              if n.type().name().split("::")[0] == "componentoutput"]
    if len(picked) != 1:
        hou.ui.displayMessage("Select one Component Output to split into assets.",
                              title="Set Up PDG Split")
        return
    node = picked[0]
    try:
        with hou.undos.group("Set up PDG split"):
            topnet = setup(node)
        found = plan(pieces(node), node.evalParm(CATEGORY_PARM))
    except Exception as e:
        hou.ui.displayMessage(str(e), severity=hou.severityType.Error,
                              title="Set Up PDG Split")
        return
    listing = "\n".join(f"  {e['category']}/{e['name']}" for e in found[:30])
    more = f"\n  ... and {len(found) - 30} more" if len(found) > 30 else ""
    hou.ui.displayMessage(
        f"{len(found)} assets from {node.path()}:\n{listing}{more}\n\n"
        f"Save the scene, then cook {topnet.path()}/publish.\n"
        "Missing assets are created when the work items are generated.",
        title="Set Up PDG Split")


# --------------------------------------------------------------------------- #
# Houdini: PDG
# --------------------------------------------------------------------------- #

def generate(item_holder, output_path: str) -> list[dict]:
    """Python Processor onGenerate: create missing assets, then add one work
    item per piece with string attributes piece, category, asset,
    department and component_output."""
    import hou
    from hio import asset_publish, asset_target
    node = hou.node(output_path)
    if node is None:
        raise RuntimeError(f"{output_path} does not exist.")
    job = asset_target.job_path()
    if not job:
        raise RuntimeError("Open this scene from the project launcher ($PROJECT_PATH "
                           "is not set).")
    if node.userData(asset_publish.USER_DATA_KEY) != "1":
        raise RuntimeError(f"{output_path} was not made in a launcher task, so it "
                           "does not publish.")
    if hou.hipFile.hasUnsavedChanges():
        raise RuntimeError("Save the scene first: each asset publishes from the "
                           "saved .hip.")
    department = node.evalParm(asset_target.DEPARTMENT_PARM)
    entries = plan(pieces(node), node.evalParm(CATEGORY_PARM))
    existing = {tuple(value.split("/")) for value, _ in asset_target.asset_choices(job)}
    created = ensure_assets(job, missing_assets(entries, existing))
    if created:
        logging.info("PDG split created assets: %s",
                     ", ".join(f"{c}/{n}" for c, n in created))
    for index, entry in enumerate(entries):
        item = item_holder.addWorkItem(index=index)
        item.setStringAttrib("piece", entry["piece"])
        item.setStringAttrib("category", entry["category"])
        item.setStringAttrib("asset", entry["name"])
        item.setStringAttrib("department", department)
        item.setStringAttrib("component_output", output_path)
        try:
            item.setLabel(f"{entry['category']}/{entry['name']}")
        except Exception:
            pass
    return entries


def ensure_assets(job, wanted: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Create launcher assets (no dialog) and their Shot Builder units."""
    from hio import asset_target
    made = []
    for category, name in wanted:
        try:
            asset_target.create_asset(job, category, name)
            made.append((category, name))
        except FileExistsError:
            pass
    if made:
        from hio import shotbuilder_sync
        shotbuilder_sync.sync(job, set_context=False)
    return made


def _attr(work_item, key: str) -> str:
    for getter in ("stringAttribValue", "attribValue"):
        fn = getattr(work_item, getter, None)
        if fn is not None:
            try:
                value = fn(key)
            except Exception:
                continue
            if value is not None:
                return str(value)
    raise KeyError(f"Work item has no '{key}' attribute.")


def cook(work_item) -> str:
    """Python Script (out of process): publish one piece as its asset."""
    path = publish_piece(_attr(work_item, "component_output"),
                         _attr(work_item, "category"), _attr(work_item, "asset"),
                         _attr(work_item, "piece"), _attr(work_item, "department"))
    try:
        import shotbuilder
        work_item.addOutputFile(shotbuilder.HprUri(path).resolvedPath(), "file/usd")
    except Exception:
        logging.debug("No output file recorded for %s", path, exc_info=True)
    return path


def publish_piece(output_path: str, category: str, name: str, piece: str,
                  department: str | None = None) -> str:
    """Save one piece to disk as category/name. Returns the department
    layer's hpr path; raises if nothing was published."""
    import hou
    from hio import asset_publish, asset_target
    node = hou.node(output_path)
    if node is None:
        raise RuntimeError(f"{output_path} does not exist in {hou.hipFile.path()}.")
    old = {p: node.parm(p).unexpandedString()
           for p in (asset_target.TARGET_PARM, asset_target.DEPARTMENT_PARM)}
    hou.setContextOption(OPTION, piece)
    try:
        node.parm(asset_target.TARGET_PARM).set(asset_target.token(category, name))
        if department:
            node.parm(asset_target.DEPARTMENT_PARM).set(department)
        asset_target.apply_target(node)
        node.parm("execute").pressButton()
        path = node.userData(asset_publish.LAST_PUBLISH_KEY)
    finally:
        hou.removeContextOption(OPTION)
        for parm_name, value in old.items():
            node.parm(parm_name).set(value)
        try:
            asset_target.apply_target(node)
        except Exception:
            logging.debug("Could not restore %s", output_path, exc_info=True)
    if not path:
        raise RuntimeError(f"{category}/{name}: nothing was published (see the log).")
    logging.info("PDG split published %s (%s) -> %s", piece, f"{category}/{name}", path)
    return path


def _comment_flag():
    import hou
    return hou.nodeFlag.DisplayComment
