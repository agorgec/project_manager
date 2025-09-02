"""
settings_manager.py

This module provides the `SettingsManager` class, which simplifies loading
and saving project-specific settings to a hidden `.settings.json` file
stored inside a given job directory.

Features:
- Safe JSON loading with error handling for missing or malformed files.
- Convenient save method that writes settings with pretty-printed formatting.
- Logging support for all major operations and errors.

Intended Use:
-------------
Instantiate `SettingsManager` with a job path, then call `.load()` to read
settings and `.save(data)` to persist updates.

Example:
    from pathlib import Path
    manager = SettingsManager(Path("/projects/my_job"))
    settings = manager.load()
    settings["last_user"] = "alice"
    manager.save(settings)
"""

from pathlib import Path
import json
import logging


# -----------------------------------------------------------------------------
# Settings Manager
# -----------------------------------------------------------------------------
class SettingsManager:
    """
    A helper class for loading and saving project-specific settings
    to a JSON file stored in the job directory.

    Each job has a hidden `.settings.json` file at its root.
    This class provides safe methods to read and update that file,
    with error handling and logging.
    """

    def __init__(self, job_path: Path):
        """
        Initialize a SettingsManager instance.

        Args:
            job_path (Path): The root path of the job directory.
                             The `.settings.json` file will be created/read here.
        """
        # Define the path where settings will be stored
        self.settings_path = job_path / ".settings.json"

    def load_json(self, path: str | Path) -> dict:
        """
        Load JSON data from a given file path.

        Args:
            path (str | Path): Path to the JSON file.

        Returns:
            dict: The parsed JSON data as a dictionary.
                  Returns an empty dictionary on error.
        """
        try:
            with open(path, "r", encoding="utf-8") as file:
                return json.load(file)

        # Handle common errors with logging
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
            dict: Dictionary of settings if file exists and is valid,
                  otherwise an empty dictionary.
        """
        if self.settings_path.exists():
            return self.load_json(self.settings_path)
        return {}

    def save(self, data: dict) -> None:
        """
        Save settings to the `.settings.json` file.

        Args:
            data (dict): The settings data to save.

        Raises:
            Exception: If an unexpected error occurs during saving.
        """
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)  # Pretty-print JSON
            logging.debug("Settings saved to %s", self.settings_path)

        # Handle permission issues separately
        except PermissionError:
            logging.error("Permission denied writing %s", self.settings_path)
        except Exception as e:
            logging.error("Failed to save settings to %s: %s", self.settings_path, e)
            raise
