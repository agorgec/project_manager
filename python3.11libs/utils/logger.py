"""
logger_setup.py

This module provides a custom logging setup designed for PySide6 applications.
It includes a handler (`QTextBrowserHandler`) that safely redirects log
messages to a QTextBrowser widget in the GUI, as well as a helper class
(`LoggerSetup`) to configure both console and GUI logging.

Features:
---------
- Redirect Python `logging` output into a QTextBrowser widget.
- Automatically include the current system username in log messages.
- Configurable log levels (default: INFO).
- Easy integration into PySide6 applications.

Example:
    from PySide6.QtWidgets import QTextBrowser
    from logger_setup import LoggerSetup

    browser = QTextBrowser()
    logger_setup = LoggerSetup(browser, level=logging.DEBUG)
    logger = logger_setup.get_logger()

    logger.info("Application started")
"""

import logging
import weakref
from getpass import getuser
from PySide6.QtCore import QObject, Signal, Slot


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

    @Slot()
    def _on_browser_deleted(self):
        """Called when the QTextBrowser is deleted."""
        self._browser_ref = lambda: None  # replace with no-op ref

    @Slot(str)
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

        if browser:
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
