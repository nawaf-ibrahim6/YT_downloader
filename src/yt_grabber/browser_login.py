"""Read a Google login from the user's real browser. No Qt imports here."""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass

import yt_dlp

# (label shown to the user, name yt-dlp uses)
BROWSERS = [
    ("Firefox", "firefox"),
    ("Google Chrome", "chrome"),
    ("Chromium", "chromium"),
    ("Brave", "brave"),
    ("Microsoft Edge", "edge"),
    ("Vivaldi", "vivaldi"),
    ("Opera", "opera"),
]

SIGN_IN_URL = (
    "https://accounts.google.com/ServiceLogin"
    "?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F"
)

_GOOGLE_DOMAINS = ("google.com", "youtube.com")
# If none of these is present, the user isn't signed in (or not finished yet).
_SESSION_COOKIE_NAMES = {"SID", "SAPISID", "__Secure-1PSID", "__Secure-3PSID"}


@dataclass(frozen=True)
class BrowserCookie:
    name: str
    value: str
    domain: str  # a leading "." means "this domain and its subdomains"
    path: str
    secure: bool
    expires: int | None  # unix seconds; None for a session cookie


def browser_from_desktop_id(desktop_id: str) -> str | None:
    """Map e.g. 'google-chrome.desktop' to yt-dlp's browser name."""
    name = desktop_id.lower()
    for needle, browser in (
        ("firefox", "firefox"),
        ("chromium", "chromium"),
        ("chrome", "chrome"),
        ("brave", "brave"),
        ("edge", "edge"),
        ("vivaldi", "vivaldi"),
        ("opera", "opera"),
    ):
        if needle in name:
            return browser
    return None


def detect_default_browser() -> str | None:
    try:
        result = subprocess.run(
            ["xdg-settings", "get", "default-web-browser"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return browser_from_desktop_id(result.stdout.strip())


def _is_google_domain(domain: str) -> bool:
    host = domain.lstrip(".").lower()
    return any(host == d or host.endswith("." + d) for d in _GOOGLE_DOMAINS)


def load_google_cookies(
    browser: str, profile: str | None = None
) -> list[BrowserCookie]:
    """Read the Google and YouTube cookies out of an installed browser.

    Raises an exception with a readable message if the browser's cookies can't
    be found or decrypted (for example a locked keyring).
    """
    spec = (browser, profile) if profile else (browser,)
    options = {"quiet": True, "no_warnings": True, "cookiesfrombrowser": spec}
    with yt_dlp.YoutubeDL(options) as ydl:
        jar = ydl.cookiejar

    now = time.time()
    cookies: list[BrowserCookie] = []
    for c in jar:
        if not _is_google_domain(c.domain):
            continue
        if c.expires and c.expires <= now:
            continue  # already expired
        cookies.append(
            BrowserCookie(
                name=c.name,
                value=c.value or "",
                domain=c.domain,
                path=c.path or "/",
                secure=bool(c.secure),
                expires=int(c.expires) if c.expires else None,
            )
        )
    return cookies


def has_google_session(cookies: list[BrowserCookie]) -> bool:
    return any(c.name in _SESSION_COOKIE_NAMES for c in cookies)
