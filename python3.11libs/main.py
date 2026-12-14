"""
Main application entry point for the Project Launcher.

This script initializes a PyQt6 application, loads the root project path
from the `PROJECTS` environment variable, and launches the `Launcher`
window centered on the user's primary screen.

PyQt6 aborts the process on an exception raised inside a slot; the
exception hook installed here logs it and shows a message instead.

Functions:
    center_window(window):
        Centers the provided window on the primary screen.

    main():
        Initializes the QApplication, creates and displays the
        main application window, and starts the event loop.
"""

import logging
import os
import sys
import traceback
from PyQt6.QtWidgets import QApplication, QMessageBox

from launcher.launcher import Launcher
from utils.theme import load_stylesheet


def center_window(window):
    """
    Center the given window on the primary screen.

    Args:
        window (QWidget): The window to center.
    """
    screen = QApplication.primaryScreen()
    if not screen:
        return  # Safety check if no screen is available

    screen_geometry = screen.availableGeometry()

    # Fit the window to the screen. With display scaling (e.g. 150% on a
    # 1080p Wayland desktop) the usable area can be smaller than the
    # window's designed size, which would push parts of it off screen.
    width = min(window.width(), int(screen_geometry.width() * 0.9))
    height = min(window.height(), int(screen_geometry.height() * 0.9))
    window.resize(max(width, window.minimumWidth()), max(height, window.minimumHeight()))

    window_geometry = window.frameGeometry()
    window_geometry.moveCenter(screen_geometry.center())
    window.move(window_geometry.topLeft())


def _excepthook(exc_type, exc, tb):
    """Log unexpected errors and show them instead of aborting the app."""
    logging.error("Unhandled error", exc_info=(exc_type, exc, tb))
    if QApplication.instance() is not None:
        details = "".join(traceback.format_exception(exc_type, exc, tb))
        box = QMessageBox(QMessageBox.Icon.Critical, "Unexpected error", str(exc))
        box.setDetailedText(details)
        box.exec()


def main():
    """
    Application entry point.

    Initializes the QApplication, creates the main window, centers it on
    the screen, and starts the event loop.
    """
    sys.excepthook = _excepthook
    app = QApplication(sys.argv)
    app.setStyle("Fusion")  # consistent base for the stylesheet
    app.setStyleSheet(load_stylesheet())

    # Load root path from environment
    root_path = os.getenv("PROJECTS")
    if not root_path:
        raise EnvironmentError("PROJECTS environment variable not set.")

    # Create main application window
    win = Launcher(root_path)
    win.show()

    # Center the window on screen
    center_window(win)

    # Start event loop
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
