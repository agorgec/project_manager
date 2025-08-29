"""
services.py

This module provides the `Services` class, a utility/service layer for managing
project-related tasks in the launcher UI. Its responsibilities include:

- Monitoring disk and project folder usage, with updates to the UI.
- Constructing namespace paths from the project task tree.
- Launching Houdini with project-specific environment variables set.

The `Services` class expects a `launcher` object that exposes:
- UI widgets (usage_bar, proj_size_label, task_tree).
- Project control logic (`proj_control`, `tree_setter`).

Intended for use within a Houdini project launcher application.
"""

from pathlib import Path
import shutil
import os
import subprocess


class Services:
    """
    A utility/service class that provides helper functions for:
    - Monitoring disk/project usage.
    - Managing namespace paths from the task tree.
    - Launching Houdini with proper environment variables.

    This class expects to be initialized with a `launcher` object, which should
    expose UI widgets (like `usage_bar`, `proj_size_label`, `task_tree`)
    and project control logic (`proj_control`, `tree_setter`).
    """

    def __init__(self, launcher):
        """
        Initialize the Services class with a reference to the main launcher.

        Args:
            launcher: The main launcher object containing references to the UI
                      and project management components.
        """
        self.launcher = launcher

    def update_usage(self):
        """
        Update the disk usage and current project size in the UI.
        """
        self._calc_available_space()
        self._calc_proj_usage()

    def _calc_available_space(self):
        """
        Calculate the available disk space and update the usage bar in the UI.
        - Uses `shutil.disk_usage` to get total/used/free space.
        - Updates the progress bar format and value.
        """
        usage = shutil.disk_usage(self.launcher.root_path)
        percentage = int(usage.used / usage.total * 100)

        # Convert free space to GB (1 GB = 1024^3 bytes)
        free_gb = usage.free / (1024**3)

        # Update the usage bar label and percentage
        self.launcher.usage_bar.setFormat(f"Free: {free_gb:.1f} GB  (%p%)")
        self.launcher.usage_bar.setValue(percentage)

    def _calc_proj_usage(self):
        """
        Calculate the current project folder size and update the label in the UI.
        - Uses `get_folder_size` to recursively sum all file sizes.
        - Displays the result in a human-readable format (KB, MB, GB...).
        """
        self.launcher.proj_size_label.clear()
        if hasattr(self.launcher.proj_control, "job"):
            job_path = self.launcher.proj_control.job_path
            size = Services.get_folder_size(job_path)

            text = f"Project Size: {Services.format_size(size)}"
            self.launcher.proj_size_label.setText(text)

    def namespace_from_browser(self):
        """
        Build a namespace path (hierarchical shot/task path) from the selected
        item in the task tree.

        Returns:
            str | None: The constructed shot path (e.g., "sequence/shot/task"),
                        or None if the selection is invalid.
        """
        index = self.launcher.task_tree.currentIndex()
        if index.isValid():
            item = self.launcher.model.itemFromIndex(index)

            # Only process if this is a valid DEFAULT_TASK
            if item.text() in self.launcher.tree_setter.DEFAULT_TASKS:
                names = Services._build_namespace(item)
                names.reverse()
                shot_path = "/".join(names)
                return shot_path
        return None

    def launch_houdini(self):
        """
        Launch Houdini in a new terminal session, with project and shot
        environment variables set:
        - PROJECT_PATH → project root directory
        - SHOT_PATH   → full path to the selected shot/task
        - SHOT        → namespace string (underscored)

        This spawns a `gnome-terminal` instance and runs `houdini`.
        """
        index = self.launcher.task_tree.currentIndex()

        if index.isValid():
            item = self.launcher.model.itemFromIndex(index)

            if item.text() in self.launcher.tree_setter.DEFAULT_TASKS:
                project_path = str(self.launcher.proj_control.job_path)
                shot_path = str(self.namespace_from_browser())

                # Define environment variables for Houdini
                os.environ["PROJECT_PATH"] = project_path
                os.environ["SHOT_PATH"] = f"{project_path}/{shot_path}/{item.text()}"
                os.environ["SHOT"] = "_".join(shot_path.split("/")[1:])

                # Launch Houdini inside gnome-terminal
                subprocess.Popen(
                    ["gnome-terminal", "--", "bash", "-c", "houdini; exec bash"]
                )

    # ---------------------- Static Utilities ----------------------

    @staticmethod
    def _build_namespace(item):
        """
        Recursively build the namespace hierarchy for a given tree item.

        Args:
            item (QStandardItem): The current tree item.

        Returns:
            list[str]: A list of parent names up the hierarchy.
        """
        names = []
        parent = item.parent()

        if parent is not None:
            text = parent.text()
            if text in ("Episodes", "Sequences", "Assets"):
                text = text.lower()
            names.append(parent.text())
            names.extend(Services._build_namespace(parent))

        return names

    @staticmethod
    def get_folder_size(path: str) -> int:
        """
        Recursively calculate the total size of a folder in bytes.

        Args:
            path (str): Path to the folder.

        Returns:
            int: Total size of all files in the folder (in bytes).
        """
        return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())

    @staticmethod
    def format_size(size_bytes: int) -> str:
        """
        Convert a file size in bytes into a human-readable string.

        Args:
            size_bytes (int): The size in bytes.

        Returns:
            str: Human-readable size string (e.g., "512 KB", "1.23 GB").
        """
        if size_bytes == 0:
            return "0 B"

        units = ["B", "KB", "MB", "GB", "TB", "PB"]
        i = 0
        size = float(size_bytes)

        # Divide until the size fits into the appropriate unit
        while size >= 1024 and i < len(units) - 1:
            size /= 1024
            i += 1

        return f"{size:.2f} {units[i]}"
