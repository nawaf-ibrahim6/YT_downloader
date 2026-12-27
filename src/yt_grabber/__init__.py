"""YT Grabber: a small YouTube downloader."""

import logging
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QWidget

from yt_grabber.instance import InstanceGuard
from yt_grabber.paths import app_data_dir
from yt_grabber.theme import STYLESHEET
from yt_grabber.ui import MainWindow

APP_ID = "yt-grabber"
ICON_PATH = Path(__file__).parent / "resources" / "yt-grabber.svg"


def _setup_logging() -> None:
    """Without a terminal, errors would vanish, so write them to a log file."""
    directory = app_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=directory / "app.log",
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    logging.getLogger("yt_grabber").setLevel(logging.INFO)  # lookup timings

    def log_uncaught(exc_type, exc, tb) -> None:
        logging.critical("Uncaught exception", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = log_uncaught


def _bring_to_front(window: QWidget) -> None:
    window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()


def main() -> None:
    _setup_logging()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName("YT Grabber")
    app.setDesktopFileName(APP_ID)  # lets the desktop match window and launcher
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    app.setStyleSheet(STYLESHEET)

    guard = InstanceGuard()
    if not guard.acquire():
        sys.exit(0)  # another copy is running and was asked to come forward
    app.aboutToQuit.connect(guard.release)

    window = MainWindow()
    guard.activated.connect(lambda: _bring_to_front(window))
    window.show()
    sys.exit(app.exec())
