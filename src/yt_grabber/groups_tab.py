"""The Groups tab: build groups of videos and download them together."""

from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from yt_grabber.downloader import Progress
from yt_grabber.formatting import describe_progress, size_text, totals_text
from yt_grabber.group_dialogs import GroupEditDialog, create_group_interactively
from yt_grabber.group_store import (
    STATUS_DONE,
    STATUS_FAILED,
    DuplicateGroupError,
    Group,
    GroupItem,
    GroupStore,
    totals,
)
from yt_grabber.settings import AppSettings
from yt_grabber.workers import GroupDownloadWorker, SizeCheckWorker

STATUS_TEXT = {"pending": "Pending", "done": "Done", "failed": "Failed"}
STATUS_COLORS = {"done": QColor("#2e9e5b"), "failed": QColor("#d64550")}


class GroupsTab(QWidget):
    item_downloaded = Signal(object, object)  # GroupItem, Path
    message = Signal(str)  # a short note for the window's status bar

    def __init__(self, store: GroupStore, settings: AppSettings) -> None:
        super().__init__()
        self._store = store
        self._settings = settings
        self._groups: list[Group] = []
        self._items: list[GroupItem] = []

        self._worker: GroupDownloadWorker | None = None
        self._size_worker: SizeCheckWorker | None = None
        self._auto_check_group_id: int | None = None  # a check waiting its turn
        self._running_group_id: int | None = None
        self._run_group_name = ""
        self._run_dest = Path()
        self._current_item_id: int | None = None

        self._build_ui()
        self.refresh()

    # ---- Public API ------------------------------------------------------

    def refresh(self, select_group_id: int | None = None) -> None:
        """Reload groups from the database, keeping (or choosing) a selection."""
        wanted = select_group_id
        if wanted is None:
            current = self._selected_group()
            wanted = current.id if current else None

        self._groups = self._store.groups()
        row_to_select = 0 if self._groups else -1
        self.group_list.blockSignals(True)
        self.group_list.clear()
        for row, group in enumerate(self._groups):
            count = len(self._store.items(group.id))
            entry = QListWidgetItem(f"{group.name} ({count})")
            entry.setToolTip(group.dest_dir)
            self.group_list.addItem(entry)
            if group.id == wanted:
                row_to_select = row
        self.group_list.setCurrentRow(row_to_select)
        self.group_list.blockSignals(False)

        self._populate_items()
        self._update_buttons()

    def shutdown(self) -> None:
        for worker in (self._worker, self._size_worker):
            if worker is not None and worker.isRunning():
                worker.cancel()
                worker.wait(5000)

    # ---- UI construction -------------------------------------------------

    def _build_ui(self) -> None:
        # Left: the list of groups.
        self.group_list = QListWidget()
        self.group_list.currentRowChanged.connect(self._on_group_selected)
        self.new_btn = QPushButton("New")
        self.new_btn.clicked.connect(self._on_new_group)
        self.edit_btn = QPushButton("Edit")
        self.edit_btn.clicked.connect(self._on_edit_group)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.clicked.connect(self._on_delete_group)

        group_buttons = QHBoxLayout()
        group_buttons.addWidget(self.new_btn)
        group_buttons.addWidget(self.edit_btn)
        group_buttons.addWidget(self.delete_btn)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("Groups"))
        left_layout.addWidget(self.group_list, 1)
        left_layout.addLayout(group_buttons)

        # Right: the selected group's videos, then the download controls.
        self.header_label = QLabel("No group selected.")
        self.header_label.setWordWrap(True)

        self.items_table = QTableWidget(0, 4)
        self.items_table.setHorizontalHeaderLabels(
            ["Title", "Quality", "Size", "Status"]
        )
        self.items_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.items_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.items_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.items_table.verticalHeader().setVisible(False)
        self.items_table.setAlternatingRowColors(True)
        header = self.items_table.horizontalHeader()
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.items_table.itemSelectionChanged.connect(self._update_buttons)

        self.remove_btn = QPushButton("Remove video")
        self.remove_btn.clicked.connect(self._on_remove_item)
        self.clear_done_btn = QPushButton("Clear completed")
        self.clear_done_btn.clicked.connect(self._on_clear_completed)
        self.check_btn = QPushButton("Check sizes")
        self.check_btn.setToolTip(
            "Look up how big the videos without a known size are (one by one)"
        )
        self.check_btn.clicked.connect(self._on_check_sizes)
        item_buttons = QHBoxLayout()
        item_buttons.addWidget(self.remove_btn)
        item_buttons.addWidget(self.clear_done_btn)
        item_buttons.addStretch()
        item_buttons.addWidget(self.check_btn)

        self.run_label = QLabel("")
        self.run_label.setWordWrap(True)
        self.item_bar = QProgressBar()
        self.item_bar.setRange(0, 100)
        self.group_bar = QProgressBar()
        self.group_bar.setRange(0, 1)
        self.group_bar.setFormat("%v / %m videos")
        self.status_label = QLabel("")

        self.download_btn = QPushButton("Download group")
        self.download_btn.setObjectName("primary")
        self.download_btn.clicked.connect(self._on_download_group)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._on_cancel)
        run_buttons = QHBoxLayout()
        run_buttons.addStretch()
        run_buttons.addWidget(self.download_btn)
        run_buttons.addWidget(self.cancel_btn)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.header_label)
        right_layout.addWidget(self.items_table, 1)
        right_layout.addLayout(item_buttons)
        right_layout.addWidget(self.run_label)
        right_layout.addWidget(QLabel("Current video:"))
        right_layout.addWidget(self.item_bar)
        right_layout.addWidget(QLabel("Group progress:"))
        right_layout.addWidget(self.group_bar)
        right_layout.addWidget(self.status_label)
        right_layout.addLayout(run_buttons)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([240, 760])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.addWidget(splitter)

    # ---- Selection and display ------------------------------------------

    def _selected_group(self) -> Group | None:
        row = self.group_list.currentRow()
        return self._groups[row] if 0 <= row < len(self._groups) else None

    def _selected_item(self) -> GroupItem | None:
        row = self.items_table.currentRow()
        if 0 <= row < len(self._items) and self.items_table.selectedItems():
            return self._items[row]
        return None

    def _is_checking(self) -> bool:
        return self._size_worker is not None and self._size_worker.isRunning()

    def _is_running(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _on_group_selected(self, _row: int) -> None:
        self._populate_items()
        self._update_buttons()

    def _populate_items(self) -> None:
        group = self._selected_group()
        if group is None:
            self._items = []
            self.header_label.setText(
                "No group selected. Create one with \u201cNew\u201d."
            )
        else:
            self._items = self._store.items(group.id)
            self.header_label.setText(
                f"<span style='font-size:14pt; font-weight:600;'>"
                f"{escape(group.name)}</span><br>Saves to: {escape(group.dest_dir)}"
                f"<br>{escape(totals_text(totals(self._items)))}"
            )

        self.items_table.setRowCount(len(self._items))
        for row, item in enumerate(self._items):
            if item.id == self._current_item_id:
                status = "Downloading..."
            else:
                status = STATUS_TEXT.get(item.status, item.status)
            size = (
                size_text(item.size_bytes, item.size_estimate)
                if item.size_bytes
                else "\u2014"
            )
            for col, text in enumerate([item.title, item.quality_label, size, status]):
                cell = QTableWidgetItem(text)
                if col == 2:
                    cell.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if col == 3 and item.status == STATUS_FAILED and item.error:
                    cell.setToolTip(item.error)
                if col == 3 and item.id != self._current_item_id:
                    color = STATUS_COLORS.get(item.status)
                    if color is not None:
                        cell.setForeground(color)
                self.items_table.setItem(row, col, cell)

    def _update_buttons(self) -> None:
        group = self._selected_group()
        running = self._is_running()
        busy = running or self._is_checking()
        has_group = group is not None
        locked = busy and has_group and group.id == self._running_group_id
        needs_size = any(
            i.status != STATUS_DONE and not i.size_bytes for i in self._items
        )

        self.edit_btn.setEnabled(has_group and not locked)
        self.delete_btn.setEnabled(has_group and not locked)
        self.remove_btn.setEnabled(self._selected_item() is not None and not locked)
        self.clear_done_btn.setEnabled(
            has_group
            and not locked
            and any(i.status == STATUS_DONE for i in self._items)
        )
        self.check_btn.setEnabled(has_group and not busy and needs_size)
        self.download_btn.setEnabled(
            has_group and not busy and any(i.status != STATUS_DONE for i in self._items)
        )
        self.cancel_btn.setEnabled(busy)

    # ---- Managing groups and items --------------------------------------

    def _on_new_group(self) -> None:
        group = create_group_interactively(
            self, self._store, self._settings.download_dir
        )
        if group is not None:
            self.refresh(select_group_id=group.id)

    def _on_edit_group(self) -> None:
        group = self._selected_group()
        if group is None:
            return
        dialog = GroupEditDialog(self, "Edit group", group.name, group.dest_dir)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                self._store.update_group(group.id, dialog.name, dialog.folder)
            except DuplicateGroupError:
                QMessageBox.warning(
                    self, "Name taken", "A group with that name already exists."
                )
                continue
            self.refresh(select_group_id=group.id)
            return

    def _on_delete_group(self) -> None:
        group = self._selected_group()
        if group is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete group",
            f"Delete “{group.name}” and its list of videos?\n"
            "Files that were already downloaded are not deleted.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._store.delete_group(group.id)
            self.refresh()

    def _on_remove_item(self) -> None:
        item = self._selected_item()
        if item is not None:
            self._store.remove_item(item.id)
            self.refresh()

    def _on_clear_completed(self) -> None:
        group = self._selected_group()
        if group is not None:
            self._store.clear_completed(group.id)
            self.refresh(select_group_id=group.id)

    # ---- Downloading the group ------------------------------------------

    def _on_download_group(self) -> None:
        group = self._selected_group()
        if group is None or self._is_running() or self._is_checking():
            return
        items = [i for i in self._store.items(group.id) if i.status != STATUS_DONE]
        if not items:
            return

        self._running_group_id = group.id
        self._run_group_name = group.name
        self._run_dest = Path(group.dest_dir)
        self.group_bar.setRange(0, len(items))
        self.group_bar.setValue(0)
        self.item_bar.setRange(0, 100)
        self.item_bar.setValue(0)
        self.run_label.setText(f"Starting group “{group.name}”...")
        self.status_label.setText("")

        worker = GroupDownloadWorker(items, self._run_dest)
        worker.item_started.connect(self._on_item_started)
        worker.progress.connect(self._on_progress)
        worker.item_succeeded.connect(self._on_item_succeeded)
        worker.item_failed.connect(self._on_item_failed)
        worker.all_done.connect(self._on_all_done)
        worker.cancelled.connect(self._on_cancelled)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()
        self._update_buttons()

    def _on_cancel(self) -> None:
        self.status_label.setText("Cancelling...")
        for worker in (self._worker, self._size_worker):
            if worker is not None and worker.isRunning():
                worker.cancel()

    def _on_item_started(self, position: int, total: int, item: GroupItem) -> None:
        self._current_item_id = item.id
        self.run_label.setText(
            f"Group “{self._run_group_name}”: video {position} of {total}"
            f" - {item.title}"
        )
        self.item_bar.setRange(0, 100)
        self.item_bar.setValue(0)
        self.status_label.setText("Starting...")
        self._populate_items()

    def _on_progress(self, p: Progress) -> None:
        if p.status == "processing":
            self.item_bar.setRange(0, 0)  # busy indicator
            self.status_label.setText("Merging / converting...")
            return
        self.item_bar.setRange(0, 100)
        self.item_bar.setValue(int(p.percent))
        self.status_label.setText(describe_progress(p))

    def _on_item_succeeded(self, item: GroupItem, path: Path | None) -> None:
        self._store.set_status(item.id, STATUS_DONE)
        self.group_bar.setValue(self.group_bar.value() + 1)
        self.item_downloaded.emit(item, path or self._run_dest)
        self._populate_items()

    def _on_item_failed(self, item: GroupItem, message: str) -> None:
        self._store.set_status(item.id, STATUS_FAILED, message)
        self.group_bar.setValue(self.group_bar.value() + 1)
        self._populate_items()

    def _on_all_done(self, succeeded: int, failed: int) -> None:
        self.item_bar.setRange(0, 100)
        self.item_bar.setValue(100 if succeeded else 0)
        self.run_label.setText(f"Group “{self._run_group_name}” finished.")
        self.status_label.setText(f"{succeeded} downloaded, {failed} failed.")
        message = f"“{self._run_group_name}”: {succeeded} downloaded, {failed} failed."
        if failed:
            message += (
                "\n\nFailed videos stay in the group. Hover over their status "
                "to see why, and press “Download group” to retry them."
            )
        QMessageBox.information(self, "Group finished", message)

    def _on_cancelled(self) -> None:
        self.item_bar.setRange(0, 100)
        self.item_bar.setValue(0)
        self.run_label.setText("")
        self.status_label.setText(
            "Cancelled. Finished videos are kept; the rest stay pending."
        )

    def _on_worker_finished(self) -> None:
        self._current_item_id = None
        self._running_group_id = None
        self._populate_items()
        self._update_buttons()
        self._start_auto_check()  # a check requested while the download ran

    # ---- Checking sizes --------------------------------------------------

    def _on_check_sizes(self) -> None:
        group = self._selected_group()
        if group is None or self._is_running() or self._is_checking():
            return
        if not self._unknown_items(group.id):
            self.message.emit("All sizes are already known.")
            return
        self._start_size_worker(group.id)

    def request_size_check(self, group_id: int) -> None:
        """Look up a group's missing sizes now, or as soon as the current job ends."""
        self._auto_check_group_id = group_id
        if not (self._is_running() or self._is_checking()):
            self._start_auto_check()

    def _start_auto_check(self) -> None:
        group_id, self._auto_check_group_id = self._auto_check_group_id, None
        if group_id is not None and self._unknown_items(group_id):
            self._start_size_worker(group_id)

    def _unknown_items(self, group_id: int) -> list[GroupItem]:
        return [
            i
            for i in self._store.items(group_id)
            if i.status != STATUS_DONE and not i.size_bytes
        ]

    def _start_size_worker(self, group_id: int) -> None:
        items = self._unknown_items(group_id)
        self._running_group_id = group_id
        self.status_label.setText(f"Checking sizes... 0 / {len(items)}")
        worker = SizeCheckWorker(items)
        worker.item_checked.connect(self._on_item_checked)
        worker.progress.connect(self._on_size_progress)
        worker.all_done.connect(self._on_sizes_done)
        worker.finished.connect(self._on_size_worker_finished)
        self._size_worker = worker
        worker.start()
        self._update_buttons()

    def _on_item_checked(
        self, item_id: int, title: str, size: object, estimate: bool
    ) -> None:
        size_bytes = size if isinstance(size, int) else None
        self._store.update_details(item_id, size_bytes, estimate, title)
        self._populate_items()

    def _on_size_progress(self, done: int, total: int) -> None:
        self.status_label.setText(f"Checking sizes... {done} / {total}")

    def _on_sizes_done(self) -> None:
        items = self._store.items(self._running_group_id or 0)
        summary = totals_text(totals(items))
        self.status_label.setText(f"Sizes checked. {summary}")
        self.message.emit(f"Sizes checked: {summary}")

    def _on_size_worker_finished(self) -> None:
        self._running_group_id = None
        self._populate_items()
        self._update_buttons()
        self._start_auto_check()  # videos added while this check was running
