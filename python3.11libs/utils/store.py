"""
store.py

Pipeline data: the one place the launcher and the Houdini hooks read and
write published USD versions. Plain Python (no Houdini, no pxr), so the
launcher can use it on any interpreter.

Where publishes live (Shot Builder's HPR layout):

    <job>/publish/usd/<type>/<unit>/<layer>.usda/<layer>_vNNN.usda

e.g. publish/usd/shot/sq010_sh0010/anim.usda/anim_v003.usda. Shot Builder
stores no author, date or comment with a version, so every publish made
through the launcher's hooks gets a record next to it, in a hidden
.records folder (Shot Builder counts any anim_vNNN.* file in anim.usda/ as
a version, but ignores sub-folders):

    .../anim.usda/.records/anim_v003.json

with the fields of ``PublishRecord`` (see ``to_dict``). The record is the
same shape an API would send, so this module can later be backed by a
server without changing its callers. Versions without a record (made
outside the hooks) fall back to the file's owner and modification time.

Example:
    from utils import store
    layers = store.unit_publishes(job_path, "shot", "sq010_sh0010")
    for layer, versions in layers.items():
        print(layer, versions[0].version, versions[0].user, versions[0].comment)
"""

from __future__ import annotations

import getpass
import json
import logging
import os
import pwd
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

SCHEMA = "projlauncher.publish/1"
RECORDS_FOLDER = ".records"
# Launcher-only (not Shot Builder): versions taken out of a layer folder are
# kept in publish/usd/.retracted/<date>/<type>/<unit>/<layer>/ with their
# record and snapshot, plus a <name>.retract.json note (who, when, why).
# Shot Builder only counts the files left in the layer folder, so the
# previous version becomes the latest again.
RETRACTED_FOLDER = ".retracted"
USD_FOLDER = Path("publish") / "usd"
VERSION_RE = re.compile(r"^(?P<layer>.+)_v(?P<num>\d+)\.(?P<ext>usda|usdc|usd)$")
# Text of the empty v001 the launcher's Shot Builder sync creates
EMPTY_MARKER = "Empty first version created by the project launcher"
UNIT_TYPES = ("shot", "seq", "set", "asset")


@dataclass
class PublishRecord:
    """One published version of a Shot Builder layer."""

    unit_type: str                      # "shot" | "seq" | "set" | "asset"
    unit: str                           # e.g. "sq010_sh0010"
    layer: str                          # e.g. "anim.usda"
    version: int                        # 3 for anim_v003.usda
    file: str                           # absolute path of the version file
    user: str = ""
    time: str = ""                      # ISO 8601, local time
    comment: str = ""
    task: str = ""                      # launcher task it was published from
    hip: str = ""                       # source hip file
    hip_version: str = ""               # HIO version of that hip, e.g. "v12"
    frame_range: list[int] | None = None
    houdini: str = ""                   # Houdini version string
    source: str = ""                    # "shotoutput" | "componentoutput" | ...
    node: str = ""                      # publishing node path
    extra: dict = field(default_factory=dict)
    empty: bool = False                 # the launcher's placeholder v001
    structural: bool = False            # unit layer (shot.usda...) without a record
    has_record: bool = False            # False: user/time come from the file

    @property
    def hpr(self) -> str:
        """Shot Builder path of the layer (always resolves to the latest)."""
        return f"hpr:{self.unit_type}/{self.unit}/{self.layer}"

    @property
    def label(self) -> str:
        return f"v{self.version:03d}"

    @property
    def when(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.time)
        except (TypeError, ValueError):
            return None

    def to_dict(self) -> dict:
        """Record as written to .records/<layer>_vNNN.json (and as an API payload)."""
        data = asdict(self)
        data.pop("empty", None)
        data.pop("has_record", None)
        data.pop("structural", None)
        data["schema"] = SCHEMA
        data["hpr"] = self.hpr
        return data


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

def usd_root(job_path) -> Path:
    """publish/usd folder of a job."""
    return Path(job_path) / USD_FOLDER


def record_path(version_file) -> Path:
    """The .json record of a version file: <layer dir>/.records/<name>.json."""
    path = Path(version_file)
    return path.parent / RECORDS_FOLDER / f"{path.stem}.json"


def thumbnail_path(version_file) -> Path:
    """Viewport snapshot of a publish: <layer dir>/.records/<name>.png."""
    return record_path(version_file).with_suffix(".png")


def thumbnail_of(version_file) -> Path | None:
    """The publish's snapshot if one was saved, else None."""
    path = thumbnail_path(version_file)
    return path if path.is_file() else None


def parse_version_file(version_file):
    """
    (unit_type, unit, layer, version) of a version file path, or None when
    it is not inside publish/usd/<type>/<unit>/<layer>.usda/.
    """
    path = Path(version_file)
    match = VERSION_RE.match(path.name)
    if not match or len(path.parts) < 4:
        return None
    layer_dir, unit_dir, type_dir = path.parent, path.parent.parent, path.parent.parent.parent
    if not layer_dir.name.endswith((".usda", ".usdc", ".usd")):
        return None
    return type_dir.name, unit_dir.name, layer_dir.name, int(match.group("num"))


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def _is_empty_placeholder(path: Path) -> bool:
    """True for the empty v001 the launcher makes when it creates a unit."""
    try:
        if path.stat().st_size > 2048:
            return False
        return EMPTY_MARKER in path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def _owner(stat_result) -> str:
    try:
        return pwd.getpwuid(stat_result.st_uid).pw_name
    except KeyError:
        return str(stat_result.st_uid)


def read_version(version_file) -> PublishRecord | None:
    """PublishRecord of one version file: its record, or owner/mtime."""
    path = Path(version_file)
    parsed = parse_version_file(path)
    if parsed is None:
        return None
    unit_type, unit, layer, version = parsed
    rec = PublishRecord(unit_type, unit, layer, version, str(path))
    data = None
    rpath = record_path(path)
    if rpath.is_file():
        try:
            data = json.loads(rpath.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            logging.warning("Unreadable publish record %s: %s", rpath, e)
    if isinstance(data, dict):
        for key in ("user", "time", "comment", "task", "hip", "hip_version",
                    "houdini", "source", "node"):
            if isinstance(data.get(key), str):
                setattr(rec, key, data[key])
        if isinstance(data.get("frame_range"), list):
            rec.frame_range = data["frame_range"]
        if isinstance(data.get("extra"), dict):
            rec.extra = data["extra"]
        rec.has_record = True
    try:
        st = path.stat()
    except OSError:
        return rec
    if not rec.user:
        rec.user = _owner(st)
    if not rec.time:
        rec.time = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
    rec.empty = not rec.has_record and version == 1 and _is_empty_placeholder(path)
    # The unit's own layer only wires department layers together; Shot
    # Builder (or the launcher's sync) rewrites it when the unit changes
    rec.structural = not rec.has_record and layer == f"{unit_type}.usda"
    return rec


def _version_files(layer_dir: Path):
    try:
        entries = list(os.scandir(layer_dir))
    except OSError:
        return []
    return [Path(e.path) for e in entries if e.is_file() and VERSION_RE.match(e.name)]


def _layer_order(job_path, unit_type: str) -> list[str]:
    """Department layer order of a unit type from project.json (strongest first)."""
    try:
        config = json.loads((usd_root(job_path) / "project.json").read_text(encoding="utf-8"))
        subs = config["project"]["unit_templates"][unit_type]["sublayers"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [Path(s).name for s in subs if not str(s).startswith("__")]


def unit_publishes(job_path, unit_type: str, unit: str) -> dict[str, list[PublishRecord]]:
    """
    Every version of every layer of a unit, newest first per layer.

    Layers are ordered like the unit's sublayers in project.json (strongest
    first), then any others, then the unit's own layer (e.g. shot.usda).
    """
    unit_dir = usd_root(job_path) / unit_type / unit
    layers: dict[str, list[PublishRecord]] = {}
    try:
        layer_dirs = [Path(e.path) for e in os.scandir(unit_dir) if e.is_dir()]
    except OSError:
        return layers
    for layer_dir in layer_dirs:
        records = [r for r in (read_version(f) for f in _version_files(layer_dir)) if r]
        if records:
            layers[layer_dir.name] = sorted(records, key=lambda r: r.version, reverse=True)
    order = _layer_order(job_path, unit_type)
    unit_layer = f"{unit_type}.usda"

    def rank(name: str):
        if name == unit_layer:
            return (2, 0, name)
        return (0, order.index(name), name) if name in order else (1, 0, name)

    return {name: layers[name] for name in sorted(layers, key=rank)}


def recent_publishes(job_path, limit: int = 100, include_empty: bool = False) -> list[PublishRecord]:
    """
    Newest publishes across the whole job (project-wide activity). The
    launcher's empty v001s and unit layers without a record are left out
    unless `include_empty`.
    """
    root = usd_root(job_path)
    found: list[tuple[float, Path]] = []
    for unit_type in UNIT_TYPES:
        try:
            units = [e for e in os.scandir(root / unit_type) if e.is_dir()]
        except OSError:
            continue
        for unit in units:
            try:
                layer_dirs = [e for e in os.scandir(unit.path) if e.is_dir()]
            except OSError:
                continue
            for layer_dir in layer_dirs:
                for f in _version_files(Path(layer_dir.path)):
                    try:
                        found.append((f.stat().st_mtime, f))
                    except OSError:
                        continue
    found.sort(key=lambda x: x[0], reverse=True)
    out: list[PublishRecord] = []
    for _mtime, f in found:
        rec = read_version(f)
        if rec is None or ((rec.empty or rec.structural) and not include_empty):
            continue
        out.append(rec)
        if len(out) >= limit:
            break
    # A record's own time beats the file's (copies keep their publish time)
    out.sort(key=lambda r: r.time, reverse=True)
    return out


def snapshot(job_path) -> set[str]:
    """Paths of all version files now; compare later with ``new_versions``."""
    root = usd_root(job_path)
    files = set()
    for unit_type in UNIT_TYPES:
        for layer_dir in (root / unit_type).glob("*/*"):
            if layer_dir.is_dir():
                files.update(str(f) for f in _version_files(layer_dir))
    return files


def new_versions(job_path, before: set[str]) -> list[Path]:
    """Version files that appeared since ``snapshot`` returned `before`."""
    return sorted(Path(f) for f in snapshot(job_path) - set(before))


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def write_record(version_file, **fields) -> PublishRecord | None:
    """
    Write the .json record of a published version (atomically).

    Unit, layer and version come from the file's path; `fields` fill the
    rest (user, time, comment, task, hip, hip_version, frame_range,
    houdini, source, node, extra). Missing user/time default to now.
    """
    path = Path(version_file)
    parsed = parse_version_file(path)
    if parsed is None:
        logging.warning("Not a Shot Builder version file, no record: %s", path)
        return None
    rec = PublishRecord(*parsed, file=str(path))
    for key, value in fields.items():
        if hasattr(rec, key) and value is not None:
            setattr(rec, key, value)
    rec.user = rec.user or os.environ.get("USER", "")
    rec.time = rec.time or datetime.now().isoformat(timespec="seconds")
    rec.has_record = True
    target = record_path(path)
    try:
        target.parent.mkdir(exist_ok=True)
    except OSError:
        logging.exception("Could not create %s", target.parent)
        return None
    fd, tmp = tempfile.mkstemp(prefix=".rec_", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(rec.to_dict(), fh, indent=2)
        os.chmod(tmp, 0o664)
        os.replace(tmp, target)
    except OSError:
        logging.exception("Could not write publish record %s", target)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return None
    logging.debug("Publish record written: %s", target)
    return rec


# --------------------------------------------------------------------------- #
# Retract / restore
# --------------------------------------------------------------------------- #

class RetractError(Exception):
    """A version that cannot be retracted or restored (message says why)."""


def _move(src: Path, dest: Path) -> None:
    """Move a file (a rename on the same drive), creating the folder."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dest))


def retract(job_path, version_file, user: str = "", reason: str = "") -> Path:
    """
    Take a published version out of its layer folder (with its record and
    snapshot) into publish/usd/.retracted/<date>/<type>/<unit>/<layer>/.
    The layer's latest becomes the version before it.

    Refused for the launcher's empty v001, a unit layer, and the only
    version of a layer (Shot Builder needs at least one).

    Returns:
        The retracted version file's new path.
    """
    path = Path(version_file)
    rec = read_version(path)
    if rec is None:
        raise RetractError(f"{path.name} is not a published version.")
    if rec.empty or rec.structural:
        raise RetractError(f"{rec.hpr} {rec.label} is created by the launcher and cannot be retracted.")
    others = [f for f in _version_files(path.parent) if f != path]
    if not others:
        raise RetractError(f"{rec.hpr} {rec.label} is the layer's only version.")
    now = datetime.now()
    dest_dir = (usd_root(job_path) / RETRACTED_FOLDER / now.strftime("%Y-%m-%d")
                / rec.unit_type / rec.unit / path.parent.name)
    dest = dest_dir / path.name
    if dest.exists():
        dest_dir = dest_dir.with_name(f"{path.parent.name}_{now.strftime('%H%M%S')}")
        dest = dest_dir / path.name
    note = {
        "schema": "projlauncher.retract/1",
        "file": str(path),                       # where it goes back on restore
        "hpr": rec.hpr, "version": rec.version,
        "retracted_by": user or getpass.getuser(),
        "retracted_at": now.isoformat(timespec="seconds"),
        "reason": reason,
        "publish": rec.to_dict(),
    }
    dest_dir.mkdir(parents=True, exist_ok=True)
    _move(path, dest)
    for extra in (record_path(path), thumbnail_path(path)):
        if extra.exists():
            _move(extra, dest_dir / RECORDS_FOLDER / extra.name)
    (dest_dir / f"{path.stem}.retract.json").write_text(json.dumps(note, indent=2), encoding="utf-8")
    logging.info("Retracted %s %s → %s (%s)", rec.hpr, rec.label, dest, reason or "no reason")
    return dest


def retracted_versions(job_path, unit_type: str | None = None, unit: str | None = None) -> list[dict]:
    """
    Retract notes, newest first, each with "retracted_file" (where the
    version is kept now). Filtered to one unit when given.
    """
    root = usd_root(job_path) / RETRACTED_FOLDER
    notes = []
    for note_file in root.glob("*/*/*/*/*.retract.json"):
        try:
            note = json.loads(note_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pub = note.get("publish", {})
        if unit_type and (pub.get("unit_type") != unit_type or pub.get("unit") != unit):
            continue
        note["retracted_file"] = str(note_file.parent / Path(note.get("file", "")).name)
        note["note_file"] = str(note_file)
        notes.append(note)
    notes.sort(key=lambda n: n.get("retracted_at", ""), reverse=True)
    return notes


def restore(note: dict) -> Path:
    """
    Put a retracted version back where it was published (with its record
    and snapshot). Refused if that version number has been published again
    since.
    """
    src = Path(note["retracted_file"])
    dest = Path(note["file"])
    if dest.exists():
        raise RetractError(f"{dest.name} exists again (published after the retract); "
                           "it cannot be restored under the same number.")
    if not src.exists():
        raise RetractError(f"The retracted file is missing: {src}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _move(src, dest)
    for extra in (src.parent / RECORDS_FOLDER / f"{src.stem}.json",
                  src.parent / RECORDS_FOLDER / f"{src.stem}.png"):
        if extra.exists():
            _move(extra, dest.parent / RECORDS_FOLDER / extra.name)
    Path(note["note_file"]).unlink(missing_ok=True)
    logging.info("Restored %s → %s", src.name, dest)
    return dest


# --------------------------------------------------------------------------- #
# Mismatch check
# --------------------------------------------------------------------------- #

def source_unit(rec: PublishRecord, job_path, key_paths: dict[str, tuple]) -> tuple[str, str] | None:
    """
    (unit_type, unit) of the task the publish was made in, from its hip
    path: <job>/<key path>/<task>/houdini/... `key_paths` maps unit keys
    ("shot/sq01_sh01") to settings key paths (usdproject.unit_key_paths).
    """
    if not rec.hip:
        return None
    try:
        parts = Path(rec.hip).relative_to(job_path).parts
    except ValueError:
        return None
    if "houdini" not in parts:
        return None
    key_path = tuple(parts[:parts.index("houdini") - 1])
    for key, path in key_paths.items():
        if tuple(path) == key_path:
            unit_type, _, unit = key.partition("/")
            return unit_type, unit
    return None


def mismatch(rec: PublishRecord, job_path, key_paths: dict[str, tuple], tasks=None) -> str:
    """
    Why a publish looks misplaced, or "" if it looks right: made in another
    shot / sequence / asset / set than where it landed, or in another
    department than its layer (when the layer is a department, e.g. fx.usda).
    A sequence task publishing into its own shots is fine.
    """
    if not rec.has_record or rec.empty or rec.structural:
        return ""
    reasons = []
    src = source_unit(rec, job_path, key_paths)
    if src and src != (rec.unit_type, rec.unit):
        own_shot = (src[0] == "seq" and rec.unit_type == "shot"
                    and rec.unit.startswith(src[1] + "_"))
        if not own_shot:
            reasons.append(f"made in {src[0]}/{src[1]}, published into {rec.unit_type}/{rec.unit}")
    layer = rec.layer.rsplit(".", 1)[0]
    departments = set(tasks or ()) or {"anim", "cfx", "fx", "layout", "lighting", "comp",
                                         "model", "lookdev", "rig", "groom", "surfacing"}
    if rec.task and layer in departments and rec.task != layer:
        reasons.append(f"made in the {rec.task} task, published into the {layer} layer")
    return "; ".join(reasons)


# --------------------------------------------------------------------------- #
# First publish
# --------------------------------------------------------------------------- #

FIRST_PUBLISH_NOTE = ("v001 is the empty starter layer the launcher creates so Shot "
                      "Builder can target it; real publishes start at v002.")


def is_first_publish(rec: PublishRecord) -> bool:
    """True for a layer's first real publish: every lower version in its
    folder is the launcher's empty starter (usually v002 above an empty v001)."""
    if rec is None or rec.empty or rec.structural or rec.version <= 1:
        return False
    folder = Path(rec.file).parent
    for f in _version_files(folder):
        parsed = parse_version_file(f)
        if parsed and parsed[3] < rec.version and not _is_empty_placeholder(f):
            return False
    return True
