"""Helpers for showing sizes, times and download progress as text."""

from __future__ import annotations

from yt_grabber.downloader import Progress, Quality
from yt_grabber.group_store import Totals


def format_size(num_bytes: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if num_bytes < 1024:
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TiB"


def format_eta(seconds: int | None) -> str:
    if seconds is None:
        return "--:--"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def describe_progress(p: Progress) -> str:
    """One status line: percent, size, speed and ETA."""
    total = format_size(p.total) if p.total else "?"
    speed = f"{format_size(p.speed)}/s" if p.speed else "-"
    return (
        f"{p.percent:.1f}%  |  {format_size(p.downloaded)} / {total}"
        f"  |  {speed}  |  ETA {format_eta(p.eta)}"
    )


def size_text(size_bytes: int | None, estimate: bool = False) -> str:
    """'48.2 MiB', '~5.1 MiB' for an estimate, or '?' when unknown."""
    if not size_bytes:
        return "?"
    return ("~" if estimate else "") + format_size(size_bytes)


def quality_text(quality: Quality) -> str:
    """A quality for the dropdown, with its size when known."""
    if not quality.size_bytes:
        return quality.label
    size = size_text(quality.size_bytes, quality.size_is_estimate)
    return f"{quality.label}  \u00b7  {size}"


def duration_text(seconds: int | None) -> str:
    if not seconds:
        return "--:--"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def totals_text(t: Totals) -> str:
    """One line about a group: how many videos are left and how big they are."""
    if t.videos == 0:
        return "No videos yet"
    if t.pending == 0:
        return f"{t.videos} videos \u00b7 all downloaded"
    text = f"{t.pending} {'video' if t.pending == 1 else 'videos'} to download"
    if not t.size_bytes:
        return text + " \u00b7 size not checked yet"
    text += f" \u00b7 {size_text(t.size_bytes, t.estimate or t.unknown > 0)}"
    if t.unknown:
        text += f" + {t.unknown} of unknown size"
    return text
