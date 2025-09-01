from pathlib import Path
from getpass import getuser
import logging

from utils.domain import Job, Episode, Sequence, Shot, Asset
from utils.setman import SettingsManager
from utils.fman import FilesystemManager


class ProjectController:
    """
    Controller for creating and managing project directory structures.

    This class handles creation of jobs, episodes, sequences, shots, and assets,
    as well as updating the corresponding project settings.

    Attributes:
        root_path (Path): The root directory for all jobs.
        job (Job | None): The current job object.
        job_path (Path | None): Path to the current job directory.
        settings (SettingsManager | None): Manager for reading/writing job settings.
        fs (FilesystemManager): Manager for filesystem operations.
        subdirs (list[str]): Default subdirectory structure for jobs.
        asset_subdirs (list[str]): Default subdirectory structure for assets.
    """

    def __init__(self, root_path: Path, job: Job | None = None):
        """
        Initialize a ProjectController.

        Args:
            root_path (Path): Root directory where projects are stored.
            job (Job | None): Optional job to initialize immediately.
        """
        self.root_path = root_path
        self.set_job(job)
        self.fs = FilesystemManager()

        # Default directory structure for new jobs
        self.subdirs = ["cache", "renders/3d", "renders/comp", "publish"]

        # Default asset subdirectories
        self.asset_subdirs = list(map(lambda x: f"{x}/assets", self.subdirs))
        self.asset_subdirs.append("assets")

        logging.debug("Initialized ProjectController with root_path=%s", root_path)

    def set_job(self, job: Job | None = None) -> None:
        """
        Set the active job and load job templates/settings.

        Args:
            job (Job | None): The job to set as active.
        """
        if job is not None:
            self.job = job
            self.job_path = self.root_path / job.name
            self.settings = SettingsManager(self.job_path)

            # Locate templates
            this_folder = Path(__file__).parent
            temps = this_folder / ".." / ".." / "templates"

            # Load templates
            job_template = temps / "job_template.json"
            self.job_template = self.settings.load_json(job_template)

            component_template = temps / "component_template.json"
            self.component_template = self.settings.load_json(component_template)

            logging.debug("Set job: %s (path=%s)", job.name, self.job_path)

    def create_job(self) -> None:
        """
        Create a new job directory structure with optional episodic mode.
        """
        if self.job_path.exists():
            logging.debug("Job %s already exists at %s", self.job.name, self.job_path)
            return

        # Ensure correct top-level key in job template
        self.job_template.setdefault(
            "episodes" if self.job.episodic else "sequences", {}
        )
        logging.debug("Job template prepared for episodic=%s", self.job.episodic)

        # Append episodic or sequence subdir
        mode_dir = "episodes" if self.job.episodic else "sequences"
        self.subdirs.append(mode_dir)
        logging.debug("Added mode-specific subdir: %s", mode_dir)

        # Create filesystem paths
        paths = self.fs.resolve_paths(self.job_path, self.job_template)
        self.fs.create_paths(paths)
        logging.debug("Created job paths: %s", paths)

        # Save job metadata in settings
        self.settings.save(
            {
                "creator": getuser(),
                "job_name": self.job.name,
                "fps": self.job.fps,
                "episodic": self.job.episodic,
            }
        )
        logging.debug(
            "Saved job settings: job=%s, fps=%d, episodic=%s",
            self.job.name,
            self.job.fps,
            self.job.episodic,
        )

    def create_episode(self, episode: Episode) -> None:
        """
        Create an episode directory structure and update settings.

        Args:
            episode (Episode): The episode to create.
        """
        if not self.job.episodic:
            logging.debug(
                "Cannot create episode: job %s is not episodic", self.job.name
            )
            return

        base_paths = [self.job_path / subdir / episode.name for subdir in self.subdirs]
        self.fs.create_paths(base_paths)
        logging.debug("Created episode paths: %s", base_paths)

        # Update settings
        settings = self.settings.load()
        settings.setdefault("episodes", {})[episode.name] = {}
        self.settings.save(settings)
        logging.debug("Updated settings with new episode: %s", episode.name)

    def create_sequence(
        self, sequence: Sequence, episode: Episode | None = None
    ) -> None:
        """
        Create a sequence directory structure and update settings.

        Args:
            sequence (Sequence): The sequence to create.
            episode (Episode | None): The parent episode, if episodic.
        """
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
        logging.debug("Created sequence paths: %s", base_paths)

        # Update settings
        settings = self.settings.load()
        if episode:
            settings.setdefault("episodes", {}).setdefault(episode.name, {})[
                sequence.name
            ] = {}
            logging.debug(
                "Added sequence %s under episode %s", sequence.name, episode.name
            )
        else:
            settings.setdefault("sequences", {})[sequence.name] = {}
            logging.debug("Added sequence %s under job root", sequence.name)

        self.settings.save(settings)

    def create_shot(
        self, shot: Shot, sequence: Sequence, episode: Episode | None = None
    ) -> None:
        """
        Create a new shot directory structure and update the project settings.

        Args:
            shot (Shot): The shot to create.
            sequence (Sequence): Parent sequence of the shot.
            episode (Episode | None): Parent episode, if episodic.
        """
        # Build shot paths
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
        logging.debug("Base shot paths: %s", base_paths)

        # Expand paths using component template
        resolved_paths = [
            resolved_path
            for base in base_paths
            for resolved_path in self.fs.resolve_paths(base, self.component_template)
        ]
        self.fs.create_paths(resolved_paths)
        logging.debug("Created resolved shot paths: %s", resolved_paths)

        # Update settings
        settings = self.settings.load()
        if episode:
            target_dict = settings["episodes"][episode.name][sequence.name]
        else:
            target_dict = settings["sequences"][sequence.name]

        target_dict[shot.name] = {"frange": shot.frange}
        target_dict[shot.name].setdefault("leaf", True)

        self.settings.save(settings)
        logging.debug("Updated settings with new shot: %s", shot.name)

    def create_asset(self, asset: Asset) -> None:
        """
        Create an asset directory structure and update settings.

        Args:
            asset (Asset): The asset to create.
        """
        # Generate asset paths
        base_paths = [
            resolved
            for base in self.asset_subdirs
            for resolved in self.fs.resolve_paths(
                self.job_path / f"{base}/{asset.type}/{asset.name}",
                self.component_template,
            )
        ]
        self.fs.create_paths(base_paths)
        logging.debug("Created asset paths: %s", base_paths)

        # Update settings
        settings = self.settings.load()
        settings.setdefault("assets", {}).setdefault(asset.type, {})[asset.name] = {
            "frange": asset.frange
        }
        settings["assets"][asset.type][asset.name].setdefault("leaf", True)

        self.settings.save(settings)
        logging.debug(
            "Updated settings with new asset: %s (%s)", asset.name, asset.type
        )

    def get_valid_projects(self) -> list[str]:
        """
        Get list of valid projects with settings files.

        Returns:
            list[str]: Names of valid projects.
        """

        def has_settings_file(path: Path) -> bool:
            try:
                return (path / ".settings.json").is_file()
            except PermissionError:
                logging.debug("Permission denied when checking settings for %s", path)
                return False

        valid_projects = [
            x.name
            for x in sorted(self.root_path.iterdir(), key=lambda x: str(x).lower())
            if x.is_dir() and has_settings_file(x)
        ]
        logging.debug("Found valid projects: %s", valid_projects)
        return valid_projects
