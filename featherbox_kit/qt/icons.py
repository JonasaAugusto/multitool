"""Ícones de linha próprios (SVG 24x24, sem material de terceiros)."""

# ruff: noqa: E501

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_PATHS = {
    "back": '<path d="M20 12H4"/><path d="M11 5l-7 7 7 7"/>',
    "home": '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h5v-6h4v6h5V10"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5"/>',
    "settings": '<path d="M4 6h10M18 6h2M4 12h2M10 12h10M4 18h10M18 18h2"/>'
    '<circle cx="16" cy="6" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="16" cy="18" r="2"/>',
    "menu": '<path d="M4 6h16M4 12h16M4 18h16"/>',
    "tool": '<path d="M14 6a4 4 0 005 5l-9 9a2.1 2.1 0 01-3-3z"/><path d="M14 6a4 4 0 015-2l-3 3 1 3 '
    '3-1"/>',
    "qrcode": '<path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4z"/><path d="M14 14h2v2M20 14v2M14 18v2h2'
    'M18 18h2v2"/>',
    "activity": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "save": '<path d="M5 4h11l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6"/>',
    "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "restore": '<path d="M4 4v6h6"/><path d="M5 10a8 8 0 11-1 5"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="M16 16l5 5"/>',
    "logout": '<path d="M14 4H5v16h9M10 12h11M18 8l4 4-4 4"/>',
    "folder": '<path d="M3 6h6l2 2h10v11H3z"/>',
    "file": '<path d="M6 3h8l4 4v14H6zM14 3v5h4"/>',
    "image": '<path d="M4 5h16v14H4z"/><circle cx="9" cy="10" r="1.5"/><path d="M4 17l5-4 4 3 3-3 '
    '4 4"/>',
    "audio": '<path d="M9 18V6l10-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="16" cy="16" r="3"/>',
    "video": '<path d="M3 6h12v12H3zM15 10l6-3v10l-6-3"/>',
    "text": '<path d="M5 6h14M5 11h14M5 16h9"/>',
    "code": '<path d="M9 8l-5 4 5 4M15 8l5 4-5 4"/>',
    "shield": '<path d="M12 3l8 3v6c0 5-4 8-8 9-4-1-8-4-8-9V6z"/>',
    "sparkles": '<path d="M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2zM19 16v5M16.500 18.500h5"/>',
    "cloud": '<path d="M7 18a4 4 0 010-8 6 6 0 0111-1 4.500 4.500 0 01-1 9z"/>',
    "refresh": '<path d="M20 12a8 8 0 11-3-6M20 3v5h-5"/>',
    "play": '<path d="M8 5l11 7-11 7z"/>',
    "stop": '<path d="M6 6h12v12H6z"/>',
}


def builtin_names() -> list[str]:
    return sorted(_PATHS)


def _svg(name: str, color: str) -> bytes:
    body = _PATHS.get(name, _PATHS["tool"])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        f"{body}</svg>"
    ).encode()


def render(data: bytes, size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(data)).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def pixmap(name: str, color: str | QColor, size: int = 24, folder: Path | None = None) -> QPixmap:
    """name é um ícone embutido ou um arquivo .svg dentro de folder (usa currentColor)."""
    color = QColor(color).name()
    if name.endswith(".svg") and folder is not None:
        file = folder / Path(name).name
        if file.is_file():
            return render(file.read_bytes().replace(b"currentColor", color.encode()), size)
    return render(_svg(name, color), size)


def icon(
    name: str,
    color: str | QColor,
    folder: Path | None = None,
    disabled: str | QColor | None = None,
) -> QIcon:
    """``disabled`` é a cor com o botão desligado; sem ela, o Qt clareia ``color``."""
    result = QIcon()
    for size in (20, 24, 40, 48):
        result.addPixmap(pixmap(name, color, size, folder))
        if disabled is not None:
            result.addPixmap(pixmap(name, disabled, size, folder), QIcon.Mode.Disabled)
    return result
