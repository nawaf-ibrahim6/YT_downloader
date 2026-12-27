"""The History tab: a table of past downloads."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from yt_grabber.db import HistoryDB, HistoryEntry
from yt_grabber.opener import open_file, open_folder


class HistoryTab(QWidget):
    redownload_requested = Signal(str)  # url

    def __init__(self, db: HistoryDB) -> None:
        super().__init__()
        self._db = db
        self._entries: list[HistoryEntry] = []

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Date", "Title", "Quality", "Saved to"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.itemDoubleClicked.connect(lambda _item: self._on_open_file())

        self.open_file_btn = QPushButton("Open file")
        self.open_file_btn.clicked.connect(self._on_open_file)
        self.open_folder_btn = QPushButton("Open folder")
        self.open_folder_btn.clicked.connect(self._on_open_folder)
        self.redownload_btn = QPushButton("Re-download")
        self.redownload_btn.clicked.connect(self._on_redownload)
        self.remove_btn = QPushButton("Remove entry")
        self.remove_btn.clicked.connect(self._on_remove)
        self.clear_btn = QPushButton("Clear all")
        self.clear_btn.clicked.connect(self._on_clear)

        buttons = QHBoxLayout()
        buttons.addWidget(self.open_file_btn)
        buttons.addWidget(self.open_folder_btn)
        buttons.addWidget(self.redownload_btn)
        buttons.addWidget(self.remove_btn)
        buttons.addStretch()
        buttons.addWidget(self.clear_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.addWidget(self.table)
        layout.addLayout(buttons)

        self.refresh()

    def refresh(self) -> None:
        self._entries = self._db.all()
        self.table.setRowCount(len(self._entries))
        for row, entry in enumerate(self._entries):
            values = [entry.downloaded_at, entry.title, entry.quality, entry.path]
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self._update_buttons()

    def _selected(self) -> HistoryEntry | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._entries) and self.table.selectedItems():
            return self._entries[row]
        return None

    def _update_buttons(self) -> None:
        has_selection = self._selected() is not None
        self.open_file_btn.setEnabled(has_selection)
        self.open_folder_btn.setEnabled(has_selection)
        self.redownload_btn.setEnabled(has_selection)
        self.remove_btn.setEnabled(has_selection)
        self.clear_btn.setEnabled(bool(self._entries))

    def _on_open_file(self) -> None:
        entry = self._selected()
        if entry is not None and not open_file(Path(entry.path)):
            QMessageBox.information(
                self,
                "File not found",
                f"{entry.path}\n\nThe file was moved or deleted.",
            )

    def _on_open_folder(self) -> None:
        entry = self._selected()
        if entry is not None and not open_folder(Path(entry.path)):
            QMessageBox.information(
                self, "Folder missing", "The folder no longer exists."
            )

    def _on_redownload(self) -> None:
        entry = self._selected()
        if entry is not None:
            self.redownload_requested.emit(entry.url)

    def _on_remove(self) -> None:
        entry = self._selected()
        if entry is not None:
            self._db.remove(entry.id)
            self.refresh()

    def _on_clear(self) -> None:
        answer = QMessageBox.question(
            self,
            "Clear history",
            "Remove all history entries? Downloaded files are not deleted.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._db.clear()
            self.refresh()
