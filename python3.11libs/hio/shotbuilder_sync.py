"""
shotbuilder_sync.py  (runs inside Houdini)

Creates SideFX Shot Builder units for every sequence, shot and
environment asset in the launcher's .settings.json, writing the same
unit layer as SideFX's ``shotbuilder.createUnitLayer`` so the files are exactly what the Shot Builder
Project panel would make.

- New launcher items       -> new units (shots get their frame range and are
                              linked to their sequence through __seq__).
                              Episodes are only a folder level and get no unit;
                              episode units made by older versions are marked
                              deprecated.
- Items omitted in launcher -> their units are marked deprecated (reversible,
                              nothing is deleted). Only units this sync created
                              are touched; units made by hand are left alone.
- Items that come back      -> reactivated.
- $SHOT from the launcher   -> becomes the current shot context.
- Every unit and department layer gets upAxis / metersPerUnit from the job's
  .settings.json (set in the launcher's job dialog), falling back to the
  $UP_AXIS / $METERS_PER_UNIT the launcher exports, then to Y / 1.0.

Runs automatically at startup through pythonrc.py when Houdini is launched from
the launcher. Run by hand (e.g. a shelf tool) with:

    from hio import shotbuilder_sync; shotbuilder_sync.sync_ui()
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import hou

from utils.setman import SettingsManager
from utils.usdproject import iter_units

MANAGED_KEY = "projLauncher"     # customLayerData flag on units this sync created

# Fallback stage units. The real values come from the job settings
# (up_axis / meters_per_unit), chosen when the job is created in the launcher.
UP_AXIS = "Y"
METERS_PER_UNIT = 1.0


def _name(unit: str) -> str:
    return unit.strip("/").split("/")[-1]


def _type(unit: str) -> str:
    return unit.strip("/").split("/")[0]


def _layer(config, unit: str):
    from pxr import Sdf
    return Sdf.Layer.FindOrOpen(config.unitLayerPath(unit))


def _is_managed(config, unit: str) -> bool:
    layer = _layer(config, unit)
    return bool(layer and layer.customLayerData and layer.customLayerData.get(MANAGED_KEY))


def _stage_metadata(layer, up_axis: str = UP_AXIS, mpu: float = METERS_PER_UNIT) -> None:
    """Write the job's upAxis / metersPerUnit on a layer before its first Export,
    so a later save does not have to add them (and make another version)."""
    layer.pseudoRoot.SetInfo("upAxis", up_axis)
    layer.pseudoRoot.SetInfo("metersPerUnit", mpu)


def _create_unit(config, unit_type, name, sublayers, frame_data,
                 up_axis: str = UP_AXIS, mpu: float = METERS_PER_UNIT) -> None:
    """Same as shotbuilder.createUnitLayer, but adds the launcher flag and stage
    units before the single Export. Saving them afterwards would make HPR write a
    second version."""
    from pxr import Sdf
    layer = Sdf.Layer.CreateAnonymous()
    layer.subLayerPaths = sublayers
    if frame_data:
        layer.startTimeCode = float(frame_data[0])
        layer.endTimeCode = float(frame_data[1])
        layer.timeCodesPerSecond = float(frame_data[2])
    _stage_metadata(layer, up_axis, mpu)
    layer.customLayerData = {MANAGED_KEY: True}
    layer.Export(config.unitLayerPath(unit_type, name))


def _ensure_department_layers(config, unit_type: str, name: str,
                              up_axis: str = UP_AXIS,
                              mpu: float = METERS_PER_UNIT) -> list[str]:
    """Write an empty v001 for every department layer of a unit that has no
    version yet. A Shot Layer Edit can only target a layer that exists."""
    from pxr import Sdf
    unit_path = config.unitLayerPath(unit_type, name)         # hpr:shot/<name>/shot.usda
    folder = unit_path.rsplit("/", 1)[0]
    created = []
    for sub in config.subLayersForType(unit_type):
        if not sub.startswith("./"):
            continue
        path = f"{folder}/{sub[2:]}"
        if Sdf.Layer.FindOrOpen(path) is None:
            layer = Sdf.Layer.CreateAnonymous()
            layer.comment = "Empty first version created by the project launcher."
            _stage_metadata(layer, up_axis, mpu)
            layer.Export(path)
            created.append(path)
    return created


def sync(job_path: str | Path | None = None, set_context: bool = True) -> dict:
    """Bring Shot Builder units in line with the launcher. Returns a summary."""
    import shotbuilder

    summary = {"created": [], "layers": [], "deprecated": [], "reactivated": [], "skipped": [], "context": None}

    job_path = Path(job_path or os.environ.get("PROJECT_PATH", ""))
    settings = SettingsManager(job_path).load() if job_path.name else {}
    if not settings:
        logging.debug("Shot Builder sync: no launcher settings at %s", job_path)
        return summary

    config = shotbuilder.ProjectConfig()
    if not config.isValid():
        logging.warning("Shot Builder sync: no valid project.json (is %s set?)",
                        "HOUDINI_SHOTBUILDER_PROJECT_PATH")
        return summary

    unit_types = set(config.unitTypes())
    existing = {u.strip("/"): u for u in config.units("*")}   # "shot/sq010_sh0010" -> raw
    fps = settings.get("fps")
    # Stage units come from the job settings; env vars from the launcher are a fallback
    up_axis = str(settings.get("up_axis") or os.environ.get("UP_AXIS") or UP_AXIS)
    mpu = float(settings.get("meters_per_unit") or os.environ.get("METERS_PER_UNIT")
                or METERS_PER_UNIT)
    logging.debug("Shot Builder sync: upAxis=%s metersPerUnit=%s", up_axis, mpu)

    expected = []
    for unit in iter_units(settings):
        if unit.unit_type not in unit_types:
            summary["skipped"].append(unit.key)
            continue
        expected.append(unit.key)
        if unit.key in existing:
            continue

        placeholders = set(config.placeholdersForType(unit.unit_type))
        sublayers = list(config.subLayersForType(unit.unit_type))
        for link_type, link_name in unit.links.items():
            if link_type in placeholders and f"{link_type}/{link_name}" in existing:
                sublayers.append(config.unitLayerPath(link_type, link_name))

        frame_data = None
        if unit.frame_range:
            frame_data = [str(unit.frame_range[0]), str(unit.frame_range[1]),
                          str(float(fps or 24))]

        _create_unit(config, unit.unit_type, unit.name, sublayers, frame_data,
                     up_axis, mpu)
        existing = {u.strip("/"): u for u in shotbuilder.ProjectConfig().units("*")}
        if unit.key in existing:
            summary["created"].append(unit.key)
        else:
            logging.warning("Shot Builder sync: %s was not created", unit.key)

    # Give every launcher unit (new or old) its department layers.
    for key in expected:
        if key in existing:
            unit_type, name = key.split("/", 1)
            summary["layers"] += _ensure_department_layers(config, unit_type, name,
                                                           up_axis, mpu)

    # "episode" stays managed so units from older versions get deprecated
    managed_types = {"episode", "seq", "shot", "env"}
    gone, back = [], []
    for key, raw in existing.items():
        if _type(key) not in managed_types or not _is_managed(config, raw):
            continue
        deprecated = shotbuilder.isUnitDeprecated(raw)
        if key not in expected and not deprecated:
            gone.append(raw)
        elif key in expected and deprecated:
            back.append(raw)
    if gone:
        shotbuilder.setUnitsDeprecated(gone, True)
        summary["deprecated"] = [u.strip("/") for u in gone]
    if back:
        shotbuilder.setUnitsDeprecated(back, False)
        summary["reactivated"] = [u.strip("/") for u in back]
    if summary["created"]:
        shotbuilder.ProjectConfig.projectChangedCallback(shotbuilder.ProjectChangedType.ContentChanged)

    shot = os.environ.get("SHOT")
    if set_context and shot and f"shot/{shot}" in existing:
        hou.setContextOption(config.unitContextOption(), existing[f"shot/{shot}"])
        summary["context"] = f"shot/{shot}"

    logging.info("Shot Builder sync: %s", summary)
    return summary


def sync_ui() -> None:
    """Shelf-tool entry point: sync and report."""
    s = sync()
    lines = [f"Created: {len(s['created'])}", f"Empty department layers: {len(s['layers'])}", f"Deprecated: {len(s['deprecated'])}",
             f"Reactivated: {len(s['reactivated'])}"]
    if s["skipped"]:
        lines.append(f"Skipped (unit type not in project.json): {', '.join(s['skipped'])}")
    if s["context"]:
        lines.append(f"Current shot: {s['context']}")
    hou.ui.displayMessage("\n".join(lines), title="Shot Builder sync")
