"""
services.py

This module provides the `Services` class, a utility/service layer for managing
project-related tasks in the launcher UI.
"""

import logging
import os
from pathlib import Path
import shutil
from datetime import datetime
import subprocess

from PyQt6 import QtCore
from PyQt6.QtWidgets import QMessageBox

from utils.usdproject import task_env


class Services:
    """
    A utility/service class for:
    - Monitoring disk/project usage.
    - Managing namespace paths from the task tree.
    - Launching Houdini with proper environment variables.
    - Opening paths in a file manager.
    """

    def __init__(self, launcher):
        self.launcher = launcher
        logging.debug("Services initialized with launcher: %s", launcher)

    # ---------------------- Disk / Project Usage ---------------------- #

    def update_usage(self):
        """Update disk usage and current project size in the UI."""
        logging.debug("Updating disk and project usage...")
        self._calc_available_space()
        self._calc_proj_usage()

    def _calc_available_space(self):
        """Calculate available disk space and update the usage bar."""
        logging.debug("Calculating available disk space at %s", self.launcher.root_path)
        try:
            usage = shutil.disk_usage(self.launcher.root_path)
        except OSError as e:
            logging.error("Cannot read disk usage of %s: %s", self.launcher.root_path, e)
            return
        percentage = int(usage.used / usage.total * 100)
        free_gb = usage.free / (1024**3)

        logging.debug(
            "Disk usage - Total: %.2f GB, Used: %.2f GB, Free: %.2f GB, Percentage: %d%%",
            usage.total / (1024**3),
            usage.used / (1024**3),
            free_gb,
            percentage,
        )

        # Update progress bar and the text above it
        total_gb = usage.total / (1024**3)
        self.launcher.usage_bar.setFormat(f"Free: {free_gb:.1f} GB  (%p%)")
        self.launcher.usage_bar.setValue(percentage)
        self.launcher.usage_label.setText(
            f"{free_gb:,.1f} GB free of {total_gb:,.0f} GB"
        )

    def _calc_proj_usage(self):
        """Calculate current project folder size and update the UI label."""
        self.launcher.proj_size_label.clear()

        if self.launcher.proj_control.job is not None:
            job_path = self.launcher.proj_control.job_path
            logging.debug("Calculating project usage for %s", job_path)

            size = Services.get_folder_size(job_path)
            logging.debug(
                "Project size: %s bytes (%s)", size, Services.format_size(size)
            )

            text = f"This project uses {Services.format_size(size)}"
            self.launcher.proj_size_label.setText(text)
        else:
            logging.debug("No job found in proj_control, skipping project usage calc")

    # ---------------------- Shot / task lookups ---------------------- #
    #
    # A shot or asset is addressed by its settings key path, for example
    # ("sequences", "sq010", "sh010") or ("assets", "character", "hero").
    # The same path, joined with "/", is its folder under the project.

    def refresh_settings(self) -> None:
        """Re-read settings (HIO may have saved versions since the last load)."""
        pc = self.launcher.proj_control
        if pc.sm is None:
            return
        try:
            pc.settings = pc.sm.load()
        except Exception:
            logging.exception("Could not refresh settings")

    def node(self, key_path) -> dict:
        """Settings node at a key path ({} if missing)."""
        node = self.launcher.proj_control.settings
        for key in key_path:
            node = node.get(key, {}) if isinstance(node, dict) else {}
        return node if isinstance(node, dict) else {}

    def latest_versions(self, key_path, task: str) -> dict[str, tuple[str, dict]]:
        """
        Latest saved HIO version per branch for a task:
        {branch: (version_key, version_data)}, "main" first.
        """
        branches = self.node(list(key_path) + [task, "houdini"])
        latest = {}
        for branch, versions in branches.items():
            if not isinstance(versions, dict):
                continue
            keys = [k for k in versions if k.startswith("v") and k[1:].isdigit()]
            if not keys:
                continue
            key = max(keys, key=lambda k: int(k[1:]))
            latest[branch] = (key, versions[key])
        return dict(sorted(latest.items(), key=lambda kv: (kv[0] != "main", kv[0])))

    def level_env(self, key_path, task: str = "") -> dict[str, str]:
        """
        TASK_LEVEL / SHOT / SEQ / FSTART / FEND / FPS for a task of the shot,
        sequence or asset at `key_path` (a sequence spans all of its shots).
        """
        return task_env(self.launcher.proj_control.settings, list(key_path), task)

    def shot_env(self, key_path) -> dict[str, str]:
        """Frame range and fps of a shot/asset/sequence as environment variables."""
        env = self.level_env(key_path)
        return {k: v for k, v in env.items() if k in ("FSTART", "FEND", "FPS")}

    # ---------------------- Houdini Launcher ---------------------- #

    def launch_houdini(
        self,
        key_path,
        task: str,
        hip_file: str | None = None,
        branch: str | None = None,
    ) -> bool:
        """
        Launch Houdini in a new tmux window with project/shot variables set.

        Args:
            key_path: Settings key path of the shot, sequence or asset.
            task: Task name, e.g. "anim".
            hip_file: Optional .hip file to open instead of an empty scene.
            branch: HIO branch to work in (sets $BRANCH), e.g. "main".

        Returns:
            bool: True if tmux started the window.
        """
        key_path = list(key_path)
        if not key_path or not task:
            return False

        if hip_file and not Path(hip_file).is_file():
            QMessageBox.warning(
                self.launcher, "Cannot open version", f"File not found:\n{hip_file}"
            )
            return False

        pc = self.launcher.proj_control
        shot_path = "/".join(key_path)
        project_path = str(pc.job_path)
        # Make sure older jobs have a Shot Builder config too
        pc.sync_usd_project()

        settings = pc.settings
        # SHOT / SEQ / TASK_LEVEL / FSTART / FEND / FPS for a shot, sequence
        # or asset task
        level_env = self.level_env(key_path, task)
        if level_env["TASK_LEVEL"] == "sequence":
            # Sequences made before sequence tasks existed have no task folders
            try:
                pc.ensure_sequence_tasks(Path(*key_path[1:]))
            except OSError:
                logging.exception("Could not create sequence task folders")

        project_env = {
            "PROJECT_PATH": project_path,
            "HOUDINI_SHOTBUILDER_PROJECT_PATH": f"{project_path}/publish/usd/project.json",
            "SHOT_PATH": f"{project_path}/{shot_path}/{task}",
            "UP_AXIS": str(settings.get("up_axis", "Y")),
            "METERS_PER_UNIT": str(settings.get("meters_per_unit", 1.0)),
        }
        project_env.update(level_env)
        if branch:
            project_env["BRANCH"] = branch
        if hip_file:
            project_env["HIP_TO_OPEN"] = hip_file

        if not shutil.which("tmux"):
            QMessageBox.warning(
                self.launcher, "Cannot launch Houdini", "tmux was not found on PATH."
            )
            return False

        # Build an argument list (no shell string), so quotes, spaces or $ in
        # paths cannot break the command. Variables go in with tmux's -e
        # option (tmux 3.0+); fish then runs houdini_env and houdini, opening
        # $HIP_TO_OPEN when set (fish never word-splits variables).
        win_name = f"Houdini-{datetime.now().strftime('%H:%M:%S')}"
        cmd = ["tmux", "new-window", "-n", win_name]
        for key, value in project_env.items():
            cmd += ["-e", f"{key}={value}"]
        cmd += [
            "fish",
            "-c",
            "houdini_env; if set -q HIP_TO_OPEN; houdini $HIP_TO_OPEN; "
            "else; houdini; end; exec fish",
        ]

        logging.debug("Running command: %s", cmd)
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            logging.exception("Failed to start tmux")
            QMessageBox.warning(self.launcher, "Cannot launch Houdini", str(e))
            return False
        if result.returncode != 0:
            logging.error("tmux failed: %s", result.stderr.strip())
            QMessageBox.warning(
                self.launcher,
                "Cannot launch Houdini",
                result.stderr.strip() or "tmux new-window failed.",
            )
            return False
        logging.info(
            "Opened %s in Houdini%s",
            project_env["SHOT_PATH"],
            f" ({Path(hip_file).name})" if hip_file else "",
        )
        return True

    # ---------------------- File Manager ---------------------- #

    def folder_for(self, key_path, task: str | None = None) -> Path:
        """Project folder of a tree node (and optionally one of its tasks)."""
        path = self.launcher.proj_control.job_path.joinpath(*key_path)
        return path / task if task else path

    def open_in_file_manager(self, path) -> None:
        """Open a folder in the system file manager."""
        path = Path(path)
        if not path.exists():
            QMessageBox.warning(
                self.launcher, "Cannot open folder", f"Folder not found:\n{path}"
            )
            return
        path = str(path.resolve())
        logging.debug("Opening in file manager: %s", path)

        candidates = ["nautilus", "dolphin", "thunar", "nemo", "pcmanfm", "xdg-open"]
        for fm in candidates:
            if shutil.which(fm):
                try:
                    subprocess.Popen([fm, path])
                except OSError as e:
                    logging.error("Could not start %s: %s", fm, e)
                    continue
                return

        QMessageBox.warning(self.launcher, "Cannot open folder", "No file manager found.")

    # ---------------------- Static Utilities ---------------------- #

    @staticmethod
    def get_folder_size(path: str) -> int:
        """Recursively calculate total folder size in bytes."""
        logging.debug("Calculating folder size for %s", path)
        total_size = 0
        # Files can vanish or be unreadable mid-scan; skip them instead of
        # raising inside the timer callback.
        for root, _dirs, files in os.walk(path, onerror=lambda e: None):
            for name in files:
                try:
                    st = os.lstat(os.path.join(root, name))
                except OSError:
                    continue
                total_size += st.st_size
        logging.debug("Folder size at %s: %d bytes", path, total_size)
        return total_size

    @staticmethod
    def format_size(size_bytes: int) -> str:
        """Convert file size in bytes into a human-readable string."""
        if size_bytes == 0:
            logging.debug("Formatting size: 0 B")
            return "0 B"

        units = ["B", "KB", "MB", "GB", "TB", "PB"]
        i = 0
        size = float(size_bytes)

        while size >= 1024 and i < len(units) - 1:
            size /= 1024
            i += 1

        formatted = f"{size:.2f} {units[i]}"
        logging.debug("Formatted size: %s", formatted)
        return formatted
