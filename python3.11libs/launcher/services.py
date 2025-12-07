"""
services.py

This module provides the `Services` class, a utility/service layer for managing
project-related tasks in the launcher UI.
"""

import logging
from pathlib import Path
import shutil
from datetime import datetime
import subprocess

from PyQt6 import QtCore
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

        # Update progress bar format and value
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
            """Launch Houdini with project and shot environment variables set."""
            logging.debug("Launching Houdini...")

            index = self.launcher.task_tree.currentIndex()
            if not index.isValid():
                return

            item = self.launcher.tree_setter.model.itemFromIndex(index)

            if item.text() in self.launcher.tree_setter.DEFAULT_TASKS:
                project_path = str(self.launcher.proj_control.job_path)
                shot_path = self.namespace_from_browser()

                if shot_path:
                    project_env = {
                        "PROJECT_PATH": project_path,
                        "SHOT_PATH": f"{project_path}/{shot_path}/{item.text()}",
                        "SHOT": "_".join(shot_path.split("/")[1:]),
                    }

                    # 1. CONSTRUCT ENVIRONMENT STRING (Fish Syntax)
                    # Instead of setting tmux global vars, we prepend them to the command.
                    # Fish uses: set -x KEY 'value';
                    env_cmds = []
                    for key, value in project_env.items():
                        # We wrap value in quotes to handle spaces safely
                        env_cmds.append(f"set -x {key} '{value}'")

                    env_setup = "; ".join(env_cmds)

                    # 2. DEFINE THE EXECUTION COMMAND
                    # This combines: Env vars -> Conda Activate -> Run Houdini -> Keep open
                    # Note: 'houdini' works if it's in your PATH. If not, use full path /opt/hfs.../bin/houdini
                    cmd_string = f"{env_setup}; houdini_env; houdini; exec fish"

                    # 3. LAUNCH TMUX WINDOW
                    timestamp = datetime.now().strftime('%H:%M:%S')
                    win_name = f"Houdini-{timestamp}"

                    logging.debug(f"Running command: {cmd_string}")

                    subprocess.Popen([
                        "tmux",
                        "new-window",
                        "-n", win_name,
                        # We pass the whole chain as one argument to fish
                        f"fish -c \"{cmd_string}\""
                    ])

                    logging.debug("Houdini launched in new tmux window")
            else:
                logging.debug("Selected item is not a valid DEFAULT_TASK")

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
        for fm in ("nautilus", "dolphin", "thunar", "nemo", "pcmanfm"):
            if shutil.which(fm):
                logging.debug("Opening with file manager: %s", fm)
                subprocess.Popen([fm, path])
                return

        logging.debug("No specific file manager found, using xdg-open fallback")
        subprocess.Popen(["xdg-open", path])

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
        total_size = sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())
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
