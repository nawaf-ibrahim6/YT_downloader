"""The Download tab: paste a link, pick a quality, download."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPalette, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from yt_grabber.downloader import Progress, Quality, VideoInfo
from yt_grabber.formatting import describe_progress, quality_text
from yt_grabber.group_dialogs import pick_group
from yt_grabber.group_store import GroupStore
from yt_grabber.opener import open_file, open_folder
from yt_grabber.settings import AppSettings
from yt_grabber.theme import rounded_cover_pixmap, themed_icon
from yt_grabber.workers import DownloadWorker, FetchWorker
from yt_grabber.youtube_urls import extract_playlist_url, extract_video_url

THUMB_WIDTH, THUMB_HEIGHT = 256, 144
EMPTY_TITLE = "No video loaded"
EMPTY_HINT = (
    "Paste a link above, or open a video in the Browser tab "
    "and press \u201cDownload this video\u201d."
)


class DownloadTab(QWidget):
    # Emitted after a successful download: VideoInfo, Quality, Path.
    download_succeeded = Signal(object, object, object)
    # Emitted after a video is added to a group: Group, video title.
    added_to_group = Signal(object, str)
    # A playlist link (not a single video) was entered: its clean URL.
    playlist_requested = Signal(str)

    def __init__(self, settings: AppSettings, store: GroupStore) -> None:
        super().__init__()
        self._settings = settings
        self._store = store
        self._fetch_worker: FetchWorker | None = None
        self._download_worker: DownloadWorker | None = None
        self._info: VideoInfo | None = None
        self._active_quality: Quality | None = None
        self._active_dest = Path()
        self._last_path: Path | None = None

        self._build_ui()
        self._update_controls()

    # ---- Public API ------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        fetching = self._fetch_worker is not None and self._fetch_worker.isRunning()
        downloading = (
            self._download_worker is not None and self._download_worker.isRunning()
        )
        return fetching or downloading

    def start_fetch(self, url: str) -> bool:
        """Fill in a link and fetch it, as if the user had pasted it.

        Returns False (and does nothing) if a fetch or download is running.
        """
        if self.is_busy:
            return False
        self.url_edit.setText(url)
        self._on_fetch()
        return True

    def set_download_dir(self, path: str) -> None:
        self.dir_edit.setText(path)

    def shutdown(self) -> None:
        if self._download_worker is not None and self._download_worker.isRunning():
            self._download_worker.cancel()
            self._download_worker.wait(5000)
        if self._fetch_worker is not None and self._fetch_worker.isRunning():
            self._fetch_worker.wait(5000)

    # ---- UI construction -------------------------------------------------

    def _build_ui(self) -> None:
        # Link row
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("Paste a YouTube link here")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._on_fetch)
        self.fetch_btn = QPushButton("Fetch")
        self.fetch_btn.clicked.connect(self._on_fetch)
        url_row = QHBoxLayout()
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(self.fetch_btn)

        # Video card: thumbnail on the left, details on the right
        self.thumb_label = QLabel()
        self.thumb_label.setObjectName("thumb")
        self.thumb_label.setFixedSize(THUMB_WIDTH, THUMB_HEIGHT)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        self.title_label = QLabel(EMPTY_TITLE)
        self.title_label.setObjectName("title")
        self.title_label.setWordWrap(True)
        self.meta_label = QLabel(EMPTY_HINT)
        self.meta_label.setWordWrap(True)
        self.meta_label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        self._clear_thumbnail("No preview")

        text_column = QVBoxLayout()
        text_column.addWidget(self.title_label)
        text_column.addWidget(self.meta_label)
        text_column.addStretch()
        card = QFrame()
        card.setObjectName("card")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)
        card_layout.setSpacing(16)
        card_layout.addWidget(self.thumb_label)
        card_layout.addLayout(text_column, 1)

        # Options
        self.quality_combo = QComboBox()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Leave empty to use the video title")
        self.name_edit.setToolTip("File name without the extension.")
        self.dir_edit = QLineEdit(self._settings.download_dir)
        self.dir_edit.setReadOnly(True)
        self.dir_edit.setToolTip(
            "Only changes this download. Set the default in the Settings tab."
        )
        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.clicked.connect(self._on_browse)
        dir_row = QHBoxLayout()
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(self.browse_btn)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.addRow("Quality", self.quality_combo)
        form.addRow("File name", self.name_edit)
        form.addRow("Save to", dir_row)

        # Actions
        self.add_group_btn = QPushButton("Add to group...")
        self.add_group_btn.clicked.connect(self._on_add_to_group)
        self.download_btn = QPushButton("Download")
        self.download_btn.setObjectName("primary")
        self.download_btn.setIcon(
            themed_icon("folder-download", QStyle.StandardPixmap.SP_ArrowDown)
        )
        self.download_btn.clicked.connect(self._on_download)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._on_cancel)
        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(self.add_group_btn)
        button_row.addWidget(self.cancel_btn)
        button_row.addWidget(self.download_btn)

        # Progress and result
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.status_label = QLabel("")
        self.status_label.setForegroundRole(QPalette.ColorRole.PlaceholderText)

        self.open_file_btn = QPushButton("Open file")
        self.open_file_btn.setIcon(
            themed_icon("document-open", QStyle.StandardPixmap.SP_FileIcon)
        )
        self.open_file_btn.clicked.connect(self._on_open_file)
        self.open_folder_btn = QPushButton("Open folder")
        self.open_folder_btn.setIcon(
            themed_icon("folder-open", QStyle.StandardPixmap.SP_DirOpenIcon)
        )
        self.open_folder_btn.clicked.connect(self._on_open_folder)
        open_row = QHBoxLayout()
        open_row.addWidget(self.open_file_btn)
        open_row.addWidget(self.open_folder_btn)
        open_row.addStretch()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        layout.addLayout(url_row)
        layout.addWidget(card)
        layout.addLayout(form)
        layout.addLayout(button_row)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)
        layout.addLayout(open_row)
        layout.addStretch()

    # ---- Video card ------------------------------------------------------

    def _clear_thumbnail(self, text: str) -> None:
        self.thumb_label.clear()
        self.thumb_label.setText(text)

    def _show_thumbnail(self, data: bytes | None) -> None:
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data):
            self.thumb_label.setText("")
            self.thumb_label.setPixmap(
                rounded_cover_pixmap(pixmap, THUMB_WIDTH, THUMB_HEIGHT, 8)
            )
        else:
            self._clear_thumbnail("No preview")

    def _set_card(self, title: str, details: str) -> None:
        self.title_label.setText(title)
        self.meta_label.setText(details)

    def _update_controls(self) -> None:
        downloading = (
            self._download_worker is not None and self._download_worker.isRunning()
        )
        busy = self.is_busy
        has_video = self.quality_combo.count() > 0

        self.url_edit.setEnabled(not busy)
        self.fetch_btn.setEnabled(not busy)
        self.quality_combo.setEnabled(has_video and not busy)
        self.browse_btn.setEnabled(not busy)
        self.download_btn.setEnabled(has_video and not busy)
        self.add_group_btn.setEnabled(has_video and not busy)
        self.cancel_btn.setEnabled(downloading)
        self.name_edit.setEnabled(has_video and not busy)
        last = self._last_path
        self.open_file_btn.setEnabled(last is not None and last.is_file())
        self.open_folder_btn.setEnabled(last is not None)

    # ---- Fetching --------------------------------------------------------

    def _on_fetch(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            return
        # A playlist link has no single video to look up: pick videos instead.
        playlist = extract_playlist_url(url)
        if playlist is not None and extract_video_url(url) is None:
            self.playlist_requested.emit(playlist)
            return
        self.quality_combo.clear()
        self.progress_bar.setValue(0)
        self._set_card("Fetching video info...", "")
        self._clear_thumbnail("Loading...")
        self.status_label.setText("")
        self.name_edit.clear()
        self.name_edit.setPlaceholderText("Leave empty to use the video title")
        self._last_path = None

        self._fetch_worker = FetchWorker(url)
        self._fetch_worker.succeeded.connect(self._on_fetch_done)
        self._fetch_worker.thumbnail_ready.connect(self._show_thumbnail)
        self._fetch_worker.failed.connect(self._on_fetch_failed)
        self._fetch_worker.finished.connect(self._update_controls)
        self._fetch_worker.start()
        self._update_controls()

    def _on_fetch_done(self, info: VideoInfo) -> None:
        self._info = info
        minutes, seconds = divmod(info.duration or 0, 60)
        self._set_card(info.title, f"{info.uploader}  \u00b7  {minutes}:{seconds:02d}")
        self.name_edit.setPlaceholderText(info.title)
        for quality in info.qualities:
            self.quality_combo.addItem(quality_text(quality), quality)

    def _on_fetch_failed(self, message: str) -> None:
        self._info = None
        self._set_card("Could not load that link", EMPTY_HINT)
        self._clear_thumbnail("No preview")
        QMessageBox.warning(self, "Fetch failed", message)

    # ---- Downloading -----------------------------------------------------

    def _on_browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose save folder", self.dir_edit.text()
        )
        if chosen:
            self.dir_edit.setText(chosen)

    def _on_download(self) -> None:
        quality = self.quality_combo.currentData()
        if self._info is None or not isinstance(quality, Quality):
            return

        self._active_quality = quality
        self._active_dest = Path(self.dir_edit.text())
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label.setText("Starting...")
        self._last_path = None

        self._download_worker = DownloadWorker(
            self._info.url,
            quality,
            self._active_dest,
            self.name_edit.text().strip() or None,
        )
        self._download_worker.progress.connect(self._on_progress)
        self._download_worker.succeeded.connect(self._on_download_done)
        self._download_worker.cancelled.connect(self._on_download_cancelled)
        self._download_worker.failed.connect(self._on_download_failed)
        self._download_worker.finished.connect(self._update_controls)
        self._download_worker.start()
        self._update_controls()

    def _on_cancel(self) -> None:
        if self._download_worker is not None:
            self.status_label.setText("Cancelling...")
            self._download_worker.cancel()

    def _on_progress(self, p: Progress) -> None:
        if p.status == "processing":
            self.progress_bar.setRange(0, 0)  # busy indicator
            self.status_label.setText("Merging / converting...")
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(int(p.percent))
        self.status_label.setText(describe_progress(p))

    def _on_download_done(self, path: Path | None) -> None:
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.status_label.setText("Done.")
        self._last_path = path or self._active_dest
        self._update_controls()
        if self._info is not None and self._active_quality is not None:
            self.download_succeeded.emit(
                self._info, self._active_quality, path or self._active_dest
            )

    def _on_download_cancelled(self) -> None:
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label.setText("Cancelled.")

    def _on_download_failed(self, message: str) -> None:
        self.progress_bar.setRange(0, 100)
        self.status_label.setText("Failed.")
        QMessageBox.warning(self, "Download failed", message)

    # ---- Groups ----------------------------------------------------------

    def _on_add_to_group(self) -> None:
        quality = self.quality_combo.currentData()
        if self._info is None or not isinstance(quality, Quality):
            return
        group = pick_group(self, self._store, self._settings.download_dir)
        if group is None:
            return
        item_id = self._store.add_item(
            group.id,
            self._info.url,
            self._info.title,
            quality,
            self.name_edit.text().strip() or None,
        )
        if item_id is None:
            QMessageBox.information(
                self,
                "Already in group",
                f"This video at {quality.label} is already in "
                f"\u201c{group.name}\u201d.",
            )
            return
        self.status_label.setText(
            f"Added to group \u201c{group.name}\u201d ({quality.label})."
        )
        self.added_to_group.emit(group, self._info.title)

    # ---- Opening the result ----------------------------------------------

    def _on_open_file(self) -> None:
        if self._last_path is not None and not open_file(self._last_path):
            QMessageBox.information(self, "File missing", "That file no longer exists.")

    def _on_open_folder(self) -> None:
        if self._last_path is not None and not open_folder(self._last_path):
            QMessageBox.information(
                self, "Folder missing", "That folder no longer exists."
            )
