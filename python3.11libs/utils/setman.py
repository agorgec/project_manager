from pathlib import Path
import json
import logging


# -----------------------------------------------------------------------------
# Settings Manager
# -----------------------------------------------------------------------------
class SettingsManager:
    def __init__(self, job_path: Path):
        self.settings_path = job_path / ".settings.json"

    def load_json(self, path: str | Path) -> dict:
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
        if self.settings_path.exists():
            return self.load_json(self.settings_path)
        return {}

    def save(self, data: dict) -> None:
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
            logging.info("Settings saved to %s", self.settings_path)
        except PermissionError:
            logging.error("Permission denied writing %s", self.settings_path)
        except Exception as e:
            logging.error("Failed to save settings to %s: %s", self.settings_path, e)
            raise
