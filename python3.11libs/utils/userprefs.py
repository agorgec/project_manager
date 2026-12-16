"""
Per-user launcher preferences, kept outside the jobs.

Stored as JSON in ~/.config/proj_launcher/user_settings.json (or the file
named by PROJ_LAUNCHER_USER_SETTINGS). Favourite projects are kept by their
resolved folder path, so they survive the launcher's projects root moving
between mounts only if the path stays the same; a favourite whose folder is
gone is ignored.
"""

from pathlib import Path
import json
import logging
import os


def settings_path() -> Path:
    """The user settings file."""
    override = os.environ.get("PROJ_LAUNCHER_USER_SETTINGS")
    if override:
        return Path(override)
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "proj_launcher" / "user_settings.json"


def load() -> dict:
    """All user settings ({} when there is no file or it cannot be read)."""
    path = settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        logging.warning("Cannot read user settings %s: %s", path, e)
        return {}


def save(data: dict) -> None:
    """Write all user settings atomically."""
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)
    logging.debug("User settings written: %s", path)


def _key(folder) -> str:
    return str(Path(folder).expanduser().resolve())


def favourite_projects() -> list[str]:
    """Resolved folder paths of the favourite projects, as stored."""
    favs = load().get("favourite_projects", [])
    return [f for f in favs if isinstance(f, str)]


def is_favourite(folder) -> bool:
    """True when the project folder is a favourite."""
    return _key(folder) in favourite_projects()


def set_favourite(folder, on: bool) -> None:
    """Add (on=True) or remove a project folder from the favourites."""
    data = load()
    favs = [f for f in data.get("favourite_projects", []) if isinstance(f, str)]
    key = _key(folder)
    if on and key not in favs:
        favs.append(key)
    elif not on and key in favs:
        favs.remove(key)
    else:
        return
    data["favourite_projects"] = favs
    save(data)
    logging.debug("Favourite project %s: %s", "added" if on else "removed", key)
