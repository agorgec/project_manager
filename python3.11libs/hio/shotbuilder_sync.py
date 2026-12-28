"""
shotbuilder_sync.py  (runs inside Houdini)

Creates SideFX Shot Builder units for every sequence, shot, set and
asset in the launcher's .settings.json, writing the same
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
- Sets                      -> each launcher set is a set unit. A sequence's or
                              shot's set is linked through the unit's __set__
                              slot. When it changes, the unit gets one new
                              version with the new link (launcher units only).
- Old env units             -> (made from environment assets before sets
                              existed) are deprecated. Links to env/<name> are
                              replaced by set/<name> in one new version, and a
                              new set unit starts from the old env unit's
                              layers, so set dressing done there is kept.
- Assets                    -> each launcher asset is an asset unit
                              (asset/<prefix>_<name>) whose layer defines the
                              root prim /<name> (kind component). Its department
                              layers start empty; Component Builder publishes
                              from asset tasks add versions (hio.asset_publish).
- $SHOT from the launcher   -> becomes the current shot context; $SET_UNIT
                              (a set's task) opens on set/<name>, $ASSET_UNIT
                              (an asset's task) on asset/<unit>.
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
from utils.usdproject import iter_units, LEGACY_ENV_TYPE, SET_UNIT_TYPE, ASSET_UNIT_TYPE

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


def _root_prim(layer, name: str, define: bool) -> None:
    """Make /<name> the layer's default prim: defined as a component Xform
    (asset unit layer) or as an over (its department layers)."""
    from pxr import Sdf
    spec = Sdf.CreatePrimInLayer(layer, f"/{name}")
    if define:
        spec.specifier = Sdf.SpecifierDef
        spec.typeName = "Xform"
        spec.SetInfo("kind", "component")
    else:
        spec.specifier = Sdf.SpecifierOver
    layer.defaultPrim = name


def _stage_metadata(layer, up_axis: str = UP_AXIS, mpu: float = METERS_PER_UNIT) -> None:
    """Write the job's upAxis / metersPerUnit on a layer before its first Export,
    so a later save does not have to add them (and make another version)."""
    layer.pseudoRoot.SetInfo("upAxis", up_axis)
    layer.pseudoRoot.SetInfo("metersPerUnit", mpu)


def _create_unit(config, unit_type, name, sublayers, frame_data,
                 up_axis: str = UP_AXIS, mpu: float = METERS_PER_UNIT,
                 root_prim: str | None = None) -> None:
    """Same as shotbuilder.createUnitLayer, but adds the launcher flag and stage
    units (and an asset's root prim) before the single Export. Saving them
    afterwards would make HPR write a second version."""
    from pxr import Sdf
    layer = Sdf.Layer.CreateAnonymous()
    layer.subLayerPaths = sublayers
    if frame_data:
        layer.startTimeCode = float(frame_data[0])
        layer.endTimeCode = float(frame_data[1])
        layer.timeCodesPerSecond = float(frame_data[2])
    _stage_metadata(layer, up_axis, mpu)
    if root_prim:
        _root_prim(layer, root_prim, define=True)
    layer.customLayerData = {MANAGED_KEY: True}
    layer.Export(config.unitLayerPath(unit_type, name))


def _ensure_department_layers(config, unit_type: str, name: str,
                              up_axis: str = UP_AXIS,
                              mpu: float = METERS_PER_UNIT,
                              seed_folder: str | None = None,
                              root_prim: str | None = None) -> list[str]:
    """Write a v001 for every department layer of a unit that has no
    version yet. A Shot Layer Edit can only target a layer that exists.

    The layer is empty, or a copy of the same layer in `seed_folder` when
    there is one (a set taking over an old env unit's layout)."""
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
            seed = Sdf.Layer.FindOrOpen(f"{seed_folder}/{sub[2:]}") if seed_folder else None
            if seed is not None:
                layer.TransferContent(seed)
                logging.info("Shot Builder sync: %s starts from %s", path, seed.identifier)
            else:
                layer.comment = "Empty first version created by the project launcher."
            _stage_metadata(layer, up_axis, mpu)
            if root_prim and seed is None:
                _root_prim(layer, root_prim, define=False)
            layer.Export(path)
            created.append(path)
    return created


def _is_link(sublayer: str, placeholders) -> bool:
    """True for a sublayer that is another unit's layer (hpr:<type>/<name>/...)."""
    return sublayer.startswith("hpr:") and sublayer[4:].split("/", 1)[0] in placeholders


def _link_sublayers(config, unit, existing) -> list[str] | None:
    """
    Unit layers a unit links to, in the template's placeholder order.
    None when a linked unit does not exist (yet), so nothing is changed.
    """
    links = []
    for placeholder in config.placeholdersForType(unit.unit_type):
        name = unit.links.get(placeholder)
        if not name:
            continue
        if f"{placeholder}/{name}" not in existing:
            logging.warning("Shot Builder sync: %s links %s/%s, which does not exist",
                            unit.key, placeholder, name)
            return None
        links.append(config.unitLayerPath(placeholder, name))
    return links


def _update_links(config, raw: str, links: list[str]) -> bool:
    """
    Give an existing launcher unit the expected links (e.g. a new or changed
    environment). Saving writes the unit's next version, as Shot Builder's own
    setUnitsDeprecated does; nothing is written when the links already match.
    """
    from pxr import Sdf
    layer = Sdf.Layer.FindOrOpen(config.unitLayerPath(raw))
    if layer is None:
        return False
    # Links to old env units are replaced too (sets took their place)
    placeholders = set(config.placeholdersForType(raw.strip("/").split("/")[0]))
    placeholders.add(LEGACY_ENV_TYPE)
    current = list(layer.subLayerPaths)
    wanted = [s for s in current if not _is_link(s, placeholders)] + links
    if wanted == current:
        return False
    layer.subLayerPaths = wanted
    layer.Save(True)
    logging.info("Shot Builder sync: %s links %s -> %s", raw.strip("/"),
                 [s for s in current if _is_link(s, placeholders)], links)
    return True


def sync(job_path: str | Path | None = None, set_context: bool = True,
         only: str | None = None) -> dict:
    """
    Bring Shot Builder units in line with the launcher. Returns a summary.

    With `only` (a unit key, "asset/prop_chair") just that unit and its
    department layers are created if missing; no other unit is changed.
    """
    import shotbuilder

    summary = {"created": [], "relinked": [], "layers": [], "deprecated": [], "reactivated": [],
               "skipped": [], "failed": [], "context": None}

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
    root_prims = {}
    for unit in iter_units(settings):       # set units first, then seq, then shots
        if only is not None and unit.key != only:
            continue
        if unit.unit_type not in unit_types:
            summary["skipped"].append(unit.key)
            continue
        expected.append(unit.key)
        if unit.root_prim:
            root_prims[unit.key] = unit.root_prim
        links = _link_sublayers(config, unit, existing)
        if unit.key in existing:
            # Set assigned or changed in the launcher -> one new version
            raw = existing[unit.key]
            if links is not None and _is_managed(config, raw) and _update_links(config, raw, links):
                summary["relinked"].append(unit.key)
            continue

        sublayers = list(config.subLayersForType(unit.unit_type)) + (links or [])

        frame_data = None
        if unit.frame_range:
            frame_data = [str(unit.frame_range[0]), str(unit.frame_range[1]),
                          str(float(fps or 24))]

        try:
            _create_unit(config, unit.unit_type, unit.name, sublayers, frame_data,
                         up_axis, mpu, unit.root_prim)
        except Exception:
            # e.g. an asset name USD refuses; the other units still get made
            logging.exception("Shot Builder sync: could not create %s", unit.key)
            summary["failed"].append(unit.key)
            continue
        existing = {u.strip("/"): u for u in shotbuilder.ProjectConfig().units("*")}
        if unit.key in existing:
            summary["created"].append(unit.key)
        else:
            logging.warning("Shot Builder sync: %s was not created", unit.key)

    # Give every launcher unit (new or old) its department layers.
    for key in expected:
        if key in existing:
            unit_type, name = key.split("/", 1)
            seed = None
            legacy = existing.get(f"{LEGACY_ENV_TYPE}/{name}")
            if unit_type == SET_UNIT_TYPE and legacy:
                seed = config.unitLayerPath(legacy).rsplit("/", 1)[0]
            try:
                summary["layers"] += _ensure_department_layers(config, unit_type, name,
                                                               up_axis, mpu, seed,
                                                               root_prims.get(key))
            except Exception:
                logging.exception("Shot Builder sync: no department layers for %s", key)
                summary["failed"].append(key)

    # "episode" and "env" stay managed so units from older versions get deprecated
    managed_types = {"episode", "seq", "shot", SET_UNIT_TYPE, ASSET_UNIT_TYPE, LEGACY_ENV_TYPE}
    gone, back = [], []
    for key, raw in existing.items() if only is None else ():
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
    if summary["created"] or summary["relinked"]:
        shotbuilder.ProjectConfig.projectChangedCallback(shotbuilder.ProjectChangedType.ContentChanged)

    shot = os.environ.get("SHOT")
    set_unit = os.environ.get("SET_UNIT")       # a set's task
    set_key = f"{SET_UNIT_TYPE}/{set_unit}"
    asset_key = f"{ASSET_UNIT_TYPE}/{os.environ.get('ASSET_UNIT')}"   # an asset's task
    if set_context and os.environ.get("ASSET_UNIT") and asset_key in existing:
        hou.setContextOption(config.unitContextOption(), existing[asset_key])
        summary["context"] = asset_key
    elif set_context and set_unit and set_key in existing:
        hou.setContextOption(config.unitContextOption(), existing[set_key])
        summary["context"] = set_key
    elif set_context and shot and f"shot/{shot}" in existing:
        hou.setContextOption(config.unitContextOption(), existing[f"shot/{shot}"])
        summary["context"] = f"shot/{shot}"
    elif set_context and os.environ.get("SEQ") and f"seq/{os.environ['SEQ']}" in existing:
        # A sequence task without shots (yet): Shot Builder on the sequence
        seq_key = f"seq/{os.environ['SEQ']}"
        hou.setContextOption(config.unitContextOption(), existing[seq_key])
        summary["context"] = seq_key

    logging.info("Shot Builder sync: %s", summary)
    return summary


def sync_ui() -> None:
    """Shelf-tool entry point: sync and report."""
    s = sync()
    lines = [f"Created: {len(s['created'])}", f"Set links updated: {len(s['relinked'])}", f"Empty department layers: {len(s['layers'])}", f"Deprecated: {len(s['deprecated'])}",
             f"Reactivated: {len(s['reactivated'])}"]
    if s["skipped"]:
        lines.append(f"Skipped (unit type not in project.json): {', '.join(s['skipped'])}")
    if s["failed"]:
        lines.append(f"Failed (see the log): {', '.join(s['failed'])}")
    if s["context"]:
        lines.append(f"Current shot: {s['context']}")
    hou.ui.displayMessage("\n".join(lines), title="Shot Builder sync")
