"""
usdproject.py

Keeps a job's SideFX Shot Builder project in step with the launcher.

Shot Builder needs two things:
  1. A config, ``<job>/publish/usd/project.json``, describing the unit types
     (episode / seq / shot / env) and the department sublayers of each.
     The launcher writes this (``USDProject.write_config``) whenever a job,
     episode, sequence, shot or asset is created.
  2. One "unit layer" per shot / sequence / episode / environment. Shot Builder
     does NOT store these in project.json: each is a versioned USD file that
     only Houdini's HPR resolver can write. They are created from the launcher's
     ``.settings.json`` inside Houdini by ``hio.shotbuilder_sync``, using SideFX's
     own ``shotbuilder.createUnitLayer``.

This module is pure Python (no hou, no pxr) so the launcher can import it.
Both sides use ``iter_units`` so unit names always match.

Unit names match the launcher's $SHOT variable:
    episode  ep01
    seq      sq010            (episodic: ep01_sq010)
    shot     sq010_sh0010     (episodic: ep01_sq010_sh0010)
    env      <environment asset name>

``task_env`` turns a launcher task (shot, sequence or asset) into the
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

# Asset types (launcher asset_type, lowercased) that become Shot Builder "env"
# units, which shots pick through their __env__ placeholder. Characters and
# props are referenced in layout instead, so they get no unit.
ENV_ASSET_TYPES = {"environment"}

DEFAULT_START_FRAME = 1001
DEFAULT_END_FRAME = 1100

ICONS = {
    "lighting": "OBJ_light",
    "fx": "SOP_pyrosolver",
    "cfx": "SOP_vellumsolver",
    "anim": "OBJ_bone",
    "layout": "OBJ_camera",
}

COMMENTS = {
    "lighting": "Lights, light linking, render settings and AOVs.",
    "fx": "FX caches and volumes, usually references into <job>/cache.",
    "cfx": "Cloth, hair and muscle sims layered over anim.",
    "anim": "Character and prop animation.",
    "layout": "Shot camera, set dressing tweaks and asset placement.",
}


# --------------------------------------------------------------------------- #
# Units derived from the launcher's .settings.json
# --------------------------------------------------------------------------- #

@dataclass
class Unit:
    """One Shot Builder unit the launcher expects to exist."""

    unit_type: str                     # "episode" | "seq" | "shot" | "env"
    name: str                          # e.g. "sq010_sh0010"
    frame_range: tuple[int, int] | None = None
    links: dict[str, str] = field(default_factory=dict)   # placeholder type -> unit name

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


def iter_units(settings: dict) -> list[Unit]:
    """All units implied by the launcher settings, parents before children."""
    units: list[Unit] = []

    def add_sequences(parent: dict, prefix: str, episode: str | None):
        for seq, seq_node in _children(parent, "sequence"):
            seq_unit = f"{prefix}{seq}"
            links = {"episode": episode} if episode else {}
            units.append(Unit("seq", seq_unit, links=links))
            for shot, shot_node in _children(seq_node, "shot"):
                units.append(Unit("shot", f"{seq_unit}_{shot}", _frange(shot_node),
                                  links={"seq": seq_unit}))

    if settings.get("episodic"):
        for ep, ep_node in _children(settings.get("episodes", {}), "episode"):
            units.append(Unit("episode", ep))
            add_sequences(ep_node, f"{ep}_", ep)
    else:
        add_sequences(settings.get("sequences", {}), "", None)

    for asset_type, type_node in settings.get("assets", {}).items():
        if not isinstance(type_node, dict) or asset_type.lower() not in ENV_ASSET_TYPES:
            continue
        for name, _ in _children(type_node, "asset"):
            units.append(Unit("env", name))

    return units


def task_env(settings: dict, key_path, task: str) -> dict[str, str]:
    """
    Environment variables for a task of the item at `key_path`.

    Args:
        settings: The job's .settings.json contents.
        key_path: Settings key path of the item that owns the task, e.g.
            ("sequences", "sq010", "sh0010"), ("episodes", "ep01", "sq010")
            or ("assets", "prop", "chair").
        task: Task (department) name, e.g. "lighting".

    Returns:
        dict: TASK_LEVEL ("shot" | "sequence" | "asset"), SHOT, SEQ, and
        FSTART / FEND / FPS when known. Names match ``iter_units``.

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
    else:
        # Assets keep the old $SHOT (e.g. "prop_chair")
        env.update({"TASK_LEVEL": role or "asset", "SHOT": "_".join(names)})
        frange = _frange(node)

    if frange:
        env["FSTART"], env["FEND"] = str(frange[0]), str(frange[1])
    fps = settings.get("fps")
    if fps:
        env["FPS"] = f"{float(fps):g}"
    logging.debug("Task env for %s/%s: %s", "/".join(names), task, env)
    return env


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


def _sublayer(dept: str, label: str | None = None, comment: str | None = None) -> tuple[str, dict]:
    return f"./{dept}.usda", {
        "name": label or dept.capitalize(),
        "comment": comment or COMMENTS.get(dept, ""),
        "icon": ICONS.get(dept, "SHOTBUILDER_sublayer"),
    }


def build_config(job_name: str, fps: float, episodic: bool, component_template: dict) -> dict:
    """The project.json content the launcher manages."""
    shot_layers = dict(_sublayer(d) for d in shot_departments(component_template))
    shot_layers["__seq__"] = {}
    shot_layers["__env__"] = {}

    seq_layers = dict([
        _sublayer("lighting", "Sequence Lighting", "Light rig and look shared by every shot in the sequence."),
        _sublayer("layout", "Sequence Layout", "Set dressing shared by the sequence's shots."),
    ])

    templates: dict = {
        "shot": {"name": "sh%04d", "icon": "OBJ_camera", "sublayers": shot_layers},
        "seq": {"name": "sq%03d", "icon": "SHELF_film", "sublayers": seq_layers},
        "env": {
            "name": "env_%03d",
            "icon": "OBJ_geo",
            "sublayers": dict([_sublayer(
                "layout", "Environment",
                "The set: references published environment assets.")]),
        },
    }
    if episodic:
        seq_layers["__episode__"] = {}
        templates["episode"] = {
            "name": "ep%02d",
            "icon": "SHELF_film",
            "sublayers": dict([
                _sublayer("lighting", "Episode Lighting", "Look shared by the whole episode."),
                _sublayer("layout", "Episode Layout", "Sets shared by the whole episode."),
            ]),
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


def merge_config(existing: dict, generated: dict) -> dict:
    """Update the launcher-managed parts and keep anything added by hand:
    extra project keys, extra unit types and extra sublayers on a managed type."""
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
                     component_template: dict) -> bool:
        """Create or update project.json. Returns True if the file changed."""
        generated = build_config(job_name, fps, episodic, component_template)
        existing = {}
        if self.config_path.exists():
            try:
                existing = json.loads(self.config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                logging.error("Shot Builder config unreadable, not touching it: %s (%s)",
                              self.config_path, e)
                return False
        config = merge_config(existing, generated)
        if config == existing:
            return False
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        (self.config_path.parent / "caches").mkdir(exist_ok=True)
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(config, indent=4) + "\n", encoding="utf-8")
        tmp.replace(self.config_path)
        logging.debug("Shot Builder config written: %s", self.config_path)
        return True
