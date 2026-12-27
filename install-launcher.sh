#!/usr/bin/env bash
# Adds YT Grabber to your application menu (and removes it again with --uninstall).
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="$PROJECT_DIR/.venv/bin/yt-grabber"
ICON_SRC="$PROJECT_DIR/src/yt_grabber/resources/yt-grabber.svg"

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
DESKTOP_FILE="$APPS_DIR/yt-grabber.desktop"
ICON_FILE="$ICON_DIR/yt-grabber.svg"

refresh_caches() {
    command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" 2>/dev/null || true
    command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$DATA_HOME/icons/hicolor" 2>/dev/null || true
    command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
}

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -f "$DESKTOP_FILE" "$ICON_FILE"
    refresh_caches
    echo "Removed the YT Grabber launcher."
    exit 0
fi

if [[ ! -x "$BIN" ]]; then
    echo "Could not find $BIN"
    echo "Run 'uv sync' in $PROJECT_DIR first, then run this script again."
    exit 1
fi

mkdir -p "$APPS_DIR" "$ICON_DIR"
cp "$ICON_SRC" "$ICON_FILE"

cat > "$DESKTOP_FILE" << DESKTOP
[Desktop Entry]
Type=Application
Version=1.0
Name=YT Grabber
GenericName=YouTube Downloader
Comment=Browse YouTube and download videos and audio
Exec="$BIN"
Icon=yt-grabber
Terminal=false
Categories=AudioVideo;Video;Network;
Keywords=youtube;download;video;audio;music;
StartupNotify=true
StartupWMClass=yt-grabber
DESKTOP
chmod 644 "$DESKTOP_FILE"

refresh_caches
echo "Installed. Look for \"YT Grabber\" in your application menu."
echo "It runs the code in: $PROJECT_DIR"
echo "(If you move that folder, run this script again.)"