from pathlib import Path
from getpass import getuser
import logging

from utils.domain import Job, Episode, Sequence, Shot, Asset
from utils.setman import SettingsManager
from utils.fman import FilesystemManager


class ProjectController:
    def __init__(self, root_path: Path, job: Job | None = None):
        self.root_path = root_path
        self.set_job(job)
        self.fs = FilesystemManager()

        self.subdirs = ["cache", "renders/3d", "renders/comp", "publish"]
        self.asset_subdirs = list(map(lambda x: f"{x}/assets", self.subdirs))
        self.asset_subdirs.append("assets")

    def set_job(self, job: Job | None = None) -> None:
        """Initialize Job"""
        if job is not None:
            self.job = job
            self.job_path = self.root_path / job.name
            self.settings = SettingsManager(self.job_path)

            this_folder = Path(__file__).parent
            temps = this_folder / ".." / ".." / "templates"

            job_template = temps / "job_template.json"
            self.job_template = self.settings.load_json(job_template)

            component_template = temps / "component_template.json"
            self.component_template = self.settings.load_json(component_template)
            logging.info("Current job: %s", job.name)

    def create_job(self) -> None:
        """
        Create a new job directory structure with optional episodic mode.
        """
        if self.job_path.exists():
            # Log the problem first
            logging.error("Job %s already exists at %s", self.job.name, self.job_path)
            # exit process
            return

        self.job_template.setdefault(
            "episodes" if self.job.episodic else "sequences", {}
        )

        # Append 'episodes' or 'sequences' to subdirs
        self.subdirs.append("episodes" if self.job.episodic else "sequences")

        # Resolve and create paths
        paths = self.fs.resolve_paths(self.job_path, self.job_template)
        self.fs.create_paths(paths)

        # Save job settings
        self.settings.save(
            {
                "creator": getuser(),
                "job_name": self.job.name,
                "fps": self.job.fps,
                "episodic": self.job.episodic,
            }
        )

        logging.info(
            "Successfully created job %s (Fps=%d) (episodic=%s)",
            self.job.name,
            self.job.fps,
            self.job.episodic,
        )

    def create_episode(self, episode: Episode) -> None:
        """Create an episode directory structure and update settings."""
        if not self.job.episodic:
            logging.error("Job %s is not an episodic")
            return

        base_paths = [self.job_path / subdir / episode.name for subdir in self.subdirs]
        self.fs.create_paths(base_paths)

        # Update settings
        settings = self.settings.load()
        settings.setdefault("episodes", {})[episode.name] = {}
        self.settings.save(settings)

    def create_sequence(
        self, sequence: Sequence, episode: Episode | None = None
    ) -> None:
        """Create a sequence directory structure and update settings."""
        if episode:
            base_paths = [
                self.job_path / subdir / episode.name / sequence.name
                for subdir in self.subdirs
            ]
        else:
            base_paths = [
                self.job_path / subdir / sequence.name for subdir in self.subdirs
            ]

        self.fs.create_paths(base_paths)

        # Update settings
        settings = self.settings.load()
        if episode:
            settings.setdefault("episodes", {}).setdefault(episode.name, {})[
                sequence.name
            ] = {}
        else:
            settings.setdefault("sequences", {})[sequence.name] = {}

        self.settings.save(settings)

    def create_shot(
        self, shot: Shot, sequence: Sequence, episode: Episode | None = None
    ) -> None:
        """Create a new shot directory structure and update the project settings."""
        # Build base shot paths for all subdirectories
        if episode:
            base_paths = [
                self.job_path / subdir / episode.name / sequence.name / shot.name
                for subdir in self.subdirs
            ]
        else:
            base_paths = [
                self.job_path / subdir / sequence.name / shot.name
                for subdir in self.subdirs
            ]

        # Resolve paths
        resolved_paths = [
            resolved_path
            for base in base_paths
            for resolved_path in self.fs.resolve_paths(base, self.component_template)
        ]

        # Create the physical directories
        self.fs.create_paths(resolved_paths)

        # Update settings.json with the new shot info
        settings = self.settings.load()

        if episode:
            target_dict = settings["episodes"][episode.name][sequence.name]
        else:
            target_dict = settings["sequences"][sequence.name]

        target_dict[shot.name] = {"frange": shot.frange}
        target_dict[shot.name].setdefault("leaf", True)

        # Save updated settings
        self.settings.save(settings)

    def create_asset(self, asset: Asset) -> None:
        """Create an asset directory structure and update settings."""
        # Generate all paths
        base_paths = [
            resolved
            for base in self.asset_subdirs
            for resolved in self.fs.resolve_paths(
                self.job_path / f"{base}/{asset.type}/{asset.name}",
                self.component_template,
            )
        ]
        self.fs.create_paths(base_paths)

        # Update settings
        settings = self.settings.load()
        settings.setdefault("assets", {}).setdefault(asset.type, {})[asset.name] = {
            "frange": asset.frange
        }
        settings["assets"][asset.type][asset.name].setdefault("leaf", True)
        self.settings.save(settings)

    def get_valid_projects(self) -> list[str]:
        """Get list of valid projects with settings files."""

        def has_settings_file(path: Path) -> bool:
            try:
                return (path / ".settings.json").is_file()
            except PermissionError:
                return False

        return [
            x.name
            for x in sorted(self.root_path.iterdir(), key=lambda x: str(x).lower())
            if x.is_dir() and has_settings_file(x)
        ]
