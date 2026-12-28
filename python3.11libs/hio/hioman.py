"""
HIO Manager API (Logic Layer)

This module provides the backend for Houdini I/O (HIO):
  - Versioned save/load of .hip files.
  - Branch/component management.
  - Settings persistence (nested dict helpers).
  - Environment propagation to Houdini + OS (SHOT_PATH, BRANCH).

It logs via the root logger. When running headless, configure logging
(e.g., logging.basicConfig(level=logging.INFO)) before using this API.
"""

import os
import logging
import re
from pathlib import Path
from datetime import datetime
from getpass import getuser

from utils.setman import SettingsManager
from utils.fman import FilesystemManager

from PySide6.QtWidgets import QMessageBox

import hou


class HIOManager:
    """
    Houdini I/O Manager (logic layer).

    Provides:
      - Branch/component management.
      - Versioning (save/load hip files with metadata).
      - Settings persistence.
      - Environment propagation (SHOT_PATH, BRANCH).
    """

    HIP_EXTENSION: str = ".hiplc"

    # ------------------------------------------------------------------
    # Initialization
    # ------------------------------------------------------------------
    def __init__(self) -> None:
        """Initialize state, load settings, and set up helpers."""
        # Read at construction (not import) so a new manager sees current env
        self.PROJECT_PATH: Path = Path(os.getenv("PROJECT_PATH", "."))
        self.sm = SettingsManager(self.PROJECT_PATH)
        self.settings = self.sm.load()
        self.fs = FilesystemManager()

        # Environment-driven defaults
        self.branch: str = os.environ.get("BRANCH", "main")
        # Sequence tasks (TASK_LEVEL=sequence) name their hips after $SEQ;
        # $SHOT is then only the shot Shot Builder opens on
        # $HIO_SHOT / $HIO_SEQ: the launched task's shot and sequence. $SHOT
        # and $SEQ follow the shot picked in Shot Builder (hio.shot_follow),
        # but hips keep the task's name.
        self.task_level: str = os.getenv("TASK_LEVEL", "shot")
        seq = os.environ["HIO_SEQ"] if "HIO_SEQ" in os.environ else os.getenv("SEQ")
        self.seq: str | None = seq or None
        if self.task_level == "sequence" and self.seq:
            self.shot: str | None = os.getenv("HIO_SHOT") or self.seq
        else:
            self.shot = os.getenv("HIO_SHOT") or os.getenv("SHOT")
        self.shot_path: Path = Path(os.getenv("SHOT_PATH", "."))
        self.branch_path: Path = self.shot_path / "houdini" / self.branch

        # Component is assumed to be last folder in shot path
        self.component: str = (
            self.shot_path.parts[-1] if len(self.shot_path.parts) > 0 else ""
        )

        self.set_target_keys()

        logging.debug(
            "HIOManager initialized: shot=%s branch=%s component=%s",
            self.shot,
            self.branch,
            self.component,
        )

    # ------------------------------------------------------------------
    # Branch / Component Management
    # ------------------------------------------------------------------
    def _init_branch_structure(self) -> None:
        """Create filesystem layout for a branch from template if it doesn't exist."""
        if not self.branch_path.exists():
            this_folder = Path(__file__).parent
            template_path = (
                this_folder / ".." / ".." / "templates/houdini_template.json"
            )
            houdini_template = self.sm.load_json(str(template_path))

            # Resolve + create folder structure from template
            paths = self.fs.resolve_paths(self.branch_path, houdini_template)
            self.fs.create_paths(paths)

            # Ensure settings tree exists for this branch path
            with self.sm.locked() as settings:
                if self._get_nested(settings, self.target_keys) is None:
                    self._update_settings(settings, self.target_keys)
                self.settings = settings
            logging.debug("Branch structure initialized at %s", self.branch_path)

    # ------------------------------------------------------------------
    # Version Management
    # ------------------------------------------------------------------
    def get_next_version(self, versions: dict) -> int:
        """Next version number of the current branch: after the highest in its
        versions mapping (keys like 'v1', 'v2') and on disk."""
        version_numbers = [
            int(k.lstrip("v"))
            for k in (*versions, *self._versions_on_disk())
            if k.startswith("v") and k[1:].isdigit()
        ]
        next_v = max(version_numbers, default=0) + 1
        logging.debug("Computed next version: v%s", next_v)
        return next_v

    def _versions_on_disk(self) -> list[str]:
        """
        Version keys of this task and branch's hips on disk, whoever saved
        them. The settings can miss some (item omitted and made again,
        settings restored), and a save must never replace one of them.
        """
        prefix = "_".join([self.shot or "unknown", self.branch, self.component or "comp"])
        pattern = re.compile(rf"^{re.escape(prefix)}_.+_(v\d+)\.hip(?:lc|nc)?$")
        try:
            names = os.listdir(self.branch_path / "hip")
        except FileNotFoundError:
            return []
        return [m.group(1) for name in names if (m := pattern.match(name))]

    def reload(self) -> None:
        """Re-read settings from disk (other processes may have changed them)."""
        self.settings = self.sm.load()

    def quick_save(self, comment: str = "") -> bool:
        """Save the current Houdini session to a new version and update
        metadata/settings. False when the user cancelled it."""
        self._init_branch_structure()
        self.reload()

        versions = self.get_nested_dict(self.target_keys) or {}
        new_version = f"v{self.get_next_version(versions)}"
        logging.debug("Preparing to save new version: %s", new_version)

        # First version in a new branch → confirm with the user
        if new_version == "v1":
            warning_ok = self._branch_warning_msg()
            if not warning_ok:
                logging.debug("User cancelled first save to v1")
                return False

        hip_path = self.branch_path / "hip"
        os.makedirs(hip_path, exist_ok=True)
        filename = "_".join(
            [self.shot or "unknown", self.branch, self.component or "comp", getuser()]
        )

        # Hold the settings lock while picking the version number, saving the
        # hip file and recording it, so two artists saving to the same branch
        # cannot both claim the same version. Other processes' changes are
        # kept because the file is re-read under the lock.
        with self.sm.locked() as settings:
            versions = self._get_nested(settings, self.target_keys) or {}
            new_version = f"v{self.get_next_version(versions)}"
            save_path = hip_path / f"{filename}_{new_version}{self.HIP_EXTENSION}"

            if self.is_home():
                self._set_globals()
            else:
                self.apply_task_env()        # the hip now belongs to this task
            from hio import thumbnail
            thumbnail._state["busy"] = True      # taken below, after the lock
            try:
                hou.hipFile.save(str(save_path))
            finally:
                thumbnail._state["busy"] = False
            logging.debug("Hip file saved → %s", save_path)

            now = datetime.now()
            version_dict = {
                "Comments": comment,
                "Date": now.strftime("%d-%m-%Y"),
                "User": getuser(),
                "Time": now.strftime("%H:%M:%S"),
                "Hip": str(save_path),
            }
            self._update_settings(
                settings, list(self.target_keys) + [new_version], version_dict
            )
            self.settings = settings

        logging.debug("New version %s saved and settings updated", new_version)

        # Viewport snapshot next to the hip, shown by the launcher (after the
        # settings lock: a flipbook can take a moment)
        try:
            from hio import thumbnail
            thumbnail.save_for(save_path)
        except Exception:
            logging.exception("Thumbnail failed for %s", save_path)
        return True

    def load_version(self, version_key: str, mode: bool = True) -> None:
        """Load a specific version of the hip file by version key (e.g., 'v2')."""
        self.reload()
        versions = self.get_nested_dict(self.target_keys) or {}
        if not versions:
            logging.debug("No versions available to load")
            return

        hip_path = versions.get(version_key, {}).get("Hip")
        if not hip_path:
            logging.debug("Requested version key %s not found in settings", version_key)
            return

        # Handle unsaved changes
        new_scene = hou.hipFile.isNewFile()
        if hou.hipFile.hasUnsavedChanges() and not (new_scene and self._scene_is_empty()):
            result = self._unsaved_changes_warning_msg()
            if result == "save" and new_scene:
                # Never saved, so it has no file yet: a new HIO version of the
                # scene's own task, which may not be the one browsed here
                if not HIOManager().quick_save():
                    logging.debug("Load cancelled: the new scene was not saved")
                    return
            elif result == "save":
                hou.hipFile.save()
            elif result is None:
                logging.debug("Load cancelled due to unsaved changes")
                return

        self.open_hip(hip_path, mode)
        logging.debug("Loaded version %s from %s", version_key, hip_path)

    @staticmethod
    def _scene_is_empty() -> bool:
        """True for a scene with no nodes but the ones Houdini starts with
        (an empty TOP network in /tasks, an empty network in /img)."""
        try:
            for network in hou.node("/").children():
                for node in network.children():
                    if network.name() not in ("tasks", "img"):
                        return False
                    if any("scheduler" not in n.type().name() for n in node.children()):
                        return False
            return True
        except Exception:
            logging.debug("Could not look for nodes in the scene", exc_info=True)
            return False                     # ask rather than lose work

    def open_hip(self, hip_path: str, mode: bool = True) -> None:
        """
        Open a hip of HIO's current target and move the session to its task
        and branch. Load warnings (missing assets...) are shown afterwards:
        the hip is open, so the session has to follow it.
        """

        def scene_event_callback(event_type):
            if event_type == hou.hipFileEventType.BeforeLoad:
                hou.setUpdateMode(hou.updateMode.Manual)

        warning = ""
        # Temporarily attach callback to change update mode before load
        if mode:
            hou.hipFile.addEventCallback(scene_event_callback)
        try:
            try:
                hou.hipFile.load(hip_path, suppress_save_prompt=True)
            except hou.LoadWarning as e:
                warning = str(e) or "Unknown warning"
                logging.warning("%s loaded with warnings: %s", hip_path, warning)
            if not self.is_home():
                self.apply_task_env()        # the loaded hip belongs to this task
            else:
                self._putenv("BRANCH", self.branch)    # maybe another branch of it
        finally:
            # Always detach, or every later load would switch to Manual mode
            if scene_event_callback in hou.hipFile.eventCallbacks():
                hou.hipFile.removeEventCallback(scene_event_callback)
        if warning:
            self._load_warning_msg(hip_path, warning)

    def quick_load(self, mode: bool = True) -> None:
        """Load the latest version (highest numeric vN) for current target_keys."""
        self.reload()
        versions = self.get_nested_dict(self.target_keys) or {}
        if not versions:
            logging.debug("No versions to load (latest)")
            return
        version_numbers = [
            int(k[1:]) for k in versions if k.startswith("v") and k[1:].isdigit()
        ]
        if not version_numbers:
            return
        latest = f"v{max(version_numbers)}"
        self.load_version(latest, mode)

    # ------------------------------------------------------------------
    # Dialogs / Messages
    # ------------------------------------------------------------------
    def _unsaved_changes_warning_msg(self):
        """
        Prompt user when unsaved changes exist before loading a scene.

        Returns:
            'save' | 'discard' | None
        """
        msg = QMessageBox()
        msg.setWindowTitle("Unsaved Changes")
        msg.setText("This file has unsaved changes. Save before loading?")
        msg.setIcon(QMessageBox.Warning)
        msg.setStandardButtons(
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel
        )

        msg.button(QMessageBox.Save).setText("Save and Open")
        msg.button(QMessageBox.Discard).setText("Discard and Open")
        msg.setDefaultButton(QMessageBox.Save)

        result = msg.exec_()
        if result == QMessageBox.Save:
            logging.debug("Unsaved changes dialog: save")
            return "save"
        if result == QMessageBox.Discard:
            logging.debug("Unsaved changes dialog: discard")
            return "discard"
        logging.debug("Unsaved changes dialog: cancel")
        return None

    def _load_warning_msg(self, hip_path: str, warning: str) -> None:
        """Show what Houdini warned about while opening a hip."""
        msg = QMessageBox()
        msg.setWindowTitle("Loaded with warnings")
        msg.setText(f"{Path(hip_path).name} was opened with warnings.")
        msg.setInformativeText(warning)
        msg.setIcon(QMessageBox.Warning)
        msg.exec_()

    def _branch_warning_msg(self):
        """Show a warning when creating the first version in a branch."""
        msg = QMessageBox()
        msg.setWindowTitle("New Branch Warning")
        msg.setText(f"Starting a New Branch → {self.branch}")
        msg.setIcon(QMessageBox.Warning)

        confirm_btn = msg.addButton("Confirm", QMessageBox.AcceptRole)
        msg.addButton("Cancel", QMessageBox.RejectRole)

        msg.exec_()
        confirmed = msg.clickedButton() == confirm_btn
        logging.debug("Branch warning confirmed=%s", confirmed)
        return confirmed

    # ------------------------------------------------------------------
    # Helpers: settings tree traversal / updates
    # ------------------------------------------------------------------
    def get_nested_dict(self, target_items: tuple[str, ...]) -> dict | None:
        """Traverse the loaded settings using the provided path (tuple of keys)."""
        return self._get_nested(self.settings, target_items)

    @staticmethod
    def _get_nested(settings: dict, target_items) -> dict | None:
        tmp_dict = settings
        for part in target_items:
            if not isinstance(tmp_dict, dict) or part not in tmp_dict:
                logging.debug("Nested dict lookup failed at '%s'", part)
                return None
            tmp_dict = tmp_dict[part]
        logging.debug("Nested dict lookup succeeded for %s", target_items)
        return tmp_dict

    def set_target_keys(self) -> None:
        """Set target_keys path parts used to locate versions in settings."""
        try:
            self.target_keys = self.branch_path.relative_to(self.PROJECT_PATH).parts
        except Exception:
            self.target_keys = tuple()
        logging.debug("Target keys set to %s", self.target_keys)

    def _update_settings(
        self,
        settings: dict,
        target_items: tuple[str, ...],
        leaf_value: object | None = None,
    ) -> None:
        """Write leaf_value into the nested settings dict, creating intermediates as needed."""
        if not target_items:
            return
        if leaf_value is None:
            leaf_value = {}

        key = target_items[0]
        if len(target_items) == 1:
            settings[key] = leaf_value
            logging.debug("Settings updated: %s = %s", key, leaf_value)
            return

        next_dict = settings.setdefault(key, {})
        self._update_settings(next_dict, target_items[1:], leaf_value)

    # ------------------------------------------------------------------
    # Home task and moving a hip between tasks
    # ------------------------------------------------------------------
    # Groups a hip may move within: asset hips stay in asset tasks, set hips
    # in set tasks; shot and sequence hips move freely between shots and
    # sequences (with a warning).
    GROUPS = {"asset": "asset", "set": "set", "shot": "shot", "sequence": "shot"}
    # Variables a task sets; the ones a new task does not set are cleared
    TASK_VARS = ("TASK_LEVEL", "SHOT", "SEQ", "FSTART", "FEND", "FPS", "ASSET_TYPE",
                 "ASSET_NAME", "ASSET_UNIT", "ASSET_EXPORT_DIR", "SET_UNIT", "JOB_CACHE")

    @staticmethod
    def home_path() -> Path | None:
        """Task folder the open hip belongs to: $SHOT_PATH (set by the
        launcher, then by every save/load into another task)."""
        value = os.environ.get("SHOT_PATH")
        return Path(value) if value else None

    def is_home(self) -> bool:
        """True if HIO's current target is the open hip's own task."""
        home = self.home_path()
        return home is None or Path(self.shot_path) == home

    def describe(self, shot_path: Path | None = None) -> str:
        """Readable task, e.g. "EP01/SQ01/sh01 anim" or "vehicle/chair model"."""
        path = Path(shot_path or self.shot_path)
        try:
            parts = path.relative_to(self.PROJECT_PATH).parts
        except ValueError:
            return str(path)
        return f"{'/'.join(parts[1:-1])} {parts[-1]}" if len(parts) > 2 else "/".join(parts)

    def _level_of(self, shot_path: Path) -> str | None:
        """Task level (shot/sequence/asset/set) of a task folder."""
        from utils.usdproject import task_env
        try:
            parts = Path(shot_path).relative_to(self.PROJECT_PATH).parts
        except ValueError:
            return None
        if len(parts) < 2:
            return None
        return task_env(self.settings, list(parts[:-1]), parts[-1]).get("TASK_LEVEL")

    def save_check(self) -> tuple[str, str]:
        """
        Can the open hip be saved into HIO's current target?

        Returns:
            ("ok", "") for its own task, ("warn", message) for another task
            of the same group, ("block", message) across groups (an asset
            hip into a shot, a shot hip into a set, ...).
        """
        home = self.home_path()
        if home is None or self.is_home():
            return "ok", ""
        home_level = os.environ.get("TASK_LEVEL") or self._level_of(home)
        target_level = self.task_level or self._level_of(self.shot_path)
        here, there = self.describe(home), self.describe(self.shot_path)
        home_group = self.GROUPS.get(home_level or "")
        target_group = self.GROUPS.get(target_level or "")
        if home_group and target_group and home_group != target_group:
            kinds = {"asset": "asset tasks", "set": "set tasks", "shot": "shots and sequences"}
            return "block", (f"This hip belongs to {here} ({home_level}).\n"
                             f"It can only be saved into {kinds[home_group]}, "
                             f"not into {there} ({target_level}).")
        return "warn", (f"Save into {there} instead of {here}?\n\n"
                        f"The hip and the session's variables will move to {there}.")

    @staticmethod
    def _unsetenv(name: str) -> None:
        os.environ.pop(name, None)
        try:
            hou.unsetenv(name)
            hou.hscript(f"set -u {name}")
        except Exception:
            logging.debug("Could not unset %s", name, exc_info=True)

    def apply_task_env(self) -> dict[str, str]:
        """
        Make HIO's current target the session's task, as a launch would: the
        task variables (TASK_LEVEL, SHOT, SEQ, FSTART/FEND/FPS, ASSET_*,
        SET_UNIT; others cleared), SHOT_PATH, BRANCH, HIO_SHOT/HIO_SEQ,
        Shot Builder's shot and the playbar range.
        """
        from utils.usdproject import task_env
        parts = Path(self.shot_path).relative_to(self.PROJECT_PATH).parts
        key_path, task = list(parts[:-1]), parts[-1]
        env = task_env(self.settings, key_path, task)
        if env.get("TASK_LEVEL") == "asset" and env.get("ASSET_TYPE"):
            env["ASSET_EXPORT_DIR"] = str(self.PROJECT_PATH / "publish" / "assets" / env["ASSET_TYPE"]
                                          / env["ASSET_NAME"] / task / "component")
        from utils.usdproject import cache_dir
        cache = cache_dir(self.PROJECT_PATH, self.settings, key_path, task)
        if cache is not None:
            env["JOB_CACHE"] = str(cache)
        for name in self.TASK_VARS:
            if name in env:
                self._putenv(name, env[name])
            else:
                self._unsetenv(name)
        self._putenv("SHOT_PATH", self.shot_path)
        self._putenv("BRANCH", self.branch)
        self.task_level = env.get("TASK_LEVEL", self.task_level)
        self.seq = env.get("SEQ") or None
        self.shot = self.seq if self.task_level == "sequence" and self.seq else env.get("SHOT")
        self._putenv("HIO_SHOT", self.shot or "")
        self._putenv("HIO_SEQ", self.seq or "")

        # Shot Builder on the new task's unit (without hio.shot_follow
        # overriding a sequence's full range with its first shot's)
        unit = {"asset": f"asset/{env.get('ASSET_UNIT')}", "set": f"set/{env.get('SET_UNIT')}"}.get(
            self.task_level,
            f"shot/{env['SHOT']}" if env.get("SHOT")
            else f"seq/{env['SEQ']}" if env.get("SEQ") else None)   # a sequence without shots
        if unit:
            try:
                from hio import shot_follow
                shot_follow._state["last"] = unit
                hou.setContextOption("shot", unit)
            except Exception:
                logging.exception("Could not set Shot Builder to %s", unit)
        try:
            self.apply_shot_range()
        except Exception:
            logging.exception("Could not apply the frame range of %s", self.describe())
        logging.info("Session moved to %s", self.describe())
        return env

    @staticmethod
    def _putenv(name: str, value) -> None:
        """Set a variable in the OS and Houdini environment."""
        os.environ[name] = str(value)
        hou.putenv(name, str(value))
        hou.hscript(f'set -g {name} = "{value}"')

    def _set_globals(self) -> None:
        """Propagate shot/sequence + branch into OS and Houdini environment.

        $SHOT is only changed for shot/asset tasks: for a sequence task it
        stays the shot Shot Builder is on (set by the launcher).

        $SHOT and $SEQ are only set when the task itself changed ($HIO_SHOT /
        $HIO_SEQ differ): otherwise they keep the shot picked in Shot Builder
        (hio.shot_follow), e.g. when saving."""
        task_changed = (os.environ.get("HIO_SHOT") != (self.shot or "")
                        or os.environ.get("HIO_SEQ", "") != (self.seq or ""))
        self._putenv("SHOT_PATH", self.shot_path)
        self._putenv("BRANCH", self.branch)
        self._putenv("TASK_LEVEL", self.task_level)
        if self.shot:
            self._putenv("HIO_SHOT", self.shot)
        self._putenv("HIO_SEQ", self.seq or "")
        if self.seq and task_changed:
            self._putenv("SEQ", self.seq)
        if self.task_level != "sequence" and self.shot and task_changed:
            self._putenv("SHOT", self.shot)
        if self.task_level == "asset":
            # Keep Component Builder publishing (hio.asset_publish) on this asset
            try:
                asset_type, name = self.shot_path.relative_to(self.PROJECT_PATH).parts[1:3]
            except (ValueError, TypeError):
                asset_type = name = None
            if asset_type and name:
                from utils.usdproject import asset_unit_name
                self._putenv("ASSET_TYPE", asset_type)
                self._putenv("ASSET_NAME", name)
                self._putenv("ASSET_UNIT", asset_unit_name(asset_type, name))
                self._putenv(
                    "ASSET_EXPORT_DIR",
                    self.PROJECT_PATH / "publish" / "assets" / asset_type / name
                    / self.shot_path.name / "component",
                )
        if self.task_level == "set" and self.shot:
            # set_<name> -> the set unit Shot Builder opens on
            self._putenv("SET_UNIT", self.shot[len("set_"):] if self.shot.startswith("set_") else self.shot)

        logging.debug(
            "Environment set: SHOT_PATH=%s BRANCH=%s TASK_LEVEL=%s SEQ=%s",
            self.shot_path,
            self.branch,
            self.task_level,
            self.seq,
        )

    # ------------------------------------------------------------------
    # Shot frame range
    # ------------------------------------------------------------------
    def shot_range(self) -> tuple[int, int, float | None] | None:
        """
        Frame range and fps for the current shot/asset.

        Uses $FSTART/$FEND/$FPS set by the launcher, falling back to the
        shot's entry in the project settings.

        Returns:
            (start, end, fps) or None if no range is known.
        """
        start, end = os.getenv("FSTART"), os.getenv("FEND")
        fps = os.getenv("FPS")
        try:
            if start and end:
                return int(start), int(end), float(fps) if fps else None
        except ValueError:
            logging.warning("Ignoring invalid FSTART/FEND/FPS: %s %s %s", start, end, fps)

        # target_keys = (..., shot, task, "houdini", branch)
        shot = self.get_nested_dict(tuple(self.target_keys[:-3])) or {}
        frange = shot.get("frange")
        if isinstance(frange, (list, tuple)) and len(frange) == 2:
            fps_setting = self.settings.get("fps")
            return int(frange[0]), int(frange[1]), float(fps_setting) if fps_setting else None
        return None

    def apply_shot_range(self) -> bool:
        """
        Set Houdini's fps, frame range and playback range to the shot's.

        Returns:
            bool: True if a range was applied.
        """
        shot_range = self.shot_range()
        if shot_range is None:
            logging.debug("No shot frame range to apply")
            return False
        start, end, fps = shot_range
        if fps:
            hou.setFps(fps)  # before the range, which is kept in frames
        hou.playbar.setFrameRange(start, end)
        hou.playbar.setPlaybackRange(start, end)
        hou.setFrame(start)
        hou.hscript(f"set -g FSTART = {start}")
        hou.hscript(f"set -g FEND = {end}")
        logging.info("Applied shot range %s-%s at %s fps", start, end, fps or "scene")
        return True

    # ------------------------------------------------------------------
    # Comment updates
    # ------------------------------------------------------------------
    def update_version_comment(self, version: str, comment: str) -> None:
        """Persist the comment text for a version into settings and save."""
        comment_path = list(self.target_keys) + [version, "Comments"]
        with self.sm.locked() as settings:
            self._update_settings(settings, comment_path, comment)
            self.settings = settings
        logging.debug("Saved comment for %s to settings", version)
