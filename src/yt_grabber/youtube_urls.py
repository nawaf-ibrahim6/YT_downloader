"""Recognise YouTube video links. No Qt imports in this module."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
}
_SHORT_HOSTS = {"youtu.be", "www.youtu.be"}
_PLAYLIST_ID = re.compile(r"^[A-Za-z0-9_-]{10,}$")
_PATH_STYLE = re.compile(r"^/(?:shorts|live)/([^/?#]+)")


def extract_video_url(url: str) -> str | None:
    """Return a clean single-video URL, or None if `url` isn't a video page.

    Playlist and tracking parameters are dropped, so a video opened from a
    playlist downloads as one video.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    video_id = ""

    if host in _YOUTUBE_HOSTS:
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif match := _PATH_STYLE.match(parsed.path):
            video_id = match.group(1)
    elif host in _SHORT_HOSTS:
        video_id = parsed.path.lstrip("/").split("/")[0]

    if _VIDEO_ID.match(video_id):
        return f"https://www.youtube.com/watch?v={video_id}"
    return None


def extract_playlist_url(url: str) -> str | None:
    """A clean playlist URL if `url` points at (or into) a playlist."""
    parsed = urlparse(url)
    if (parsed.hostname or "").lower() not in _YOUTUBE_HOSTS:
        return None
    if parsed.path not in ("/playlist", "/watch"):
        return None
    query = parse_qs(parsed.query)
    list_id = query.get("list", [""])[0]
    is_mix = list_id.startswith("RD") and len(list_id) > 2
    if not (is_mix or _PLAYLIST_ID.match(list_id)):
        return None
    if list_id.startswith("RD"):
        # A YouTube "Mix" can't be opened on its own, only next to a video, so
        # keep the video in the link. Mixes named RD<video id> carry it in the id.
        video_id = query.get("v", [""])[0] or list_id[2:]
        if _VIDEO_ID.match(video_id):
            return f"https://www.youtube.com/watch?v={video_id}&list={list_id}"
    return f"https://www.youtube.com/playlist?list={list_id}"
