"""
logger.py

This module provides a custom logging setup for Qt applications. It works
with whichever Qt binding the application already loaded (PyQt6 for the
launcher, PySide6 inside Houdini), so the two are never mixed in one
process.
It includes a handler (`QTextBrowserHandler`) that safely redirects log
messages to a QTextBrowser widget in the GUI, as well as a helper class
(`LoggerSetup`) to configure both console and GUI logging.

Features:
---------
- Redirect Python `logging` output into a QTextBrowser widget.
- Automatically include the current system username in log messages.
- Configurable log levels (default: INFO).
- Handlers remove themselves when their widget is destroyed.

Example:
    from PySide6.QtWidgets import QTextBrowser
    from utils.logger import LoggerSetup

    browser = QTextBrowser()
    logger_setup = LoggerSetup(browser, level=logging.DEBUG)
    logger = logger_setup.get_logger()

    logger.info("Application started")
"""

import logging
import sys
import weakref
from getpass import getuser

# Use the binding that is already loaded; default to PySide6 (Houdini).
if "PyQt6" in sys.modules and "PySide6" not in sys.modules:
    from PyQt6.QtCore import QObject, pyqtSignal as Signal
else:
    from PySide6.QtCore import QObject, Signal


class LogEmitter(QObject):
    log_signal = Signal(str)


class QTextBrowserHandler(logging.Handler):
    """Logging handler that safely sends log messages to a QTextBrowser."""

    def __init__(self, browser):
        super().__init__()
        self._browser_ref = weakref.ref(
            browser
        )  # weak reference avoids dangling pointer
        self.emitter = LogEmitter()
        self.emitter.log_signal.connect(self._append_to_browser)

        # Clear reference when browser is destroyed
        browser.destroyed.connect(self._on_browser_deleted)

    def emit(self, record: logging.LogRecord):
        msg = self.format(record)
        self.emitter.log_signal.emit(msg)

    def _on_browser_deleted(self, *_):
        """Called when the QTextBrowser is deleted: detach this handler."""
        self._browser_ref = lambda: None  # replace with no-op ref
        logging.getLogger().removeHandler(self)

    # Plain method: this handler is not a QObject, so no @Slot decorator
    def _append_to_browser(self, msg: str):
        browser = self._browser_ref()
        if browser is not None:  # still alive
            browser.append(msg)


class LoggerSetup:
    """
    Helper class for configuring Python logging with optional QTextBrowser output.
    """

    def __init__(self, browser=None, level=logging.INFO):
        """
        Initialize the logging setup.

        Args:
            browser (QTextBrowser, optional): If provided, log messages are also
                displayed in this QTextBrowser widget.
            level (int): Logging level (default: logging.INFO).
        """
        self.logger = logging.getLogger()  # root logger
        self.logger.setLevel(level)

        # Include username in logs for context
        user = getuser()
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] [" + user + "]: %(message)s"
        )

        if browser is not None:
            # One handler per widget: drop any left over from earlier setups
            for handler in list(self.logger.handlers):
                if isinstance(handler, QTextBrowserHandler) and (
                    handler._browser_ref() is None
                    or handler._browser_ref() is browser
                ):
                    self.logger.removeHandler(handler)
            text_browser_handler = QTextBrowserHandler(browser)
            text_browser_handler.setFormatter(formatter)
            self.logger.addHandler(text_browser_handler)

    def get_logger(self):
        """
        Retrieve the configured logger.

        Returns:
            logging.Logger: The root logger configured with handlers.
        """
        return self.logger
