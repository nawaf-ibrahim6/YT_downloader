"""Pick videos from a playlist (for example 10 to 21) and add them to a group."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from yt_grabber.downloader import PlaylistEntry, PlaylistInfo, preset_qualities
from yt_grabber.formatting import duration_text
from yt_grabber.group_dialogs import pick_group
from yt_grabber.group_store import Group, GroupStore
from yt_grabber.settings import AppSettings
from yt_grabber.workers import PlaylistWorker

# A playlist may still be loading when the dialog closes; keep that thread alive
# until it finishes instead of destroying a running QThread.
_STILL_RUNNING: set[PlaylistWorker] = set()
_CHECKED, _UNCHECKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked


class PlaylistDialog(QDialog):
    def __init__(
        self, parent: QWidget, url: str, store: GroupStore, settings: AppSettings
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add videos from a playlist")
        self.resize(820, 620)
        self._store = store
        self._settings = settings
        self._entries: list[PlaylistEntry] = []
        self._bulk_change = False

        # Results, read by the caller after exec().
        self.group: Group | None = None
        self.added = 0
        self.skipped = 0
        self.playlist_title = ""

        self._build_ui()
        self._set_enabled(False)
        self._worker = PlaylistWorker(url)
        self._worker.succeeded.connect(self._on_loaded)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    # ---- UI --------------------------------------------------------------

    def _build_ui(self) -> None:
        self.title_label = QLabel("Loading playlist...")
        self.title_label.setStyleSheet("font-size: 15pt; font-weight: bold;")
        self.title_label.setWordWrap(True)
        self.subtitle_label = QLabel("Fetching the list of videos")

        self.from_spin, self.to_spin = QSpinBox(), QSpinBox()
        for spin in (self.from_spin, self.to_spin):
            spin.setRange(1, 1)
        self.range_btn = QPushButton("Select range")
        self.range_btn.clicked.connect(self._select_range)
        self.all_btn = QPushButton("All")
        self.all_btn.clicked.connect(lambda: self._apply(lambda _e: True))
        self.none_btn = QPushButton("None")
        self.none_btn.clicked.connect(lambda: self._apply(lambda _e: False))
        self.summary_label = QLabel("")
        self.summary_label.setStyleSheet("font-weight: bold;")

        tools = QHBoxLayout()
        for widget in (
            QLabel("From"),
            self.from_spin,
            QLabel("to"),
            self.to_spin,
            self.range_btn,
            self.all_btn,
            self.none_btn,
        ):
            tools.addWidget(widget)
        tools.addStretch()
        tools.addWidget(self.summary_label)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["#", "Title", "Length"])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemChanged.connect(self._update_summary)
        self.table.cellClicked.connect(self._on_cell_clicked)

        self.message_label = QLabel("")
        self.message_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message_label.setWordWrap(True)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.message_label)
        self.stack.addWidget(self.table)

        self.quality_combo = QComboBox()
        for quality in preset_qualities():
            self.quality_combo.addItem(quality.label, quality)
        wanted = self.quality_combo.findText(settings_quality(self._settings))
        self.quality_combo.setCurrentIndex(max(wanted, 0))
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self.add_btn = QPushButton("Add to group...")
        self.add_btn.setObjectName("primary")
        self.add_btn.clicked.connect(self._on_add)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Quality for all"))
        bottom.addWidget(self.quality_combo)
        bottom.addStretch()
        bottom.addWidget(cancel_btn)
        bottom.addWidget(self.add_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(self.title_label)
        layout.addWidget(self.subtitle_label)
        layout.addLayout(tools)
        layout.addWidget(self.stack, 1)
        layout.addLayout(bottom)

    def _set_enabled(self, enabled: bool) -> None:
        for widget in (
            self.from_spin,
            self.to_spin,
            self.range_btn,
            self.all_btn,
            self.none_btn,
            self.add_btn,
        ):
            widget.setEnabled(enabled)

    # ---- Loading ---------------------------------------------------------

    def _on_loaded(self, info: PlaylistInfo) -> None:
        self._entries = info.entries
        self.playlist_title = info.title
        hidden = sum(1 for e in info.entries if not e.available)
        self.title_label.setText(info.title)
        text = f"{len(info.entries)} videos"
        if hidden:
            text += f"  \u00b7  {hidden} unavailable (private or deleted)"
        self.subtitle_label.setText(text)

        self._bulk_change = True
        self.table.setRowCount(len(info.entries))
        for row, entry in enumerate(info.entries):
            cells = [
                QTableWidgetItem(str(entry.index)),
                QTableWidgetItem(entry.title),
                QTableWidgetItem(duration_text(entry.duration)),
            ]
            for column, cell in enumerate(cells):
                if not entry.available:
                    cell.setFlags(Qt.ItemFlag.NoItemFlags)
                elif column == 0:
                    cell.setFlags(
                        Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                    )
                    cell.setCheckState(_UNCHECKED)
                self.table.setItem(row, column, cell)
        self._bulk_change = False

        last = max(len(info.entries), 1)
        for spin in (self.from_spin, self.to_spin):
            spin.setRange(1, last)
        self.from_spin.setValue(1)
        self.to_spin.setValue(last)
        self.stack.setCurrentWidget(self.table)
        self._set_enabled(True)
        self._update_summary()

    def _on_failed(self, message: str) -> None:
        self.title_label.setText("Couldn't load that playlist")
        self.subtitle_label.setText("")
        self.message_label.setText(message)
        self.stack.setCurrentWidget(self.message_label)

    # ---- Selecting -------------------------------------------------------

    def _is_checked(self, row: int) -> bool:
        item = self.table.item(row, 0)
        return item is not None and item.checkState() == _CHECKED

    def _checked_entries(self) -> list[PlaylistEntry]:
        return [
            e
            for row, e in enumerate(self._entries)
            if e.available and self._is_checked(row)
        ]

    def _apply(self, should_check) -> None:
        self._bulk_change = True
        for row, entry in enumerate(self._entries):
            item = self.table.item(row, 0)
            if item is not None and entry.available:
                item.setCheckState(_CHECKED if should_check(entry) else _UNCHECKED)
        self._bulk_change = False
        self._update_summary()

    def _select_range(self) -> None:
        low = min(self.from_spin.value(), self.to_spin.value())
        high = max(self.from_spin.value(), self.to_spin.value())
        self._apply(lambda e: low <= e.index <= high)
        if low <= len(self._entries):
            self.table.scrollToItem(self.table.item(low - 1, 0))

    def _on_cell_clicked(self, row: int, column: int) -> None:
        item = self.table.item(row, 0)
        if (
            column != 0
            and item is not None
            and item.flags() & Qt.ItemFlag.ItemIsEnabled
        ):
            item.setCheckState(_UNCHECKED if self._is_checked(row) else _CHECKED)

    def _update_summary(self, *_args: object) -> None:
        if self._bulk_change:
            return
        chosen = self._checked_entries()
        seconds = sum(e.duration or 0 for e in chosen)
        self.summary_label.setText(
            f"{len(chosen)} selected  \u00b7  {duration_text(seconds)}"
            if chosen
            else "Nothing selected"
        )

    # ---- Adding ----------------------------------------------------------

    def _on_add(self) -> None:
        chosen = self._checked_entries()
        if not chosen:
            QMessageBox.information(
                self,
                "Nothing selected",
                "Tick some videos, or use \u201cSelect range\u201d.",
            )
            return
        group = pick_group(self, self._store, self._settings.download_dir)
        if group is None:
            return
        quality = self.quality_combo.currentData()
        for entry in chosen:
            if self._store.add_item(group.id, entry.url, entry.title, quality) is None:
                self.skipped += 1
            else:
                self.added += 1
        self.group = group
        self.accept()

    # ---- Closing ---------------------------------------------------------

    def done(self, result: int) -> None:
        worker = self._worker
        if worker.isRunning():
            worker.succeeded.disconnect()
            worker.failed.disconnect()
            _STILL_RUNNING.add(worker)
            worker.finished.connect(lambda: _STILL_RUNNING.discard(worker))
        super().done(result)


def settings_quality(settings: AppSettings) -> str:
    return settings.quick_quality
