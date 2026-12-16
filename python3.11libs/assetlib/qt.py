"""
qt.py

The Qt binding of the host: PySide6 in Houdini, PyQt6 in the launcher.
The asset library widgets import Qt from here so one browser serves both.

    from assetlib.qt import QtCore, QtGui, QtWidgets, Signal

PyQt6 is used when it is already loaded (the launcher imports it before
the library) or when PySide6 is not installed.
"""

from __future__ import annotations

import sys

if "PyQt6" in sys.modules and "PySide6" not in sys.modules:
    BINDING = "PyQt6"
else:
    try:
        import PySide6  # noqa: F401
        BINDING = "PySide6"
    except ImportError:
        BINDING = "PyQt6"

if BINDING == "PySide6":
    from PySide6 import QtCore, QtGui, QtWidgets
    Signal = QtCore.Signal
else:
    from PyQt6 import QtCore, QtGui, QtWidgets
    Signal = QtCore.pyqtSignal

__all__ = ["BINDING", "QtCore", "QtGui", "QtWidgets", "Signal"]
