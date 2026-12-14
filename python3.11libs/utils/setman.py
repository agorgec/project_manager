"""
setman.py

This module provides the `SettingsManager` class, which loads and saves
project-specific settings in a hidden `.settings.json` file stored inside
a job directory.

Features:
- Loading raises `SettingsError` on a corrupt file instead of returning an
  empty dict, so a bad file is never silently overwritten.
- Atomic saves (temp file + os.replace).
- `locked()` for read-modify-write under a file lock, so the launcher and
  Houdini sessions do not overwrite each other's changes.

Example:
    from pathlib import Path
    manager = SettingsManager(Path("/projects/my_job"))
    with manager.locked() as settings:
        settings["last_user"] = "alice"
"""

import json
import logging
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

try:  # POSIX advisory locking; not available on Windows
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None


class SettingsError(RuntimeError):
    """Raised when a settings file exists but cannot be read or parsed."""


# -----------------------------------------------------------------------------
# Settings Manager
# -----------------------------------------------------------------------------
class SettingsManager:
    """
    A helper class for loading and saving project-specific settings
    to a JSON file stored in the job directory.

    Each job has a hidden `.settings.json` file at its root.

    Several processes (the launcher, one or more Houdini sessions) write
    to the same file, so callers that change settings should use
    :meth:`locked`, which re-reads the file under a lock, lets the caller
    modify it, and writes it back atomically.
    """

    def __init__(self, job_path: Path):
        """
        Initialize a SettingsManager instance.

        Args:
            job_path (Path): The root path of the job directory.
                             The `.settings.json` file will be created/read here.
        """
        self.settings_path = Path(job_path) / ".settings.json"
        self.lock_path = Path(job_path) / ".settings.json.lock"

    def load_json(self, path: str | Path) -> dict:
        """
        Load JSON data from a given file path (used for templates).

        Returns an empty dictionary if the file is missing or invalid.
        """
        try:
            with open(path, "r", encoding="utf-8") as file:
                return json.load(file)
        except FileNotFoundError:
            logging.error("JSON file not found: %s", path)
        except json.JSONDecodeError as e:
            logging.error("Invalid JSON format in %s: %s", path, e)
        except Exception as e:
            logging.error("Unexpected error loading %s: %s", path, e)
        return {}

    def load(self) -> dict:
        """
        Load settings from the `.settings.json` file.

        Returns:
            dict: The settings, or an empty dict if the file does not exist.

        Raises:
            SettingsError: If the file exists but cannot be read or parsed.
                Callers must not save over a file they failed to read.
        """
        if not self.settings_path.exists():
            return {}
        try:
            with open(self.settings_path, "r", encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, json.JSONDecodeError) as e:
            raise SettingsError(f"Cannot read {self.settings_path}: {e}") from e
        if not isinstance(data, dict):
            raise SettingsError(f"{self.settings_path} does not contain an object")
        return data

    def save(self, data: dict) -> None:
        """
        Save settings atomically: write a temp file next to the target,
        then replace the target with it, so a crash never leaves a
        half-written file.

        Raises:
            OSError: If the file cannot be written.
        """
        directory = self.settings_path.parent
        fd, tmp_name = tempfile.mkstemp(
            prefix=".settings.", suffix=".tmp", dir=directory
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
                f.flush()
                os.fsync(f.fileno())
            if self.settings_path.exists():
                os.chmod(tmp_name, self.settings_path.stat().st_mode & 0o777)
            else:
                os.chmod(tmp_name, 0o666 & ~_current_umask())
            os.replace(tmp_name, self.settings_path)
            logging.debug("Settings saved to %s", self.settings_path)
        except Exception:
            logging.error("Failed to save settings to %s", self.settings_path)
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @contextmanager
    def locked(self):
        """
        Read-modify-write the settings under an exclusive lock.

        Usage::

            with manager.locked() as settings:
                settings["x"] = 1
            # saved on exit; not saved if the block raises

        Yields:
            dict: The settings freshly read from disk.
        """
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.lock_path, "a+", encoding="utf-8") as lock_file:
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                data = self.load()
                yield data
                self.save(data)
            finally:
                if fcntl is not None:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _current_umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask
