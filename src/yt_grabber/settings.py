"""App-wide settings, stored with QSettings."""

from __future__ import annotations

from PySide6.QtCore import QObject, QSettings, QStandardPaths, Signal


class AppSettings(QObject):
    download_dir_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._q = QSettings("yt-grabber", "yt-grabber")

    @property
    def download_dir(self) -> str:
        fallback = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation
        )
        return str(self._q.value("download_dir", fallback))

    @download_dir.setter
    def download_dir(self, value: str) -> None:
        self._q.setValue("download_dir", value)
        self.download_dir_changed.emit(value)

    @property
    def quick_group_id(self) -> int:
        return int(self._q.value("quick_group_id", 0) or 0)

    @quick_group_id.setter
    def quick_group_id(self, value: int) -> None:
        self._q.setValue("quick_group_id", value)

    @property
    def quick_quality(self) -> str:
        return str(self._q.value("quick_quality", "Audio only (MP3)"))

    @quick_quality.setter
    def quick_quality(self, value: str) -> None:
        self._q.setValue("quick_quality", value)

    @property
    def login_browser(self) -> str:
        return str(self._q.value("login_browser", ""))

    @login_browser.setter
    def login_browser(self, value: str) -> None:
        self._q.setValue("login_browser", value)

    @property
    def login_profile(self) -> str:
        return str(self._q.value("login_profile", ""))

    @login_profile.setter
    def login_profile(self, value: str) -> None:
        self._q.setValue("login_profile", value)
