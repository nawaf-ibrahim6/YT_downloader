"""The Settings tab: default save folder and YouTube account login."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from yt_grabber.browser_login import (
    BROWSERS,
    SIGN_IN_URL,
    BrowserCookie,
    detect_default_browser,
    has_google_session,
)
from yt_grabber.settings import AppSettings
from yt_grabber.workers import LoginImportWorker


class SettingsTab(QWidget):
    # Emitted with the Google/YouTube cookies read from the user's browser.
    cookies_imported = Signal(object)  # list[BrowserCookie]
    sign_out_requested = Signal()

    def __init__(self, settings: AppSettings) -> None:
        super().__init__()
        self._settings = settings
        self._import_worker: LoginImportWorker | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(16)
        layout.addLayout(self._build_folder_row())
        layout.addWidget(self._build_account_box())
        layout.addStretch()

    # ---- Default folder --------------------------------------------------

    def _build_folder_row(self) -> QHBoxLayout:
        self.dir_edit = QLineEdit(self._settings.download_dir)
        self.dir_edit.setReadOnly(True)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._on_browse_folder)

        row = QHBoxLayout()
        row.addWidget(QLabel("Default save folder:"))
        row.addWidget(self.dir_edit, 1)
        row.addWidget(browse_btn)
        return row

    def _on_browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose default save folder", self.dir_edit.text()
        )
        if chosen:
            self._settings.download_dir = chosen
            self.dir_edit.setText(chosen)

    # ---- YouTube account -------------------------------------------------

    def _build_account_box(self) -> QGroupBox:
        box = QGroupBox("YouTube account")

        intro = QLabel(
            "Google refuses sign-ins inside embedded browsers, so sign in with "
            "your normal browser and then import that login here."
        )
        intro.setWordWrap(True)

        self.sign_in_btn = QPushButton("1. Open Google sign-in in my browser")
        self.sign_in_btn.clicked.connect(self._on_open_sign_in)

        self.browser_combo = QComboBox()
        for label, key in BROWSERS:
            self.browser_combo.addItem(label, key)
        preferred = (
            self._settings.login_browser or detect_default_browser() or "firefox"
        )
        index = self.browser_combo.findData(preferred)
        self.browser_combo.setCurrentIndex(max(index, 0))

        browser_row = QHBoxLayout()
        browser_row.addWidget(QLabel("2. Import the login from:"))
        browser_row.addWidget(self.browser_combo)
        browser_row.addStretch()

        self.profile_edit = QLineEdit(self._settings.login_profile)
        self.profile_edit.setPlaceholderText(
            "Optional: browser profile folder (empty = default profile)"
        )
        self.profile_edit.setToolTip(
            "Only needed for non-default profiles or Firefox/Chrome forks, e.g.\n"
            "~/.mozilla/firefox/xxxx.default-release\n"
            "or ~/.config/google-chrome/Profile 1"
        )
        profile_btn = QPushButton("Browse...")
        profile_btn.clicked.connect(self._on_browse_profile)
        profile_row = QHBoxLayout()
        profile_row.addWidget(self.profile_edit, 1)
        profile_row.addWidget(profile_btn)

        self.import_btn = QPushButton("Import login")
        self.import_btn.clicked.connect(self._on_import)
        self.sign_out_btn = QPushButton("Sign out of the app")
        self.sign_out_btn.setToolTip("Deletes the app's saved cookies.")
        self.sign_out_btn.clicked.connect(self.sign_out_requested)
        action_row = QHBoxLayout()
        action_row.addWidget(self.import_btn)
        action_row.addWidget(self.sign_out_btn)
        action_row.addStretch()

        self.login_status = QLabel("Not imported yet.")
        self.login_status.setWordWrap(True)

        note = QLabel(
            "<small>This copies your Google session cookies from the browser "
            "into this app, so treat the app's data folder like a saved "
            "password. Don't sign out of Google in your browser afterwards: "
            "that ends the session for the app too.</small>"
        )
        note.setWordWrap(True)

        box_layout = QVBoxLayout(box)
        box_layout.addWidget(intro)
        box_layout.addWidget(self.sign_in_btn)
        box_layout.addLayout(browser_row)
        box_layout.addLayout(profile_row)
        box_layout.addLayout(action_row)
        box_layout.addWidget(self.login_status)
        box_layout.addWidget(note)
        return box

    def set_login_status(self, text: str) -> None:
        self.login_status.setText(text)

    def _on_open_sign_in(self) -> None:
        if QDesktopServices.openUrl(QUrl(SIGN_IN_URL)):
            self.login_status.setText(
                "Sign in in your browser, come back here, then press “Import login”."
            )
        else:
            QMessageBox.information(
                self,
                "Open it yourself",
                f"Open this address in your browser:\n{SIGN_IN_URL}",
            )

    def _on_browse_profile(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose the browser profile folder", str(Path.home())
        )
        if chosen:
            self.profile_edit.setText(chosen)

    def _on_import(self) -> None:
        browser = str(self.browser_combo.currentData())
        profile = self.profile_edit.text().strip()
        self._settings.login_browser = browser
        self._settings.login_profile = profile

        self.import_btn.setEnabled(False)
        self.login_status.setText(
            f"Reading cookies from {self.browser_combo.currentText()}... "
            "(your system may ask to unlock its keyring)"
        )
        worker = LoginImportWorker(browser, profile or None)
        worker.succeeded.connect(self._on_import_done)
        worker.failed.connect(self._on_import_failed)
        worker.finished.connect(lambda: self.import_btn.setEnabled(True))
        self._import_worker = worker
        worker.start()

    def _on_import_done(self, cookies: list[BrowserCookie]) -> None:
        if not has_google_session(cookies):
            self.login_status.setText(
                f"No Google login found in {self.browser_combo.currentText()}. "
                "Finish signing in (step 1), then try again. Chrome-based "
                "browsers can take a short while to save a new login to disk."
            )
            return
        self.cookies_imported.emit(cookies)

    def _on_import_failed(self, message: str) -> None:
        self.login_status.setText("Could not read the browser's cookies.")
        QMessageBox.warning(self, "Import failed", message)

    def shutdown(self) -> None:
        if self._import_worker is not None and self._import_worker.isRunning():
            self._import_worker.wait(5000)
