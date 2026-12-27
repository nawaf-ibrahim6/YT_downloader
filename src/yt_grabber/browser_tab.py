"""The Browser tab: embedded YouTube with a "download this video?" prompt."""

from __future__ import annotations

import re
from urllib.parse import quote_plus

from PySide6.QtCore import QDateTime, Qt, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from yt_grabber.browser_login import BrowserCookie
from yt_grabber.paths import app_data_dir
from yt_grabber.theme import themed_icon
from yt_grabber.youtube_urls import extract_playlist_url, extract_video_url

HOME_URL = "https://www.youtube.com"
GENERIC_PROMPT = "Download this video?"
PAUSE_VIDEO_JS = (
    "(() => { const v = document.querySelector('video'); if (v) v.pause(); })()"
)


def _make_profile(parent: QWidget) -> QWebEngineProfile:
    """A named profile keeps cookies, so you stay logged in between runs."""
    storage = app_data_dir() / "webprofile"
    storage.mkdir(parents=True, exist_ok=True)

    profile = QWebEngineProfile("yt-grabber", parent)
    profile.setPersistentStoragePath(str(storage / "storage"))
    profile.setCachePath(str(storage / "cache"))
    profile.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
    )
    # Google is more willing to show its sign-in page to a browser that doesn't
    # announce itself as QtWebEngine, so strip that token from the user agent.
    profile.setHttpUserAgent(re.sub(r"\s*QtWebEngine/\S+", "", profile.httpUserAgent()))
    return profile


def _clean_title(title: str) -> str:
    title = re.sub(r"^\(\d+\)\s*", "", title)  # "(3) " notification prefix
    return re.sub(r"\s*-\s*YouTube$", "", title).strip()


class BrowserTab(QWidget):
    download_requested = Signal(str)  # clean video URL
    quick_add_requested = Signal(str, str)  # clean video URL, page title
    playlist_requested = Signal(str)  # clean playlist URL
    change_quick_target_requested = Signal()
    # You stayed on a page for a moment: its video URL and playlist URL ('' = none).
    lookahead_requested = Signal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self._video_url: str | None = None
        self._dismissed_url: str | None = None
        self._playlist_url: str | None = None
        self._dwell_timer = QTimer(self)
        self._dwell_timer.setSingleShot(True)
        self._dwell_timer.setInterval(2500)
        self._dwell_timer.timeout.connect(self._on_dwell)

        self._profile = _make_profile(self)
        self._page = QWebEnginePage(self._profile, self)
        self.view = QWebEngineView()
        self.view.setPage(self._page)

        self._build_ui()
        self._add_shortcuts()

        self.view.urlChanged.connect(self._on_url_changed)
        self.view.titleChanged.connect(self._on_title_changed)
        self.view.loadFinished.connect(self._update_nav)
        self.view.load(QUrl(HOME_URL))

    # ---- Public API ------------------------------------------------------

    def import_cookies(self, cookies: list[BrowserCookie]) -> int:
        """Install a login copied from the user's real browser, then reload."""
        store = self._profile.cookieStore()
        for c in cookies:
            cookie = QNetworkCookie(c.name.encode(), c.value.encode())
            if c.domain.startswith("."):
                cookie.setDomain(c.domain)  # host-only cookies get no domain
            cookie.setPath(c.path)
            cookie.setSecure(c.secure)
            if c.expires:
                cookie.setExpirationDate(QDateTime.fromSecsSinceEpoch(c.expires))
            store.setCookie(cookie, QUrl(f"https://{c.domain.lstrip('.')}{c.path}"))
        self.view.load(QUrl(HOME_URL))
        return len(cookies)

    def clear_login(self) -> None:
        """Delete every cookie in the app's browser, which signs it out."""
        self._profile.cookieStore().deleteAllCookies()
        self.view.load(QUrl(HOME_URL))

    def shutdown(self) -> None:
        """Release the page before the profile to avoid WebEngine warnings."""
        self.view.setPage(None)
        self._page.deleteLater()

    # ---- UI construction -------------------------------------------------

    def _build_ui(self) -> None:
        self.back_btn = self._icon_button(
            "go-previous", QStyle.StandardPixmap.SP_ArrowBack, "Back"
        )
        self.back_btn.clicked.connect(self.view.back)
        self.forward_btn = self._icon_button(
            "go-next", QStyle.StandardPixmap.SP_ArrowForward, "Forward"
        )
        self.forward_btn.clicked.connect(self.view.forward)
        self.reload_btn = self._icon_button(
            "view-refresh", QStyle.StandardPixmap.SP_BrowserReload, "Reload"
        )
        self.reload_btn.clicked.connect(self.view.reload)
        self.home_btn = self._icon_button(
            "go-home", QStyle.StandardPixmap.SP_DirHomeIcon, "YouTube home"
        )
        self.home_btn.clicked.connect(lambda: self.view.load(QUrl(HOME_URL)))

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("Search YouTube or enter an address")
        self.url_edit.returnPressed.connect(self._on_address_entered)

        self.download_nav_btn = QPushButton("Download this video")
        self.download_nav_btn.setObjectName("primary")
        self.download_nav_btn.setIcon(
            themed_icon("folder-download", QStyle.StandardPixmap.SP_ArrowDown)
        )
        self.download_nav_btn.clicked.connect(self._request_download)

        nav = QHBoxLayout()
        for widget in (self.back_btn, self.forward_btn, self.reload_btn, self.home_btn):
            nav.addWidget(widget)
        nav.addWidget(self.url_edit, 1)
        nav.addWidget(self.download_nav_btn)

        self.banner = QFrame()
        self.banner.setObjectName("banner")
        self.banner_label = QLabel(GENERIC_PROMPT)
        self.banner_download_btn = QPushButton("Download...")
        self.banner_download_btn.clicked.connect(self._request_download)
        self.banner_dismiss_btn = QPushButton("Not now")
        self.banner_dismiss_btn.clicked.connect(self._dismiss_banner)
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.addWidget(self.banner_label, 1)
        banner_layout.addWidget(self.banner_download_btn)
        banner_layout.addWidget(self.banner_dismiss_btn)
        self.banner.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        layout.addLayout(nav)
        layout.addWidget(self.banner)
        layout.addWidget(self.view, 1)

        self._update_nav()

    @staticmethod
    def _icon_button(theme_name: str, fallback: QStyle.StandardPixmap, tip: str):
        button = QPushButton()
        button.setIcon(themed_icon(theme_name, fallback))
        button.setToolTip(tip)
        button.setFixedWidth(40)
        return button

    # ---- Navigation ------------------------------------------------------

    def _on_address_entered(self) -> None:
        text = self.url_edit.text().strip()
        if not text:
            return
        if " " in text or "." not in text:
            self.view.load(
                QUrl(f"https://www.youtube.com/results?search_query={quote_plus(text)}")
            )
        else:
            self.view.load(QUrl.fromUserInput(text))

    def _update_nav(self) -> None:
        history = self.view.history()
        self.back_btn.setEnabled(history.canGoBack())
        self.forward_btn.setEnabled(history.canGoForward())

    def _on_url_changed(self, url: QUrl) -> None:
        text = url.toString()
        self.url_edit.setText(text)
        self.url_edit.setCursorPosition(0)
        self._update_nav()

        self._video_url = extract_video_url(text)
        self._playlist_url = extract_playlist_url(text)
        self.download_nav_btn.setEnabled(self._video_url is not None)
        self._update_shortcuts()

        key = self._video_url or self._playlist_url
        if key is None:
            self._dwell_timer.stop()
            self._dismissed_url = None  # left the page; ask again next time
            self.banner.hide()
        else:
            self._dwell_timer.start()  # restarts if you move on quickly
            if key != self._dismissed_url:
                self._show_banner()

    def _on_title_changed(self, title: str) -> None:
        if self._video_url is None or self._video_url == self._dismissed_url:
            return
        clean = _clean_title(title)
        if clean and clean != "YouTube":
            self.banner_label.setText(f"Download \u201c{clean}\u201d?")

    # ---- Download prompt -------------------------------------------------

    def _dismiss_banner(self) -> None:
        self._dismissed_url = self._video_url or self._playlist_url
        self.banner.hide()

    def _request_download(self) -> None:
        if self._video_url is None:
            return
        self.view.page().runJavaScript(PAUSE_VIDEO_JS)
        self.banner.hide()
        self.download_requested.emit(self._video_url)

    # ---- Quick add and playlist shortcuts --------------------------------

    def _add_shortcuts(self) -> None:
        """Add the Quick add and Playlist buttons to the toolbar and the prompt bar."""
        self.quick_btn = QToolButton()
        self.quick_btn.setText("Quick add")
        self.quick_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.quick_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.quick_btn.setIcon(
            themed_icon("list-add", QStyle.StandardPixmap.SP_FileDialogNewFolder)
        )
        menu = QMenu(self.quick_btn)
        self.target_action = menu.addAction("Quick-add target not set")
        self.target_action.setEnabled(False)
        menu.addSeparator()
        change = menu.addAction("Change target...")
        change.triggered.connect(self.change_quick_target_requested)
        self.quick_btn.setMenu(menu)
        self.quick_btn.clicked.connect(self._request_quick_add)

        self.playlist_nav_btn = QPushButton("Playlist")
        self.playlist_nav_btn.setToolTip("Choose videos from this playlist")
        self.playlist_nav_btn.clicked.connect(self._request_playlist)

        nav = self.layout().itemAt(0).layout()  # the toolbar row from _build_ui
        nav.insertWidget(nav.count() - 1, self.playlist_nav_btn)
        nav.insertWidget(nav.count() - 1, self.quick_btn)  # just before Download

        self.banner_quick_btn = QPushButton("Quick add")
        self.banner_quick_btn.clicked.connect(self._request_quick_add)
        self.banner_playlist_btn = QPushButton("Choose from playlist...")
        self.banner_playlist_btn.clicked.connect(self._request_playlist)
        banner_layout = self.banner.layout()
        position = banner_layout.indexOf(self.banner_download_btn)
        banner_layout.insertWidget(position, self.banner_quick_btn)
        banner_layout.insertWidget(position, self.banner_playlist_btn)
        self._update_shortcuts()

    def _update_shortcuts(self) -> None:
        self.quick_btn.setEnabled(self._video_url is not None)
        self.playlist_nav_btn.setVisible(self._playlist_url is not None)

    def _show_banner(self) -> None:
        has_video = self._video_url is not None
        self.banner_label.setText(GENERIC_PROMPT if has_video else "This is a playlist")
        self.banner_download_btn.setVisible(has_video)
        self.banner_quick_btn.setVisible(has_video)
        self.banner_playlist_btn.setVisible(self._playlist_url is not None)
        self.banner.show()

    def set_quick_target_text(self, text: str) -> None:
        self.target_action.setText(text)
        self.quick_btn.setToolTip(f"Add this video to your group in one click\n{text}")

    def _request_quick_add(self) -> None:
        if self._video_url is None:
            return
        title = _clean_title(self.view.title())
        if not title or title == "YouTube":
            title = self._video_url  # "Check sizes" replaces it with the real title
        self.quick_add_requested.emit(self._video_url, title)

    def _request_playlist(self) -> None:
        if self._playlist_url is None:
            return
        self.view.page().runJavaScript(PAUSE_VIDEO_JS)
        self.banner.hide()
        self.playlist_requested.emit(self._playlist_url)

    def _on_dwell(self) -> None:
        self.lookahead_requested.emit(self._video_url or "", self._playlist_url or "")
