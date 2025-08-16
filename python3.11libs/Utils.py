from pathlib import Path
from getpass import getuser
import json


class ProjectCreator:
    def __init__(self, root_path):
        self.root_path = Path(root_path)
        self.job_path = None
        self.job_name = None
        self.is_episodic = False
        self.subdirs = [
            "cache",
            "renders/3d",
            "renders/comp",
            "publish",
        ]

    # ---------------- Utility helpers ----------------
    def load_json(self, path):
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)

    def save_json(self, path, data):
        with open(path, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=4)

    def get_settings(self):
        return self.load_json(self.job_path / "settings.json")

    def save_settings(self, settings):
        self.save_json(self.job_path / "settings.json", settings)

    def resolve_path(self, base_path, structure):
        """Recursively turn a nested dict into a list of paths."""
        paths = []
        for key, value in structure.items():
            current = base_path / key
            if isinstance(value, dict) and value:
                paths.extend(self.resolve_path(current, value))
            else:
                paths.append(current)
        return paths

    def create_paths(self, paths):
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)
            print(f"Created: {path}")

    # ---------------- Main API ----------------
    def create_job(self, template_json, fps, episodic=False):
        if not self.job_name:
            raise ValueError("job_name must be set before creating a job.")

        if self.job_path.exists():
            raise FileExistsError(f"Job '{self.job_name}' already exists.")

        template = self.load_json(template_json)
        template.setdefault("episodes" if episodic else "sequences", {})

        # Create folder structure
        paths = self.resolve_path(self.job_path, template)
        self.create_paths(paths)

        # Write settings
        settings = {
            "creator": getuser(),
            "job_name": self.job_name,
            "id": "",
            "fps": fps,
            "episodic": episodic,
        }
        self.save_settings(settings)

    def create_episode(self, ep_name):
        if not self.job_path:
            raise ValueError("No job created yet.")

        base_paths = [self.job_path / subdir / ep_name for subdir in self.subdirs]
        self.create_paths(base_paths)

        settings = self.get_settings()
        settings.setdefault("episodes", {})[ep_name] = {}
        self.save_settings(settings)

    def create_asset(self, args, frange, template_json):
        if not self.job_path:
            raise ValueError("No job created yet.")

        asset_type, value = args
        if not value:
            return  # nothing to create

        template = self.load_json(template_json)
        base_dirs = [
            "assets",
            "cache/assets",
            "renders/3d/assets",
            "renders/comp/assets",
            "publish/assets",
        ]

        # Generate all paths
        all_paths = [
            resolved
            for base in base_dirs
            for resolved in self.resolve_path(
                self.job_path / f"{base}/{asset_type}/{value}", template
            )
        ]
        self.create_paths(all_paths)

        # Update settings
        settings = self.get_settings()
        settings.setdefault("assets", {}).setdefault(asset_type, {})[value] = {
            "frange": frange
        }
        settings["assets"][asset_type][value].setdefault("leaf", True)
        self.save_settings(settings)

    def create_sequence(self, seq_name, ep_name=None):
        if not self.job_path:
            raise ValueError("No job created yet.")

        if ep_name:
            base_paths = [
                self.job_path / subdir / ep_name / seq_name for subdir in self.subdirs
            ]
        else:
            base_paths = [self.job_path / subdir / seq_name for subdir in self.subdirs]

        self.create_paths(base_paths)

        # Update settings
        settings = self.get_settings()

        if ep_name:
            settings["episodes"][ep_name][seq_name] = {}
        else:
            settings.setdefault("sequences", {})[seq_name] = {}

        self.save_settings(settings)

    def create_shot(self, seq_name, shot_name, frange, template_json, ep_name=None):
        if not self.job_path:
            raise ValueError("No Job created yet")

        # Create paths
        if ep_name:
            base_paths = [
                self.job_path / subdir / ep_name / seq_name / shot_name
                for subdir in self.subdirs
            ]
        else:
            base_paths = [
                self.job_path / subdir / seq_name / shot_name for subdir in self.subdirs
            ]

        template = self.load_json(template_json)
        resolved_paths = [
            resolved_path
            for base in base_paths
            for resolved_path in self.resolve_path(base, template)
        ]
        self.create_paths(resolved_paths)

        # Update settings
        settings = self.get_settings()

        if ep_name:
            settings["episodes"][ep_name][seq_name][shot_name] = {"frange": frange}
            settings["episodes"][ep_name][seq_name][shot_name].setdefault("leaf", True)
        else:
            settings["sequences"][seq_name][shot_name] = {"frange": frange}
            settings["sequences"][seq_name][shot_name].setdefault("leaf", True)

        self.save_settings(settings)
