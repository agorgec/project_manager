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
from getpass import getuser
from PySide6.QtCore import QObject, Signal
from PySide6 import QtCore


class LogEmitter(QObject):
    log_signal = Signal(str)


class QTextBrowserHandler(logging.Handler):
    def __init__(self, browser):
        super().__init__()
        self.browser = browser
        self.emitter = LogEmitter()
        self.emitter.log_signal.connect(self._append_to_browser)

    def emit(self, record: logging.LogRecord):
        msg = self.format(record)
        self.emitter.log_signal.emit(msg)

    @QtCore.Slot(str)
    def _append_to_browser(self, msg: str):
        self.browser.append(msg)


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

        # Add QTextBrowser handler if a browser widget is provided
        if browser:
            text_browser_handler = QTextBrowserHandler(browser)
            text_browser_handler.setFormatter(formatter)
            self.logger.addHandler(text_browser_handler)

        # Console handler can also be added if desired
        # (currently, root logger defaults to sys.stderr without adding a handler)

    def get_logger(self):
        """
        Retrieve the configured logger.

        Returns:
            logging.Logger: The root logger configured with handlers.
        """
        return self.logger
