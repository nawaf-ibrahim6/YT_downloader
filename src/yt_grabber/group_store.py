"""Download groups stored in SQLite. No Qt imports in this module."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from yt_grabber.downloader import Quality
from yt_grabber.paths import app_data_dir

STATUS_PENDING = "pending"
STATUS_DONE = "done"
STATUS_FAILED = "failed"


class DuplicateGroupError(Exception):
    """A group with that name already exists."""


@dataclass(frozen=True)
class Group:
    id: int
    name: str
    dest_dir: str


@dataclass(frozen=True)
class GroupItem:
    id: int
    group_id: int
    url: str
    title: str
    quality_label: str
    format_selector: str
    audio_only: bool
    filename: str | None
    status: str
    error: str | None
    size_bytes: int | None = None
    size_estimate: bool = False

    @property
    def quality(self) -> Quality:
        return Quality(
            self.quality_label,
            self.format_selector,
            self.audio_only,
            self.size_bytes,
            self.size_estimate,
        )


@dataclass(frozen=True)
class Totals:
    videos: int  # all videos in the group
    pending: int  # still to download
    size_bytes: int  # known size of the pending ones
    unknown: int  # pending videos whose size isn't known yet
    estimate: bool  # some known sizes are estimates


def totals(items: list[GroupItem]) -> Totals:
    pending = [i for i in items if i.status != STATUS_DONE]
    known = [i for i in pending if i.size_bytes]
    return Totals(
        len(items),
        len(pending),
        sum(i.size_bytes or 0 for i in known),
        len(pending) - len(known),
        any(i.size_estimate for i in known),
    )


def default_groups_path() -> Path:
    return app_data_dir() / "groups.db"


class GroupStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        # "groups" is a reserved word in newer SQLite, so the table is prefixed.
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS download_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                dest_dir TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS group_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER NOT NULL
                    REFERENCES download_groups(id) ON DELETE CASCADE,
                url TEXT NOT NULL,
                title TEXT NOT NULL,
                quality_label TEXT NOT NULL,
                format_selector TEXT NOT NULL,
                audio_only INTEGER NOT NULL,
                filename TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                error TEXT,
                size_bytes INTEGER,
                size_estimate INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """Add the size columns to a database made by an older version."""
        rows = self._conn.execute("PRAGMA table_info(group_items)")
        columns = {r["name"] for r in rows}
        if "size_bytes" not in columns:
            self._conn.execute("ALTER TABLE group_items ADD COLUMN size_bytes INTEGER")
        if "size_estimate" not in columns:
            self._conn.execute(
                "ALTER TABLE group_items"
                " ADD COLUMN size_estimate INTEGER NOT NULL DEFAULT 0"
            )

    # ---- Groups ----------------------------------------------------------

    def groups(self) -> list[Group]:
        rows = self._conn.execute(
            "SELECT * FROM download_groups ORDER BY name COLLATE NOCASE"
        )
        return [Group(r["id"], r["name"], r["dest_dir"]) for r in rows]

    def add_group(self, name: str, dest_dir: str) -> Group:
        try:
            cur = self._conn.execute(
                "INSERT INTO download_groups (name, dest_dir) VALUES (?, ?)",
                (name, dest_dir),
            )
        except sqlite3.IntegrityError as exc:
            raise DuplicateGroupError(name) from exc
        self._conn.commit()
        return Group(int(cur.lastrowid or 0), name, dest_dir)

    def update_group(self, group_id: int, name: str, dest_dir: str) -> None:
        try:
            self._conn.execute(
                "UPDATE download_groups SET name = ?, dest_dir = ? WHERE id = ?",
                (name, dest_dir, group_id),
            )
        except sqlite3.IntegrityError as exc:
            raise DuplicateGroupError(name) from exc
        self._conn.commit()

    def delete_group(self, group_id: int) -> None:
        self._conn.execute("DELETE FROM download_groups WHERE id = ?", (group_id,))
        self._conn.commit()

    # ---- Items -----------------------------------------------------------

    def items(self, group_id: int) -> list[GroupItem]:
        rows = self._conn.execute(
            "SELECT * FROM group_items WHERE group_id = ? ORDER BY id", (group_id,)
        )
        return [
            GroupItem(
                id=r["id"],
                group_id=r["group_id"],
                url=r["url"],
                title=r["title"],
                quality_label=r["quality_label"],
                format_selector=r["format_selector"],
                audio_only=bool(r["audio_only"]),
                filename=r["filename"],
                status=r["status"],
                error=r["error"],
                size_bytes=r["size_bytes"],
                size_estimate=bool(r["size_estimate"]),
            )
            for r in rows
        ]

    def add_item(
        self,
        group_id: int,
        url: str,
        title: str,
        quality: Quality,
        filename: str | None = None,
    ) -> int | None:
        """Add a video to a group. Returns None if it's already there."""
        duplicate = self._conn.execute(
            "SELECT 1 FROM group_items"
            " WHERE group_id = ? AND url = ? AND quality_label = ?",
            (group_id, url, quality.label),
        ).fetchone()
        if duplicate:
            return None
        cur = self._conn.execute(
            "INSERT INTO group_items (group_id, url, title, quality_label,"
            " format_selector, audio_only, filename, size_bytes, size_estimate)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                group_id,
                url,
                title,
                quality.label,
                quality.format_selector,
                int(quality.audio_only),
                filename,
                quality.size_bytes,
                int(quality.size_is_estimate),
            ),
        )
        self._conn.commit()
        return cur.lastrowid

    def update_details(
        self, item_id: int, size_bytes: int | None, estimate: bool, title: str = ""
    ) -> None:
        """Store a looked-up size, and a better title if one was found."""
        self._conn.execute(
            "UPDATE group_items SET size_bytes = ?, size_estimate = ? WHERE id = ?",
            (size_bytes, int(estimate), item_id),
        )
        if title:
            self._conn.execute(
                "UPDATE group_items SET title = ? WHERE id = ?", (title, item_id)
            )
        self._conn.commit()

    def set_status(self, item_id: int, status: str, error: str | None = None) -> None:
        self._conn.execute(
            "UPDATE group_items SET status = ?, error = ? WHERE id = ?",
            (status, error, item_id),
        )
        self._conn.commit()

    def remove_item(self, item_id: int) -> None:
        self._conn.execute("DELETE FROM group_items WHERE id = ?", (item_id,))
        self._conn.commit()

    def clear_completed(self, group_id: int) -> None:
        self._conn.execute(
            "DELETE FROM group_items WHERE group_id = ? AND status = ?",
            (group_id, STATUS_DONE),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
