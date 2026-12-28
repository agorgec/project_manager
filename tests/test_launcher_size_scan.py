"""The launcher measures the project size without holding up the window. Runs
itself in its own process, like test_launcher_refresh."""

import os
import subprocess
import sys
from pathlib import Path

LIBS = Path(__file__).resolve().parents[1] / "python3.11libs"


def test_size_scan_in_its_own_process(tmp_path):
    import importlib.util

    import pytest
    if importlib.util.find_spec("PyQt6") is None:
        pytest.skip("needs PyQt6")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(LIBS),
           "PROJ_LAUNCHER_USER_SETTINGS": str(tmp_path / "user.json")}
    done = subprocess.run([sys.executable, __file__, str(tmp_path / "projects")],
                          env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def check(root: Path) -> None:
    from PyQt6.QtWidgets import QApplication
    app = QApplication([])

    import threading
    import time

    from launcher.launcher import Launcher
    from launcher.services import Services
    from utils.domain import Job
    from utils.projcontrol import ProjectController

    root.mkdir()
    ProjectController(root, Job("show", 24)).create_job()
    window = Launcher(root)

    def wait(condition):
        end = time.monotonic() + 10
        while not condition():
            assert time.monotonic() < end, window.proj_size_label.text()
            app.processEvents()
            time.sleep(0.01)

    label, services = window.proj_size_label, window.services
    wait(lambda: label.text().startswith("This project uses"))

    go, asked, real = threading.Event(), [], Services.get_folder_size

    def slow(path, stop=None):
        asked.append(path)
        go.wait(10)
        return 5 * 1024**3
    Services.get_folder_size = staticmethod(slow)
    try:
        services._size_scan._next = 0
        shown = label.text()
        for _ in range(3):                     # returns at once, one scan at a time
            services.update_usage()
        wait(lambda: asked)
        assert len(asked) == 1 and label.text() == shown
        go.set()
        wait(lambda: label.text() == "This project uses 5.00 GB")
    finally:
        go.set()
        Services.get_folder_size = staticmethod(real)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
