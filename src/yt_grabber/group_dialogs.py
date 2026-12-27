"""Dialogs for creating, editing and choosing groups."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from yt_grabber.group_store import DuplicateGroupError, Group, GroupStore

NEW_GROUP_LABEL = "New group..."


class GroupEditDialog(QDialog):
    """Asks for a group name and the folder its downloads are saved to."""

    def __init__(
        self, parent: QWidget, title: str, name: str = "", folder: str = ""
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(480)

        self.name_edit = QLineEdit(name)
        self.name_edit.setPlaceholderText("e.g. Anime OSTs")
        self.dir_edit = QLineEdit(folder)
        self.dir_edit.setReadOnly(True)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._on_browse)

        dir_row = QHBoxLayout()
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse_btn)

        form = QFormLayout()
        form.addRow("Group name:", self.name_edit)
        form.addRow("Save folder:", dir_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    @property
    def name(self) -> str:
        return self.name_edit.text().strip()

    @property
    def folder(self) -> str:
        return self.dir_edit.text().strip()

    def _on_browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose save folder for this group", self.folder
        )
        if chosen:
            self.dir_edit.setText(chosen)

    def _on_accept(self) -> None:
        if not self.name:
            QMessageBox.warning(self, "Name needed", "Please enter a group name.")
        elif not self.folder:
            QMessageBox.warning(self, "Folder needed", "Please choose a save folder.")
        else:
            self.accept()


def create_group_interactively(
    parent: QWidget, store: GroupStore, default_dir: str
) -> Group | None:
    """Ask for a name and folder, create the group, and return it."""
    dialog = GroupEditDialog(parent, "New group", folder=default_dir)
    while dialog.exec() == QDialog.DialogCode.Accepted:
        try:
            return store.add_group(dialog.name, dialog.folder)
        except DuplicateGroupError:
            QMessageBox.warning(
                parent, "Name taken", "A group with that name already exists."
            )
    return None


def pick_group(parent: QWidget, store: GroupStore, default_dir: str) -> Group | None:
    """Let the user choose an existing group or create a new one."""
    groups = store.groups()
    if not groups:
        return create_group_interactively(parent, store, default_dir)

    labels = [f"{g.name}  ({g.dest_dir})" for g in groups] + [NEW_GROUP_LABEL]
    choice, accepted = QInputDialog.getItem(
        parent, "Add to group", "Group:", labels, 0, False
    )
    if not accepted:
        return None
    if choice == NEW_GROUP_LABEL:
        return create_group_interactively(parent, store, default_dir)
    return groups[labels.index(choice)]
