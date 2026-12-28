"""
usdproject.py

Keeps a job's SideFX Shot Builder project in step with the launcher.

Shot Builder needs two things:
  1. A config, ``<job>/publish/usd/project.json``, describing the unit types
     (seq / shot / set) and the department sublayers of each. Episodes are
     only a folder level and get no unit.
     The launcher writes this (``USDProject.write_config``) whenever a job,
     episode, sequence, shot, set or asset is created.
  2. One "unit layer" per shot / sequence / set. Shot Builder
     does NOT store these in project.json: each is a versioned USD file that
     only Houdini's HPR resolver can write. They are created from the launcher's
     ``.settings.json`` inside Houdini by ``hio.shotbuilder_sync``, using SideFX's
     own ``shotbuilder.createUnitLayer``.

This module is pure Python (no hou, no pxr) so the launcher can import it.
Both sides use ``iter_units`` so unit names always match.

Unit names match the launcher's $SHOT variable:
    seq      sq010            (episodic: ep01_sq010)
    shot     sq010_sh0010     (episodic: ep01_sq010_sh0010)
    set      <set name>       (the launcher's Sets section)
    asset    <prefix>_<name>  (char_hero, env_forest_kit, prop_chair, veh_truck)

A set is a location shots happen in (e.g. "forest_clearing"), assembled in
its layout layer from published assets. Sequences and shots link a set
through their __set__ slot. Sets replace the old "env" unit type, which was
made from environment assets; ``merge_config`` drops that type from
project.json and ``hio.shotbuilder_sync`` deprecates the old env units.

An asset unit layer defines the asset's root prim /<name> (kind component)
and sublayers its department layers (lookdev, cfx, fx, rig, model). Each
department layer references what Component Builder exported from that task
(see ``hio.asset_publish``). Sets and shots reference
hpr:asset/<unit>/asset.usda, so they always get the latest publish.

``task_env`` turns a launcher task (shot, sequence, set or asset) into the
$SHOT / $SEQ / $TASK_LEVEL / $FSTART / $FEND / $FPS variables Houdini gets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import json
import logging


# --------------------------------------------------------------------------- #
# Conventions. Change these, not the code below.
# --------------------------------------------------------------------------- #

CONFIG_RELPATH = Path("publish") / "usd" / "project.json"
ENV_VAR = "HOUDINI_SHOTBUILDER_PROJECT_PATH"
UNIT_CONTEXT_OPTION = "shot"

# Shot department layers, strongest first. Departments from
# component_template.json that are missing here are added just above layout;
# NON_USD_DEPARTMENTS are left out.
DEPARTMENT_ORDER = ["lighting", "fx", "cfx", "anim", "layout"]
NON_USD_DEPARTMENTS = {"comp"}

# Unit type of the launcher's sets, and the placeholder sequences and shots
# link them through (__set__).
SET_UNIT_TYPE = "set"

# Unit type / placeholder used before sets existed (env units made from
# environment assets). Only removed from project.json when it is exactly
# what the launcher generated.
LEGACY_ENV_TYPE = "env"
LEGACY_ENV_SUBLAYERS = {"./layout.usda"}

# Asset units: unit type, name prefix per launcher asset type (others use the
# type itself) and department layers, strongest first. Asset tasks from
# asset_template.json missing here are added just above model.
ASSET_UNIT_TYPE = "asset"
ASSET_PREFIXES = {"character": "char", "environment": "env", "prop": "prop", "vehicle": "veh"}
ASSET_DEPARTMENT_ORDER = ["lookdev", "cfx", "fx", "rig", "model"]
NON_USD_ASSET_TASKS: set[str] = set()

DEFAULT_START_FRAME = 1001
DEFAULT_END_FRAME = 1100

ICONS = {
    "lighting": "OBJ_light",
    "fx": "SOP_pyrosolver",
    "cfx": "SOP_vellumsolver",
    "anim": "OBJ_bone",
    "layout": "OBJ_camera",
    "lookdev": "SHOP_principledshader",
    "rig": "OBJ_bone",
    "model": "SOP_box",
}

COMMENTS = {
    "lighting": "Lights, light linking, render settings and AOVs.",
    "fx": "FX caches and volumes, usually references into <job>/cache.",
    "cfx": "Cloth, hair and muscle sims layered over anim.",
    "anim": "Character and prop animation.",
    "layout": "Shot camera, set dressing tweaks and asset placement.",
    "lookdev": "Materials and look: the lookdev task's Component Builder publish.",
    "rig": "Rig / deformation setup published from the rig task.",
    "model": "Geometry (and its variants): the model task's Component Builder publish.",
}


# --------------------------------------------------------------------------- #
# Units derived from the launcher's .settings.json
# --------------------------------------------------------------------------- #

@dataclass
class Unit:
    """One Shot Builder unit the launcher expects to exist."""

    unit_type: str                     # "seq" | "shot" | "set" | "asset"
    name: str                          # e.g. "sq010_sh0010"
    frame_range: tuple[int, int] | None = None
    links: dict[str, str] = field(default_factory=dict)   # placeholder type -> unit name
    root_prim: str | None = None       # asset units: their root prim name

    @property
    def key(self) -> str:
        return f"{self.unit_type}/{self.name}"


def _children(node: dict, role: str):
    """Yield (name, child) for child dicts of a settings node with a given user_role."""
    for name, child in node.items():
        if isinstance(child, dict) and child.get("user_role") == role:
            yield name, child


def _frange(node: dict) -> tuple[int, int] | None:
    fr = node.get("frange")
    if isinstance(fr, (list, tuple)) and len(fr) == 2:
        return int(fr[0]), int(fr[1])
    return None


def asset_unit_name(asset_type: str, name: str) -> str:
    """Shot Builder unit name of a launcher asset, e.g. ("prop", "chair") -> "prop_chair"."""
    prefix = ASSET_PREFIXES.get(asset_type.lower(), asset_type.lower())
    return f"{prefix}_{name}"


def assets(settings: dict) -> list[tuple[str, str]]:
    """(asset_type, name) of every launcher asset, sorted."""
    found = []
    for asset_type, type_node in settings.get("assets", {}).items():
        if isinstance(type_node, dict):
            found += [(asset_type, name) for name, _ in _children(type_node, "asset")]
    return sorted(found)


def sets(settings: dict) -> list[str]:
    """Names of the job's sets (the launcher's Sets section), sorted."""
    return sorted(name for name, _ in _children(settings.get("sets", {}), "set"))


def linked_set(node: dict) -> str | None:
    """
    The set a sequence or shot links. Jobs from before sets existed stored
    an environment asset under "env"; the launcher migrates that to "set"
    when the job is opened, so "env" is only read as a fallback.
    """
    for key in ("set", "env"):
        if isinstance(node.get(key), str) and node[key]:     # not a shot of that name
            return node[key]
    return None


def unit_for_key_path(key_path, role: str | None = None) -> tuple[str, str] | None:
    """
    Shot Builder unit (type, name) of a launcher item, named like
    ``iter_units``: ("sequences", "sq010", "sh0010") -> ("shot",
    "sq010_sh0010"), ("episodes", "ep01", "sq010") -> ("seq", "ep01_sq010"),
    ("assets", "prop", "chair") -> ("asset", "prop_chair"), ("sets",
    "forest") -> ("set", "forest"). `role` is the item's user_role (shot or
    sequence); None for anything that has no unit.
    """
    key_path = [str(k) for k in key_path]
    if not key_path:
        return None
    group = key_path[0]
    if group == "assets" and len(key_path) == 3:
        return ASSET_UNIT_TYPE, asset_unit_name(key_path[1], key_path[2])
    if group == "sets" and len(key_path) == 2:
        return SET_UNIT_TYPE, key_path[1]
    if group in ("sequences", "episodes") and role in ("shot", "sequence"):
        return ("shot" if role == "shot" else "seq"), "_".join(key_path[1:])
    return None


def unit_key_paths(settings: dict) -> dict[str, list[str]]:
    """
    Launcher settings key path of every unit, by unit key: {"shot/sq010_sh0010":
    ["sequences", "sq010", "sh0010"], "asset/prop_chair": ["assets", "prop",
    "chair"], ...}. The reverse of ``unit_for_key_path``.
    """
    found: dict[str, list[str]] = {}

    def add(key_path, role=None):
        unit = unit_for_key_path(key_path, role)
        if unit:
            found[f"{unit[0]}/{unit[1]}"] = list(key_path)

    for asset_type, name in assets(settings):
        add(["assets", asset_type, name])
    for name in sets(settings):
        add(["sets", name])

    def walk_sequences(parent: dict, prefix: list[str]):
        for seq, seq_node in _children(parent, "sequence"):
            add(prefix + [seq], "sequence")
            for shot, _shot_node in _children(seq_node, "shot"):
                add(prefix + [seq, shot], "shot")

    if settings.get("episodic"):
        for ep, ep_node in _children(settings.get("episodes", {}), "episode"):
            walk_sequences(ep_node, ["episodes", ep])
    else:
        walk_sequences(settings.get("sequences", {}), ["sequences"])
    return found


def iter_units(settings: dict) -> list[Unit]:
    """
    All units implied by the launcher settings, parents before children.

    Set units come first, so they exist before the sequences and shots that
    link them. A sequence's set goes in the seq unit's __set__ slot, so its
    shots inherit it through __seq__; a shot's own set goes in the shot's
    __set__ slot, which is stronger than __seq__. A shot set equal to its
    sequence's is not linked again (it would lift the set above the
    sequence's layout for that shot).
    """
    units: list[Unit] = []
    # Asset units first: sets and shots reference them
    for asset_type, name in assets(settings):
        node = settings["assets"][asset_type][name]
        units.append(Unit(ASSET_UNIT_TYPE, asset_unit_name(asset_type, name),
                          _frange(node), root_prim=name))
    known_sets = set(sets(settings))
    for name in sorted(known_sets):
        units.append(Unit(SET_UNIT_TYPE, name))

    def set_link(node: dict) -> dict[str, str]:
        name = linked_set(node)
        if name and name not in known_sets:
            logging.warning("Set %r does not exist in the launcher; not linked", name)
        return {SET_UNIT_TYPE: name} if name in known_sets else {}

    def add_sequences(parent: dict, prefix: str):
        for seq, seq_node in _children(parent, "sequence"):
            seq_unit = f"{prefix}{seq}"
            seq_links = set_link(seq_node)
            units.append(Unit("seq", seq_unit, links=seq_links))
            for shot, shot_node in _children(seq_node, "shot"):
                own = set_link(shot_node)
                if own and own == seq_links:
                    own = {}                     # same as the sequence: inherit
                units.append(Unit("shot", f"{seq_unit}_{shot}", _frange(shot_node),
                                  links={"seq": seq_unit, **own}))

    # An episode is only a folder level: it gets no unit or department
    # layers of its own, it just prefixes its sequences' and shots' names.
    if settings.get("episodic"):
        for ep, ep_node in _children(settings.get("episodes", {}), "episode"):
            add_sequences(ep_node, f"{ep}_")
    else:
        add_sequences(settings.get("sequences", {}), "")

    return units


def shot_sequence(units: list[Unit], shot: str) -> str | None:
    """
    Sequence unit name of a shot unit name, e.g. "sq01_B_sh01" -> "sq01_B".
    Shots the launcher does not know go to the longest sequence name they
    start with, so "sq01_B_..." is never taken for a shot of "sq01".
    """
    for unit in units:
        if unit.unit_type == "shot" and unit.name == shot:
            return unit.links.get("seq")
    return max((u.name for u in units if u.unit_type == "seq" and shot.startswith(f"{u.name}_")),
               key=len, default=None)


def sequence_shot_pattern(units: list[Unit], seq: str) -> str:
    """
    Shot Builder pattern of a sequence's shots: "shot/sq01_*". When other
    sequences' names start with this one's ("sq01_B"), their shots are taken
    out again: "shot/sq01_* ^shot/sq01_B_*".
    """
    others = sorted(u.name for u in units
                    if u.unit_type == "seq" and u.name.startswith(f"{seq}_"))
    # Own shots the exclusions would drop too (shot "B_wide" of sq01)
    own = sorted(u.name for u in units if u.unit_type == "shot" and u.links.get("seq") == seq
                 and any(u.name.startswith(f"{o}_") for o in others))
    return " ".join([f"shot/{seq}_*", *(f"^shot/{o}_*" for o in others),
                     *(f"shot/{name}" for name in own)])


def task_env(settings: dict, key_path, task: str) -> dict[str, str]:
    """
    Environment variables for a task of the item at `key_path`.

    Args:
        settings: The job's .settings.json contents.
        key_path: Settings key path of the item that owns the task, e.g.
            ("sequences", "sq010", "sh0010"), ("episodes", "ep01", "sq010"),
            ("sets", "forest") or ("assets", "prop", "chair").
        task: Task (department) name, e.g. "lighting".

    Returns:
        dict: TASK_LEVEL ("shot" | "sequence" | "set" | "asset"), SHOT, SEQ,
        and FSTART / FEND / FPS when known. Names match ``iter_units``.
        Assets also get ASSET_TYPE, ASSET_NAME and ASSET_UNIT (Shot Builder
        opens on asset/<unit>). Sets get SET_UNIT (Shot Builder opens on
        set/<name>) and SHOT "set_<name>", which names their HIO saves.

        For a sequence task SHOT is the sequence's first shot (sorted), so
        Shot Builder opens on a real shot unit; it is left out when the
        sequence has no shots. FSTART/FEND span all of its shots.
    """
    node = settings
    for key in key_path:
        node = node.get(key, {}) if isinstance(node, dict) else {}
    if not isinstance(node, dict):
        node = {}
    role = node.get("user_role")
    names = [str(k) for k in key_path[1:]]
    env: dict[str, str] = {}

    if role == "sequence":
        seq = "_".join(names)
        env.update({"TASK_LEVEL": "sequence", "SEQ": seq})
        shots = sorted(_children(node, "shot"))
        if shots:
            env["SHOT"] = f"{seq}_{shots[0][0]}"
        ranges = [r for _, shot in shots if (r := _frange(shot))]
        frange = (min(r[0] for r in ranges), max(r[1] for r in ranges)) if ranges else None
    elif role == "shot":
        env.update({"TASK_LEVEL": "shot", "SHOT": "_".join(names),
                    "SEQ": "_".join(names[:-1])})
        frange = _frange(node)
    elif role == "set":
        env.update({"TASK_LEVEL": "set", "SHOT": f"set_{names[-1]}",
                    "SET_UNIT": names[-1]})
        frange = _frange(node)
    else:
        # Assets keep the old $SHOT (e.g. "prop_chair")
        env.update({"TASK_LEVEL": role or "asset", "SHOT": "_".join(names)})
        if len(names) == 2:
            env["ASSET_TYPE"] = names[0]
            env["ASSET_NAME"] = names[1]
            env["ASSET_UNIT"] = asset_unit_name(names[0], names[1])
        frange = _frange(node)

    if frange:
        env["FSTART"], env["FEND"] = str(frange[0]), str(frange[1])
    fps = settings.get("fps")
    if fps:
        env["FPS"] = f"{float(fps):g}"
    logging.debug("Task env for %s/%s: %s", "/".join(names), task, env)
    return env


CACHE_FOLDER = "cache"


def cache_dir(job_path, settings: dict, key_path, task: str) -> Path | None:
    """
    Shared cache folder of a task, named like the render folder:
    <job>/cache/<unit type>/<unit>/<task>, e.g.
    <job>/cache/shot/sq010_sh0010/fx. Not created here: the tool that writes
    the first cache does that. None for items that have no Shot Builder unit
    (episodes).
    """
    node = settings
    for key in key_path:
        node = node.get(key, {}) if isinstance(node, dict) else {}
    role = node.get("user_role") if isinstance(node, dict) else None
    unit = unit_for_key_path(key_path, role)
    if unit is None or not task:
        return None
    return Path(job_path) / CACHE_FOLDER / unit[0] / unit[1] / task


# --------------------------------------------------------------------------- #
# project.json
# --------------------------------------------------------------------------- #

def shot_departments(component_template: dict) -> list[str]:
    """Departments from component_template.json in sublayer order, strongest first."""
    depts = [d for d in component_template if d not in NON_USD_DEPARTMENTS]
    ordered = [d for d in DEPARTMENT_ORDER if d in depts]
    extras = sorted(d for d in depts if d not in DEPARTMENT_ORDER)
    if "layout" in ordered:
        i = ordered.index("layout")
        return ordered[:i] + extras + ordered[i:]
    return ordered + extras


def asset_departments(asset_template: dict) -> list[str]:
    """Asset tasks from asset_template.json in sublayer order, strongest first."""
    depts = [d for d in asset_template if d not in NON_USD_ASSET_TASKS]
    ordered = [d for d in ASSET_DEPARTMENT_ORDER if d in depts]
    extras = sorted(d for d in depts if d not in ASSET_DEPARTMENT_ORDER)
    if "model" in ordered:
        i = ordered.index("model")
        return ordered[:i] + extras + ordered[i:]
    return ordered + extras


def _sublayer(dept: str, label: str | None = None, comment: str | None = None) -> tuple[str, dict]:
    return f"./{dept}.usda", {
        "name": label or dept.capitalize(),
        "comment": comment or COMMENTS.get(dept, ""),
        "icon": ICONS.get(dept, "SHOTBUILDER_sublayer"),
    }


def build_config(job_name: str, fps: float, episodic: bool, component_template: dict,
                 asset_template: dict | None = None) -> dict:
    """The project.json content the launcher manages. Without an
    `asset_template` the asset unit type gets the default asset tasks."""
    shot_layers = dict(_sublayer(d) for d in shot_departments(component_template))
    # A set of the shot's own comes before __seq__, so it is stronger than the
    # sequence and the sequence's set (but weaker than the shot's departments)
    shot_layers[f"__{SET_UNIT_TYPE}__"] = {}
    shot_layers["__seq__"] = {}

    seq_layers = dict([
        _sublayer("lighting", "Sequence Lighting", "Light rig and look shared by every shot in the sequence."),
        _sublayer("layout", "Sequence Layout", "Set dressing shared by the sequence's shots."),
    ])
    seq_layers[f"__{SET_UNIT_TYPE}__"] = {}      # the sequence's set, inherited by its shots

    asset_layers = dict(_sublayer(d) for d in asset_departments(
        asset_template if asset_template else dict.fromkeys(ASSET_DEPARTMENT_ORDER)))

    templates: dict = {
        "shot": {"name": "sh%04d", "icon": "OBJ_camera", "sublayers": shot_layers},
        "seq": {"name": "sq%03d", "icon": "SHELF_film", "sublayers": seq_layers},
        SET_UNIT_TYPE: {
            "name": "set_%03d",
            "icon": "OBJ_geo",
            "sublayers": dict([
                _sublayer("lighting", "Set Lighting",
                          "Look of the location (sun, sky, practicals) shared by its shots."),
                _sublayer("layout", "Set",
                          "The location: published assets referenced, placed and scattered."),
            ]),
        },
        ASSET_UNIT_TYPE: {
            "name": "asset_%03d",
            "icon": "OBJ_geo",
            "sublayers": asset_layers,
        },
    }
    return {
        "project": {
            "name": job_name,
            "unit_context_option": UNIT_CONTEXT_OPTION,
            "default_fps": f"{float(fps)}",
            "default_start_frame": f"{DEFAULT_START_FRAME}",
            "default_end_frame": f"{DEFAULT_END_FRAME}",
            "sublayer_format": "usda",
            "version_padding": 3,
            "unit_templates": templates,
            "non_versioned_folders": ["/caches/"],
        }
    }


def _drop_legacy_env(templates: dict, keep_type: bool = False) -> None:
    """
    Remove what the launcher generated before sets existed: the "env" unit
    type (only if it is exactly the launcher's) and the __env__ slots of the
    unit types the launcher manages. Anything else added by hand is kept.

    With `keep_type` the env type stays: env units exist on disk, and
    Shot Builder only lists (and can deprecate) units of a known type.
    """
    legacy = templates.get(LEGACY_ENV_TYPE)
    if (not keep_type and isinstance(legacy, dict)
            and set(legacy.get("sublayers", {})) <= LEGACY_ENV_SUBLAYERS):
        del templates[LEGACY_ENV_TYPE]
        logging.debug("Shot Builder config: removed the old env unit type")
    for unit_type in ("shot", "seq"):
        layers = templates.get(unit_type, {}).get("sublayers", {})
        if f"__{LEGACY_ENV_TYPE}__" in layers:
            del layers[f"__{LEGACY_ENV_TYPE}__"]
            logging.debug("Shot Builder config: removed __env__ from %s", unit_type)


def merge_config(existing: dict, generated: dict, keep_legacy_env: bool = False) -> dict:
    """Update the launcher-managed parts and keep anything added by hand:
    extra project keys, extra unit types and extra sublayers on a managed type.
    The launcher's old env unit type and __env__ slots are removed (sets
    replace them). The env type is kept while `keep_legacy_env` (old env
    units exist), so Shot Builder still lists them as deprecated."""
    if not isinstance(existing.get("project"), dict):
        return generated
    merged = json.loads(json.dumps(existing))
    project = merged["project"]
    gen = generated["project"]
    for key, value in gen.items():
        if key == "unit_templates":
            continue
        if key == "non_versioned_folders" and key in project:
            continue                       # leave hand edits alone
        project[key] = value
    templates = project.setdefault("unit_templates", {})
    _drop_legacy_env(templates, keep_legacy_env)
    for unit_type, tmpl in gen["unit_templates"].items():
        old = templates.get(unit_type, {})
        new = dict(old, **{k: v for k, v in tmpl.items() if k != "sublayers"})
        layers = dict(tmpl["sublayers"])
        for path, info in old.get("sublayers", {}).items():
            layers.setdefault(path, info)  # hand-added sublayers are weakest
        new["sublayers"] = layers
        templates[unit_type] = new
    return merged


class USDProject:
    """Launcher-side handle on a job's Shot Builder project."""

    def __init__(self, job_path: Path):
        self.job_path = Path(job_path)
        self.config_path = self.job_path / CONFIG_RELPATH

    def write_config(self, job_name: str, fps: float, episodic: bool,
                     component_template: dict, asset_template: dict | None = None) -> bool:
        """Create or update project.json. Returns True if the file changed."""
        generated = build_config(job_name, fps, episodic, component_template, asset_template)
        existing = {}
        if self.config_path.exists():
            try:
                existing = json.loads(self.config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                logging.error("Shot Builder config unreadable, not touching it: %s (%s)",
                              self.config_path, e)
                return False
        # Old env units on disk keep their unit type (shown as deprecated)
        legacy_units = any((self.config_path.parent / LEGACY_ENV_TYPE).glob(
            f"*/{LEGACY_ENV_TYPE}.usda"))
        config = merge_config(existing, generated, keep_legacy_env=legacy_units)
        # Compare as text: dict equality ignores key order, and the order of a
        # template's sublayers is its layer strength
        if json.dumps(config) == json.dumps(existing):
            return False
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        (self.config_path.parent / "caches").mkdir(exist_ok=True)
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(config, indent=4) + "\n", encoding="utf-8")
        tmp.replace(self.config_path)
        logging.debug("Shot Builder config written: %s", self.config_path)
        return True
