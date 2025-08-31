import logging
from getpass import getuser
from PyQt6.QtCore import QObject, pyqtSignal


class QTextBrowserHandler(logging.Handler, QObject):
    """Custom logging handler that sends logs to a QTextBrowser safely."""

    log_signal = pyqtSignal(str)

    def __init__(self, browser):
        logging.Handler.__init__(self)
        QObject.__init__(self)
        self.browser = browser
        self.log_signal.connect(self._append_to_browser)

    def emit(self, record):
        msg = self.format(record)
        self.log_signal.emit(msg)

    def _append_to_browser(self, msg: str):
        self.browser.append(msg)


class LoggerSetup:
    """Helper to configure logging for both console and QTextBrowser."""

    def __init__(self, browser=None, level=logging.INFO):
        self.logger = logging.getLogger()  # root logger
        self.logger.setLevel(level)

        # Formatter includes username
        user = getuser()
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] [" + user + "]: %(message)s"
        )

        # QTextBrowser logging
        if browser:
            text_browser_handler = QTextBrowserHandler(browser)
            text_browser_handler.setFormatter(formatter)
            self.logger.addHandler(text_browser_handler)

    def get_logger(self):
        return self.logger
