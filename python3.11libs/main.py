"""
Main application entry point for the Project Launcher.

This script initializes a PyQt6 application, applies a modern dark
theme using the `qtmodern` library, loads the root project path from
the `PROJECTS` environment variable, and launches the `Launcher` window.
The window is wrapped in a `qtmodern` ModernWindow for a polished UI
and is automatically centered on the user's primary screen.

Functions:
    center_window(window):
        Centers the provided window on the primary screen.

    main():
        Initializes the QApplication, creates and displays the
        main application window, and starts the event loop.
"""

import os
import sys
from PyQt6.QtWidgets import QApplication

import qtmodern.styles
import qtmodern.windows
from launcher.launcher import Launcher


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
    window_geometry = window.frameGeometry()
    window_geometry.moveCenter(screen_geometry.center())
    window.move(window_geometry.topLeft())


def main():
    """
    Application entry point.

    Initializes the QApplication, creates and styles the main window,
    wraps it with a qtmodern ModernWindow, centers it on the screen,
    and starts the event loop.
    """
    app = QApplication(sys.argv)

    # Load root path from environment
    root_path = os.getenv("PROJECTS")
    if not root_path:
        raise EnvironmentError("PROJECTS environment variable not set.")

    # Create main application window
    win = Launcher(root_path)

    # Apply dark modern style
    qtmodern.styles.dark(app)

    # Wrap window with ModernWindow container
    mw = qtmodern.windows.ModernWindow(win)
    mw.show()

    # Center the window on screen
    center_window(mw)

    # Start event loop
    app.exec()


if __name__ == "__main__":
    main()
