"""Download logic built on yt-dlp. No Qt imports in this module."""

from __future__ import annotations

import copy
import http.client
import logging
import re
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.utils import sanitize_filename

log = logging.getLogger(__name__)


class DownloadCancelledError(Exception):
    """Raised when the user cancels a running download."""


@dataclass(frozen=True)
class Quality:
    label: str
    format_selector: str
    audio_only: bool = False
    size_bytes: int | None = None
    size_is_estimate: bool = False


@dataclass(frozen=True)
class VideoInfo:
    url: str
    title: str
    uploader: str
    duration: int | None
    qualities: list[Quality]
    thumbnail_url: str | None = None
    thumbnail_data: bytes | None = None


@dataclass(frozen=True)
class Progress:
    status: str  # "downloading" | "processing"
    percent: float
    downloaded: int
    total: int | None
    speed: float | None  # bytes per second
    eta: int | None  # seconds


@dataclass(frozen=True)
class PlaylistEntry:
    index: int  # position in the playlist, from 1, as YouTube numbers it
    video_id: str
    title: str
    url: str
    duration: int | None
    available: bool


@dataclass(frozen=True)
class PlaylistInfo:
    title: str
    url: str
    entries: list[PlaylistEntry]


@dataclass(frozen=True)
class ItemDetails:
    title: str
    size_bytes: int | None
    size_is_estimate: bool


MP3_BITRATE_KBPS = 192
PRESET_HEIGHTS = (1080, 720, 480, 360, 240, 144)
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")

# What yt-dlp found for a video is kept for a while, so downloading it right
# after looking it up (or checking its size) doesn't look it up all over again.
_LOOKUP_TTL = 20 * 60  # seconds; stream links stay valid much longer
_LOOKUP_MAX = 40
_lookups: dict[str, tuple[float, dict[str, Any]]] = {}


def _remember(url: str, raw: dict[str, Any]) -> None:
    if not raw.get("formats"):
        return
    if len(_lookups) >= _LOOKUP_MAX:
        _lookups.pop(next(iter(_lookups)), None)  # drop the oldest
    _lookups[url] = (time.monotonic(), raw)


def _recall(url: str) -> dict[str, Any] | None:
    entry = _lookups.get(url)
    if entry is None:
        return None
    if time.monotonic() - entry[0] > _LOOKUP_TTL:
        _lookups.pop(url, None)
        return None
    return entry[1]


_UNAVAILABLE_TITLES = {"[Private video]", "[Deleted video]"}


def _pick_thumbnail(info: dict[str, Any]) -> str | None:
    """Prefer a mid-sized 16:9 JPEG over the huge default thumbnail."""
    candidates = []
    for thumb in info.get("thumbnails") or []:
        url, width, height = thumb.get("url"), thumb.get("width"), thumb.get("height")
        if not (url and width and height):
            continue
        if urlparse(url).path.lower().endswith(".jpg") and width <= 700:
            candidates.append((width / height >= 1.7, width, url))
    if candidates:
        return max(candidates)[2]
    return info.get("thumbnail")


def fetch_thumbnail(
    url: str | None, timeout: float = 6.0, max_bytes: int = 2_000_000
) -> bytes | None:
    """Download a thumbnail. Any problem just means no preview, never an error."""
    if not url or urlparse(url).scheme not in ("http", "https"):
        return None
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(max_bytes + 1)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return data if len(data) <= max_bytes else None


def build_outtmpl(dest_dir: Path, filename: str | None) -> str:
    """Build yt-dlp's output template, using a custom name if one was given."""
    folder = str(dest_dir).replace("%", "%%")
    stem = sanitize_filename(filename.strip()) if filename else ""
    if stem:
        return f"{folder}/{stem.replace('%', '%%')}.%(ext)s"
    return f"{folder}/%(title)s.%(ext)s"


_PLAYLIST_TTL = 10 * 60
_playlists: dict[str, tuple[float, PlaylistInfo]] = {}
_inflight: dict[str, threading.Event] = {}  # lookups running in the background
MIX_LIMIT = 50  # a YouTube Mix is endless, so only its first videos are listed


def _wait_for_inflight(key: str) -> None:
    """If this lookup is already running in the background, wait for it."""
    event = _inflight.get(key)
    if event is not None:
        event.wait(90)


def _start_background(key: str, work: Callable[[], object]) -> None:
    if key in _inflight:
        return
    event = threading.Event()
    _inflight[key] = event

    def run() -> None:
        try:
            work()
        except Exception:
            log.info("background lookup of %s failed", key, exc_info=True)
        finally:
            _inflight.pop(key, None)
            event.set()

    threading.Thread(target=run, daemon=True).start()


def _extract_raw(url: str) -> dict[str, Any]:
    started = time.perf_counter()
    with yt_dlp.YoutubeDL(_ydl_options()) as ydl:
        raw = ydl.extract_info(url, download=False, process=False)
        if not raw.get("formats"):  # e.g. a short link: resolve it
            raw = ydl.process_ie_result(raw, download=False)
    _remember(url, raw)
    log.info("looked up %s in %.1fs", url, time.perf_counter() - started)
    return raw


def _get_raw(url: str) -> dict[str, Any]:
    """What yt-dlp knows about a video: remembered, in progress, or looked up now."""
    _wait_for_inflight(url)
    raw = _recall(url)
    return raw if raw is not None else _extract_raw(url)


def prefetch(url: str) -> None:
    """Look a video up in the background, so fetching or downloading it is instant."""
    if _recall(url) is None:
        _start_background(url, lambda: _extract_raw(url))


def _cached_playlist(url: str) -> PlaylistInfo | None:
    entry = _playlists.get(url)
    if entry is None or time.monotonic() - entry[0] > _PLAYLIST_TTL:
        return None
    return entry[1]


def prefetch_playlist(url: str) -> None:
    if _cached_playlist(url) is None:
        _start_background(url, lambda: _extract_playlist(url))


def _ydl_options(**extra: Any) -> dict[str, Any]:
    return {
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "noplaylist": True,
        **extra,
    }


def _selected_size(raw: dict[str, Any], selector: str) -> tuple[int | None, bool]:
    """Ask yt-dlp which streams `selector` would pick, and add up their sizes."""
    try:
        with yt_dlp.YoutubeDL(_ydl_options(format=selector)) as ydl:
            chosen = ydl.process_ie_result(copy.deepcopy(raw), download=False)
    except Exception:
        return None, False
    parts = chosen.get("requested_formats") or [chosen]
    sizes = [p.get("filesize") or p.get("filesize_approx") for p in parts]
    if not sizes or not all(sizes):
        return None, False
    return int(sum(sizes)), any(not p.get("filesize") for p in parts)


def quality_size(raw: dict[str, Any], quality: Quality) -> tuple[int | None, bool]:
    """Download size of `quality` in bytes, and whether it is only an estimate."""
    if quality.audio_only:  # the MP3 is re-encoded: size follows from the bitrate
        duration = raw.get("duration")
        if not duration:
            return None, False
        return int(duration * MP3_BITRATE_KBPS * 1000 / 8), True
    return _selected_size(raw, quality.format_selector)


def _build_qualities(info: dict[str, Any], raw: dict[str, Any]) -> list[Quality]:
    heights = {
        f["height"]
        for f in info.get("formats", [])
        if f.get("height") and f.get("vcodec") not in (None, "none")
    }
    qualities = [
        Quality(f"{h}p", f"bv*[height<={h}]+ba/b[height<={h}]")
        for h in sorted(heights, reverse=True)
    ]
    qualities.append(Quality("Audio only (MP3)", "ba/b", audio_only=True))
    sized = []
    for quality in qualities:
        size, estimate = quality_size(raw, quality)
        sized.append(replace(quality, size_bytes=size, size_is_estimate=estimate))
    return sized


def fetch_info(url: str) -> VideoInfo:
    """Look up a video and build the list of qualities that really exist."""
    started = time.perf_counter()
    raw = _get_raw(url)
    looked_up = time.perf_counter()
    with yt_dlp.YoutubeDL(_ydl_options()) as ydl:
        info = ydl.process_ie_result(copy.deepcopy(raw), download=False)
    if info.get("_type") == "playlist" or info.get("entries") is not None:
        raise ValueError("That link is a playlist, not a single video.")
    qualities = _build_qualities(info, raw if raw.get("formats") else info)
    log.info(
        "fetch_info: lookup %.1fs, qualities and sizes %.1fs (%s)",
        looked_up - started,
        time.perf_counter() - looked_up,
        url,
    )
    return VideoInfo(
        url=url,
        title=info.get("title", "Unknown title"),
        uploader=info.get("uploader") or "Unknown uploader",
        duration=info.get("duration"),
        qualities=qualities,
        thumbnail_url=_pick_thumbnail(info),
    )


def fetch_item_details(url: str, quality: Quality) -> ItemDetails:
    """Look up the title and download size of one video at one quality."""
    raw = _get_raw(url)
    size, estimate = quality_size(raw, quality)
    return ItemDetails(raw.get("title") or "", size, estimate)


def preset_qualities() -> list[Quality]:
    """Qualities that suit any video, for choosing many at once."""
    presets = [
        Quality("Audio only (MP3)", "ba/b", audio_only=True),
        Quality("Best available", "bv*+ba/b"),
    ]
    presets += [
        Quality(f"{h}p", f"bv*[height<={h}]+ba/b[height<={h}]") for h in PRESET_HEIGHTS
    ]
    return presets


def preset_by_label(label: str) -> Quality | None:
    return next((q for q in preset_qualities() if q.label == label), None)


def playlist_from_info(info: dict[str, Any], url: str) -> PlaylistInfo:
    entries = []
    for position, entry in enumerate(info.get("entries") or [], start=1):
        entry = entry or {}
        video_id = str(entry.get("id") or "")
        title = entry.get("title") or "Untitled"
        duration = entry.get("duration")
        entries.append(
            PlaylistEntry(
                index=position,
                video_id=video_id,
                title=title,
                url=f"https://www.youtube.com/watch?v={video_id}",
                duration=int(duration) if duration else None,
                available=bool(_VIDEO_ID.match(video_id))
                and title not in _UNAVAILABLE_TITLES,
            )
        )
    return PlaylistInfo(info.get("title") or "Playlist", url, entries)


def _extract_playlist(url: str) -> PlaylistInfo:
    started = time.perf_counter()
    extra = {"playlistend": MIX_LIMIT} if "list=RD" in url else {}
    options = _ydl_options(noplaylist=False, extract_flat="in_playlist", **extra)
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
    playlist = playlist_from_info(info or {}, url)
    if not playlist.entries:
        raise ValueError("No videos were found in that playlist.")
    _playlists[url] = (time.monotonic(), playlist)
    log.info(
        "listed %d videos of %s in %.1fs",
        len(playlist.entries),
        url,
        time.perf_counter() - started,
    )
    return playlist


def fetch_playlist(url: str) -> PlaylistInfo:
    """List a playlist's videos quickly, without looking up each one."""
    _wait_for_inflight(url)
    return _cached_playlist(url) or _extract_playlist(url)


def download(
    url: str,
    quality: Quality,
    dest_dir: Path,
    on_progress: Callable[[Progress], None],
    cancel_event: threading.Event,
    filename: str | None = None,
) -> Path | None:
    """Download one video and return its final file path.

    Blocks until finished, failed or cancelled.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)

    def progress_hook(d: dict[str, Any]) -> None:
        if cancel_event.is_set():
            raise DownloadCancelledError
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes", 0)
            percent = done / total * 100 if total else 0.0
            on_progress(
                Progress(
                    "downloading", percent, done, total, d.get("speed"), d.get("eta")
                )
            )

    def postprocessor_hook(d: dict[str, Any]) -> None:
        if d["status"] == "started":
            on_progress(Progress("processing", 100.0, 0, None, None, None))

    opts: dict[str, Any] = {
        "format": quality.format_selector,
        "outtmpl": build_outtmpl(dest_dir, filename),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
    }
    if quality.audio_only:
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": str(MP3_BITRATE_KBPS),
            }
        ]
    else:
        opts["merge_output_format"] = "mp4"

    known = _recall(url)

    def run(use_known: bool) -> Any:
        with yt_dlp.YoutubeDL(opts) as ydl:
            if use_known and known is not None:
                return ydl.process_ie_result(copy.deepcopy(known), download=True)
            return ydl.extract_info(url, download=True)

    try:
        try:
            result = run(True)
        except Exception:
            if known is None or cancel_event.is_set():
                raise
            _lookups.pop(url, None)  # stale stream links: look the video up again
            result = run(False)
    except Exception:
        # yt-dlp may wrap our exception, so check the flag instead.
        if cancel_event.is_set():
            raise DownloadCancelledError from None
        raise

    downloads = (result or {}).get("requested_downloads") or []
    if downloads and downloads[0].get("filepath"):
        return Path(downloads[0]["filepath"])
    return None
