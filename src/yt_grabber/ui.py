"""Main window: ties the tabs together."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QStyle,
    QTabWidget,
)

from yt_grabber.browser_login import BrowserCookie
from yt_grabber.browser_tab import BrowserTab
from yt_grabber.db import HistoryDB, default_db_path
from yt_grabber.download_tab import DownloadTab
from yt_grabber.downloader import (
    Quality,
    VideoInfo,
    prefetch,
    prefetch_playlist,
    preset_by_label,
    preset_qualities,
)
from yt_grabber.group_dialogs import pick_group
from yt_grabber.group_store import Group, GroupItem, GroupStore, default_groups_path
from yt_grabber.groups_tab import GroupsTab
from yt_grabber.history_tab import HistoryTab
from yt_grabber.playlist_dialog import PlaylistDialog
from yt_grabber.settings import AppSettings
from yt_grabber.settings_tab import SettingsTab
from yt_grabber.theme import ICON_SIZE, themed_icon


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("YT Grabber")
        self.resize(1100, 760)
        self.setMinimumSize(880, 620)

        self._settings = AppSettings()
        self._db = HistoryDB(default_db_path())
        self._groups = GroupStore(default_groups_path())

        self.browser_tab = BrowserTab()
        self.download_tab = DownloadTab(self._settings, self._groups)
        self.groups_tab = GroupsTab(self._groups, self._settings)
        self.history_tab = HistoryTab(self._db)
        self.settings_tab = SettingsTab(self._settings)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setIconSize(ICON_SIZE)
        SP = QStyle.StandardPixmap
        for widget, icon_name, fallback, label in (
            (self.browser_tab, "internet-web-browser", SP.SP_ComputerIcon, "Browser"),
            (self.download_tab, "folder-download", SP.SP_ArrowDown, "Download"),
            (
                self.groups_tab,
                "view-list-details",
                SP.SP_FileDialogDetailedView,
                "Groups",
            ),
            (
                self.history_tab,
                "document-open-recent",
                SP.SP_FileDialogContentsView,
                "History",
            ),
            (self.settings_tab, "configure", SP.SP_DesktopIcon, "Settings"),
        ):
            self.tabs.addTab(widget, themed_icon(icon_name, fallback), label)
        self.setCentralWidget(self.tabs)

        self.browser_tab.download_requested.connect(self._request_download)
        self.history_tab.redownload_requested.connect(self._request_download)
        self.download_tab.download_succeeded.connect(self._on_download_succeeded)
        self.download_tab.added_to_group.connect(self._on_added_to_group)
        self.groups_tab.item_downloaded.connect(self._on_group_item_downloaded)
        self.groups_tab.message.connect(
            lambda text: self.statusBar().showMessage(text, 8000)
        )
        self.browser_tab.quick_add_requested.connect(self._on_quick_add)
        self.browser_tab.playlist_requested.connect(self._open_playlist)
        self.browser_tab.lookahead_requested.connect(self._on_lookahead)
        self.browser_tab.change_quick_target_requested.connect(
            self._choose_quick_target
        )
        self.download_tab.playlist_requested.connect(self._open_playlist)
        self.settings_tab.cookies_imported.connect(self._on_cookies_imported)
        self.settings_tab.sign_out_requested.connect(self._on_sign_out)
        self._settings.download_dir_changed.connect(self.download_tab.set_download_dir)
        self._update_quick_target_label()

    def _request_download(self, url: str) -> None:
        """Send a link to the Download tab, where quality and name are chosen."""
        if not self.download_tab.start_fetch(url):
            QMessageBox.information(
                self,
                "Please wait",
                "A fetch or download is still running. Try again when it finishes.",
            )
            return
        self.tabs.setCurrentWidget(self.download_tab)

    def _on_download_succeeded(self, info: VideoInfo, quality: Quality, path) -> None:
        self._db.add(info.title, info.url, quality.label, str(path))
        self.history_tab.refresh()

    def _on_added_to_group(self, group: Group, title: str) -> None:
        self.groups_tab.refresh(select_group_id=group.id)
        self.statusBar().showMessage(
            f"Added \u201c{title}\u201d to group \u201c{group.name}\u201d.", 6000
        )

    def _on_group_item_downloaded(self, item: GroupItem, path: Path) -> None:
        self._db.add(item.title, item.url, item.quality_label, str(path))
        self.history_tab.refresh()

    def _on_lookahead(self, video_url: str, playlist_url: str) -> None:
        """You've stayed on a page: look it up now, so using it later is instant."""
        if video_url:
            prefetch(video_url)
        if playlist_url:
            prefetch_playlist(playlist_url)

    # ---- Quick add and playlists -----------------------------------------

    def _quick_target(self) -> tuple[Group, Quality] | None:
        group = next(
            (g for g in self._groups.groups() if g.id == self._settings.quick_group_id),
            None,
        )
        quality = preset_by_label(self._settings.quick_quality)
        return (group, quality) if group and quality else None

    def _update_quick_target_label(self) -> None:
        target = self._quick_target()
        if target is None:
            text = "Quick-add target not set (click Quick add to choose)"
        else:
            text = f"Adds to \u201c{target[0].name}\u201d as {target[1].label}"
        self.browser_tab.set_quick_target_text(text)

    def _choose_quick_target(self) -> bool:
        """Ask which group Quick add fills, and at what quality."""
        group = pick_group(self, self._groups, self._settings.download_dir)
        if group is None:
            return False
        labels = [q.label for q in preset_qualities()]
        current = max(
            labels.index(self._settings.quick_quality)
            if self._settings.quick_quality in labels
            else 0,
            0,
        )
        label, accepted = QInputDialog.getItem(
            self,
            "Quick add",
            f"Quality for videos you quick-add to \u201c{group.name}\u201d:",
            labels,
            current,
            False,
        )
        if not accepted:
            return False
        self._settings.quick_group_id = group.id
        self._settings.quick_quality = label
        self.groups_tab.refresh(select_group_id=group.id)  # it may be a new group
        self._update_quick_target_label()
        return True

    def _on_quick_add(self, url: str, title: str) -> None:
        target = self._quick_target()
        if target is None:
            if not self._choose_quick_target():
                return
            target = self._quick_target()
            if target is None:
                return
        group, quality = target
        if self._groups.add_item(group.id, url, title, quality) is None:
            message = f"Already in \u201c{group.name}\u201d at {quality.label}."
        else:
            self.groups_tab.refresh(select_group_id=group.id)
            self.groups_tab.request_size_check(group.id)
            message = f"Added to \u201c{group.name}\u201d \u00b7 {quality.label}"
        self.statusBar().showMessage(message, 6000)

    def _open_playlist(self, url: str) -> None:
        dialog = PlaylistDialog(self, url, self._groups, self._settings)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.group is None:
            return
        self.groups_tab.refresh(select_group_id=dialog.group.id)
        message = f"Added {dialog.added} videos to \u201c{dialog.group.name}\u201d"
        if dialog.skipped:
            message += f" ({dialog.skipped} were already there)"
        self.statusBar().showMessage(message + ". Checking sizes...", 10000)
        self.groups_tab.request_size_check(dialog.group.id)
        self.tabs.setCurrentWidget(self.groups_tab)

    def _on_cookies_imported(self, cookies: list[BrowserCookie]) -> None:
        """Install the imported login and show the user their YouTube."""
        count = self.browser_tab.import_cookies(cookies)
        self.settings_tab.set_login_status(
            f"Imported {count} cookies. If YouTube doesn't show your account, "
            "reload the Browser tab or import again."
        )
        self.tabs.setCurrentWidget(self.browser_tab)
        self.statusBar().showMessage("Login imported. YouTube was reloaded.", 6000)

    def _on_sign_out(self) -> None:
        self.browser_tab.clear_login()
        self.settings_tab.set_login_status(
            "Signed out. The app's cookies were deleted."
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        self.download_tab.shutdown()
        self.groups_tab.shutdown()
        self.settings_tab.shutdown()
        self.browser_tab.shutdown()
        self._db.close()
        self._groups.close()
        super().closeEvent(event)
