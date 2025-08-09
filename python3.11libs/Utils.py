from pathlib import Path
from getpass import getuser
import json


class ProjectCreator:
    def __init__(self, root_path):
        self.root_path = Path(root_path)
        self.job_path = None
        self.job_name = None
        self.seq_name = None

    def resolve_path(self, base_path, structure):
        paths = []
        for key, value in structure.items():
            current_path = base_path / key
            if isinstance(value, dict) and value:
                paths += self.resolve_path(current_path, value)
            else:
                paths.append(current_path)

        return paths

    def load_json(self, template):
        with open(template, "r", encoding="utf-8") as file:
            return json.load(file)

    def dump_settings(self, fps, episodic):
        settings = {
            "creator": getuser(),
            "job_name": self.job_name,
            "id": "",
            "fps": fps,
            "episodic": episodic,
        }
        with open(self.job_path / "settings.json", "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=4)

    def create_paths(self, paths):
        for path in paths:
            if not path.exists():
                path.mkdir(parents=True)
                print(f"Created: {path}")

    def create_job(self, job_name, template_json, fps, episodic=False):
        self.job_name = job_name
        self.job_path = self.root_path / self.job_name

        if not self.job_path.exists():
            template = self.load_json(template_json)
            paths = self.resolve_path(self.job_path, template)
            self.create_paths(paths)
            self.dump_settings(fps, episodic)

    def create_component(
        self, seq_name, shot_name=None, frange=None, template_json=None
    ):
        subdirs = [
            "shots",
            "cache",
            "renders/3d",
            "renders/comp",
            "publish",
        ]

        settings_path = str(self.job_path / "settings.json")
        settings_json = self.load_json(settings_path)

        # Create paths
        if shot_name and template_json:
            base_paths = [
                self.job_path / subdir / seq_name / shot_name for subdir in subdirs
            ]
            template = self.load_json(template_json)
            resolved_paths = [
                resolved_path
                for base in base_paths
                for resolved_path in self.resolve_path(base, template)
            ]
            self.create_paths(resolved_paths)

            # Update settings JSON for shot
            sequence = settings_json.setdefault("sequences", {}).setdefault(
                seq_name, {}
            )
            sequence.setdefault("shots", {})[shot_name] = {"frange": frange}

        else:
            base_paths = [self.job_path / subdir / seq_name for subdir in subdirs]
            self.create_paths(base_paths)

            # Update settings JSON for sequence only
            settings_json.setdefault("sequences", {})[seq_name] = {}

        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump(settings_json, f, indent=4)

    def create_asset(self, args, frange, template_json):
        asset_type, value = args
        if not value:
            return

        settings_path = str(self.job_path / "settings.json")
        settings_json = self.load_json(settings_path)

        # Prepare paths
        base_dirs = [
            "assets",
            "cache/assets",
            "renders/3d/assets",
            "renders/comp/assets",
            "publish/assets",
        ]
        template = self.load_json(template_json)
        all_paths = [
            resolved_path
            for base in base_dirs
            for resolved_path in self.resolve_path(
                self.job_path / f"{base}/{asset_type}/{value}", template
            )
        ]
        self.create_paths(all_paths)

        # Update settings.json
        settings_json.setdefault("assets", {}).setdefault(asset_type, {})[value] = {
            "frange": frange
        }

        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump(settings_json, f, indent=4)
