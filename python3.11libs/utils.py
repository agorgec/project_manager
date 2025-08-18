"""
ProjectCreator — a utility class for creating structured project directories
and updating a JSON-based project settings file.

This module is intended for managing VFX/animation project folder structures.
It supports jobs, episodes, sequences, shots, and assets, based on a JSON
template describing the directory layout.

Main Features:
    - Load and save JSON settings
    - Create folder structures recursively from templates
    - Maintain project metadata in a settings.json file
"""

from pathlib import Path
from getpass import getuser
import json


class ProjectCreator:
    """
    A utility for creating project directories and managing their metadata.

    Attributes:
        root_path (Path): Root directory for all projects.
        job_path (Path | None): Path to the currently active job.
        job_name (str | None): Name of the active job.
        is_episodic (bool): Whether the current project is episodic.
        subdirs (list[str]): Default subdirectories for sequences/shots.
    """

    def __init__(self, root_path: str):
        self.root_path = Path(root_path)
        self.job_path: Path | None = None
        self.job_name: str | None = None
        self.is_episodic = False
        self.subdirs = [
            "cache",
            "renders/3d",
            "renders/comp",
            "publish",
        ]

    # ---------------- Utility helpers ----------------
    def load_json(self, path: str | Path) -> dict:
        """Load a JSON file into a Python dictionary."""
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)

    def save_json(self, path: str | Path, data: dict) -> None:
        """Save a dictionary to a JSON file."""
        with open(path, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=4)

    def get_settings(self) -> dict:
        """Load the current job's settings.json."""
        return self.load_json(self.job_path / "settings.json")

    def save_settings(self, settings: dict) -> None:
        """Save the given settings dictionary to settings.json."""
        self.save_json(self.job_path / "settings.json", settings)

    def resolve_path(self, base_path: Path, structure: dict) -> list[Path]:
        """
        Recursively convert a nested directory dictionary into a list of paths.

        Args:
            base_path (Path): The base directory path.
            structure (dict): Nested dictionary describing folders.

        Returns:
            list[Path]: All resolved directory paths.
        """
        paths = []
        for key, value in structure.items():
            current = base_path / key
            if isinstance(value, dict) and value:
                paths.extend(self.resolve_path(current, value))
            else:
                paths.append(current)
        return paths

    def create_paths(self, paths: list[Path]) -> None:
        """Create a list of directories if they do not already exist."""
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)
            print(f"Created: {path}")

    # ---------------- Main API ----------------
    def create_job(
        self, template_json: str | Path, fps: int, episodic: bool = False
    ) -> None:
        """
        Create a new job folder structure based on a JSON template.

        Args:
            template_json (str | Path): Path to template JSON file.
            fps (int): Frames per second for the project.
            episodic (bool): Whether the project has episodes.

        Raises:
            ValueError: If job_name is not set.
            FileExistsError: If the job already exists.
        """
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

    def create_episode(self, ep_name: str) -> None:
        """Create an episode directory structure and update settings."""
        if not self.job_path:
            raise ValueError("No job created yet.")

        base_paths = [self.job_path / subdir / ep_name for subdir in self.subdirs]
        self.create_paths(base_paths)

        settings = self.get_settings()
        settings.setdefault("episodes", {})[ep_name] = {}
        self.save_settings(settings)

    def create_asset(
        self, args: tuple[str, str], frange: tuple, template_json: str | Path
    ) -> None:
        """Create an asset directory structure and update settings."""
        if not self.job_path:
            raise ValueError("No job created yet.")

        asset_type, value = args
        if not value:
            return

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

    def create_sequence(self, seq_name: str, ep_name: str | None = None) -> None:
        """Create a sequence directory structure and update settings."""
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
            settings.setdefault("episodes", {}).setdefault(ep_name, {})[seq_name] = {}
        else:
            settings.setdefault("sequences", {})[seq_name] = {}

        self.save_settings(settings)

    def create_shot(
        self,
        seq_name: str,
        shot_name: str,
        frange: tuple,
        template_json: str,
        ep_name: str | None = None,
    ) -> None:
        """
        Create a new shot directory structure and update the project settings.

        Args:
            seq_name (str): The sequence name.
            shot_name (str): The shot name.
            frange (tuple): Frame range for the shot, e.g., (1001, 1100).
            template_json (str): Path to the JSON file containing the directory template.
            ep_name (str | None): Optional episode name. If provided, the shot is created
                                under that episode; otherwise, it's created under sequences.

        Raises:
            ValueError: If no job has been created yet (`self.job_path` is not set).
        """
        if not self.job_path:
            raise ValueError("No Job created yet")

        # Build base shot paths for all subdirectories
        if ep_name:
            base_paths = [
                self.job_path / subdir / ep_name / seq_name / shot_name
                for subdir in self.subdirs
            ]
        else:
            base_paths = [
                self.job_path / subdir / seq_name / shot_name for subdir in self.subdirs
            ]

        # Load template and resolve paths
        template = self.load_json(template_json)
        resolved_paths = [
            resolved_path
            for base in base_paths
            for resolved_path in self.resolve_path(base, template)
        ]

        # Create the physical directories
        self.create_paths(resolved_paths)

        # Update settings.json with the new shot info
        settings = self.get_settings()

        target_dict = (
            settings["episodes"][ep_name][seq_name]
            if ep_name
            else settings["sequences"][seq_name]
        )
        target_dict[shot_name] = {"frange": frange}
        target_dict[shot_name].setdefault("leaf", True)

        # Save updated settings
        self.save_settings(settings)
