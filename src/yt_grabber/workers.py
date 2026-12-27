"""Background threads so the UI never freezes."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from yt_grabber.browser_login import load_google_cookies
from yt_grabber.downloader import (
    DownloadCancelledError,
    Quality,
    download,
    fetch_info,
    fetch_item_details,
    fetch_playlist,
    fetch_thumbnail,
)
from yt_grabber.group_store import GroupItem


class FetchWorker(QThread):
    succeeded = Signal(object)  # VideoInfo, as soon as it is known
    thumbnail_ready = Signal(object)  # bytes or None, a moment later
    failed = Signal(str)

    def __init__(self, url: str) -> None:
        super().__init__()
        self._url = url

    def run(self) -> None:
        try:
            info = fetch_info(self._url)
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(info)  # show the title and sizes without waiting
        self.thumbnail_ready.emit(fetch_thumbnail(info.thumbnail_url))


class DownloadWorker(QThread):
    progress = Signal(object)  # Progress
    succeeded = Signal(object)  # Path | None
    cancelled = Signal()
    failed = Signal(str)

    def __init__(
        self, url: str, quality: Quality, dest_dir: Path, filename: str | None = None
    ) -> None:
        super().__init__()
        self._url = url
        self._quality = quality
        self._dest_dir = dest_dir
        self._filename = filename
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            path = download(
                self._url,
                self._quality,
                self._dest_dir,
                self.progress.emit,
                self._cancel_event,
                self._filename,
            )
        except DownloadCancelledError:
            self.cancelled.emit()
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.succeeded.emit(path)


class GroupDownloadWorker(QThread):
    """Downloads a list of group items one after another.

    A failing item is reported and skipped, so one bad video never stops the
    rest of the group. Cancelling stops the current item and the whole run.
    """

    item_started = Signal(int, int, object)  # position (1-based), total, GroupItem
    progress = Signal(object)  # Progress
    item_succeeded = Signal(object, object)  # GroupItem, Path | None
    item_failed = Signal(object, str)  # GroupItem, message
    all_done = Signal(int, int)  # succeeded count, failed count
    cancelled = Signal()

    def __init__(self, items: list[GroupItem], dest_dir: Path) -> None:
        super().__init__()
        self._items = items
        self._dest_dir = dest_dir
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        succeeded = failed = 0
        total = len(self._items)
        for position, item in enumerate(self._items, start=1):
            if self._cancel_event.is_set():
                self.cancelled.emit()
                return
            self.item_started.emit(position, total, item)
            try:
                path = download(
                    item.url,
                    item.quality,
                    self._dest_dir,
                    self.progress.emit,
                    self._cancel_event,
                    item.filename,
                )
            except DownloadCancelledError:
                self.cancelled.emit()
                return
            except Exception as exc:
                failed += 1
                self.item_failed.emit(item, str(exc))
            else:
                succeeded += 1
                self.item_succeeded.emit(item, path)
        self.all_done.emit(succeeded, failed)


class LoginImportWorker(QThread):
    """Reads Google cookies from a real browser (can be slow if a keyring asks)."""

    succeeded = Signal(object)  # list[BrowserCookie]
    failed = Signal(str)

    def __init__(self, browser: str, profile: str | None) -> None:
        super().__init__()
        self._browser = browser
        self._profile = profile

    def run(self) -> None:
        try:
            self.succeeded.emit(load_google_cookies(self._browser, self._profile))
        except Exception as exc:
            self.failed.emit(str(exc))


def looks_unnamed(title: str, url: str) -> bool:
    """True if a stored title is only a placeholder (a URL, 'YouTube', nothing)."""
    clean = title.strip()
    return (
        not clean
        or clean == url
        or clean.startswith(("http://", "https://"))
        or clean in ("YouTube", "Untitled")
    )


class PlaylistWorker(QThread):
    succeeded = Signal(object)  # PlaylistInfo
    failed = Signal(str)

    def __init__(self, url: str) -> None:
        super().__init__()
        self._url = url

    def run(self) -> None:
        try:
            self.succeeded.emit(fetch_playlist(self._url))
        except Exception as exc:
            self.failed.emit(str(exc))


class SizeCheckWorker(QThread):
    """Looks up the size (and a proper title) of group items, a few at a time."""

    PARALLEL = 3  # enough to be quick, few enough to stay polite to YouTube

    # item id, better title ("" = keep), size in bytes or None, is estimate
    item_checked = Signal(int, str, object, bool)
    progress = Signal(int, int)  # checked so far, total
    all_done = Signal()

    def __init__(self, items: list[GroupItem]) -> None:
        super().__init__()
        self._items = items
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def _look_up(self, item: GroupItem) -> tuple[GroupItem, object]:
        if self._cancel_event.is_set():
            return item, None
        try:
            return item, fetch_item_details(item.url, item.quality)
        except Exception:
            return item, None

    def run(self) -> None:
        total = len(self._items)
        with ThreadPoolExecutor(max_workers=self.PARALLEL) as pool:
            for done, (item, details) in enumerate(
                pool.map(self._look_up, self._items), start=1
            ):
                if details is not None:
                    title = details.title if looks_unnamed(item.title, item.url) else ""
                    self.item_checked.emit(
                        item.id, title, details.size_bytes, details.size_is_estimate
                    )
                self.progress.emit(done, total)
        self.all_done.emit()
