"""
logger_setup.py

This module provides a custom logging setup designed for PyQt applications.
It includes a handler (`QTextBrowserHandler`) that safely redirects log
messages to a QTextBrowser widget in the GUI, as well as a helper class
(`LoggerSetup`) to configure both console and GUI logging.

Features:
---------
- Redirect Python `logging` output into a QTextBrowser widget.
- Automatically include the current system username in log messages.
- Configurable log levels (default: INFO).
- Easy integration into PyQt applications.

Example:
    from PyQt6.QtWidgets import QTextBrowser
    from logger_setup import LoggerSetup

    browser = QTextBrowser()
    logger_setup = LoggerSetup(browser, level=logging.DEBUG)
    logger = logger_setup.get_logger()

    logger.info("Application started")
"""

import logging
from getpass import getuser
from PyQt6.QtCore import QObject, pyqtSignal


class QTextBrowserHandler(logging.Handler, QObject):
    """
    Custom logging handler that emits log messages as signals,
    which are then appended to a QTextBrowser widget in a thread-safe way.
    """

    # Signal that carries the log message string
    log_signal = pyqtSignal(str)

    def __init__(self, browser):
        """
        Initialize the handler.

        Args:
            browser (QTextBrowser): The QTextBrowser widget to display logs in.
        """
        logging.Handler.__init__(self)
        QObject.__init__(self)

        self.browser = browser
        # Connect log signal to the append method
        self.log_signal.connect(self._append_to_browser)

    def emit(self, record):
        """
        Format and send the log record to the QTextBrowser.

        Args:
            record (logging.LogRecord): The log record to emit.
        """
        msg = self.format(record)
        self.log_signal.emit(msg)

    def _append_to_browser(self, msg: str):
        """
        Append a log message to the QTextBrowser.

        Args:
            msg (str): The formatted log message.
        """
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
