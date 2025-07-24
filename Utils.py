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
            template = json.load(file)
        return template

    def create_paths(self, paths):
        for path in paths:
            if not Path(path).exists():
                Path(path).mkdir(parents=True)
                print(f"Created: {path}")

    def create_job(self, job_name, template_json):
        folders = [p.name for p in self.root_path.iterdir() if p.is_dir()]

        self.job_name = job_name
        self.job_path = self.root_path / self.job_name

        if job_name not in folders:
            template_dict = self.load_json(template_json)
            paths = self.resolve_path(self.job_path, template_dict)
            self.create_paths(paths)

    def create_component(self, seq_name, shot_name=None, template_json=None):
        paths = [
            self.job_path / f"shots/{seq_name}",
            self.job_path / f"cache/{seq_name}",
            self.job_path / f"renders/3d/{seq_name}",
            self.job_path / f"renders/comp/{seq_name}",
            self.job_path / f"publish/{seq_name}",
        ]

        if seq_name and shot_name:
            paths = [path / shot_name for path in paths]
            if template_json:
                template_dict = self.load_json(template_json)
                paths = [
                    p for path in paths for p in self.resolve_path(path, template_dict)
                ]

        self.create_paths(paths)

    def create_asset(self, args, template_json):
        asset_types = ("character", "environment", "prop", "rnd", "texture")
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
                template_dict = self.load_json(template_json)
                paths = [
                    p for path in paths for p in self.resolve_path(path, template_dict)
                ]
                self.create_paths(paths)
