from pathlib import Path
import json


class ProjManager:
    def __init__(self, root_path, job_template):
        self.root_path = Path(root_path)
        self.job_template = job_template

    def resolve_path(self, base_path, structure):
        paths = []
        for key, value in structure.items():
            current_path = base_path / key
            if isinstance(value, dict) and value:
                paths += self.resolve_path(current_path, value)
            else:
                paths.append(current_path)

        return paths

    def create_job(self):
        with open(self.job_template, "r") as file:
            template = json.load(file)

        paths = self.resolve_path(self.job_path, template)

        for path in paths:
            path = Path(path)
            path.mkdir(parents=True, exist_ok=True)
            print(f"Created: {path}")

    def set_job(self, job_name):
        folders = [p.name for p in self.root_path.iterdir() if p.is_dir()]
        self.job_path = self.root_path / job_name
        if job_name in folders:
            print(f"Job path is set to {self.job_path}")
        else:
            self.create_job()
