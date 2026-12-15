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
        self.task_level: str = os.getenv("TASK_LEVEL", "shot")
        self.seq: str | None = os.getenv("SEQ")
        if self.task_level == "sequence" and self.seq:
            self.shot: str | None = self.seq
        else:
            self.shot = os.getenv("SHOT")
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
        """Compute next version number from a versions mapping (expects keys like 'v1', 'v2')."""
        version_numbers = [
            int(k.lstrip("v"))
            for k in versions
            if k.startswith("v") and k[1:].isdigit()
        ]
        next_v = max(version_numbers, default=0) + 1
        logging.debug("Computed next version: v%s", next_v)
        return next_v

    def reload(self) -> None:
        """Re-read settings from disk (other processes may have changed them)."""
        self.settings = self.sm.load()

    def quick_save(self, comment: str = "") -> None:
        """Save the current Houdini session to a new version and update metadata/settings."""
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
                return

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

            self._set_globals()
            hou.hipFile.save(str(save_path))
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

    def load_version(self, version_key: str, mode: bool = True) -> None:
        """Load a specific version of the hip file by version key (e.g., 'v2')."""

        def scene_event_callback(event_type):
            if event_type == hou.hipFileEventType.BeforeLoad:
                hou.setUpdateMode(hou.updateMode.Manual)

        self.reload()
        versions = self.get_nested_dict(self.target_keys) or {}
        if not versions:
            logging.debug("No versions available to load")
            return

        # Handle unsaved changes
        if hou.hipFile.hasUnsavedChanges() and not hou.hipFile.isNewFile():
            result = self._unsaved_changes_warning_msg()
            if result == "save":
                hou.hipFile.save()
            elif result is None:
                logging.debug("Load cancelled due to unsaved changes")
                return

        hip_path = versions.get(version_key, {}).get("Hip")
        if not hip_path:
            logging.debug("Requested version key %s not found in settings", version_key)
            return

        # Temporarily attach callback to change update mode before load
        if mode:
            hou.hipFile.addEventCallback(scene_event_callback)
        try:
            hou.hipFile.load(hip_path, suppress_save_prompt=True)
            logging.debug("Loaded version %s from %s", version_key, hip_path)
        finally:
            # Always detach, or every later load would switch to Manual mode
            if scene_event_callback in hou.hipFile.eventCallbacks():
                hou.hipFile.removeEventCallback(scene_event_callback)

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

    @staticmethod
    def _putenv(name: str, value) -> None:
        """Set a variable in the OS and Houdini environment."""
        os.environ[name] = str(value)
        hou.putenv(name, str(value))
        hou.hscript(f'set -g {name} = "{value}"')

    def _set_globals(self) -> None:
        """Propagate shot/sequence + branch into OS and Houdini environment.

        $SHOT is only changed for shot/asset tasks: for a sequence task it
        stays the shot Shot Builder is on (set by the launcher)."""
        self._putenv("SHOT_PATH", self.shot_path)
        self._putenv("BRANCH", self.branch)
        self._putenv("TASK_LEVEL", self.task_level)
        if self.seq:
            self._putenv("SEQ", self.seq)
        if self.task_level != "sequence" and self.shot:
            self._putenv("SHOT", self.shot)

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
