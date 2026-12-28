from pathlib import Path
from datetime import datetime
from getpass import getuser
import logging
import re
import shutil

from utils.domain import Job, Episode, Sequence, Shot, Asset, Set
from utils.setman import SettingsManager
from utils.fman import FilesystemManager
from utils.usdproject import USDProject, sets, linked_set


# Names become folder names, so only allow a safe subset: must start with a
# letter or digit (no ".", "..", hidden folders or empty names).
NAME_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_]*"
_NAME_RE = re.compile(rf"^{NAME_PATTERN}$")

# Keys inside a settings node that hold metadata rather than children.
# "env" is the set link of jobs made before sets existed (migrated on load)
META_KEYS = ("resolved_paths", "user_role", "frange", "leaf", "set", "env")

# Item names that would be read as metadata of the node they are stored in
RESERVED_NAMES = {*META_KEYS, "publish_only"}

ARCHIVE_DIR = "_archive"

# Folders of the per-item mirrors that older jobs have besides the work tree,
# e.g. cache/sq010/sh010 and cache/assets/prop/chair
_MIRRORS = (("cache",), ("renders", "3d"), ("renders", "comp"), ("publish",))


def validate_name(name: str, what: str = "name") -> str:
    """
    Return `name` if it is a safe folder name, otherwise raise ValueError.
    """
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise ValueError(
            f"Invalid {what} {name!r}: use letters, digits and underscores, "
            "starting with a letter or digit."
        )
    return name


def validate_item_name(name: str, what: str = "name") -> str:
    """validate_name for items stored in the settings (episodes, sequences,
    shots, sets, asset types): also refuses the settings' own keys."""
    validate_name(name, what)
    if name in RESERVED_NAMES:
        raise ValueError(f"Invalid {what} {name!r}: the launcher uses that word itself; "
                         "pick another name.")
    return name


def validate_asset_name(name: str, what: str = "asset name") -> str:
    """validate_item_name for assets, whose name is also their USD root prim:
    prim names cannot start with a digit."""
    validate_item_name(name, what)
    if name[0].isdigit():
        raise ValueError(f"Invalid {what} {name!r}: USD prim names cannot start with a "
                         "digit; start it with a letter.")
    return name


def is_publish_only(node) -> bool:
    """True for a settings node the launcher's tree hides: an asset made by a
    Houdini multi-asset publish (publish_only), or an asset type holding
    only such assets."""
    if not isinstance(node, dict):
        return False
    if node.get("user_role") == "asset":
        return bool(node.get("publish_only"))
    if node.get("user_role") == "asset_type":
        assets = [v for v in node.values()
                  if isinstance(v, dict) and v.get("user_role") == "asset"]
        return bool(assets) and all(a.get("publish_only") for a in assets)
    return False


class ProjectController:
    """
    Controller for creating and managing project directory structures.

    This class handles creation of jobs, episodes, sequences, shots, and assets,
    as well as updating the corresponding project settings.

    Attributes:
        root_path (Path): The root directory for all jobs.
        job (Job | None): The current job object.
        job_path (Path | None): Path to the current job directory.
        sm (SettingsManager | None): Manager for reading/writing job settings.
        settings (dict): Last known settings of the current job.
        fs (FilesystemManager): Manager for filesystem operations.
        subdirs (list[str]): Extra folders mirrored for each shot-tree item (none).
        asset_subdirs (list[str]): Folders that hold the asset tree.
    """

    def __init__(self, root_path: Path, job: Job | None = None):
        """
        Initialize a ProjectController.

        Args:
            root_path (Path): Root directory where projects are stored.
            job (Job | None): Optional job to initialize immediately.
        """
        self.root_path = Path(root_path)
        self.job: Job | None = None
        self.job_path: Path | None = None
        self.sm: SettingsManager | None = None
        self.settings: dict = {}
        self.job_template: dict = {}
        self.component_template: dict = {}
        self.asset_template: dict = {}
        self.set_template: dict = {}
        self.fs = FilesystemManager()

        # Only the work tree is made per episode/sequence/shot, asset and
        # set: publish/usd (Shot Builder), publish/assets (Component Builder),
        # render/ and cache/ are filled per unit by the tools that write them.
        # Jobs made before this keep their old cache/renders/publish mirrors.
        self.subdirs: list[str] = []

        # Asset work folders (assets/<type>/<name>/<task>)
        self.asset_subdirs = ["assets"]

        # Set work folders (sets/<name>/<task>)
        self.set_subdirs = ["sets"]

        self.set_job(job)
        logging.debug("Initialized ProjectController with root_path=%s", root_path)

    # ------------------------------------------------------------------
    # Job
    # ------------------------------------------------------------------
    def set_job(self, job: Job | None = None) -> None:
        """
        Set the active job and load job templates/settings.

        Args:
            job (Job | None): The job to set as active.
        """
        if job is None:
            return

        if not job.name or Path(job.name).name != job.name or job.name in (".", ".."):
            raise ValueError(f"Invalid project name {job.name!r}.")
        self.job = job
        self.job_path = self.root_path / job.name
        self.sm = SettingsManager(self.job_path)
        self.settings = self.sm.load()

        # Locate templates
        temps = Path(__file__).parent / ".." / ".." / "templates"
        self.job_template = self.sm.load_json(temps / "job_template.json")
        self.component_template = self.sm.load_json(
            temps / "component_template.json"
        )
        # Assets have their own tasks (model first); shots and sequences keep
        # component_template, which also defines Shot Builder's department layers
        asset_template = temps / "asset_template.json"
        self.asset_template = (
            self.sm.load_json(asset_template)
            if asset_template.exists()
            else dict(self.component_template)
        )
        # Sets are assembled (layout) and lit (lighting) only
        set_template = temps / "set_template.json"
        self.set_template = (
            self.sm.load_json(set_template)
            if set_template.exists()
            else {"layout": {}, "lighting": {}}
        )

        logging.debug("Set job: %s (path=%s)", job.name, self.job_path)
        if self.settings:
            try:
                self.migrate_env_links()
            except Exception:
                logging.exception("Could not move environment links to sets")

    def _require_job(self) -> None:
        if self.job is None or self.sm is None:
            raise RuntimeError("No project is selected.")

    @property
    def mode_dir(self) -> str:
        """Top-level folder for the shot tree: 'episodes' or 'sequences'."""
        return "episodes" if self.job and self.job.episodic else "sequences"

    @property
    def unit_subdirs(self) -> list[str]:
        """Subdirectories mirrored for each episode/sequence/shot of this job."""
        return self.subdirs + [self.mode_dir]

    def create_job(self) -> None:
        """
        Create a new job directory structure with optional episodic mode.
        """
        self._require_job()
        validate_name(self.job.name, "project name")
        if self.job_path.exists():
            raise FileExistsError(f"Project '{self.job.name}' already exists.")

        # Ensure correct top-level key in job template (copy, don't mutate)
        template = dict(self.job_template)
        template.setdefault(self.mode_dir, {})

        paths = self.fs.resolve_paths(self.job_path, template)
        self.fs.create_paths(paths)
        logging.debug("Created job paths: %s", paths)

        with self.sm.locked() as settings:
            settings.update(
                {
                    "creator": getuser(),
                    "job_name": self.job.name,
                    "fps": self.job.fps,
                    "episodic": self.job.episodic,
                    "up_axis": self.job.up_axis,
                    "meters_per_unit": self.job.meters_per_unit,
                }
            )
            self.settings = settings
        logging.debug("Saved job settings for %s", self.job.name)

        self.sync_usd_project()

    # ------------------------------------------------------------------
    # Episodes / sequences / shots / assets
    # ------------------------------------------------------------------
    def create_episode(self, episode: Episode) -> None:
        """
        Create an episode directory structure and update settings.

        Args:
            episode (Episode): The episode to create.
        """
        self._require_job()
        validate_item_name(episode.name, "episode name")
        if not self.job.episodic:
            raise ValueError(f"Project '{self.job.name}' is not episodic.")

        with self.sm.locked() as settings:
            episodes = settings.setdefault("episodes", {})
            if episode.name in episodes:
                raise FileExistsError(f"Episode '{episode.name}' already exists.")

            resolved_paths = [
                self.job_path / subdir / episode.name for subdir in self.unit_subdirs
            ]
            self.fs.create_paths(resolved_paths)

            episodes[episode.name] = {
                "resolved_paths": [str(path) for path in resolved_paths],
                "user_role": "episode",
            }
            self.settings = settings
        logging.debug("Created episode: %s", episode.name)

        self.sync_usd_project()

    def create_sequence(
        self, sequence: Sequence, episode: Episode | None = None
    ) -> None:
        """
        Create a sequence directory structure and update settings.

        Args:
            sequence (Sequence): The sequence to create.
            episode (Episode | None): The parent episode, if episodic.
        """
        self._require_job()
        validate_item_name(sequence.name, "sequence name")
        if self.job.episodic and not episode:
            raise ValueError("Select an episode before creating a sequence.")

        with self.sm.locked() as settings:
            if episode:
                parent = settings.setdefault("episodes", {}).get(episode.name)
                if parent is None:
                    raise KeyError(f"Episode '{episode.name}' does not exist.")
                rel = Path(episode.name) / sequence.name
            else:
                parent = settings.setdefault("sequences", {})
                rel = Path(sequence.name)

            if sequence.name in parent:
                raise FileExistsError(f"Sequence '{sequence.name}' already exists.")
            self._check_set(settings, getattr(sequence, "set_name", None))

            resolved_paths = [self.job_path / subdir / rel for subdir in self.unit_subdirs]
            self.fs.create_paths(resolved_paths)

            parent[sequence.name] = {
                "resolved_paths": [str(path) for path in resolved_paths],
                "user_role": "sequence",
            }
            if getattr(sequence, "set_name", None):
                parent[sequence.name]["set"] = sequence.set_name
            self.settings = settings
        logging.debug("Created sequence: %s", rel)

        # Sequence-level tasks (multi-shot lighting/fx...) get the same
        # department folders as a shot
        self.ensure_sequence_tasks(rel)

        self.sync_usd_project()

    def create_shot(
        self, shot: Shot, sequence: Sequence, episode: Episode | None = None
    ) -> None:
        """
        Create a new shot directory structure and update the project settings.

        Args:
            shot (Shot): The shot to create.
            sequence (Sequence): Parent sequence of the shot.
            episode (Episode | None): Parent episode, if episodic.

        Raises:
            FileExistsError: If the shot already exists (its version
                history would otherwise be overwritten).
        """
        self._require_job()
        validate_item_name(shot.name, "shot name")
        if shot.name in self.component_template:
            # Sequence task folders (e.g. sq010/lighting) sit next to the shots
            raise ValueError(
                f"Shot name {shot.name!r} is a task name; pick another name."
            )
        _validate_frange(shot.frange)

        with self.sm.locked() as settings:
            if episode:
                parent = (
                    settings.get("episodes", {})
                    .get(episode.name, {})
                    .get(sequence.name)
                )
                rel = Path(episode.name) / sequence.name / shot.name
            else:
                parent = settings.get("sequences", {}).get(sequence.name)
                rel = Path(sequence.name) / shot.name

            if parent is None:
                raise KeyError(f"Sequence '{sequence.name}' does not exist.")
            if shot.name in parent:
                raise FileExistsError(f"Shot '{shot.name}' already exists.")
            self._check_set(settings, getattr(shot, "set_name", None))
            if getattr(shot, "set_name", None) and shot.set_name == linked_set(parent):
                # Same set as the sequence: the shot inherits it
                shot.set_name = None

            base_paths = [self.job_path / subdir / rel for subdir in self.unit_subdirs]
            resolved_paths = [
                resolved_path
                for base in base_paths
                for resolved_path in self.fs.resolve_paths(
                    base, self.component_template
                )
            ]
            self.fs.create_paths(resolved_paths)

            parent[shot.name] = {
                "frange": list(shot.frange),
                "resolved_paths": [str(path) for path in resolved_paths],
                "user_role": "shot",
                "leaf": True,
            }
            if getattr(shot, "set_name", None):
                parent[shot.name]["set"] = shot.set_name
            self.settings = settings
        logging.debug("Created shot: %s", rel)

        self.sync_usd_project()

    # ------------------------------------------------------------------
    # Sets (Shot Builder set units)
    # ------------------------------------------------------------------
    def sets(self) -> list[str]:
        """Names of this job's sets."""
        return sets(self.settings or {})

    @staticmethod
    def _check_set(settings: dict, set_name: str | None) -> None:
        if set_name and set_name not in sets(settings):
            raise ValueError(f"{set_name!r} is not a set of this project.")

    def _add_set(self, settings: dict, name: str) -> list[Path]:
        """Create a set's task folders and its settings entry (inside a lock)."""
        resolved_paths = [
            path
            for base in self.set_subdirs
            for path in self.fs.resolve_paths(self.job_path / base / name, self.set_template)
        ]
        self.fs.create_paths(resolved_paths)
        settings.setdefault("sets", {})[name] = {
            "resolved_paths": [str(path) for path in resolved_paths],
            "user_role": "set",
            "leaf": True,
        }
        return resolved_paths

    def create_set(self, set_: Set) -> None:
        """
        Create a set (a location shots happen in, e.g. "forest_clearing"):
        sets/<name>/<task> folders for layout and lighting, and its settings
        entry. Houdini's Shot Builder sync makes it a set unit.

        Raises:
            FileExistsError: If the set already exists.
        """
        self._require_job()
        validate_item_name(set_.name, "set name")
        with self.sm.locked() as settings:
            if set_.name in settings.get("sets", {}):
                raise FileExistsError(f"Set '{set_.name}' already exists.")
            self._add_set(settings, set_.name)
            self.settings = settings
        logging.debug("Created set: %s", set_.name)

        self.sync_usd_project()

    def ensure_set_tasks(self, name: str) -> list[Path]:
        """
        Create a set's missing task folders from set_template.json.

        Returns:
            list[Path]: The folders that were created.
        """
        self._require_job()
        paths = [
            path
            for base in self.set_subdirs
            for path in self.fs.resolve_paths(self.job_path / base / name, self.set_template)
        ]
        missing = [path for path in paths if not path.exists()]
        if missing:
            self.fs.create_paths(missing)
            logging.debug("Created set task folders: %s", missing)
        return missing

    def assign_set(self, key_path, set_name: str | None) -> None:
        """
        Set (or clear, with None) the set of a sequence or shot.

        A sequence's set is shared by all its shots; a shot's is layered on
        top of its sequence's. Houdini's Shot Builder sync picks the change
        up on the next launch (one new unit version is written).

        Args:
            key_path: Settings key path, e.g. ("sequences", "sq010").
            set_name: Set name, or None to clear it.
        """
        self._require_job()
        key_path = tuple(key_path)
        with self.sm.locked() as settings:
            node = _get_node(settings, key_path)
            if not isinstance(node, dict) or node.get("user_role") not in (
                "sequence",
                "shot",
            ):
                raise KeyError(f"{'/'.join(key_path)} is not a sequence or shot.")
            self._check_set(settings, set_name)
            if any(isinstance(node.get(k), dict) for k in ("set", "env")):
                raise ValueError(f"{'/'.join(key_path)} has a shot named 'set' or 'env', which "
                                 "hides its set link. Omit that shot and make it under another name.")
            node.pop("env", None)
            if node.get("user_role") == "shot" and set_name:
                parent = _get_node(settings, key_path[:-1]) or {}
                if set_name == linked_set(parent):
                    # Same set as the sequence: the shot inherits it
                    logging.debug("%s inherits set %s from its sequence",
                                  "/".join(key_path), set_name)
                    set_name = None
            if set_name:
                node["set"] = set_name
            else:
                node.pop("set", None)
            if node.get("user_role") == "sequence" and set_name:
                # Shot overrides now equal to the sequence's set become inherits
                for shot_name, shot in _role_children(node, "shot"):
                    if linked_set(shot) == set_name:
                        shot.pop("set", None)
                        shot.pop("env", None)
                        logging.info("Shot %s now inherits set %s from its sequence",
                                     shot_name, set_name)
            self.settings = settings
        logging.debug("Set of %s set to %s", "/".join(key_path), set_name)

    def migrate_env_links(self) -> list[str]:
        """
        Move sequence/shot links from environment assets ("env", used before
        sets existed) to sets of the same name, creating those sets (folders
        and settings) when missing. The environment assets stay as assets.
        Nothing is written when there is nothing to move.

        Returns:
            list[str]: The sets that were created.
        """
        def linked_nodes(settings: dict):
            groups = (
                [ep for _, ep in _role_children(settings.get("episodes", {}), "episode")]
                if settings.get("episodic")
                else [settings.get("sequences", {})]
            )
            for group in groups:
                for _, seq in _role_children(group, "sequence"):
                    yield seq
                    for _, shot in _role_children(seq, "shot"):
                        yield shot

        if not any(isinstance(node.get("env"), str) for node in linked_nodes(self.settings or {})):
            return []

        created = []
        with self.sm.locked() as settings:
            for node in linked_nodes(settings):
                if not isinstance(node.get("env"), str):
                    continue                 # none, or a shot named "env"
                env = node.pop("env")
                if not env:
                    continue
                name = linked_set(node) or env
                node["set"] = name
                if name not in settings.get("sets", {}):
                    validate_name(name, "set name")
                    self._add_set(settings, name)
                    created.append(name)
            self.settings = settings
        logging.info("Moved environment links to sets; new sets: %s", created)
        self.sync_usd_project()
        return created

    def ensure_sequence_tasks(self, sequence_rel) -> list[Path]:
        """
        Create the department (task) folders of a sequence, the same ones a
        shot gets from component_template.json, e.g. sequences/sq010/lighting
        and publish/sq010/lighting. Missing folders only, so it is safe to
        call for sequences made before sequence tasks existed.

        Args:
            sequence_rel: Sequence path below the episodes/sequences folder,
                e.g. "sq010" or "ep01/sq010".

        Returns:
            list[Path]: The folders that were created.
        """
        self._require_job()
        base_paths = [
            self.job_path / subdir / Path(sequence_rel) for subdir in self.unit_subdirs
        ]
        paths = [
            path
            for base in base_paths
            for path in self.fs.resolve_paths(base, self.component_template)
        ]
        missing = [path for path in paths if not path.exists()]
        if missing:
            self.fs.create_paths(missing)
            logging.debug("Created sequence task folders: %s", missing)
        return missing

    def ensure_asset_tasks(self, asset_type: str, name: str) -> list[Path]:
        """
        Create an asset's missing task folders from asset_template.json, e.g.
        the model folders of assets made before the model task existed.

        Returns:
            list[Path]: The folders that were created.
        """
        self._require_job()
        paths = [
            path
            for base in self.asset_subdirs
            for path in self.fs.resolve_paths(
                self.job_path / base / asset_type / name, self.asset_template
            )
        ]
        missing = [path for path in paths if not path.exists()]
        if missing:
            self.fs.create_paths(missing)
            logging.debug("Created asset task folders: %s", missing)
        return missing

    def create_asset(self, asset: Asset, publish_only: bool = False) -> None:
        """
        Create an asset directory structure and update settings.

        Args:
            asset (Asset): The asset to create.
            publish_only (bool): Only register it (settings, so the Library and
                Shot Builder know it): no work folders, and the launcher's
                tree does not list it. Made by Houdini multi-asset publishes.
                Creating it again normally makes it a launcher asset.

        Raises:
            FileExistsError: If the asset already exists.
        """
        self._require_job()
        asset_type = validate_item_name(asset.type.lower(), "asset type")
        validate_asset_name(asset.name)
        _validate_frange(asset.frange)

        with self.sm.locked() as settings:
            type_dict = settings.setdefault("assets", {}).setdefault(
                asset_type, {"user_role": "asset_type"}
            )
            existing = type_dict.get(asset.name)
            promote = isinstance(existing, dict) and existing.get("publish_only") \
                and not publish_only
            if existing is not None and not promote:
                raise FileExistsError(
                    f"Asset '{asset_type}/{asset.name}' already exists."
                )

            resolved_paths = [] if publish_only else [
                resolved
                for base in self.asset_subdirs
                for resolved in self.fs.resolve_paths(
                    self.job_path / base / asset_type / asset.name,
                    self.asset_template,
                )
            ]
            if resolved_paths:
                self.fs.create_paths(resolved_paths)

            node = dict(existing) if promote else {}
            node.pop("publish_only", None)
            node.update({
                "frange": list(asset.frange),
                "resolved_paths": [str(path) for path in resolved_paths],
                "user_role": "asset",
                "leaf": True,
            })
            if publish_only:
                node["publish_only"] = True
            type_dict[asset.name] = node
            self.settings = settings
        logging.debug("Created asset: %s/%s%s", asset_type, asset.name,
                      " (publish only)" if publish_only else "")

        self.sync_usd_project()

    def get_valid_projects(self) -> list[str]:
        """
        Get list of valid projects with settings files.

        Returns:
            list[str]: Names of valid projects.
        """

        def has_settings_file(path: Path) -> bool:
            try:
                return path.is_dir() and (path / ".settings.json").is_file()
            except PermissionError:
                logging.debug("Permission denied when checking settings for %s", path)
                return False

        try:
            entries = sorted(self.root_path.iterdir(), key=lambda x: str(x).lower())
        except OSError as e:
            logging.error("Cannot list projects in %s: %s", self.root_path, e)
            return []

        valid_projects = [x.name for x in entries if has_settings_file(x)]
        logging.debug("Found valid projects: %s", valid_projects)
        return valid_projects

    # ------------------------------------------------------------------
    # Omit
    # ------------------------------------------------------------------
    def omit(self, key_path: list[str] | tuple[str, ...]) -> Path | None:
        """
        Remove a component from the project and archive its folders.

        Folders are moved (not deleted) to
        `<job>/_archive/<timestamp>_<user>/<original relative path>`, so an
        omit can be undone by moving them back.

        Args:
            key_path: Full key path of the component in the settings, e.g.
                ("sequences", "sq010", "sh010") or ("assets", "prop", "chair").
                Using the full path (not just the name) means items with the
                same name in different places are never confused.

        Returns:
            Path | None: The archive folder used, or None if nothing moved.
        """
        self._require_job()
        key_path = tuple(key_path)
        if len(key_path) < 2:
            raise ValueError(f"Refusing to omit top-level key {key_path!r}.")

        job_root = self.job_path.resolve()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        archive_root = self.job_path / ARCHIVE_DIR / f"{stamp}_{getuser()}"
        moved_any = False

        with self.sm.locked() as settings:
            parent = _get_node(settings, key_path[:-1])
            name = key_path[-1]
            if not isinstance(parent, dict) or name not in parent:
                raise KeyError(f"{'/'.join(key_path)} not found in settings.")
            node = parent[name]

            # Shallowest first: once a parent folder is archived, its
            # children's folders are gone and are skipped below.
            all_paths = sorted(
                set(_collect_resolved_paths(node)), key=lambda p: len(Path(p).parts)
            )
            for path_str in all_paths:
                path = _path_in_job(path_str, key_path, job_root)
                if not path.is_dir():
                    logging.debug("Not a directory, skipping: %s", path)
                    continue

                real = path.resolve()
                rel = self._safe_relative(real, job_root)
                if rel is None:
                    logging.error("Refusing to omit path outside the project: %s", path)
                    continue

                dest = archive_root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(real), str(dest))
                moved_any = True
                logging.debug("Archived %s -> %s", real, dest)

                # Remove the component's own folder if it is now empty
                container = real.parent
                if container.name == name and container != job_root:
                    try:
                        if not any(container.iterdir()):
                            container.rmdir()
                    except OSError:
                        pass

            if all_paths and not moved_any:
                logging.warning("Omitted %s, but none of its folders were found",
                                "/".join(key_path))
            del parent[name]
            _prune_empty(settings, key_path[:-1])
            self.settings = settings

        logging.debug("Omitted %s", "/".join(key_path))
        return archive_root if moved_any else None

    @staticmethod
    def _safe_relative(path: Path, job_root: Path) -> Path | None:
        """
        Return `path` relative to `job_root` if it is strictly inside the job
        and not a protected location, otherwise None.
        """
        try:
            rel = path.relative_to(job_root)
        except ValueError:
            return None
        if len(rel.parts) < 2 or rel.parts[0] == ARCHIVE_DIR:
            # Never move the job root, a top-level folder, or the archive
            return None
        return rel

    def sync_usd_project(self) -> None:
        """
        Create or update the job's Shot Builder config (publish/usd/project.json).
        Units (sequences/shots/sets) are created from
        .settings.json inside Houdini by hio.shotbuilder_sync.
        """
        try:
            settings = getattr(self, "settings", None) or {}
            USDProject(self.job_path).write_config(
                job_name=self.job.name,
                fps=settings.get("fps", self.job.fps),
                episodic=bool(settings.get("episodic", self.job.episodic)),
                component_template=getattr(self, "component_template", {}) or {},
                asset_template=getattr(self, "asset_template", {}) or None,
            )
        except Exception:
            # Never let USD setup block creating folders in the launcher.
            logging.exception("Failed to update Shot Builder config")



# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _validate_frange(frange) -> None:
    start, end = frange
    if start > end:
        raise ValueError(f"Start frame {start} is after end frame {end}.")


def _get_node(settings: dict, key_path) -> dict | None:
    node = settings
    for key in key_path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _collect_resolved_paths(node) -> list[str]:
    """All resolved_paths of a node and its children."""
    if not isinstance(node, dict):
        return []
    paths = []
    for value in node.values():
        if isinstance(value, dict):          # metadata values are never dicts
            paths.extend(_collect_resolved_paths(value))
    paths.extend(node.get("resolved_paths", []))
    return paths


def _path_in_job(path_str: str, key_path: tuple[str, ...], job_root: Path) -> Path:
    """
    Where a stored folder of the item at `key_path` is now. Settings hold full
    paths, so after a job is moved, renamed or mounted elsewhere they point to
    its old place: the part from the item's tree on is then looked up in this
    job. Paths that are inside the job, or not the item's, are returned as is.
    """
    path = Path(path_str)
    if path.resolve().is_relative_to(job_root):
        return path
    trees = [mirror + tail for mirror in _MIRRORS for tail in (key_path, key_path[1:])]
    for tree in (*trees, key_path):
        for i in range(len(path.parts) - len(tree), 0, -1):
            if path.parts[i:i + len(tree)] == tree:
                moved = job_root.joinpath(*path.parts[i:])
                if moved.is_dir():
                    return moved
    return path


def _role_children(node: dict, role: str):
    """(name, child) for the child dicts of a settings node with a user_role."""
    for name, child in (node or {}).items():
        if isinstance(child, dict) and child.get("user_role") == role:
            yield name, child


def _prune_empty(settings: dict, key_path) -> None:
    """
    Walk back up `key_path`, removing parents left with no children
    (only metadata). Never removes top-level sections.
    """
    for depth in range(len(key_path), 1, -1):
        parent = _get_node(settings, key_path[: depth - 1])
        key = key_path[depth - 1]
        node = parent.get(key) if isinstance(parent, dict) else None
        if not isinstance(node, dict):
            return
        has_children = any(k not in META_KEYS or isinstance(v, dict) for k, v in node.items())
        # Episodes/sequences keep their own folders; only prune grouping
        # nodes such as asset types that have no folders of their own.
        if has_children or "resolved_paths" in node:
            return
        del parent[key]
