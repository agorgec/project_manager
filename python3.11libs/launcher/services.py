"""
services.py

This module provides the `Services` class, a utility/service layer for managing
project-related tasks in the launcher UI.
"""

import logging
from pathlib import Path
import shutil
import os
import subprocess


class Services:
    """
    A utility/service class for:
    - Monitoring disk/project usage.
    - Managing namespace paths from the task tree.
    - Launching Houdini with proper environment variables.
    """

    def __init__(self, launcher):
        self.launcher = launcher
        logging.debug("Services initialized with launcher: %s", launcher)

    def update_usage(self):
        """Update disk usage and current project size in the UI."""
        logging.debug("Updating disk and project usage")
        self._calc_available_space()
        self._calc_proj_usage()

    def _calc_available_space(self):
        """Calculate available disk space and update the usage bar."""
        logging.debug("Calculating available disk space at %s", self.launcher.root_path)
        usage = shutil.disk_usage(self.launcher.root_path)
        percentage = int(usage.used / usage.total * 100)
        free_gb = usage.free / (1024**3)

        logging.debug(
            "Disk usage - Total: %.2f GB, Used: %.2f GB, Free: %.2f GB, Percentage: %d%%",
            usage.total / (1024**3),
            usage.used / (1024**3),
            free_gb,
            percentage,
        )

        self.launcher.usage_bar.setFormat(f"Free: {free_gb:.1f} GB  (%p%)")
        self.launcher.usage_bar.setValue(percentage)

    def _calc_proj_usage(self):
        """Calculate current project folder size and update the UI label."""
        self.launcher.proj_size_label.clear()
        if hasattr(self.launcher.proj_control, "job"):
            job_path = self.launcher.proj_control.job_path
            logging.debug("Calculating project usage for %s", job_path)

            size = Services.get_folder_size(job_path)
            logging.debug(
                "Project size: %s bytes (%s)", size, Services.format_size(size)
            )

            text = f"Project Size: {Services.format_size(size)}"
            self.launcher.proj_size_label.setText(text)
        else:
            logging.debug("No job found in proj_control, skipping project usage calc")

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

    def launch_houdini(self):
        """Launch Houdini with project and shot environment variables set."""
        logging.debug("Launching Houdini...")

        index = self.launcher.task_tree.currentIndex()
        if index.isValid():
            item = self.launcher.tree_setter.model.itemFromIndex(index)
            logging.debug("Selected item for Houdini launch: %s", item.text())

            if item.text() in self.launcher.tree_setter.DEFAULT_TASKS:
                project_path = str(self.launcher.proj_control.job_path)
                shot_path = str(self.namespace_from_browser())

                os.environ["PROJECT_PATH"] = project_path
                os.environ["SHOT_PATH"] = f"{project_path}/{shot_path}/{item.text()}"
                os.environ["SHOT"] = "_".join(shot_path.split("/")[1:])

                logging.debug(
                    "Environment set - PROJECT_PATH=%s, SHOT_PATH=%s, SHOT=%s",
                    os.environ["PROJECT_PATH"],
                    os.environ["SHOT_PATH"],
                    os.environ["SHOT"],
                )

                subprocess.Popen(
                    ["gnome-terminal", "--", "bash", "-c", "houdini; exec bash"]
                )
                logging.debug("Houdini launched in new gnome-terminal")
            else:
                logging.debug(
                    "Selected item is not a valid DEFAULT_TASK, skipping launch"
                )
        else:
            logging.debug("No valid index selected, skipping Houdini launch")

    # ---------------------- Static Utilities ---------------------- #

    @staticmethod
    def _build_namespace(item):
        """Recursively build namespace hierarchy for a tree item."""
        names = []
        parent = item.parent()

        if parent is not None:
            text = parent.text()
            if text in ["Episodes", "Sequences", "Assets"]:
                text = text.lower()
            names.append(text)
            logging.debug("Namespace segment added: %s", text)
            names.extend(Services._build_namespace(parent))

        return names

    @staticmethod
    def get_folder_size(path: str) -> int:
        """Recursively calculate total folder size in bytes."""
        logging.debug("Calculating folder size for %s", path)
        total_size = sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())
        logging.debug("Folder size at %s: %d bytes", path, total_size)
        return total_size

    @staticmethod
    def format_size(size_bytes: int) -> str:
        """Convert file size in bytes into a human-readable string."""
        if size_bytes == 0:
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
