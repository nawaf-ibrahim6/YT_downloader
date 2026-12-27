"""Look and feel: a small stylesheet driven by the system palette, plus icons.

Colours come from the user's own palette, so the app follows light or dark mode
and the system accent colour instead of forcing a theme.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication, QStyle

STYLESHEET = """
QPushButton#primary {
    background-color: palette(highlight);
    color: palette(highlighted-text);
    border: 1px solid palette(highlight);
    border-radius: 6px;
    padding: 6px 18px;
    font-weight: 600;
}
QPushButton#primary:hover { border: 1px solid palette(highlighted-text); }
QPushButton#primary:pressed { padding-top: 7px; padding-bottom: 5px; }
QPushButton#primary:disabled {
    background-color: palette(button);
    color: palette(mid);
    border: 1px solid palette(mid);
}

QFrame#card { border: 1px solid palette(mid); border-radius: 10px; }
QLabel#thumb { background-color: palette(alternate-base); border-radius: 8px; }
QLabel#title { font-size: 14pt; font-weight: 600; }

QFrame#banner { background-color: palette(highlight); border-radius: 8px; }
QFrame#banner QLabel { color: palette(highlighted-text); font-weight: 600; }

QProgressBar {
    border: 1px solid palette(mid);
    border-radius: 6px;
    text-align: center;
    min-height: 18px;
}
QProgressBar::chunk { background-color: palette(highlight); border-radius: 5px; }
"""

ICON_SIZE = QSize(20, 20)


def themed_icon(name: str, fallback: QStyle.StandardPixmap) -> QIcon:
    """A icon from the user's icon theme, or a built-in one if it has none."""
    icon = QIcon.fromTheme(name)
    if icon.isNull():
        icon = QApplication.style().standardIcon(fallback)
    return icon


def rounded_cover_pixmap(
    source: QPixmap, width: int, height: int, radius: int
) -> QPixmap:
    """Scale to fill width x height (cropping the overflow) with rounded corners."""
    screen = QGuiApplication.primaryScreen()
    dpr = screen.devicePixelRatio() if screen else 1.0
    target = QSize(round(width * dpr), round(height * dpr))

    scaled = source.scaled(
        target,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    left = (scaled.width() - target.width()) // 2
    top = (scaled.height() - target.height()) // 2
    cropped = scaled.copy(left, top, target.width(), target.height())

    result = QPixmap(target)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(
        0, 0, target.width(), target.height(), radius * dpr, radius * dpr
    )
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    result.setDevicePixelRatio(dpr)
    return result
