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

    # ---------------------- Namespace Helpers ---------------------- #

    def namespace_from_browser(self):
        """Build a namespace path from the selected item in the task tree."""
        index = self.launcher.task_tree.currentIndex()
        if index.isValid():
            item = self.launcher.tree_setter.model.itemFromIndex(index)
            logging.debug("Selected tree item: %s", item.text())

            if item.text() in self.launcher.tree_setter.DEFAULT_TASKS:
                names = Services._build_namespace(item)
                names.reverse()
                shot_path = "/".join(names)
                logging.debug("Built namespace: %s", shot_path)
                return shot_path

        logging.debug("No valid task selected in task tree")
        return None

    # ---------------------- Houdini Launcher ---------------------- #

    def launch_houdini(self):
        """Launch Houdini in a new tmux window with project/shot variables set."""
        logging.debug("Launching Houdini...")

        index = self.launcher.task_tree.currentIndex()
        if not index.isValid():
            return

        item = self.launcher.tree_setter.model.itemFromIndex(index)
        if item.text() not in self.launcher.tree_setter.DEFAULT_TASKS:
            logging.debug("Selected item is not a valid DEFAULT_TASK")
            return

        shot_path = self.namespace_from_browser()
        if not shot_path:
            return

        project_path = str(self.launcher.proj_control.job_path)
        project_env = {
            "PROJECT_PATH": project_path,
            "SHOT_PATH": f"{project_path}/{shot_path}/{item.text()}",
            "SHOT": "_".join(shot_path.split("/")[1:]),
        }

        if not shutil.which("tmux"):
            QMessageBox.warning(
                self.launcher, "Cannot launch Houdini", "tmux was not found on PATH."
            )
            return

        # Build an argument list (no shell string), so quotes, spaces or $ in
        # paths cannot break the command. Variables go in with tmux's -e
        # option (tmux 3.0+); fish then runs houdini_env and houdini.
        win_name = f"Houdini-{datetime.now().strftime('%H:%M:%S')}"
        cmd = ["tmux", "new-window", "-n", win_name]
        for key, value in project_env.items():
            cmd += ["-e", f"{key}={value}"]
        cmd += ["fish", "-c", "houdini_env; houdini; exec fish"]

        logging.debug("Running command: %s", cmd)
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            logging.exception("Failed to start tmux")
            QMessageBox.warning(self.launcher, "Cannot launch Houdini", str(e))
            return
        if result.returncode != 0:
            logging.error("tmux failed: %s", result.stderr.strip())
            QMessageBox.warning(
                self.launcher,
                "Cannot launch Houdini",
                result.stderr.strip() or "tmux new-window failed.",
            )
            return
        logging.debug("Houdini launched in new tmux window")

    # ---------------------- File Manager ---------------------- #

    def open_in_file_manager(self):
        """Open the selected tree item in a system file manager."""
        logging.debug("Opening selected path in file manager...")

        index = self.launcher.task_tree.currentIndex()
        if not index.isValid():
            logging.debug("No valid index selected in task tree")
            return

        item = self.launcher.tree_setter.model.itemFromIndex(index)
        logging.debug("Selected tree item: %s", item.text())

        # Handle assets differently (store lowercase name)
        if item.data(QtCore.Qt.ItemDataRole.UserRole) == "asset_type":
            item_text = item.text().lower()
        else:
            item_text = item.text()

        project_path = self.launcher.proj_control.job_path
        names = Services._build_namespace(item)

        if names:
            names.reverse()
            target_path = "/".join(names)
            go_to = project_path / target_path / item_text
        else:
            go_to = project_path / item_text.lower()

        path = str(Path(go_to).expanduser().resolve())
        logging.debug("Resolved path to open: %s", path)

        # Try common Linux file managers, fallback to xdg-open
        candidates = ["nautilus", "dolphin", "thunar", "nemo", "pcmanfm", "xdg-open"]
        for fm in candidates:
            if shutil.which(fm):
                logging.debug("Opening with file manager: %s", fm)
                try:
                    subprocess.Popen([fm, path])
                except OSError as e:
                    logging.error("Could not start %s: %s", fm, e)
                    continue
                return

        QMessageBox.warning(self.launcher, "Cannot open folder", "No file manager found.")

    # ---------------------- Static Utilities ---------------------- #

    @staticmethod
    def _build_namespace(item):
        """Recursively build namespace hierarchy for a tree item."""
        names = []
        parent = item.parent()

        if parent is not None:
            if parent.data(QtCore.Qt.ItemDataRole.UserRole) == "asset_type":
                text = parent.text().lower()
            else:
                text = parent.text()

            if text in ["Episodes", "Sequences", "Assets"]:
                text = text.lower()

            logging.debug("Namespace segment added: %s", text)
            names.append(text)
            names.extend(Services._build_namespace(parent))

        return names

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
