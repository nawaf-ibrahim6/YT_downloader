"""Keep a single copy of the app running.

Two copies would share one browser profile and fight over its files. A second
launch asks the first one to come to the front and then exits.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from yt_grabber.paths import app_data_dir


class InstanceGuard(QObject):
    activated = Signal()  # another launch asked us to come to the front

    def __init__(self, name: str = "yt-grabber", lock_dir: Path | None = None) -> None:
        super().__init__()
        self._name = name
        directory = lock_dir or app_data_dir()
        directory.mkdir(parents=True, exist_ok=True)
        # QLockFile notices locks left behind by a crashed process.
        self._lock = QLockFile(str(directory / f"{name}.lock"))
        self._server: QLocalServer | None = None

    def acquire(self) -> bool:
        """True if we are the only copy. Otherwise wake the other one, return False."""
        if self._lock.tryLock(200):
            self._start_server()
            return True
        self._notify_running_copy()
        return False

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        self._lock.unlock()

    def _start_server(self) -> None:
        QLocalServer.removeServer(self._name)  # clear a socket left by a crash
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        server.newConnection.connect(self._on_connection)
        server.listen(self._name)
        self._server = server

    def _on_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is not None:
                socket.disconnectFromServer()
        self.activated.emit()

    def _notify_running_copy(self) -> None:
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        socket.waitForConnected(1000)
        socket.disconnectFromServer()
