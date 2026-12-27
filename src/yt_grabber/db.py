"""Download history stored in SQLite. No Qt imports in this module."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from yt_grabber.paths import app_data_dir


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    title: str
    url: str
    quality: str
    path: str
    downloaded_at: str


def default_db_path() -> Path:
    return app_data_dir() / "history.db"


class HistoryDB:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS downloads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                quality TEXT NOT NULL,
                path TEXT NOT NULL,
                downloaded_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def add(self, title: str, url: str, quality: str, path: str) -> None:
        now = datetime.now().isoformat(sep=" ", timespec="seconds")
        self._conn.execute(
            "INSERT INTO downloads (title, url, quality, path, downloaded_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (title, url, quality, path, now),
        )
        self._conn.commit()

    def all(self) -> list[HistoryEntry]:
        rows = self._conn.execute("SELECT * FROM downloads ORDER BY id DESC")
        return [HistoryEntry(**dict(row)) for row in rows]

    def remove(self, entry_id: int) -> None:
        self._conn.execute("DELETE FROM downloads WHERE id = ?", (entry_id,))
        self._conn.commit()

    def clear(self) -> None:
        self._conn.execute("DELETE FROM downloads")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
