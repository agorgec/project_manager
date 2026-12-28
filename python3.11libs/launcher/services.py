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
import threading
import time

from PyQt6 import QtCore
from PyQt6.QtWidgets import QMessageBox

from utils.projcontrol import is_publish_only
from utils.usdproject import cache_dir, task_env

LAUNCHER_ROOT = Path(__file__).resolve().parents[2]   # proj_launcher/


def houdini_path(existing: str | None = None) -> str:
    """
    HOUDINI_PATH for a launched Houdini: the launcher's folder first, then
    whatever was set already, ending in "&" (Houdini's default paths).
    """
    existing = os.environ.get("HOUDINI_PATH", "") if existing is None else existing
    parts = [p for p in existing.split(";") if p and p != str(LAUNCHER_ROOT)]
    if "&" not in parts:
        parts.append("&")
    return ";".join([str(LAUNCHER_ROOT)] + parts)


def _size(n_bytes: int) -> str:
    """Human size with the same precision for every value (e.g. 30.2 GB, 1.8 TB)."""
    value = float(n_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:,.1f} {unit}"
        value /= 1024
    return f"{value:,.1f} TB"


class SizeScan(QtCore.QObject):
    """
    Measures a folder in a background thread, one at a time, so a job with
    many caches and renders never blocks the window.
    """

    done = QtCore.pyqtSignal(str, object)        # path, bytes (can exceed a C int)
    REST = 20                  # wait this many times a scan's length before the next

    def __init__(self):
        super().__init__()
        self._path: str | None = None            # last folder asked for
        self._stop: threading.Event | None = None
        self._next = 0.0                         # when it may be measured again
        self.done.connect(self._finished, QtCore.Qt.ConnectionType.QueuedConnection)

    def request(self, path) -> bool:
        """Measure `path`, dropping a scan of another folder. False when that
        folder is being measured or was just now. Emits `done` later."""
        path = str(path)
        if path == self._path:
            if self._stop is not None or time.monotonic() < self._next:
                return False
        elif self._stop is not None:
            self._stop.set()
        self._path, self._stop = path, threading.Event()
        # A daemon: closing the launcher does not wait for a long scan
        threading.Thread(target=self._run, args=(path, self._stop), daemon=True).start()
        return True

    def _run(self, path: str, stop: threading.Event) -> None:
        started = time.monotonic()
        size = Services.get_folder_size(path, stop)
        if stop.is_set():
            return
        self._next = time.monotonic() + self.REST * (time.monotonic() - started)
        try:
            self.done.emit(path, size)
        except RuntimeError:                     # the launcher closed meanwhile
            pass

    def _finished(self, path: str, _size: int) -> None:
        if path == self._path:
            self._stop = None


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
        self._size_scan = SizeScan()
        self._size_scan.done.connect(self._show_proj_size,
                                     QtCore.Qt.ConnectionType.QueuedConnection)
        self._size_shown_for: str | None = None  # job the size label is about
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
            f"{_size(usage.free)} free of {_size(usage.total)}"
        )

    def _calc_proj_usage(self):
        """Measure the current project's folder in the background; the label
        keeps the last size until the new one is there."""
        if self.launcher.proj_control.job is None:
            logging.debug("No job found in proj_control, skipping project usage calc")
            self.launcher.proj_size_label.clear()
            self._size_shown_for = None
            return
        job_path = str(self.launcher.proj_control.job_path)
        if self._size_shown_for != job_path:
            self.launcher.proj_size_label.setText("Measuring project size…")
            self._size_shown_for = job_path
        self._size_scan.request(job_path)

    def _show_proj_size(self, job_path: str, size: int) -> None:
        """A project's size is known: show it if that project is still open."""
        pc = self.launcher.proj_control
        if pc.job is None or str(pc.job_path) != job_path:
            return
        logging.debug("Project size: %s bytes", size)
        self.launcher.proj_size_label.setText(
            f"This project uses {Services.format_size(size)}")

    # ---------------------- Shot / task lookups ---------------------- #
    #
    # A shot or asset is addressed by its settings key path, for example
    # ("sequences", "sq010", "sh010") or ("assets", "character", "hero").
    # The same path, joined with "/", is its folder under the project.

    def refresh_settings(self) -> bool:
        """Re-read settings (HIO may have saved versions since the last load).
        False if they could not be read; the last known ones are kept."""
        pc = self.launcher.proj_control
        if pc.sm is None:
            return False
        try:
            pc.settings = pc.sm.load()
        except Exception:
            logging.exception("Could not refresh settings")
            return False
        return True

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
        elif level_env["TASK_LEVEL"] == "set":
            try:
                pc.ensure_set_tasks(key_path[-1])
            except OSError:
                logging.exception("Could not create set task folders")
        elif level_env["TASK_LEVEL"] == "asset" and len(key_path) == 3:
            # Assets made before the model task existed have no model folders
            try:
                pc.ensure_asset_tasks(key_path[1], key_path[2])
            except OSError:
                logging.exception("Could not create asset task folders")

        project_env = {
            "PROJECT_PATH": project_path,
            "HOUDINI_SHOTBUILDER_PROJECT_PATH": f"{project_path}/publish/usd/project.json",
            "SHOT_PATH": f"{project_path}/{shot_path}/{task}",
            # The launcher's Houdini files (pythonrc.py: Shot Builder sync and
            # playbar; scripts/lop/*_OnCreated.py: Component/Shot Output
            # publish and render setup) are only found on HOUDINI_PATH
            "HOUDINI_PATH": houdini_path(),
            "UP_AXIS": str(settings.get("up_axis", "Y")),
            "METERS_PER_UNIT": str(settings.get("meters_per_unit", 1.0)),
        }
        project_env.update(level_env)
        if level_env.get("ASSET_NAME") and level_env.get("ASSET_TYPE"):
            # Component Builder exports of this task (hio.asset_publish)
            project_env["ASSET_EXPORT_DIR"] = (
                f"{project_path}/publish/assets/{level_env['ASSET_TYPE']}/"
                f"{level_env['ASSET_NAME']}/{task}/component"
            )
        cache = cache_dir(project_path, settings, key_path, task)
        if cache is not None:
            # Shared caches (e.g. File Cache's Base Directory): made on first write
            project_env["JOB_CACHE"] = str(cache)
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

    def open_in_usdview(self, usd_file) -> bool:
        """
        Open a published USD file, or an hpr: path, in Houdini's usdview (new
        tmux window, with houdini_env and the job's Shot Builder project so
        hpr: paths resolve). Unit layers (asset.usda, shot.usda...) must be
        opened by their hpr: path: their sublayers (./lookdev.usda...) only
        resolve against it, not against the version file on disk.
        """
        is_hpr = str(usd_file).startswith("hpr:")
        usd_file = str(usd_file) if is_hpr else Path(usd_file)
        if not is_hpr and not usd_file.is_file():
            QMessageBox.warning(self.launcher, "Cannot open in usdview",
                                f"File not found:\n{usd_file}")
            return False
        if not shutil.which("tmux"):
            QMessageBox.warning(self.launcher, "Cannot open in usdview",
                                "tmux was not found on PATH.")
            return False
        project_path = str(self.launcher.proj_control.job_path)
        name = Path(usd_file.split(":", 1)[1]).parent.name if is_hpr else usd_file.stem
        cmd = ["tmux", "new-window", "-n", f"usdview-{name}",
               "-e", f"PROJECT_PATH={project_path}",
               "-e", f"HOUDINI_SHOTBUILDER_PROJECT_PATH={project_path}/publish/usd/project.json",
               "-e", f"USD_TO_OPEN={usd_file}",
               "fish", "-c", "houdini_env; usdview $USD_TO_OPEN; exec fish"]
        logging.debug("Running command: %s", cmd)
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            logging.exception("Failed to start tmux")
            QMessageBox.warning(self.launcher, "Cannot open in usdview", str(e))
            return False
        if result.returncode != 0:
            QMessageBox.warning(self.launcher, "Cannot open in usdview",
                                result.stderr.strip() or "tmux new-window failed.")
            return False
        logging.info("Opened %s in usdview", usd_file if is_hpr else usd_file.name)
        return True

    # ---------------------- File Manager ---------------------- #

    def folder_for(self, key_path, task: str | None = None) -> Path:
        """Project folder of a tree node (and optionally one of its tasks)."""
        job = self.launcher.proj_control.job_path
        if is_publish_only(self.node(key_path)):
            return job.joinpath("publish", *key_path)      # no work folders
        path = job.joinpath(*key_path)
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
    def get_folder_size(path: str, stop: threading.Event | None = None) -> int:
        """Recursively calculate total folder size in bytes. Setting `stop`
        ends it early."""
        logging.debug("Calculating folder size for %s", path)
        total_size = 0
        # Files can vanish or be unreadable mid-scan; skip them instead of
        # raising inside the timer callback.
        for root, _dirs, files in os.walk(path, onerror=lambda e: None):
            if stop is not None and stop.is_set():
                break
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
