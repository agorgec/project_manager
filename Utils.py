from pathlib import Path
import json


class ProjManager:
    def __init__(self, root_path):
        self.root_path = Path(root_path)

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
        with open(template, "r") as file:
            return json.load(file)

    def create_paths(self, paths):
        for path in paths:
            if not path.exists():
                path.mkdir(parents=True)
                print(f"Created: {path}")

    def create_job(self, job_name, template_json):
        self.job_name = job_name
        self.job_path = self.root_path / self.job_name

        if not self.job_path.exists():
            template = self.load_json(template_json)
            paths = self.resolve_path(self.job_path, template)
            self.create_paths(paths)

        data = {"creator": "project_manager"}

        with open(self.job_path / "settings.json", "w") as f:
            json.dump(data, f, indent=4)

    def create_component(self, seq_name, shot_name, template_json):
        subdirs = [
            "shots",
            "cache",
            "renders/3d",
            "renders/comp",
            "publish",
        ]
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

    def create_asset(self, args, template_json):
        asset_types = ["character", "environment", "prop", "rnd", "texture"]
        for asset_type in asset_types:
            value = args.get(asset_type, None)
            if value:
                paths = [
                    self.job_path / f"assets/{asset_type}/{value}",
                    self.job_path / f"cache/assets/{asset_type}/{value}",
                    self.job_path / f"renders/3d/assets/{asset_type}/{value}",
                    self.job_path / f"renders/comp/assets/{asset_type}/{value}",
                    self.job_path / f"publish/assets/{asset_type}/{value}",
                ]
                template = self.load_json(template_json)
                paths = [p for path in paths for p in self.resolve_path(path, template)]
                self.create_paths(paths)
